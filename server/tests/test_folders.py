import asyncio
import json
import threading
import time

from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.meeting_intelligence import Intelligence
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


def harness(tmp_path, monkeypatch, chooser):
    calls = []

    async def provider(settings, kind, source, *, messages):
        payload = json.loads(source)
        calls.append(payload)
        result = await chooser(payload)
        yield result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)

    class Engine(Intelligence):
        def __init__(self, *a, **kw):
            super().__init__(*a, provider=provider, **kw)

    monkeypatch.setattr("glean.simple_asr.Intelligence", Engine)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    for user in ["alice", "bob"]:
        auth.bootstrap(user, password_hash("pass"))
    app = create_app(
        Settings(llm_provider="openai"), store, auth_manager=auth, secure_cookies=False
    )
    return store, app, calls


def login(c, name="alice"):
    return {
        "Authorization": "Bearer "
        + c.post(
            "/api/auth/login", json={"username": name, "password": "pass", "client": "ios"}
        ).json()["access_token"]
    }


def record(c, h, name):
    return c.post(
        "/api/asr/recordings", json={"client_recording_id": name, "title": name}, headers=h
    ).json()["recording_id"]


def ready(store, rid, summary):
    row = store.get(rid)
    with store.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result) VALUES (?,?,?,?,?,?)",
            (
                rid,
                row["owner_id"],
                "title",
                "ready",
                1,
                json.dumps({"title": row["title"], "summary": summary}, ensure_ascii=False),
            ),
        )
        db.execute("UPDATE recordings SET summary_search=? WHERE id=?", (summary, rid))


def wait(c, h):
    for _ in range(200):
        result = c.get("/api/folders/organize", headers=h).json()
        if result["status"] in {"completed", "failed"}:
            return result
        time.sleep(0.01)
    raise AssertionError("folder job did not settle")


def test_folder_crud_preserves_records_and_owner(tmp_path, monkeypatch):
    async def choose(p):
        return {"existing_folder_id": None, "proposed_category": None, "confidence": 0}

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        b = login(c, "bob")
        assert c.get("/api/folders", headers=a).json()["items"] == []
        folder = c.post("/api/folders", json={"name": "  灯塔项目 · 春季  "}, headers=a)
        assert folder.status_code == 201
        fid = folder.json()["id"]
        assert (
            c.post("/api/folders", json={"name": "灯塔项目 · 春季"}, headers=a).json()["id"] == fid
        )
        assert c.post("/api/folders", json={"name": "未分类"}, headers=a).status_code == 422
        assert c.patch("/api/folders/" + fid, json={"name": "偷改"}, headers=b).status_code == 404
        rid = record(c, a, "one")
        url = "/api/asr/recordings/" + rid
        foreign = c.post("/api/folders", json={"name": "bob-folder"}, headers=b).json()["id"]
        assert c.patch(url + "/folder", json={"folder_id": foreign}, headers=a).status_code == 404
        assert c.patch(url + "/folder", json={"folder_id": fid}, headers=b).status_code == 404
        row = c.patch(url + "/folder", json={"folder_id": fid}, headers=a).json()
        assert row["folder_locked"] and row["folder_name"] == "灯塔项目 · 春季"
        assert (
            c.get("/api/asr/recordings", params={"folder": fid}, headers=a).json()["items"][0][
                "recording_id"
            ]
            == rid
        )
        assert c.get("/api/asr/recordings", params={"folder": fid}, headers=b).status_code == 404
        assert (
            c.patch("/api/folders/" + fid, json={"name": "客户甲的任意名字"}, headers=a).json()[
                "name"
            ]
            == "客户甲的任意名字"
        )
        assert c.delete("/api/folders/" + fid, headers=b).status_code == 404
        assert c.delete("/api/folders/" + fid, headers=a).status_code == 204
        row = c.get(url, headers=a).json()
        assert row["folder_id"] is None and not row["folder_locked"] and store.get(rid)
        assert not calls


