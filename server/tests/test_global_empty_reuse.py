"""Latest-only empty global Chat reuse, with real local SQLite transactions."""

import uuid
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from test_knowledge_chat import login, setup
from test_scope_v2 import manual, record


def create(c, h, scope=None, title="新对话"):
    result = c.post(
        "/api/chat/conversations",
        headers=h,
        json={"scope": scope or {"type": "global"}, "title": title},
    )
    assert result.status_code == 201, result.text
    return result.json()


def message(store, uid, cid, role="user", status="failed"):
    with store.connect() as db:
        db.execute(
            "INSERT INTO chat_messages(id,owner_id,scope,role,content,status,created_at) VALUES (?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, uid, cid, role, "synthetic", status, 1),
        )


def test_latest_empty_reuses_canonical_scope_and_title_and_all_messages_count(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        b, other = login(c, "bob")
        rid = record(store, uid, "录音")
        first = create(c, h, title="原标题")
        again = create(c, h, manual(recording_ids=[rid]), "新标题")
        assert (
            again["id"] == first["id"]
            and again["scope"] == first["scope"]
            and again["title"] == "原标题"
            and again["scope_revision"] == 1
        )
        assert create(c, b)["id"] != first["id"]
        latest = first
        for role, status in [
            ("user", "failed"),
            ("assistant", "failed"),
            ("user", "completed"),
            ("assistant", "completed"),
        ]:
            message(store, uid, latest["id"], role, status)
            new = create(c, h)
            assert new["id"] != latest["id"]
            assert create(c, h)["id"] == new["id"]
            latest = new
        with store.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM chat_scope_changes").fetchone()[0] == 0
            assert (
                db.execute("SELECT title FROM conversations WHERE id=?", (first["id"],)).fetchone()[
                    0
                ]
                == "原标题"
            )
        assert calls == []


def test_only_latest_global_nonempty_does_not_reuse_older_empty_or_deleted(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        old = create(c, h)
        message(store, uid, old["id"])
        latest = create(c, h)
        message(store, uid, latest["id"])
        with store.connect() as db:
            db.execute("DELETE FROM chat_messages WHERE scope=?", (old["id"],))
            # Artificially newer local and deleted conversations must be ignored.
            for cid, scope_type, deleted in [
                ("recording-scoped", "recording", None),
                ("deleted-global", "global", 1),
            ]:
                db.execute(
                    "INSERT INTO conversations(id,owner_id,recording_id,title,context,scope_type,created_at,updated_at,deleted_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        cid,
                        uid,
                        "missing",
                        "ignored",
                        "{}",
                        scope_type,
                        9999999999,
                        9999999999,
                        deleted,
                    ),
                )
        new = create(c, h)
        assert new["id"] not in [old["id"], latest["id"], "recording-scoped", "deleted-global"]
        assert create(c, h)["id"] == new["id"] and calls == []


def test_concurrent_creates_produce_one_empty_global(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as client:
        h, uid = login(client)

        def request(_):
            # One application lifespan; independent transports exercise real SQLite writers.
            c = TestClient(app)
            try:
                return create(c, h)["id"]
            finally:
                c.close()

        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(request, range(16)))
        assert len(set(ids)) == 1
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT COUNT(*) FROM conversations WHERE owner_id=? AND scope_type='global' AND deleted_at IS NULL",
                    (uid,),
                ).fetchone()[0]
                == 1
            )
        assert calls == []


def test_latest_creation_order_uses_id_tie_break_and_not_updated_at(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        with store.connect() as db:
            for cid, updated in [("aaa", 999999), ("zzz", 1)]:
                db.execute(
                    "INSERT INTO conversations(id,owner_id,recording_id,title,context,scope_type,scope_filter,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (cid, uid, "", cid, "{}", "global", '{"type":"global"}', 100, updated),
                )
        assert create(c, h)["id"] == "zzz" and calls == []
