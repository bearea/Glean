"""Read-only draft scope projection; never enumerates folder members into the scope."""

import base64
import hashlib
import json
import math
from typing import Literal

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from glean.core.domain import Problem

from .knowledge import SCOPE_ADAPTER, ScopeInput


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FolderAction(Strict):
    type: Literal["toggle_folder"]
    folder_id: str = Field(min_length=1, max_length=128)
    selected: bool


class RecordAction(Strict):
    type: Literal["select_record"]
    recording_id: str = Field(min_length=1, max_length=128)
    selected: bool


class Preview(Strict):
    scope: ScopeInput
    resolve_legacy: bool = False
    action: FolderAction | RecordAction | None = None
    actions: list[FolderAction | RecordAction] = Field(default_factory=list, max_length=256)

    @model_validator(mode="after")
    def exclusive_actions(self):
        if {"action", "actions"} <= self.model_fields_set:
            raise ValueError("action_and_actions_are_mutually_exclusive")
        return self


class Candidates(Strict):
    scope: ScopeInput
    actions: list[FolderAction | RecordAction] = Field(default_factory=list, max_length=256)
    view: Literal["folders", "recordings"]
    folder_id: str | None = Field(default=None, min_length=1, max_length=128)
    q: str = Field(default="", max_length=200)
    limit: Literal[20] = 20
    cursor: str | None = Field(default=None, max_length=1024)


