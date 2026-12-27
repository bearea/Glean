"""One read-only request resolves old AND scopes without broadening permissions."""

import json

from fastapi.testclient import TestClient
from test_knowledge_chat import login, setup
from test_scope_v2 import folder, manual, post, ranged, record


def snapshot(store):
    with store.connect() as db:
        return {
            t: db.execute("SELECT * FROM " + t + " ORDER BY rowid").fetchall()
            for t in ["recordings", "conversations", "chat_messages", "chat_scope_changes"]
        }


def test_legacy_mixed_and_resolves_once_without_writes(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        fid = folder(store, uid, "目标")
        other = folder(store, uid, "其他")
        yes = record(store, uid, "符合", fid, 1792195200)
        wrong_folder = record(store, uid, "其他夹", other, 1792195200)
        wrong_date = record(store, uid, "旧日期", fid, 100)
        record(store, uid, "未选ID", fid, 1792195200)
        legacy = {
            "type": "global",
            "folder_ids": [fid],
            "recording_ids": [yes, wrong_folder, wrong_date],
            "date_from": "2026-10-17",
            "date_to": "2026-10-17",
        }
        created = c.post("/api/chat/conversations", headers=h, json={"scope": legacy}).json()
        before = snapshot(store)
        resolved = post(c, h, "preview", legacy, resolve_legacy=True)
        assert resolved.status_code == 200, resolved.text
        assert resolved.json() == {
            "scope": manual(recording_ids=[yes]),
            "selected_count": 1,
            "can_save": True,
        }
        assert snapshot(store) == before
        unchanged = post(c, h, "preview", legacy).json()
        assert (
            unchanged["scope"]["recording_ids"] == sorted([yes, wrong_folder, wrong_date])
            and unchanged["selected_count"] == 1
        )
        assert snapshot(store) == before and calls == []
        with store.connect() as db:
            assert (
                json.loads(
                    db.execute(
                        "SELECT scope_filter FROM conversations WHERE id=?", (created["id"],)
                    ).fetchone()[0]
                )
                == unchanged["scope"]
            )


def test_empty_intersection_range_and_pure_ids(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        fid = folder(store, uid, "空夹")
        rid = record(store, uid, "录音")
        empty = post(
            c,
            h,
            "preview",
            {"type": "global", "folder_ids": [fid], "recording_ids": [rid]},
            resolve_legacy=True,
        ).json()
        assert empty == {"scope": manual(), "selected_count": 0, "can_save": False}
        assert post(c, h, "preview", {"type": "global"}, resolve_legacy=True).json() == {
            "scope": ranged(),
            "selected_count": 1,
            "can_save": True,
        }
        scoped = post(
            c,
            h,
            "preview",
            {"type": "global", "folder_ids": [fid], "date_to": "2026-10-17"},
            resolve_legacy=True,
        ).json()
        assert scoped == {
            "scope": ranged(folder_ids=[fid], date_to="2026-10-17"),
            "selected_count": 0,
            "can_save": True,
        }
        assert post(
            c, h, "preview", {"type": "global", "recording_ids": [rid]}, resolve_legacy=True
        ).json()["scope"] == manual(recording_ids=[rid])
        assert calls == []


def test_legacy_owner_deleted_version_and_action_guards(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        b, oid = login(c, "bob")
        fid = folder(store, uid, "夹")
        rid = record(store, uid, "录音", fid)
        foreign = record(store, oid, "机密")
        before = snapshot(store)
        assert (
            post(
                c, h, "preview", {"type": "global", "recording_ids": [foreign]}, resolve_legacy=True
            ).status_code
            == 404
        )
        assert (
            post(
                c, b, "preview", {"type": "global", "folder_ids": [fid]}, resolve_legacy=True
            ).status_code
            == 404
        )
        assert (
            post(c, h, "preview", manual(recording_ids=[rid]), resolve_legacy=True).status_code
            == 422
        )
        assert (
            post(
                c,
                h,
                "preview",
                {"type": "global"},
                resolve_legacy=True,
                action={"type": "toggle_folder", "folder_id": fid, "selected": True},
            ).status_code
            == 422
        )
        assert snapshot(store) == before
        with store.connect() as db:
            db.execute("UPDATE recordings SET deleted_at=1 WHERE id=?", (rid,))
        assert (
            post(
                c, h, "preview", {"type": "global", "recording_ids": [rid]}, resolve_legacy=True
            ).status_code
            == 404
        )
        assert calls == []


def test_legacy_resolution_keeps_shanghai_calendar_boundaries_and_v2_preview(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        fid = folder(store, uid, "日期边界")
        start = datetime(2026, 10, 17, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        ids = [
            record(store, uid, "边界录音", fid, stamp)
            for stamp in [start - 0.001, start, start + 86400 - 0.001, start + 86400]
        ]
        legacy = {
            "type": "global",
            "folder_ids": [fid],
            "recording_ids": ids,
            "date_from": "2026-10-17",
            "date_to": "2026-10-17",
        }
        before = snapshot(store)
        resolved = post(c, h, "preview", legacy, resolve_legacy=True).json()
        assert resolved == {
            "scope": manual(recording_ids=sorted(ids[1:3])),
            "selected_count": 2,
            "can_save": True,
        }
        current = manual(folder_ids=[fid], exclude_recording_ids=[ids[0]])
        assert post(c, h, "preview", current).json() == {
            "scope": current,
            "selected_count": 3,
            "can_save": True,
        }
        assert snapshot(store) == before and calls == []
