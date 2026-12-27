"""Ordered, read-only batch equivalence and candidate projection."""

from fastapi.testclient import TestClient
from test_knowledge_chat import login, setup
from test_legacy_scope_resolver import snapshot
from test_scope_v2 import folder, manual, post, ranged, record


def test_batch_equals_sequential_actions_hidden_members_and_last_count_once(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        fid = folder(store, uid, "大夹")
        outside = folder(store, uid, "外夹")
        ids = [record(store, uid, "录音", fid, i) for i in range(45)]
        extra = record(store, uid, "散选", outside)
        base = manual(
            folder_ids=[fid], recording_ids=[ids[0], extra], exclude_recording_ids=[ids[1], ids[-1]]
        )
        actions = [
            {"type": "select_record", "recording_id": ids[-2], "selected": False},
            {"type": "toggle_folder", "folder_id": fid, "selected": False},
            {"type": "select_record", "recording_id": ids[-1], "selected": True},
            {"type": "toggle_folder", "folder_id": fid, "selected": True},
            {"type": "select_record", "recording_id": ids[2], "selected": False},
        ]
        before = snapshot(store)
        canonical = base
        for action in actions:
            response = post(c, h, "preview", canonical, action=action)
            assert response.status_code == 200
            canonical = response.json()["scope"]
        expected = response.json()
        from glean.knowledge import Knowledge

        original = Knowledge.scope_count
        counts = []

        def count(self, *args):
            counts.append(1)
            return original(self, *args)

        monkeypatch.setattr(Knowledge, "scope_count", count)
        result = post(c, h, "preview", base, actions=actions)
        assert result.status_code == 200 and result.json() == expected and counts == [1]
        assert result.json()["selected_count"] == 45 and result.json()["scope"][
            "exclude_recording_ids"
        ] == [ids[2]]
        directory = post(c, h, "candidates", base, actions=actions, view="folders").json()
        entry = next(x for x in directory["items"] if x["id"] == fid)
        assert entry["selected_count"] == 44 and entry["selection"] == "partial"
        first = post(
            c, h, "candidates", base, actions=actions, view="recordings", folder_id=fid
        ).json()
        second = post(
            c,
            h,
            "candidates",
            base,
            actions=actions,
            view="recordings",
            folder_id=fid,
            cursor=first["next_cursor"],
        ).json()
        third = post(
            c,
            h,
            "candidates",
            base,
            actions=actions,
            view="recordings",
            folder_id=fid,
            cursor=second["next_cursor"],
        ).json()
        rows = first["items"] + second["items"] + third["items"]
        assert len(rows) == 45 and sum(x["selected"] for x in rows) == 44
        assert snapshot(store) == before and calls == []


def test_action_order_is_preserved_and_errors_are_atomic(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        b, oid = login(c, "bob")
        fid = folder(store, uid, "夹")
        rid = record(store, uid, "录音", fid)
        foreign = record(store, oid, "私密")
        base = manual(folder_ids=[fid])
        off = {"type": "select_record", "recording_id": rid, "selected": False}
        all_on = {"type": "toggle_folder", "folder_id": fid, "selected": True}
        before = snapshot(store)
        assert post(c, h, "preview", base, actions=[off, all_on]).json()["selected_count"] == 1
        assert post(c, h, "preview", base, actions=[all_on, off]).json()["selected_count"] == 0
        forbidden = {"type": "select_record", "recording_id": foreign, "selected": True}
        for url, kw in [("preview", {}), ("candidates", {"view": "folders"})]:
            assert post(c, h, url, base, actions=[off, forbidden], **kw).status_code == 404
            assert post(c, h, url, base, actions=[off] * 257, **kw).status_code == 422
            assert post(c, h, url, base, actions=[off] * 256, **kw).status_code == 200
            assert post(c, h, url, ranged(), actions=[off], **kw).status_code == 422
        assert post(c, h, "preview", base, action=off, actions=[]).status_code == 422
        assert (
            post(
                c, h, "preview", {"type": "global"}, resolve_legacy=True, actions=[off]
            ).status_code
            == 422
        )
        assert post(c, h, "preview", base, actions=[]).json() == post(c, h, "preview", base).json()
        assert (
            post(c, h, "candidates", base, view="folders", actions=[]).json()
            == post(c, h, "candidates", base, view="folders").json()
        )
        assert snapshot(store) == before and calls == []


def test_latest_final_scope_recovers_from_transient_explicit_id_overflow(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        with store.connect() as db:
            db.executemany(
                "INSERT INTO recordings(id,client_id,title,owner_id,created_at,status) VALUES (?,?,?,?,?,'created')",
                [(f"r{i}", f"c{i}", "合成", uid, 100) for i in range(2001)],
            )
        base = manual(recording_ids=sorted(f"r{i}" for i in range(2000)))
        select = {"type": "select_record", "recording_id": "r2000", "selected": True}
        undo = dict(select, selected=False)
        before = snapshot(store)
        # A final over-limit scope still fails, including the legacy single action.
        assert post(c, h, "preview", base, action=select).status_code == 422
        assert post(c, h, "preview", base, actions=[select]).status_code == 422
        # The user can undo an optimistic over-limit choice before settling.
        response = post(c, h, "preview", base, actions=[select, undo])
        assert response.status_code == 200, response.text
        assert response.json() == {"scope": base, "selected_count": 2000, "can_save": True}
        directory = post(c, h, "candidates", base, actions=[select, undo], view="folders")
        assert (
            directory.status_code == 200 and directory.json()["items"][0]["selected_count"] == 2000
        )
        assert snapshot(store) == before and calls == []
