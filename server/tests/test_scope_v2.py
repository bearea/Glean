"""Synthetic SQL/API only: no provider requests."""

import json
import uuid

from fastapi.testclient import TestClient
from test_knowledge_chat import login, setup


def manual(**kw):
    return (
        dict(
            type="global",
            selector_version=2,
            mode="manual",
            folder_ids=[],
            recording_ids=[],
            exclude_recording_ids=[],
            **{},
        )
        | kw
    )


def ranged(**kw):
    return (
        dict(
            type="global",
            selector_version=2,
            mode="range",
            folder_ids=[],
            date_from=None,
            date_to=None,
        )
        | kw
    )


def folder(store, uid, name, stamp=100):
    fid = uuid.uuid4().hex
    with store.connect() as db:
        db.execute(
            "INSERT INTO folders(id,owner_id,name,name_key,kind,created_at) VALUES (?,?,?,?,?,?)",
            (fid, uid, name, name.casefold(), "manual", stamp),
        )
    return fid


def record(store, uid, title, fid=None, stamp=100):
    rid = store.create(uuid.uuid4().hex, title, uid, folder_id=fid)["id"]
    with store.connect() as db:
        db.execute("UPDATE recordings SET created_at=? WHERE id=?", (stamp, rid))
    return rid


def post(c, h, url, scope, **kw):
    return c.post("/api/chat/scope/" + url, headers=h, json=dict(scope=scope, **kw))