class ScopeCandidates:
    def __init__(self, knowledge):
        self.knowledge = knowledge
        self.store = knowledge.store

    def folder(self, db, uid, fid):
        if fid == "unfiled":
            return {"id": "unfiled", "name": "未分类", "created_at": 0.0}
        row = db.execute(
            "SELECT id,name,created_at FROM folders WHERE deleted_at IS NULL AND id=? AND owner_id=?",
            (fid, uid),
        ).fetchone()
        if not row:
            raise Problem("scope_not_found", "文件夹范围不可用", 404)
        return dict(row)

    @staticmethod
    def folder_clause(fid):
        return ("r.folder_id IS NULL", []) if fid == "unfiled" else ("r.folder_id=?", [fid])

    def action(self, db, uid, scope, action, *, validate_result=True):
        if action is None:
            return scope
        if scope.get("mode") != "manual":
            raise Problem("scope_action_requires_manual", "此操作仅支持按录音选择", 422)
        folders = set(scope["folder_ids"])
        records = set(scope["recording_ids"])
        excluded = set(scope["exclude_recording_ids"])
        if isinstance(action, FolderAction):
            self.folder(db, uid, action.folder_id)
            clause, args = self.folder_clause(action.folder_id)
            # Only inspect bounded explicit IDs, never load all members of a large folder.
            bounded = records | excluded
            members = set()
            if bounded:
                members = {
                    r["id"]
                    for r in db.execute(
                        "SELECT r.id FROM recordings r WHERE r.owner_id=? AND r.deleted_at IS NULL AND "
                        + clause
                        + " AND r.id IN ("
                        + ",".join("?" for _ in bounded)
                        + ")",
                        [uid, *args, *bounded],
                    )
                }
            if action.selected:
                folders.add(action.folder_id)
            else:
                folders.discard(action.folder_id)
                records -= members
            excluded -= members
        else:
            row = db.execute(
                "SELECT folder_id FROM recordings WHERE owner_id=? AND id=? AND deleted_at IS NULL",
                (uid, action.recording_id),
            ).fetchone()
            if not row:
                raise Problem("scope_not_found", "录音范围不可用", 404)
            covered = (row["folder_id"] or "unfiled") in folders
            rid = action.recording_id
            if action.selected:
                excluded.discard(rid)
                if not covered:
                    records.add(rid)
            else:
                records.discard(rid)
                if covered:
                    excluded.add(rid)
        result = dict(
            scope,
            folder_ids=sorted(folders),
            recording_ids=sorted(records),
            exclude_recording_ids=sorted(excluded),
        )
        if not validate_result:
            return result
        try:
            return SCOPE_ADAPTER.validate_python(result).model_dump(mode="json")
        except ValidationError as exc:
            raise Problem("scope_selection_limit", "选择项超过上限，请缩小范围", 422) from exc

    def reduce_actions(self, db, uid, scope, actions):
        # The caller holds one read snapshot. No intermediate scope is persisted.
        # Pending optimistic choices may temporarily exceed the ID cap and then
        # be undone. Permissions remain per-step; only the final draft is savable.
        for index, action in enumerate(actions):
            scope = self.action(db, uid, scope, action, validate_result=index == len(actions) - 1)
        return scope

    def preview(self, uid, body):
        with self.store.connect() as db:
            db.execute("BEGIN")
            scope = self.knowledge.validate_scope(uid, body.scope.model_dump(mode="json"), db)
            if body.resolve_legacy:
                if scope.get("selector_version") is not None:
                    raise Problem("scope_resolution_requires_legacy", "仅旧范围需要转换", 422)
                if body.action is not None or body.actions:
                    raise Problem("scope_resolution_with_action", "旧范围转换不能同时修改选择", 422)
                if scope.get("recording_ids"):
                    # v1 explicit IDs are bounded to 200. Filter the full old AND clause
                    # in one SQL query; never widen folder/date AND into a union.
                    clause, args = self.knowledge.where(uid, scope)
                    ids = [
                        row["id"]
                        for row in db.execute(
                            "SELECT r.id FROM recordings r WHERE " + clause + " ORDER BY r.id", args
                        )
                    ]
                    scope = {
                        "type": "global",
                        "selector_version": 2,
                        "mode": "manual",
                        "folder_ids": [],
                        "recording_ids": ids,
                        "exclude_recording_ids": [],
                    }
                else:
                    scope = {
                        "type": "global",
                        "selector_version": 2,
                        "mode": "range",
                        "folder_ids": scope["folder_ids"],
                        "date_from": scope["date_from"],
                        "date_to": scope["date_to"],
                    }
            scope = self.reduce_actions(
                db, uid, scope, [body.action] if body.action is not None else body.actions
            )
            count = self.knowledge.scope_count(db, uid, scope)
            return {
                "scope": scope,
                "selected_count": count,
                "can_save": scope.get("mode") != "manual" or count > 0,
            }

    @staticmethod
    def fingerprint(uid, body):
        return hashlib.sha256(
            json.dumps([uid, body.view, body.folder_id, body.q], ensure_ascii=False).encode()
        ).hexdigest()

    def boundary(self, uid, body):
        if not body.cursor:
            return None
        try:
            value = json.loads(
                base64.b64decode(
                    body.cursor + "=" * (-len(body.cursor) % 4), altchars=b"-_", validate=True
                )
            )
            if (
                not isinstance(value, list)
                or len(value) != 3
                or value[2] != self.fingerprint(uid, body)
            ):
                raise ValueError()
            stamp, rid, _ = value
            if (
                isinstance(stamp, bool)
                or not isinstance(stamp, (int, float))
                or not math.isfinite(stamp)
                or not isinstance(rid, str)
                or not 1 <= len(rid) <= 128
            ):
                raise ValueError()
            return stamp, rid
        except (ValueError, TypeError, UnicodeError) as exc:
            raise Problem("invalid_cursor", "分页游标无效，请重新加载", 422) from exc

    def cursor(self, uid, body, row):
        return (
            base64.urlsafe_b64encode(
                json.dumps(
                    [row["created_at"], row["id"], self.fingerprint(uid, body)],
                    separators=(",", ":"),
                ).encode()
            )
            .decode()
            .rstrip("=")
        )

    def candidates(self, uid, body):
        if body.view == "folders" and body.folder_id is not None:
            raise Problem("invalid_scope_view", "目录视图不接受文件夹ID", 422)
        if body.view == "recordings" and body.folder_id is None:
            raise Problem("invalid_scope_view", "请指定展开的文件夹", 422)
        boundary = self.boundary(uid, body)
        with self.store.connect() as db:
            db.execute("BEGIN")
            scope = self.knowledge.validate_scope(uid, body.scope.model_dump(mode="json"), db)
            scope = self.reduce_actions(db, uid, scope, body.actions)
            selected, selected_args = self.knowledge.where(uid, scope)
            if body.view == "recordings":
                folder = self.folder(db, uid, body.folder_id)
                clause, args = self.folder_clause(body.folder_id)
                where = "r.owner_id=? AND r.deleted_at IS NULL AND " + clause
                params = [uid, *args]
                parent_match = bool(body.q and body.q.casefold() in folder["name"].casefold())
                if body.q and not parent_match:
                    where += " AND instr(lower(r.title),lower(?))>0"
                    params.append(body.q)
                if boundary:
                    where += " AND (r.created_at<? OR (r.created_at=? AND r.id<?))"
                    params.extend([boundary[0], boundary[0], boundary[1]])
                rows = [
                    dict(r)
                    for r in db.execute(
                        "SELECT r.id,r.title,r.created_at,r.folder_id,("
                        + selected
                        + ") AS selected FROM recordings r WHERE "
                        + where
                        + " ORDER BY r.created_at DESC,r.id DESC LIMIT 21",
                        [*selected_args, *params],
                    )
                ]
                for row in rows:
                    row["selected"] = bool(row["selected"])
            else:
                # The catalogue is small; counts stay in SQL. No member rows are fetched.
                folders = [
                    dict(r)
                    for r in db.execute(
                        "SELECT id,name,created_at FROM folders WHERE deleted_at IS NULL AND owner_id=?",
                        (uid,),
                    )
                ]
                folders.append(self.folder(db, uid, "unfiled"))
                rows = []
                for folder in folders:
                    clause, args = self.folder_clause(folder["id"])
                    parent_match = bool(body.q and body.q.casefold() in folder["name"].casefold())
                    matched = (
                        "1" if not body.q or parent_match else "instr(lower(r.title),lower(?))>0"
                    )
                    matched_args = [] if matched == "1" else [body.q]
                    counts = db.execute(
                        "SELECT COUNT(*) AS total_count,COALESCE(SUM("
                        + matched
                        + "),0) AS matched_count,COALESCE(SUM("
                        + selected
                        + "),0) AS selected_count,COALESCE(SUM(("
                        + matched
                        + ") AND ("
                        + selected
                        + ")),0) AS matched_selected_count FROM recordings r WHERE r.owner_id=? AND r.deleted_at IS NULL AND "
                        + clause,
                        [*matched_args, *selected_args, *matched_args, *selected_args, uid, *args],
                    ).fetchone()
                    if body.q and not parent_match and not counts["matched_count"]:
                        continue
                    row = (
                        folder
                        | dict(counts)
                        | {
                            "match_kind": ("folder" if parent_match else "recording")
                            if body.q
                            else None
                        }
                    )
                    row["selection"] = (
                        "all"
                        if row["total_count"] and row["selected_count"] == row["total_count"]
                        else "partial"
                        if row["selected_count"]
                        else "none"
                    )
                    if boundary and (row["created_at"], row["id"]) >= boundary:
                        continue
                    rows.append(row)
                rows.sort(key=lambda row: (row["created_at"], row["id"]), reverse=True)
            return {
                "items": rows[:20],
                "next_cursor": self.cursor(uid, body, rows[19]) if len(rows) > 20 else None,
            }


def install_scope_candidates(app, knowledge, owner):
    service = ScopeCandidates(knowledge)

    def error(exc):
        return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, exc.status)

    @app.post("/api/chat/scope/preview")
    def preview(body: Preview, request: Request):
        try:
            return service.preview(owner(request), body)
        except Problem as exc:
            return error(exc)

    @app.post("/api/chat/scope/candidates")
    def candidates(body: Candidates, request: Request):
        try:
            return service.candidates(owner(request), body)
        except Problem as exc:
            return error(exc)