def test_ai_reuses_custom_names_then_lazy_dedup_categories_and_unknown(tmp_path, monkeypatch):
    async def choose(p):
        if "灯塔" in p["summary"]:
            fid = next(f["id"] for f in p["folders"] if f["name"] == "我的灯塔 / Alpha 2026")
            return {"existing_folder_id": fid, "proposed_category": None, "confidence": 0.98}
        if "未知" in p["summary"]:
            return {"existing_folder_id": None, "proposed_category": "日常录音", "confidence": 0.2}
        return {"existing_folder_id": None, "proposed_category": "客户沟通", "confidence": 0.9}

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        fid = c.post("/api/folders", json={"name": "我的灯塔 / Alpha 2026"}, headers=a).json()["id"]
        project = record(c, a, "project")
        ready(store, project, "灯塔项目验收和客户沟通")
        assert len(c.get("/api/folders", headers=a).json()["items"]) == 1
        c.post("/api/folders/organize", json={}, headers=a)
        assert wait(c, a)["status"] == "completed"
        assert c.get("/api/asr/recordings/" + project, headers=a).json()["folder_id"] == fid
        assert [x["name"] for x in c.get("/api/folders", headers=a).json()["items"]] == [
            "我的灯塔 / Alpha 2026"
        ]
        for name, summary in [
            ("work1", "客户业务沟通"),
            ("work2", "本周业务推进"),
            ("unknown", "未知无关文字"),
        ]:
            ready(store, record(c, a, name), summary)
        c.post("/api/folders/organize", json={}, headers=a)
        assert wait(c, a)["status"] == "completed"
        items = c.get("/api/folders", headers=a).json()["items"]
        assert sorted(x["name"] for x in items) == sorted(
            ["客户沟通", "我的灯塔 / Alpha 2026", "日常录音"]
        )
        names = {f["id"]: f["name"] for f in items}
        assert names[fid] == "我的灯塔 / Alpha 2026"
        assert next(f for f in items if f["name"] == "客户沟通")["count"] == 2
        count = len(calls)
        c.post("/api/folders/organize", json={}, headers=a)
        wait(c, a)
        assert len(calls) == count  # All successfully classified items are cached.
        assert c.get("/api/folders", headers=a).json()["system"]["unfiled_count"] == 0
        progress = c.get("/api/folders/organize", headers=a).json()
        assert (
            progress["archived"] == 4
            and progress["unclassified"] == 0
            and progress["pending"] == 0
            and progress["complete"]
        )
        assert c.get("/api/folders", headers=login(c, "bob")).json()["items"] == []