def test_scope_union_counts_search_lazy_pages_and_hidden_exclusions(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        other, oid = login(c, "bob")
        fid = folder(store, uid, "项目讨论")
        f2 = folder(store, uid, "学习笔记")
        foreign = folder(store, oid, "项目讨论")
        ids = [
            record(store, uid, "项目" if i == 0 else "普通录音", fid, 100 + i // 2)
            for i in range(45)
        ]
        extra = record(store, uid, "项目外部", f2)
        secret = record(store, oid, "项目机密", foreign)
        scope = manual(
            folder_ids=[fid], recording_ids=[ids[0], extra, extra], exclude_recording_ids=[ids[1]]
        )
        p = post(c, h, "preview", scope).json()
        assert p["selected_count"] == 45 and p["can_save"]
        assert len(p["scope"]["recording_ids"]) == 2
        directory = post(c, h, "candidates", scope, view="folders", q="项目").json()
        f = next(x for x in directory["items"] if x["id"] == fid)
        assert (
            f["total_count"] == 45
            and f["matched_count"] == 45
            and f["selected_count"] == 44
            and f["selection"] == "partial"
            and f["match_kind"] == "folder"
        )
        assert (
            "recordings" not in f and foreign not in str(directory) and secret not in str(directory)
        )
        found = []
        cursor = None
        while True:
            page = post(
                c, h, "candidates", scope, view="recordings", folder_id=fid, q="项目", cursor=cursor
            ).json()
            assert len(page["items"]) <= 20
            found += page["items"]
            cursor = page["next_cursor"]
            if not cursor:
                break
        assert len(found) == 45 and len({x["id"] for x in found}) == 45
        assert [(x["created_at"], x["id"]) for x in found] == sorted(
            [(x["created_at"], x["id"]) for x in found], reverse=True
        )
        assert next(x for x in found if x["id"] == ids[1])["selected"] is False
        # Child-only match restricts expansion; full-folder action ignores that search/page.
        sub = post(c, h, "candidates", scope, view="folders", q="外部").json()
        assert (
            len(sub["items"]) == 1
            and sub["items"][0]["id"] == f2
            and sub["items"][0]["match_kind"] == "recording"
        )
        page = post(c, h, "candidates", scope, view="recordings", folder_id=f2, q="外部").json()
        assert [x["id"] for x in page["items"]] == [extra]
        cleared = post(
            c,
            h,
            "preview",
            scope,
            action={"type": "toggle_folder", "folder_id": fid, "selected": False},
        ).json()
        assert (
            cleared["scope"]["recording_ids"] == [extra]
            and cleared["scope"]["exclude_recording_ids"] == []
            and cleared["selected_count"] == 1
        )
        selected = post(
            c,
            h,
            "preview",
            scope,
            action={"type": "toggle_folder", "folder_id": fid, "selected": True},
        ).json()
        assert selected["scope"]["exclude_recording_ids"] == [] and selected["selected_count"] == 46
        one = post(
            c,
            h,
            "preview",
            selected["scope"],
            action={"type": "select_record", "recording_id": ids[0], "selected": False},
        ).json()
        assert (
            ids[0] not in one["scope"]["recording_ids"]
            and ids[0] in one["scope"]["exclude_recording_ids"]
            and one["selected_count"] == 45
        )
        back = post(
            c,
            h,
            "preview",
            one["scope"],
            action={"type": "select_record", "recording_id": ids[0], "selected": True},
        ).json()
        assert back["selected_count"] == 46
        first = post(c, h, "candidates", scope, view="recordings", folder_id=fid).json()[
            "next_cursor"
        ]
        assert (
            post(
                c, other, "candidates", manual(), view="recordings", folder_id=foreign, cursor=first
            ).status_code
            == 422
        )
        assert (
            post(
                c,
                h,
                "candidates",
                scope,
                view="recordings",
                folder_id=fid,
                q="different",
                cursor=first,
            ).status_code
            == 422
        )
        assert calls == []


def test_range_legacy_and_dynamic_unbounded_folder(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        fid = folder(store, uid, "多条")
        elsewhere = folder(store, uid, "其他")
        # More than the legacy 200 explicit ID cap, with no scope member materialization.
        ids = [record(store, uid, "录音", fid, 1792195200) for i in range(205)]
        extra = record(store, uid, "外部", elsewhere, 1792195200)
        scope = manual(folder_ids=[fid])
        assert post(c, h, "preview", scope).json()["selected_count"] == 205
        record(store, uid, "新增", fid, 1792195200)
        assert post(c, h, "preview", scope).json()["selected_count"] == 206
        with store.connect() as db:
            db.execute("UPDATE recordings SET deleted_at=1 WHERE id=?", (ids[-1],))
        assert post(c, h, "preview", scope).json()["selected_count"] == 205
        legacy = {"type": "global", "folder_ids": [fid], "recording_ids": [extra]}
        assert post(c, h, "preview", legacy).json()["selected_count"] == 0
        assert (
            post(
                c,
                h,
                "preview",
                ranged(folder_ids=[fid], date_from="2026-10-17", date_to="2026-10-17"),
            ).json()["selected_count"]
            == 205
        )
        assert post(c, h, "preview", ranged(date_to="2026-10-16")).json()["selected_count"] == 0
        assert post(c, h, "preview", ranged()).json()["selected_count"] == 206
        assert post(c, h, "preview", {"type": "global"}).json()["scope"] == {
            "type": "global",
            "folder_ids": [],
            "recording_ids": [],
            "date_from": None,
            "date_to": None,
        }
        assert calls == []


def test_validation_owner_version_limits_and_empty(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        b, oid = login(c, "bob")
        fid = folder(store, uid, "文件夹")
        rid = record(store, uid, "录音", fid)
        secret = record(store, oid, "secret")
        assert post(c, h, "preview", manual()).json() == {
            "scope": manual(),
            "selected_count": 0,
            "can_save": False,
        }
        for scope in [manual(recording_ids=[secret]), manual(exclude_recording_ids=[secret])]:
            assert post(c, h, "preview", scope).status_code == 404
        with store.connect() as db:
            db.execute("UPDATE recordings SET deleted_at=1 WHERE id=?", (secret,))
        assert post(c, b, "preview", manual(exclude_recording_ids=[secret])).status_code == 404
        bad = [
            manual(date_from=None),
            ranged(recording_ids=[]),
            ranged(selector_version=3),
            manual(recording_ids=["x"] * 2001),
            manual(exclude_recording_ids=["x"] * 2001),
            {"type": "global", "recording_ids": ["x"] * 201},
        ]
        for scope in bad:
            assert post(c, h, "preview", scope).status_code == 422
        assert (
            post(
                c,
                h,
                "preview",
                ranged(),
                action={"type": "toggle_folder", "folder_id": fid, "selected": True},
            ).status_code
            == 422
        )
        assert (
            post(
                c, h, "candidates", manual(), view="recordings", folder_id=fid, limit=21
            ).status_code
            == 422
        )
        assert (
            post(c, h, "candidates", manual(), view="folders", cursor="not-json").status_code == 422
        )
        assert (
            c.post("/api/chat/conversations", headers=h, json={"scope": manual()}).status_code
            == 422
        )
        conv = c.post("/api/chat/conversations", headers=h, json={"scope": ranged()}).json()
        url = "/api/chat/conversations/" + conv["id"]
        assert (
            c.patch(
                url, headers=h, json={"scope": {"type": "global"}, "expected_scope_revision": 1}
            ).status_code
            == 409
        )
        assert (
            c.patch(url, headers=h, json={"scope": manual(recording_ids=[rid])}).status_code == 422
        )
        changed = c.patch(
            url,
            headers=h,
            json={"scope": manual(recording_ids=[rid]), "expected_scope_revision": 1},
        )
        assert changed.status_code == 200 and changed.json()["scope_revision"] == 2
        assert (
            c.patch(
                url,
                headers=h,
                json={"scope": manual(recording_ids=[rid]), "expected_scope_revision": 1},
            ).status_code
            == 409
        )
        assert (
            c.patch(
                url, headers=h, json={"scope": manual(), "expected_scope_revision": 2}
            ).status_code
            == 422
        )
        assert c.get("/api/asr/capabilities", headers=h).json()["scope_selector_versions"] == [1, 2]
        assert calls == []


def test_history_snapshot_revision_and_generating_guard(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = record(store, uid, "录音")
        legacy = {"type": "global", "recording_ids": [rid]}
        conv = c.post("/api/chat/conversations", headers=h, json={"scope": legacy}).json()
        cid = conv["id"]
        snapshot = json.dumps(conv["scope"])
        with store.connect() as db:
            # Use actual existing schema to prove snapshots are not rewritten by PATCH.
            cols = [dict(r) for r in db.execute("PRAGMA table_info(chat_messages)")]
            assert cols
            db.execute(
                "INSERT INTO chat_messages(id,owner_id,scope,role,content,status,created_at,scope_snapshot) VALUES (?,?,?,?,?,?,?,?)",
                ("history", uid, cid, "user", "问题", "failed", 1, snapshot),
            )
        changed = c.patch(
            "/api/chat/conversations/" + cid,
            headers=h,
            json={"scope": manual(recording_ids=[rid]), "expected_scope_revision": 1},
        )
        assert changed.status_code == 200, changed.text
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT scope_snapshot FROM chat_messages WHERE id=?", ("history",)
                ).fetchone()[0]
                == snapshot
            )
            db.execute("UPDATE chat_messages SET status='generating' WHERE id='history'")
        blocked = c.patch(
            "/api/chat/conversations/" + cid,
            headers=h,
            json={"scope": ranged(), "expected_scope_revision": 2},
        )
        assert blocked.status_code == 409
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT scope_revision FROM conversations WHERE id=?", (cid,)
                ).fetchone()[0]
                == 2
            )
        assert calls == []


def test_action_limits_and_directory_keyset_are_explicit(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        fid = folder(store, uid, "很多条")
        folder(store, uid, "其他")
        with store.connect() as db:
            db.executemany(
                "INSERT INTO recordings(id,client_id,title,owner_id,created_at,status,folder_id) VALUES (?,?,?,?,?,'created',?)",
                [(f"r{i}", f"client{i}", "录音", uid, 100, fid) for i in range(2001)],
            )
        scope = manual(folder_ids=[fid], exclude_recording_ids=[f"r{i}" for i in range(2000)])
        response = post(
            c,
            h,
            "preview",
            scope,
            action={"type": "select_record", "recording_id": "r2000", "selected": False},
        )
        assert (
            response.status_code == 422
            and response.json()["error"]["code"] == "scope_selection_limit"
        )
        selected = post(
            c,
            h,
            "preview",
            scope,
            action={"type": "toggle_folder", "folder_id": fid, "selected": True},
        ).json()
        assert (
            selected["selected_count"] == 2001 and selected["scope"]["exclude_recording_ids"] == []
        )
        fixed = manual(recording_ids=[f"r{i}" for i in range(2000)])
        assert (
            post(
                c,
                h,
                "preview",
                fixed,
                action={"type": "select_record", "recording_id": "r2000", "selected": True},
            ).status_code
            == 422
        )
        for i in range(22):
            folder(store, uid, "目录" + str(i), 100 + i // 2)
        result = []
        cursor = None
        while True:
            page = post(c, h, "candidates", manual(), view="folders", cursor=cursor).json()
            result += page["items"]
            cursor = page["next_cursor"]
            if not cursor:
                break
        assert len(result) == 25 and len({x["id"] for x in result}) == 25
        assert calls == []