def test_manual_move_wins_inflight_and_failure_does_not_move(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    mode = {"fail": False}

    async def choose(p):
        if mode["fail"]:
            return "{"
        entered.set()
        while not release.is_set():
            await asyncio.sleep(0.005)
        return {"existing_folder_id": None, "proposed_category": "项目讨论", "confidence": 0.99}

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        fid = c.post("/api/folders", json={"name": "手工固定位置"}, headers=a).json()["id"]
        rid = record(c, a, "one")
        ready(store, rid, "项目会议")
        c.post("/api/folders/organize", json={}, headers=a)
        assert entered.wait(1)
        original = c.get("/api/folders/organize", headers=a).json()["run_id"]
        again = c.post("/api/folders/organize", json={}, headers=a).json()
        assert again["run_id"] == original
        c.patch("/api/asr/recordings/" + rid + "/folder", json={"folder_id": fid}, headers=a)
        release.set()
        assert wait(c, a)["status"] == "completed"
        row = c.get("/api/asr/recordings/" + rid, headers=a).json()
        assert row["folder_id"] == fid and row["folder_locked"]
        assert len(c.get("/api/folders", headers=a).json()["items"]) == 1
        count = len(calls)
        c.post("/api/folders/organize", json={}, headers=a)
        wait(c, a)
        assert len(calls) == count
        mode["fail"] = True
        c.post("/api/asr/recordings/" + rid + "/auto-folder", headers=a)
        assert wait(c, a)["status"] == "failed"
        assert c.get("/api/asr/recordings/" + rid, headers=a).json()["folder_id"] == fid


def test_known_synonym_reuse_does_not_rename_or_create(tmp_path, monkeypatch):
    async def choose(p):
        return {"existing_folder_id": None, "proposed_category": "客户沟通", "confidence": 0.9}

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        fid = c.post("/api/folders", json={"name": "客户交流"}, headers=a).json()["id"]
        rid = record(c, a, "客户沟通")
        ready(store, rid, "业务需求")
        c.post("/api/folders/organize", json={}, headers=a)
        wait(c, a)
        assert c.get("/api/asr/recordings/" + rid, headers=a).json()["folder_id"] == fid
        assert [f["name"] for f in c.get("/api/folders", headers=a).json()["items"]] == ["客户交流"]


def test_keyset_twenty_ties_new_insert_scope_and_literal_search(tmp_path, monkeypatch):
    async def choose(p):
        raise AssertionError("no AI during pagination")

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        b = login(c, "bob")
        ids = [record(c, a, "record" + str(i)) for i in range(45)]
        record(c, b, "foreign")
        with store.connect() as db:
            db.execute("UPDATE recordings SET created_at=1000")
        page = c.get("/api/asr/recordings", headers=a).json()
        assert len(page["items"]) == 20 and page["has_more"]
        cursor = page["next_cursor"]
        seen = [r["recording_id"] for r in page["items"]]
        assert (
            c.get(
                "/api/asr/recordings", params={"cursor": cursor, "folder": "unfiled"}, headers=a
            ).status_code
            == 422
        )
        assert (
            c.get(
                "/api/asr/recordings", params={"cursor": cursor, "q": "other"}, headers=a
            ).status_code
            == 422
        )
        assert c.get("/api/asr/recordings", params={"cursor": cursor}, headers=b).status_code == 422
        newest = record(c, a, "brand-new")
        while cursor:
            page = c.get("/api/asr/recordings", params={"cursor": cursor}, headers=a).json()
            assert len(page["items"]) <= 20
            seen.extend(r["recording_id"] for r in page["items"])
            cursor = page["next_cursor"]
        assert len(seen) == len(set(seen)) == 45 and set(seen) == set(ids) and newest not in seen
        assert c.get("/api/asr/recordings", headers=a).json()["items"][0]["recording_id"] == newest
        c.patch("/api/asr/recordings/" + ids[0], json={"title": "100%项目"}, headers=a)
        ready(store, ids[1], "独立摘要检索标记")
        assert [
            r["recording_id"]
            for r in c.get("/api/asr/recordings", params={"q": "%"}, headers=a).json()["items"]
        ] == [ids[0]]
        assert [
            r["recording_id"]
            for r in c.get("/api/asr/recordings", params={"q": "摘要检索"}, headers=a).json()[
                "items"
            ]
        ] == [ids[1]]
        fid = c.post("/api/folders", json={"name": "分页类别"}, headers=a).json()["id"]
        for rid in ids[:25]:
            c.patch("/api/asr/recordings/" + rid + "/folder", json={"folder_id": fid}, headers=a)
        first = c.get("/api/asr/recordings", params={"folder": fid}, headers=a).json()
        second = c.get(
            "/api/asr/recordings", params={"folder": fid, "cursor": first["next_cursor"]}, headers=a
        ).json()
        assert len(first["items"]) == 20 and len(second["items"]) == 5 and not second["has_more"]
        assert not calls


async def test_new_ready_title_auto_classifies_only_when_enabled(tmp_path):
    from glean.folders import FolderService

    calls = []

    async def provider(settings, kind, source, *, messages):
        calls.append(messages[0]["content"])
        if "existing_folder_id" in messages[0]["content"]:
            yield json.dumps(
                {"existing_folder_id": None, "proposed_category": "学习笔记", "confidence": 0.99}
            )
        else:
            yield json.dumps(
                {"title": "培训笔记", "summary": "产品培训与学习知识"}, ensure_ascii=False
            )

    store = RecordingStore(tmp_path / "r.sqlite3")
    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    folders = FolderService(store, engine)
    with store.connect() as db:
        folders.settings(db, "owner")
        db.execute("UPDATE folder_settings SET auto_enabled=1 WHERE owner_id='owner'")
    rid = store.create("new", "", "owner")["id"]
    store.begin(rid)
    store.save(
        rid,
        {
            "type": "result",
            "text": "培训正文",
            "utterances": [],
            "raw_result": {},
            "is_final": True,
        },
    )
    engine.schedule(store.get(rid), "title")
    await asyncio.gather(*engine.tasks)
    await asyncio.gather(*folders.tasks.values())
    row = store.get(rid)
    assert folders.fields(row)["folder_name"] == "学习笔记" and len(calls) == 2
    with store.connect() as db:
        db.execute("UPDATE folder_settings SET auto_enabled=0 WHERE owner_id='owner'")
    second = store.create("disabled", "", "owner")["id"]
    store.begin(second)
    store.save(
        second,
        {
            "type": "result",
            "text": "第二份培训",
            "utterances": [],
            "raw_result": {},
            "is_final": True,
        },
    )
    engine.schedule(store.get(second), "title")
    await asyncio.gather(*engine.tasks)
    assert store.get(second)["folder_id"] is None and len(calls) == 3


def test_manual_title_wins_generated_metadata_and_summary_endpoint(tmp_path, monkeypatch):
    async def choose(p):
        raise AssertionError("no classification")

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        rid = record(c, a, "original")
        ready(store, rid, "独立摘要")
        with store.connect() as db:
            db.execute(
                "UPDATE meeting_outputs SET result=? WHERE recording_id=?",
                (json.dumps({"title": "旧生成标题", "summary": "独立摘要"}), rid),
            )
        c.patch("/api/asr/recordings/" + rid, json={"title": "用户手动标题"}, headers=a)
        for suffix in ["", "/title", "/summary"]:
            assert (
                c.get("/api/asr/recordings/" + rid + suffix, headers=a).json()["title"]
                == "用户手动标题"
            )


def test_create_in_folder_is_atomic_manual_and_selection_does_not_drift(tmp_path, monkeypatch):
    async def choose(p):
        raise AssertionError("selected folder recordings must not classify")

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        b = login(c, "bob")
        fid = c.post("/api/folders", json={"name": "录音目标"}, headers=a).json()["id"]
        other = c.post("/api/folders", json={"name": "另一目标"}, headers=a).json()["id"]
        foreign = c.post("/api/folders", json={"name": "别人的夹"}, headers=b).json()["id"]
        body = {"client_recording_id": "record-in-folder", "title": "用户录音", "folder_id": fid}
        created = c.post("/api/asr/recordings", json=body, headers=a)
        assert created.status_code == 201 and created.json()["folder_id"] == fid
        rid = created.json()["recording_id"]
        assert store.get(rid)["folder_source"] == "manual"
        store.begin(rid)
        store.save(
            rid,
            {
                "type": "result",
                "text": "最终文字",
                "utterances": [],
                "raw_result": {},
                "is_final": True,
            },
        )
        ready(store, rid, "本录音摘要")
        c.get("/api/asr/recordings", params={"folder": other}, headers=a)
        c.post("/api/asr/recordings", json={**body, "folder_id": other}, headers=a)
        c.post("/api/folders/organize", json={}, headers=a)
        wait(c, a)
        result = c.get("/api/asr/recordings/" + rid, headers=a).json()
        assert result["folder_id"] == fid and result["folder_locked"] and not calls
        assert (
            c.post(
                "/api/asr/recordings",
                json={"client_recording_id": "foreign", "folder_id": foreign},
                headers=a,
            ).status_code
            == 404
        )
        assert (
            c.post(
                "/api/asr/recordings",
                json={"client_recording_id": "missing", "folder_id": "missing"},
                headers=a,
            ).status_code
            == 404
        )
        unfiled = c.post(
            "/api/asr/recordings",
            json={"client_recording_id": "virtual", "folder_id": None},
            headers=a,
        ).json()["recording_id"]
        assert not c.get("/api/asr/recordings/" + unfiled, headers=a).json()["folder_locked"]
        deleted = c.post("/api/folders", json={"name": "即将删除"}, headers=a).json()["id"]
        c.delete("/api/folders/" + deleted, headers=a)
        assert (
            c.post(
                "/api/asr/recordings",
                json={"client_recording_id": "deleted-folder", "folder_id": deleted},
                headers=a,
            ).status_code
            == 404
        )


def test_twenty_folder_cap_duplicate_reuse_and_ai_unclassified(tmp_path, monkeypatch):
    async def choose(p):
        assert p["max_folders"] == 20
        return {
            "existing_folder_id": p["folders"][0]["id"],
            "proposed_category": None,
            "confidence": 0.2,
        }

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        for i in range(20):
            assert (
                c.post("/api/folders", json={"name": "自定义" + str(i)}, headers=a).status_code
                == 201
            )
        assert c.post("/api/folders", json={"name": "自定义0"}, headers=a).status_code == 200
        r = c.post("/api/folders", json={"name": "第二十一夹"}, headers=a)
        assert r.status_code == 422 and r.json()["error"] == {
            "code": "folder_limit_reached",
            "limit": 20,
            "current": 20,
        }
        rid = record(c, a, "旅行")
        ready(store, rid, "准备暑假旅行规划")
        c.post("/api/folders/organize", json={}, headers=a)
        result = wait(c, a)
        assert (
            result["unclassified"] == 0
            and result["pending"] == 0
            and result["archived"] == 1
            and result["failed"] == 0
        )
        folders = c.get("/api/folders", headers=a).json()
        assert (
            folders["folder_limit"] == 20
            and folders["remaining"] == 0
            and len(folders["items"]) == 20
        )
        # Older above-limit accounts retain every existing folder and may reuse names.
        uid = store.get(rid)["owner_id"]
        with store.connect() as db:
            db.execute(
                "INSERT INTO folders(id,owner_id,name,name_key,kind,created_at) VALUES (?,?,?,?,?,?)",
                ("legacy-over", uid, "历史超额", "历史超额", "manual", time.time()),
            )
        assert len(c.get("/api/folders", headers=a).json()["items"]) == 21
        assert c.post("/api/folders", json={"name": "历史超额"}, headers=a).status_code == 200


def test_recording_date_filter_before_pagination_shanghai_and_cursor(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    async def choose(p):
        raise AssertionError("date listing must not call AI")

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    stamp = datetime(2026, 10, 17, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
    with TestClient(app) as c:
        a = login(c)
        b = login(c, "bob")
        ids = [record(c, a, "date-" + str(i)) for i in range(25)]
        before = record(c, a, "date-before")
        after = record(c, a, "date-after")
        record(c, b, "date-foreign")
        with store.connect() as db:
            db.execute("UPDATE recordings SET created_at=?", (stamp + 1,))
            db.execute("UPDATE recordings SET created_at=? WHERE id=?", (stamp - 0.001, before))
            db.execute("UPDATE recordings SET created_at=? WHERE id=?", (stamp + 86400, after))
            db.execute("UPDATE recordings SET created_at=? WHERE id=?", (stamp, ids[0]))
            db.execute("UPDATE recordings SET created_at=? WHERE id=?", (stamp + 86399.999, ids[1]))
        dates = {"date_from": "2026-10-17", "date_to": "2026-10-17"}
        first = c.get("/api/asr/recordings", params=dates, headers=a).json()
        assert len(first["items"]) == 20 and first["has_more"]
        cursor = first["next_cursor"]
        second = c.get("/api/asr/recordings", params={**dates, "cursor": cursor}, headers=a).json()
        seen = [v["recording_id"] for p in [first, second] for v in p["items"]]
        assert (
            len(seen) == len(set(seen)) == 25 and set(seen) == set(ids) and not second["has_more"]
        )
        for changed in [
            {},
            {"date_from": "2026-10-16", "date_to": "2026-10-17"},
            {"date_from": "2026-10-17"},
        ]:
            assert (
                c.get(
                    "/api/asr/recordings", params={**changed, "cursor": cursor}, headers=a
                ).status_code
                == 422
            )
        for invalid in [
            {"date_from": "2026-10-18", "date_to": "2026-10-17"},
            {"date_from": "2026-02-30"},
            {"date_to": "20261017"},
            {"date_from": ""},
        ]:
            assert c.get("/api/asr/recordings", params=invalid, headers=a).status_code == 422
        assert [
            v["recording_id"]
            for v in c.get(
                "/api/asr/recordings", params={"date_to": "2026-10-16"}, headers=a
            ).json()["items"]
        ] == [before]
        assert [
            v["recording_id"]
            for v in c.get(
                "/api/asr/recordings", params={"date_from": "2026-10-18"}, headers=a
            ).json()["items"]
        ] == [after]
        assert (
            len(
                c.get("/api/asr/recordings", params={**dates, "q": "date-24"}, headers=a).json()[
                    "items"
                ]
            )
            == 1
        )
        assert not calls


def test_candidate_multiple_folders_union_dates_intersection_and_stable_cursor(
    tmp_path, monkeypatch
):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    async def choose(p):
        raise AssertionError("candidate query must not call AI")

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        b = login(c, "bob")
        fa = c.post("/api/folders", json={"name": "甲"}, headers=a).json()["id"]
        fb = c.post("/api/folders", json={"name": "乙"}, headers=a).json()["id"]
        foreign = c.post("/api/folders", json={"name": "外部"}, headers=b).json()["id"]
        ids = [record(c, a, "candidate-" + str(i)) for i in range(25)]
        excluded = record(c, a, "excluded")
        old = record(c, a, "old")
        record(c, b, "foreign")
        with store.connect() as db:
            db.execute(
                "UPDATE recordings SET created_at=?",
                (datetime(2026, 10, 17, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp(),),
            )
            for rid in ids[:15]:
                db.execute("UPDATE recordings SET folder_id=? WHERE id=?", (fa, rid))
            db.execute("UPDATE recordings SET folder_id=? WHERE id=?", (fb, excluded))
            db.execute("UPDATE recordings SET created_at=1 WHERE id=?", (old,))
        base = [("date_from", "2026-10-17"), ("date_to", "2026-10-17")]
        selected = base + [("folder_ids", fa), ("folder_ids", "unfiled")]
        first = c.get("/api/asr/recordings", params=selected, headers=a).json()
        assert len(first["items"]) == 20 and first["has_more"]
        cursor = first["next_cursor"]
        second = c.get(
            "/api/asr/recordings",
            params=base
            + [
                ("folder_ids", "unfiled"),
                ("folder_ids", fa),
                ("folder_ids", fa),
                ("cursor", cursor),
            ],
            headers=a,
        )
        assert second.status_code == 200
        second = second.json()
        assert (
            {v["recording_id"] for p in [first, second] for v in p["items"]} == set(ids)
            and len(second["items"]) == 5
            and not second["has_more"]
        )
        assert (
            c.get(
                "/api/asr/recordings",
                params=base + [("folder_ids", fa), ("cursor", cursor)],
                headers=a,
            ).status_code
            == 422
        )
        assert (
            c.get("/api/asr/recordings", params=base + [("cursor", cursor)], headers=a).status_code
            == 422
        )
        assert (
            len(
                c.get("/api/asr/recordings", params=selected + [("folder", fa)], headers=a).json()[
                    "items"
                ]
            )
            == 15
        )
        assert (
            len(
                c.get(
                    "/api/asr/recordings", params=base + [("folder_ids", "unfiled")], headers=a
                ).json()["items"]
            )
            == 10
        )
        assert (
            c.get("/api/asr/recordings", params={"folder_ids": foreign}, headers=a).status_code
            == 404
        )
        for bad in ["", "all"]:
            assert (
                c.get("/api/asr/recordings", params={"folder_ids": bad}, headers=a).status_code
                == 422
            )
        assert not calls


def test_explicit_organization_rechecks_unfiled_and_preserves_manual_folders(tmp_path, monkeypatch):
    mode = {"match": False}

    async def choose(payload):
        if not mode["match"]:
            return {"existing_folder_id": None, "proposed_category": None, "confidence": 0.1}
        return {
            "existing_folder_id": next(
                f["id"] for f in payload["folders"] if f["name"] == "软件测试"
            ),
            "proposed_category": None,
            "confidence": 0.99,
        }

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        fid = c.post("/api/folders", json={"name": "软件测试"}, headers=a).json()["id"]
        uncertain = record(c, a, "unfiled-ready")
        ready(store, uncertain, "录音界面出现闪烁，需要排查软件问题")
        manual = record(c, a, "manual-unfiled-ready")
        ready(store, manual, "软件测试结果")
        c.patch("/api/asr/recordings/" + manual + "/folder", json={"folder_id": None}, headers=a)
        pinned = record(c, a, "manual-pinned")
        ready(store, pinned, "手工指定目录")
        c.patch("/api/asr/recordings/" + pinned + "/folder", json={"folder_id": fid}, headers=a)
        pending = record(c, a, "no-summary")
        c.patch("/api/asr/recordings/" + pending + "/folder", json={"folder_id": None}, headers=a)
        c.post("/api/folders/organize", json={}, headers=a)
        assert wait(c, a)["status"] == "failed"
        assert len(calls) == 2 and store.get(uncertain)["folder_id"] is None
        mode["match"] = True
        c.post("/api/folders/organize", json={}, headers=a)
        assert wait(c, a)["status"] == "completed"
        assert len(calls) == 4
        assert store.get(uncertain)["folder_id"] == fid and store.get(manual)["folder_id"] == fid
        assert (
            store.get(pinned)["folder_id"] == fid and store.get(pinned)["folder_source"] == "manual"
        )
        assert (
            store.get(pending)["folder_id"] is None
            and store.get(pending)["folder_source"] == "none"
        )
        c.post("/api/folders/organize", json={}, headers=a)
        assert wait(c, a)["status"] == "completed"
        assert len(calls) == 4  # Filed recordings are not billed again for unchanged input.
        assert [f["name"] for f in c.get("/api/folders", headers=a).json()["items"]] == ["软件测试"]


def test_enabling_auto_and_moving_to_unfiled_reclassifies_ready_content(tmp_path, monkeypatch):
    async def choose(payload):
        return {
            "existing_folder_id": next(
                f["id"] for f in payload["folders"] if f["name"] == "软件测试"
            ),
            "proposed_category": None,
            "confidence": 0.99,
        }

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        fid = c.post("/api/folders", json={"name": "软件测试"}, headers=a).json()["id"]
        rid = record(c, a, "legacy-manual-unfiled")
        ready(store, rid, "软件界面和录音功能测试")
        # Historical unfiled markers must not be treated as custom-folder locks.
        with store.connect() as db:
            db.execute("UPDATE recordings SET folder_source='manual' WHERE id=?", (rid,))
        c.patch("/api/folders/settings", json={"auto_enabled": True}, headers=a)
        assert wait(c, a)["status"] == "completed" and store.get(rid)["folder_id"] == fid
        c.patch("/api/asr/recordings/" + rid + "/folder", json={"folder_id": None}, headers=a)
        assert (
            wait(c, a)["status"] == "completed"
            and store.get(rid)["folder_id"] == fid
            and len(calls) == 2
        )
        pending = record(c, a, "pending-no-summary")
        c.patch("/api/asr/recordings/" + pending + "/folder", json={"folder_id": None}, headers=a)
        assert store.get(pending)["folder_id"] is None and len(calls) == 2
        c.patch("/api/asr/recordings/" + rid + "/folder", json={"folder_id": fid}, headers=a)
        c.post("/api/folders/organize", json={}, headers=a)
        wait(c, a)
        assert store.get(rid)["folder_source"] == "manual" and len(calls) == 2


async def test_automatic_title_ready_accepts_legacy_manual_unfiled(tmp_path):
    from glean.folders import FolderService

    async def provider(settings, kind, source, *, messages):
        yield json.dumps(
            {"existing_folder_id": None, "proposed_category": "软件测试", "confidence": 0.99}
        )

    store = RecordingStore(tmp_path / "r.sqlite3")
    engine = Intelligence(store, Settings(llm_provider="openai"), provider)
    folders = FolderService(store, engine)
    rid = store.create("legacy-auto", "", "owner")["id"]
    ready(store, rid, "软件功能测试结果")
    with store.connect() as db:
        folders.settings(db, "owner")
        db.execute("UPDATE folder_settings SET auto_enabled=1 WHERE owner_id='owner'")
        db.execute("UPDATE recordings SET folder_source='manual' WHERE id=?", (rid,))
    folders.on_ready("owner", rid)
    await asyncio.gather(*folders.tasks.values())
    row = store.get(rid)
    assert folders.fields(row)["folder_name"] == "软件测试" and row["folder_source"] == "ai"


def test_unclear_content_does_not_create_a_catchall_folder(tmp_path, monkeypatch):
    async def choose(payload):
        return {"existing_folder_id": None, "proposed_category": "其他录音", "confidence": 0.99}

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        rid = record(c, a, "unclear")
        ready(store, rid, "零散问候，没有明确议题")
        c.post("/api/folders/organize", json={}, headers=a)
        assert wait(c, a)["status"] == "failed"
        assert store.get(rid)["folder_id"] is None
        assert c.get("/api/folders", headers=a).json()["items"] == []


def test_unfiled_move_during_active_classification_does_not_drop_result(tmp_path, monkeypatch):
    entered = threading.Event()
    release = threading.Event()

    async def choose(payload):
        entered.set()
        while not release.is_set():
            await asyncio.sleep(0.005)
        return {
            "existing_folder_id": next(
                f["id"] for f in payload["folders"] if f["name"] == "软件测试"
            ),
            "proposed_category": None,
            "confidence": 0.99,
        }

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        fid = c.post("/api/folders", json={"name": "软件测试"}, headers=a).json()["id"]
        rid = record(c, a, "during-classification")
        ready(store, rid, "录音软件测试")
        c.post("/api/folders/organize", json={}, headers=a)
        assert entered.wait(1)
        c.patch("/api/asr/recordings/" + rid + "/folder", json={"folder_id": None}, headers=a)
        release.set()
        assert wait(c, a)["status"] == "completed"
        assert store.get(rid)["folder_id"] == fid and len(calls) == 1


def test_missing_or_over_limit_choice_is_failure_not_success(tmp_path, monkeypatch):
    async def choose(payload):
        return {"existing_folder_id": None, "proposed_category": "旅行规划", "confidence": 0.99}

    store, app, calls = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        for i in range(20):
            c.post("/api/folders", json={"name": "分类" + str(i)}, headers=a)
        rid = record(c, a, "limit-invalid")
        ready(store, rid, "旅行计划")
        c.post("/api/folders/organize", json={}, headers=a)
        result = wait(c, a)
        assert result["status"] == "failed" and result["failed"] == 1
        assert store.get(rid)["folder_id"] is None
        assert len(c.get("/api/folders", headers=a).json()["items"]) == 20


def test_deleted_folder_tombstone_preserves_name_members_and_rejects_all_entrypoints(
    tmp_path, monkeypatch
):
    async def choose(p):
        return {"existing_folder_id": None, "proposed_category": None, "confidence": 0}

    store, app, _ = harness(tmp_path, monkeypatch, choose)
    with TestClient(app) as c:
        a = login(c)
        fid = c.post("/api/folders", json={"name": "保留历史"}, headers=a).json()["id"]
        rid = record(c, a, "soft-folder")
        url = "/api/asr/recordings/" + rid
        c.patch(url + "/folder", json={"folder_id": fid}, headers=a).raise_for_status()
        assert c.delete("/api/folders/" + fid, headers=a).status_code == 204
        assert c.get("/api/folders", headers=a).json()["items"] == []
        assert c.get(url, headers=a).json()["folder_id"] is None
        with store.connect() as db:
            row = db.execute("SELECT * FROM folders WHERE id=?", (fid,)).fetchone()
            assert row["deleted_at"] and row["name"] == "保留历史"
            assert json.loads(row["deleted_memberships"])[0]["id"] == rid
            assert json.loads(row["deleted_memberships"])[0]["folder_source"] == "manual"
        assert c.patch("/api/folders/" + fid, json={"name": "不得改"}, headers=a).status_code == 404
        assert c.patch(url + "/folder", json={"folder_id": fid}, headers=a).status_code == 404
        assert c.get("/api/asr/recordings", params={"folder": fid}, headers=a).status_code == 404
        assert (
            c.post(
                "/api/asr/recordings",
                json={"client_recording_id": "dead-folder", "folder_id": fid},
                headers=a,
            ).status_code
            == 404
        )
        assert (
            c.post(
                "/api/asr/text-imports",
                json={
                    "client_import_id": "dead-folder",
                    "text": "不能放入已删夹",
                    "folder_id": fid,
                },
                headers=a,
            ).status_code
            == 404
        )
        second = c.post("/api/folders", json={"name": "保留历史"}, headers=a)
        assert second.status_code == 201 and second.json()["id"] != fid
        with store.connect() as db:
            assert db.execute("SELECT count(*) FROM folders").fetchone()[0] == 2


def test_legacy_folder_schema_upgrade_preserves_rows_and_is_repeatable(tmp_path, monkeypatch):
    import sqlite3

    path = tmp_path / "r.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE folders(id TEXT PRIMARY KEY,owner_id TEXT NOT NULL,name TEXT NOT NULL,name_key TEXT NOT NULL,kind TEXT NOT NULL,created_at REAL NOT NULL,UNIQUE(owner_id,name_key))"
        )
        db.execute("INSERT INTO folders VALUES ('legacy','owner','旧文件夹','旧文件夹','manual',1)")

    async def choose(p):
        return {"existing_folder_id": None, "proposed_category": None, "confidence": 0}

    for _ in range(2):
        store, app, _ = harness(tmp_path, monkeypatch, choose)
        with store.connect() as db:
            row = db.execute("SELECT * FROM folders WHERE id='legacy'").fetchone()
            assert (
                row["name"] == "旧文件夹"
                and row["deleted_at"] is None
                and row["deleted_memberships"] == "[]"
            )
