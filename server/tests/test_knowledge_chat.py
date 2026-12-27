import asyncio
import json
import time
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.knowledge import CitationGuard, Knowledge, tokens
from glean.meeting_intelligence import Intelligence
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore


def bundle(text):
    return {
        "minutes": {
            "sections": [{"heading": "纪要内容", "content": text}],
            "decisions": [],
            "action_items": [],
            "open_questions": [],
        },
        "mindmap": {"label": "主题", "children": []},
    }


def setup(tmp_path, monkeypatch, reply=None, title_reply=None, max_input=50000):
    calls = []

    async def provider(settings, kind, source, *, messages):
        if kind == "title":
            if title_reply:
                async for delta in title_reply(messages):
                    yield delta
            else:
                yield json.dumps({"title": "合成纪要问答"})
            return
        calls.append(messages)
        if reply:
            async for delta in reply(messages):
                yield delta
        else:
            yield "依据资料[S"
            yield "1]。"
            yield "非法引文[S999]。"

    class Engine(Intelligence):
        def __init__(self, *a, **kw):
            super().__init__(*a, provider=provider, **kw)

    monkeypatch.setattr("glean.simple_asr.Intelligence", Engine)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    for user in ["alice", "bob"]:
        auth.bootstrap(user, password_hash("pass"))
    app = create_app(
        Settings(llm_provider="openai", llm_max_input_characters=max_input),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )
    return store, auth, app, calls


def login(c, user="alice"):
    data = c.post(
        "/api/auth/login", json={"username": user, "password": "pass", "client": "ios"}
    ).json()
    return {"Authorization": "Bearer " + data["access_token"]}, data["user"]["id"]


def seed(store, uid, text, title="合成会议", revision=1, created_at=None):
    rid = store.create(uuid.uuid4().hex, title, uid)["id"]
    with store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision) VALUES (?,?,?,?,?,?,?)",
            (
                rid,
                uid,
                "summary",
                "ready",
                1,
                json.dumps(bundle(text), ensure_ascii=False),
                revision,
            ),
        )
        if created_at is not None:
            db.execute("UPDATE recordings SET created_at=? WHERE id=?", (created_at, rid))
    return rid


def conv(c, h, scope=None):
    r = c.post("/api/chat/conversations", json={"scope": scope or {"type": "global"}}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def events(response):
    result = []
    kind = ""
    for line in response.text.splitlines():
        if line.startswith("event: "):
            kind = line[7:]
        elif line.startswith("data: "):
            result.append((kind, json.loads(line[6:])))
    return result


def ask(c, h, cid, message="预算依据是什么", key=None):
    r = c.post(
        "/api/chat/conversations/" + cid + "/messages",
        json={"message": message, "client_message_id": key or uuid.uuid4().hex},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return events(r)


def test_full_sources_guard_owner_and_fixed_version_edit_delete(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "预算9万元，不增加预算。张三周五提交测试报告。")
        seed(store, other, "机密预算98万元。")
        conversation = conv(c, a)
        cid = conversation["id"]
        answer = ask(c, a, cid, key="one")
        done = next(v for k, v in answer if k == "done")
        assert (
            done["coverage"]["complete"]
            and done["coverage"]["read_documents"] == 1
            and done["citations"] == ["S1"]
            and done["invalid_citations_removed"]
        )
        output = "".join(v["text"] for k, v in answer if k == "delta")
        assert "[S999]" not in output and "[引用不可用]" in output
        cards = next(v["items"] for k, v in answer if k == "sources")
        assert (
            cards[0]["recording_id"] == rid
            and cards[0]["audio_ref"] is None
            and cards[0]["offset_unit"] == "unicode_codepoint"
        )
        assert "98万" not in json.dumps(answer, ensure_ascii=False)
        url = cards[0]["view_url"]
        source = c.get(url, headers=a)
        assert (
            source.status_code == 200
            and source.json()["minutes_version"] == 1
            and "9万" in source.json()["minutes"]["sections"][0]["content"]
        )
        assert c.get(url, headers=b).status_code == 404
        assert c.get(url.replace("/S1", "/S999"), headers=a).status_code == 404
        assert (
            c.post(
                "/api/chat/conversations",
                json={"scope": {"type": "global", "recording_ids": [rid]}},
                headers=b,
            ).status_code
            == 404
        )
        assert (
            c.post(
                "/api/chat/conversations/" + cid + "/messages",
                json={"message": "again", "client_message_id": "one"},
                headers=a,
            ).status_code
            == 409
        )
        # Editing minutes creates v2; previous answer still opens v1, next question gets v2.
        edit = c.patch(
            "/api/asr/recordings/" + rid + "/minutes",
            json=bundle("预算17万元，旧预算已撤销。"),
            headers=a,
        )
        assert edit.status_code == 200 and edit.json()["minutes_version"] == 2
        assert "9万" in c.get(url, headers=a).json()["minutes"]["sections"][0]["content"]
        newer = ask(c, a, cid)
        newcards = next(v["items"] for k, v in newer if k == "sources")
        assert all(s["minutes_version"] == 2 for s in newcards)
        assert "9万" not in json.dumps(calls[-1], ensure_ascii=False) and "17万" in json.dumps(
            calls[-1], ensure_ascii=False
        )
        assert next(v for k, v in newer if k == "retrieval" and v["phase"] == "ready")[
            "materials_changed"
        ]
        assert c.delete("/api/asr/recordings/" + rid, headers=b).status_code == 404
        assert c.delete("/api/asr/recordings/" + rid, headers=a).status_code == 204
        assert c.get(url, headers=a).status_code == 404
        history = c.get("/api/chat/conversations/" + cid + "/messages", headers=a).json()["items"]
        assistant = [m for m in history if m["role"] == "assistant"]
        assert (
            assistant[0]["sources"][0]["status"] == "deleted"
            and assistant[0]["sources"][0]["excerpt"] == ""
        )
        count = len(calls)
        empty = ask(c, a, cid)
        assert (
            next(v for k, v in empty if k == "done")["response_origin"] == "coverage_notice"
            and len(calls) == count
        )
        assert c.get("/api/asr/recordings/" + rid, headers=a).status_code == 404


def test_125_documents_tail_fact_fts_short_name_and_exhaustive_boundary(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        target = None
        for i in range(125):
            text = (
                "唯一预算９万元，负责人张三，编号A17。"
                if i == 120
                else "一般纪要没有特别事项。" + ("背景讨论。" * 100)
            )
            rid = seed(store, uid, text, title="会议" + str(i))
            if i == 120:
                target = rid
        seed(store, other, "预算98万元，负责人张三，编号A17。")
        store.create("pending", "未生成", uid)["id"]
        cid = conv(c, a)["id"]
        answer = ask(c, a, cid, "张三预算9万元A17")
        ready = next(v for k, v in answer if k == "retrieval" and v["phase"] == "ready")
        coverage = ready["coverage"]
        assert (
            coverage["eligible_recordings"] == 126
            and coverage["ready_documents"] == 125
            and coverage["pending_recordings"] == 1
            and coverage["mode"] == "retrieval"
            and not coverage["complete"]
        )
        assert ready["retrieval_backend"] == "fts5_bm25"
        sources = next(v["items"] for k, v in answer if k == "sources")
        assert any(s["recording_id"] == target for s in sources) and all(
            "98万" not in s["excerpt"] for s in sources
        )
        count = len(calls)
        all_result = ask(c, a, cid, "列出所有会议全部待办并给费用合计")
        done = next(v for k, v in all_result if k == "done")
        assert (
            done["response_origin"] == "coverage_notice"
            and done["coverage"]["mode"] == "insufficient"
            and done["coverage"]["omitted_reason"] == "budget_exceeded"
            and len(calls) == count
        )
        # A two-character name and a single character use authorized local matching.
        short = ask(c, a, cid, "张")
        assert any(
            s["recording_id"] == target for k, v in short if k == "sources" for s in v["items"]
        )
        rebuilt = c.post("/api/chat/index/rebuild", headers=a)
        assert rebuilt.status_code == 200 and rebuilt.json()["rebuilt_documents"] == 125


def test_folder_and_shanghai_date_scope_and_move_invalidation(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        fid = c.post("/api/folders", json={"name": "项目甲"}, headers=a).json()["id"]
        other = c.post("/api/folders", json={"name": "项目乙"}, headers=a).json()["id"]
        stamp = datetime(2026, 10, 17, 0, 1, tzinfo=ZoneInfo("Asia/Shanghai")).timestamp()
        rid = seed(store, uid, "项目甲预算9万元。", created_at=stamp)
        seed(store, uid, "前一天预算8万元。", created_at=stamp - 86400)
        c.patch("/api/asr/recordings/" + rid + "/folder", json={"folder_id": fid}, headers=a)
        cid = conv(
            c,
            a,
            {
                "type": "global",
                "folder_ids": [fid],
                "date_from": "2026-10-17",
                "date_to": "2026-10-17",
            },
        )["id"]
        first = ask(c, a, cid)
        cards = next(v["items"] for k, v in first if k == "sources")
        assert len(cards) == 1 and cards[0]["recording_id"] == rid
        c.patch("/api/asr/recordings/" + rid + "/folder", json={"folder_id": other}, headers=a)
        assert c.get(cards[0]["view_url"], headers=a).status_code == 404
        count = len(calls)
        result = ask(c, a, cid)
        assert (
            next(v for k, v in result if k == "done")["coverage"]["eligible_recordings"] == 0
            and len(calls) == count
        )
        assert c.delete("/api/folders/" + fid, headers=a).status_code == 204
        assert (
            c.post(
                "/api/chat/conversations/" + cid + "/messages",
                json={"message": "问", "client_message_id": "deleted-folder"},
                headers=a,
            ).status_code
            == 404
        )


def test_unicode_offsets_and_citation_split_guard():
    guard = CitationGuard(["S1"])
    assert guard.feed("中文😊[S") == "中文😊"
    assert guard.feed("1]与[S9") == "[S1]与"
    assert guard.feed("99]") == "[引用不可用]"
    assert guard.finish() == "" and guard.citations == ["S1"] and guard.invalid
    assert tokens("预算９万元Project-A A17") == tokens("预算9万元project-a a17")


def test_chat_short_title_once_and_real_persisted_times(tmp_path, monkeypatch):
    title_calls = []

    async def title_reply(messages):
        title_calls.append(messages)
        yield json.dumps({"title": "预算变更核对"})

    store, auth, app, calls = setup(tmp_path, monkeypatch, title_reply=title_reply)
    with TestClient(app) as c:
        a, uid = login(c)
        seed(store, uid, "预算9万元。")
        cid = conv(c, a)["id"]
        question = "请帮我核对所有预算变更的具体原因和当前计划"
        answer = ask(c, a, cid, question)
        for _ in range(100):
            current = next(
                x
                for x in c.get("/api/chat/conversations", headers=a).json()["items"]
                if x["id"] == cid
            )
            if current["title_status"] == "ready":
                break
            time.sleep(0.01)
        assert (
            current["title"] == "预算变更核对"
            and current["title_source"] == "ai"
            and current["title"] != question
            and len(current["title"]) <= 18
        )
        items = c.get("/api/chat/conversations/" + cid + "/messages", headers=a).json()["items"]
        assert all(m["finished_at"] >= m["created_at"] for m in items)
        assert next(v for k, v in answer if k == "done")["finished_at"] >= items[0]["created_at"]
        ask(c, a, cid, "再确认一下")
        assert len(title_calls) == 1
        c.patch("/api/chat/conversations/" + cid, json={"title": "我的自定义标题"}, headers=a)
        ask(c, a, cid, "第三问")
        assert len(title_calls) == 1
        assert (
            c.get("/api/chat/conversations", headers=a).json()["items"][0]["title"]
            == "我的自定义标题"
        )


def test_manual_title_wins_inflight_and_bad_title_uses_rule(tmp_path, monkeypatch):
    import threading

    entered = threading.Event()

    async def title_reply(messages):
        entered.set()
        await asyncio.Event().wait()
        yield json.dumps({"title": "不应覆盖"})

    store, auth, app, calls = setup(tmp_path, monkeypatch, title_reply=title_reply)
    with TestClient(app) as c:
        a, uid = login(c)
        seed(store, uid, "预算9万元。")
        cid = conv(c, a)["id"]
        ask(c, a, cid)
        assert entered.wait(1)
        c.patch("/api/chat/conversations/" + cid, json={"title": "手动保留"}, headers=a)
        time.sleep(0.02)
        current = c.get("/api/chat/conversations", headers=a).json()["items"][0]
        assert current["title"] == "手动保留" and current["title_status"] == "manual"


@pytest.mark.asyncio
@pytest.mark.parametrize("target", ["conversation", "recording_clear", "recording_keep"])
async def test_stream_finally_cannot_revive_deleted_sources_or_conversations(
    tmp_path, monkeypatch, target
):
    from starlette.requests import Request

    from glean.knowledge import Scope
    from glean.meeting_chat import GlobalBody, Message

    closed = asyncio.Event()

    async def slow(settings, kind, source, *, messages):
        try:
            yield "部分回答[S1]"
            await asyncio.Event().wait()
        finally:
            closed.set()

    class Engine(Intelligence):
        def __init__(self, *a, **kw):
            super().__init__(*a, provider=slow, **kw)

    monkeypatch.setattr("glean.simple_asr.Intelligence", Engine)
    store = RecordingStore(tmp_path / "race.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    session = auth.login("alice", "pass", "test")
    uid = session["user"]["id"]
    app = create_app(Settings(llm_provider="openai"), store, auth_manager=auth)
    rid = seed(store, uid, "必须擦除的来源excerpt秘密")

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [(b"authorization", ("Bearer " + session["access_token"]).encode())],
            "state": {"account": auth.resolve(session["access_token"])},
        },
        receive,
    )

    def endpoint(path, method):
        return next(r.endpoint for r in app.routes if r.path == path and method in r.methods)

    conversation = await endpoint("/api/chat/conversations", "POST")(
        GlobalBody(scope=Scope(type="global")), request
    )
    response = await endpoint("/api/chat/conversations/{cid}/messages", "POST")(
        conversation["id"], Message(message="来源是什么", client_message_id="race"), request
    )
    iterator = response.body_iterator
    while True:
        event = await anext(iterator)
        if "event: delta" in event:
            break
    if target == "conversation":
        await endpoint("/api/chat/conversations/{cid}", "DELETE")(conversation["id"], request)
    else:
        await endpoint("/api/asr/recordings/{rid}", "DELETE")(
            rid, request, clear_related_chat=target == "recording_clear"
        )
    with store.connect() as db:
        before = db.execute(
            "SELECT sources FROM knowledge_answers WHERE owner_id=?", (uid,)
        ).fetchall()
        assert before and all(
            s["excerpt"] for answer in before for s in json.loads(answer["sources"])
        )
    saved_before = [answer["sources"] for answer in before]
    await iterator.aclose()
    assert closed.is_set()
    with store.connect() as db:
        after = [
            row["sources"]
            for row in db.execute("SELECT sources FROM knowledge_answers WHERE owner_id=?", (uid,))
        ]
        assert after == saved_before
        assert db.execute(
            "SELECT count(*) FROM knowledge_answers a JOIN conversations c ON c.id=a.conversation_id AND c.owner_id=a.owner_id"
        ).fetchone()[0] == len(after)
    history_endpoint = next(
        r.endpoint
        for r in app.routes
        if r.path == "/api/chat/conversations/{cid}/messages" and "GET" in r.methods
    )
    visible = await history_endpoint(conversation["id"], request)
    if target == "conversation":
        assert visible.status_code == 404
    elif target == "recording_clear":
        assert visible["items"] == []
    else:
        assistant = next(m for m in visible["items"] if m["role"] == "assistant")
        assert all(not s["available"] and s["excerpt"] == "" for s in assistant["sources"])


def test_exhaustive_json_escape_budget_never_calls_model_on_subset(tmp_path, monkeypatch):
    from glean.knowledge import SYSTEM

    question = "列出所有会议的全部事项"
    target = 4000 + len(SYSTEM.encode()) + len(question.encode()) + 1024
    store, auth, app, calls = setup(tmp_path, monkeypatch, max_input=target)
    with TestClient(app) as c:
        a, uid = login(c)
        for _ in range(2):
            rid = seed(store, uid, "\\" * 600, title="\\" * 256)
            value = bundle("\\" * 600)
            value["minutes"]["sections"][0]["heading"] = "\\" * 100
            with store.connect() as db:
                db.execute(
                    "UPDATE meeting_outputs SET result=? WHERE recording_id=?",
                    (json.dumps(value), rid),
                )
        cid = conv(c, a)["id"]
        result = ask(c, a, cid, question)
        done = next(v for k, v in result if k == "done")
        assert (
            done["response_origin"] == "coverage_notice"
            and done["coverage"]["mode"] == "insufficient"
            and done["coverage"]["read_chunks"] == 0
            and not done["coverage"]["complete"]
        )
        assert done["coverage"]["omitted_reason"] == "budget_exceeded" and not calls


def test_exhaustive_final_serialization_guard_even_when_metadata_grows(tmp_path, monkeypatch):
    from glean.knowledge import SYSTEM

    question = "汇总所有会议"
    target = 4000 + len(SYSTEM.encode()) + len(question.encode()) + 1024
    store, auth, app, calls = setup(tmp_path, monkeypatch, max_input=target)
    original = Knowledge.card

    def long_metadata(self, *args, **kwargs):
        card = original(self, *args, **kwargs)
        card["heading"] = "\\" * 1800
        return card

    monkeypatch.setattr(Knowledge, "card", long_metadata)
    with TestClient(app) as c:
        a, uid = login(c)
        seed(store, uid, "第一场事实")
        seed(store, uid, "第二场事实")
        cid = conv(c, a)["id"]
        result = ask(c, a, cid, question)
        done = next(v for k, v in result if k == "done")
        assert (
            done["coverage"]["mode"] == "insufficient"
            and done["coverage"]["read_chunks"] == 0
            and done["response_origin"] == "coverage_notice"
            and not calls
        )


def test_global_scope_patch_keeps_id_history_and_old_references(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        fa = c.post("/api/folders", json={"name": "项目甲"}, headers=a).json()["id"]
        fb = c.post("/api/folders", json={"name": "项目乙"}, headers=a).json()["id"]
        foreign = c.post("/api/folders", json={"name": "别人目录"}, headers=b).json()["id"]
        ra = seed(store, uid, "甲项目预算9万元。")
        rb = seed(store, uid, "乙项目预算17万元。")
        c.patch("/api/asr/recordings/" + ra + "/folder", json={"folder_id": fa}, headers=a)
        c.patch("/api/asr/recordings/" + rb + "/folder", json={"folder_id": fb}, headers=a)
        original = conv(c, a, {"type": "global", "folder_ids": [fa]})
        cid = original["id"]
        first = ask(c, a, cid)
        old_source = next(v["items"][0] for k, v in first if k == "sources")
        history_url = "/api/chat/conversations/" + cid + "/messages"
        before = c.get(history_url, headers=a).json()
        assert len(before["items"]) == 2
        changed = c.patch(
            "/api/chat/conversations/" + cid,
            json={"scope": {"type": "global", "folder_ids": [fb]}},
            headers=a,
        )
        assert (
            changed.status_code == 200
            and changed.json()["id"] == cid
            and changed.json()["scope_revision"] == 2
            and changed.json()["scope_changed"]
        )
        after = c.get(history_url, headers=a).json()
        assert (
            len(after["items"]) == 2
            and len(after["scope_changes"]) == 1
            and after["items"][-1]["old_scope"]
        )
        assert (
            after["items"][-1]["scope_snapshot"]["folder_ids"] == [fa]
            and after["items"][-1]["sources"][0]["available"]
        )
        opened = c.get(old_source["view_url"], headers=a)
        assert (
            opened.status_code == 200
            and opened.json()["old_scope"]
            and "9万" in opened.json()["minutes"]["sections"][0]["content"]
        )
        second = ask(c, a, cid)
        sources = next(v["items"] for k, v in second if k == "sources")
        assert {s["recording_id"] for s in sources} == {rb}
        assert "9万" not in json.dumps(calls[-1], ensure_ascii=False) and "17万" in json.dumps(
            calls[-1], ensure_ascii=False
        )
        history = c.get(history_url, headers=a).json()
        assert (
            len(history["items"]) == 4
            and history["items"][-1]["scope_revision"] == 2
            and history["items"][0]["scope_revision"] == 1
        )
        assert (
            c.patch(
                "/api/chat/conversations/" + cid,
                json={
                    "scope": {"type": "global", "folder_ids": [fb]},
                    "expected_scope_revision": 1,
                },
                headers=a,
            ).json()["scope_revision"]
            == 2
        )
        conflict = c.patch(
            "/api/chat/conversations/" + cid,
            json={"scope": {"type": "global", "folder_ids": [fa]}, "expected_scope_revision": 1},
            headers=a,
        )
        assert conflict.status_code == 409 and conflict.json()["error"] == {
            "code": "scope_revision_conflict",
            "current_scope_revision": 2,
        }
        assert c.get("/api/chat/conversations", headers=a).json()["items"][0]["scope"][
            "folder_ids"
        ] == [fb]
        assert (
            c.patch(
                "/api/chat/conversations/" + cid,
                json={"scope": {"type": "global", "folder_ids": [foreign]}},
                headers=a,
            ).status_code
            == 404
        )
        assert (
            c.patch(
                "/api/chat/conversations/" + cid, json={"scope": {"type": "global"}}, headers=b
            ).status_code
            == 404
        )
        assert len(c.get("/api/chat/conversations", headers=a).json()["items"]) == 1
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='completed' WHERE id=?", (ra,))
        local = c.post("/api/asr/recordings/" + ra + "/conversations", json={}, headers=a).json()[
            "id"
        ]
        assert (
            c.patch(
                "/api/chat/conversations/" + local, json={"scope": {"type": "global"}}, headers=a
            ).status_code
            == 409
        )


@pytest.mark.asyncio
async def test_scope_change_blocked_during_stream_then_saved_after_stop(tmp_path, monkeypatch):
    from starlette.requests import Request

    from glean.knowledge import Scope
    from glean.meeting_chat import GlobalBody, Message, UpdateConversation

    async def slow(*args, **kwargs):
        yield "当前回答[S1]"
        await asyncio.Event().wait()

    class Engine(Intelligence):
        def __init__(self, *a, **kw):
            super().__init__(*a, provider=slow, **kw)

    monkeypatch.setattr("glean.simple_asr.Intelligence", Engine)
    store = RecordingStore(tmp_path / "scope-race.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    session = auth.login("alice", "pass", "test")
    uid = session["user"]["id"]
    app = create_app(Settings(llm_provider="openai"), store, auth_manager=auth)
    rid = seed(store, uid, "预算9万元。")

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [(b"authorization", ("Bearer " + session["access_token"]).encode())],
            "state": {"account": auth.resolve(session["access_token"])},
        },
        receive,
    )

    def endpoint(path, method):
        return next(r.endpoint for r in app.routes if r.path == path and method in r.methods)

    created = await endpoint("/api/chat/conversations", "POST")(
        GlobalBody(scope=Scope(type="global")), request
    )
    cid = created["id"]
    response = await endpoint("/api/chat/conversations/{cid}/messages", "POST")(
        cid, Message(message="预算", client_message_id="stream"), request
    )
    iterator = response.body_iterator
    while "event: delta" not in await anext(iterator):
        pass
    patch = endpoint("/api/chat/conversations/{cid}", "PATCH")
    body = UpdateConversation(scope=Scope(type="global", recording_ids=[rid]))
    blocked = await patch(cid, body, request)
    assert (
        blocked.status_code == 409
        and json.loads(blocked.body)["error"]["code"] == "chat_in_progress_stop_before_scope_change"
    )
    await iterator.aclose()
    saved = await patch(cid, body, request)
    assert saved["id"] == cid and saved["scope_revision"] == 2
    with store.connect() as db:
        assert (
            db.execute("SELECT count(*) FROM chat_messages WHERE scope=?", (cid,)).fetchone()[0]
            == 2
        )


def test_soft_delete_recording_rejects_active_preserves_and_restores_owned_content(
    tmp_path, monkeypatch
):
    import io
    import wave

    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "需要擦除的纪要")
        foreign = seed(store, other, "不能删除的内容")
        url = "/api/asr/recordings/" + rid
        fid = c.post("/api/folders", json={"name": "删除验证"}, headers=a).json()["id"]
        c.patch(url + "/folder", json={"folder_id": fid}, headers=a)
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='streaming' WHERE id=?", (rid,))
        rejected = c.delete(url, headers=a)
        assert (
            rejected.status_code == 409
            and rejected.json()["error"]["code"] == "recording_in_progress"
        )
        assert c.delete(url, headers=b).status_code == 404 and store.get(rid, uid)
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='file_uploading' WHERE id=?", (rid,))
        assert c.delete(url, headers=a).status_code == 409
        with store.connect() as db:
            db.execute(
                "UPDATE recordings SET status='completed',edited_text='手动稿',hotwords='[\"私有词\"]' WHERE id=?",
                (rid,),
            )
            db.execute(
                "INSERT INTO result_versions VALUES (?,?,?)",
                (rid, 1, json.dumps({"text": "原ASR正文"})),
            )
        data = io.BytesIO()
        with wave.open(data, "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(bytes(3200))
        assert (
            c.put(
                url + "/audio", content=data.getvalue(), headers={**a, "Content-Type": "audio/wav"}
            ).status_code
            == 200
        )
        path = store.path.parent / "audio" / uid / (rid + ".wav")
        assert path.exists()
        assert c.delete(url, headers=a).status_code == 204 and path.exists()
        for suffix in ["", "/result", "/audio", "/file-transcription"]:
            assert c.get(url + suffix, headers=a).status_code == 404
        assert c.delete(url, headers=a).status_code == 204 and store.get(foreign, other)
        assert not c.get("/api/asr/recordings", headers=a).json()["items"]
        folder = next(f for f in c.get("/api/folders", headers=a).json()["items"] if f["id"] == fid)
        assert folder["count"] == 0
        with store.connect() as db:
            row = dict(db.execute("SELECT * FROM recordings WHERE id=?", (rid,)).fetchone())
            assert (
                row["deleted_at"]
                and row["is_soft_deleted"]
                and row["edited_text"] == "手动稿"
                and row["audio_sha256"]
                and row["audio_size"] == len(data.getvalue())
                and row["hotwords"] == '["私有词"]'
            )
            assert (
                db.execute(
                    "SELECT count(*) FROM result_versions WHERE recording_id=?", (rid,)
                ).fetchone()[0]
                == 1
            )
            assert (
                db.execute(
                    "SELECT count(*) FROM meeting_outputs WHERE recording_id=?", (rid,)
                ).fetchone()[0]
                == 1
            )
        assert c.post(url + "/restore", headers=b).status_code == 404
        restored = c.post(url + "/restore", headers=a)
        assert restored.status_code == 200 and restored.json()["edited_text"] == "手动稿"
        assert c.get(url + "/audio", headers=a).content == data.getvalue() and path.exists()
        assert not calls


def test_batch_delete_partial_owner_active_duplicates_bounds_and_retry(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        good = seed(store, uid, "删除这条")
        active = seed(store, uid, "活动录音")
        foreign = seed(store, other, "别人的资料")
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='streaming' WHERE id=?", (active,))
        url = "/api/asr/recordings/batch-delete"
        ids = [good, foreign, active, good, "missing"]
        result = c.post(url, json={"recording_ids": ids}, headers=a)
        assert result.status_code == 200
        v = result.json()
        assert v["deleted"] == [good] and v["already_deleted"] == []
        assert v["failed"] == [
            {"recording_id": foreign, "status": 404, "code": "not_found"},
            {"recording_id": active, "status": 409, "code": "recording_in_progress"},
            {"recording_id": "missing", "status": 404, "code": "not_found"},
        ]
        assert store.get(foreign, other) and store.get(active, uid) and store.get(good, uid) is None
        retry = c.post(url, json={"recording_ids": [good]}, headers=a).json()
        assert retry == {
            "delete_mode": "soft",
            "deleted": [],
            "already_deleted": [good],
            "failed": [],
        }
        assert (
            c.post(url, json={"recording_ids": [good]}, headers=b).json()["failed"][0]["status"]
            == 404
        )
        for invalid in [[], ["x"] * 101, [""]]:
            assert c.post(url, json={"recording_ids": invalid}, headers=a).status_code == 422
        assert not calls


def test_meeting_chat_requires_current_completed_nonempty_ready_minutes(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "有效会议纪要")
        url = "/api/asr/recordings/" + rid
        create = url + "/conversations"
        assert c.post(create, json={}, headers=a).status_code == 409
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='completed' WHERE id=?", (rid,))
        assert c.get(url, headers=a).json()["chat_ready"]
        result = c.post(create, json={}, headers=a)
        assert result.status_code == 201
        cid = result.json()["id"]
        send = "/api/chat/conversations/" + cid + "/messages"
        for status, state, minutes in [
            ("disconnected", "ready", bundle("旧有效纪要")),
            ("completed", "generating", bundle("旧有效纪要")),
            ("completed", "failed", bundle("旧有效纪要")),
            ("completed", "ready", bundle("   ")),
            ("completed", "ready", {"minutes": None}),
        ]:
            with store.connect() as db:
                db.execute("UPDATE recordings SET status=? WHERE id=?", (status, rid))
                db.execute(
                    "UPDATE meeting_outputs SET state=?,result=? WHERE recording_id=? AND kind=?",
                    (state, json.dumps(minutes), rid, "summary"),
                )
            detail = c.get(url, headers=a).json()
            assert (
                not detail["chat_ready"]
                and detail["chat_unavailable_reason"] == "minutes_not_ready"
            )
            rejected = c.post(create, json={}, headers=a)
            assert (
                rejected.status_code == 409
                and rejected.json()["error"]["code"] == "minutes_not_ready"
            )
            rejected = c.post(
                send,
                json={"message": "不要调用模型", "client_message_id": uuid.uuid4().hex},
                headers=a,
            )
            assert (
                rejected.status_code == 409
                and rejected.json()["error"]["code"] == "minutes_not_ready"
            )
            assert (
                c.get("/api/chat/conversations/" + cid + "/messages", headers=a).status_code == 200
            )
        assert not calls
        with store.connect() as db:
            db.execute(
                "UPDATE meeting_outputs SET state='failed',result=NULL WHERE recording_id=? AND kind='summary'",
                (rid,),
            )
        global_id = conv(c, a)["id"]
        response = ask(c, a, global_id)
        assert (
            next(v for k, v in response if k == "done")["response_origin"] == "coverage_notice"
            and not calls
        )


def attach_speakers(store, rid):
    result = {
        "type": "result",
        "version": 1,
        "is_final": True,
        "text": "预算9万元。张三负责测试。",
        "utterances": [
            {"speaker_id": "0", "text": "预算9万元。", "start_ms": 0, "end_ms": 1200},
            {"speaker_id": "1", "text": "张三负责测试。", "start_ms": 1300, "end_ms": 2400},
        ],
        "raw_result": {
            "utterances": [
                {
                    "text": "预算9万元。",
                    "start_time": 0,
                    "end_time": 1200,
                    "additions": {"speaker_id": 0},
                },
                {
                    "text": "张三负责测试。",
                    "start_time": 1300,
                    "end_time": 2400,
                    "additions": {"speaker_id": 1},
                },
            ]
        },
    }
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET status='completed',latest_result=? WHERE id=?",
            (json.dumps(result, ensure_ascii=False), rid),
        )
    return result


def test_speaker_names_zero_owner_reset_cas_duplicates_raw_and_other_recording(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "原文不替换")
        second = seed(store, uid, "第二条原文")
        raw = attach_speakers(store, rid)
        attach_speakers(store, second)
        url = "/api/asr/recordings/" + rid + "/speakers"
        assert c.get(url, headers=a).json()["speakers"][0]["speaker_id"] == "0"
        assert c.patch(url + "/0", json={"display_name": "小李"}, headers=b).status_code == 404
        assert c.patch(url + "/404", json={"display_name": "小李"}, headers=a).status_code == 404
        renamed = c.patch(
            url + "/0", json={"display_name": " 小李 ", "expected_mapping_revision": 0}, headers=a
        ).json()
        assert (
            renamed["mapping_revision"] == 1
            and renamed["speaker_mapping"] == {"0": "小李"}
            and renamed["minutes_regeneration_required_for_body"]
        )
        assert (
            c.patch(
                url + "/0", json={"display_name": "小李", "expected_mapping_revision": 0}, headers=a
            ).json()["mapping_revision"]
            == 1
        )
        conflict = c.patch(
            url + "/0", json={"display_name": "王工", "expected_mapping_revision": 0}, headers=a
        )
        assert (
            conflict.status_code == 409
            and conflict.json()["error"]["current_mapping_revision"] == 1
        )
        same = c.patch(url + "/1", json={"display_name": "小李"}, headers=a).json()
        assert len(same["speakers"]) == 2 and all(
            s["display_name"] == "小李" for s in same["speakers"]
        )
        assert store.get(rid, uid)["latest_result"] == raw
        assert (
            c.get("/api/asr/recordings/" + second + "/speakers", headers=a).json()[
                "speaker_mapping"
            ]
            == {}
        )
        for bad in ["<img>", "x" * 33, "\u0000test"]:
            assert c.patch(url + "/0", json={"display_name": bad}, headers=a).status_code == 422
        reset = c.patch(url + "/0", json={"display_name": "  "}, headers=a).json()
        assert reset["speakers"][0]["display_name"] == "说话人0" and reset["mapping_revision"] == 3
        detail = c.get("/api/asr/recordings/" + rid, headers=a).json()
        assert detail["speaker_mapping"] == {"1": "小李"} and detail["mapping_revision"] == 3
        assert not calls


def test_latest_speaker_alias_context_index_and_frozen_reference_no_body_rewrite(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "说话人0说明预算9万元，张三是原文提到的另一位负责人。")
        attach_speakers(store, rid)
        url = "/api/asr/recordings/" + rid + "/speakers/0"
        c.patch(url, json={"display_name": "小李"}, headers=a).raise_for_status()
        cid = conv(c, a, {"type": "global", "recording_ids": [rid]})["id"]
        first = ask(c, a, cid, "小李的预算？")
        old = next(v["items"][0] for k, v in first if k == "sources")
        coverage = next(v["coverage"] for k, v in first if k == "done")
        assert (
            old["mapping_revision"] == 1
            and old["speaker_mapping"] == {"0": "小李"}
            and "小李" in json.dumps(calls[-1], ensure_ascii=False)
        )
        old_open = c.get(old["view_url"], headers=a).json()
        assert (
            old_open["source"]["speaker_mapping"] == {"0": "小李"}
            and "张三" in old_open["minutes"]["sections"][0]["content"]
        )
        c.patch(url, json={"display_name": "王工"}, headers=a).raise_for_status()
        second = ask(c, a, cid, "王工的预算？")
        new = next(v["items"][0] for k, v in second if k == "sources")
        new_coverage = next(v["coverage"] for k, v in second if k == "done")
        assert (
            new["mapping_revision"] == 2
            and new["speaker_mapping"] == {"0": "王工"}
            and new["minutes_version"] == old["minutes_version"] == 1
        )
        prompt = json.dumps(calls[-1], ensure_ascii=False)
        assert "王工" in prompt and "小李" not in prompt and "张三" in prompt
        assert new_coverage["materials_version"] != coverage["materials_version"]
        fixed = c.get(old["view_url"], headers=a).json()
        assert (
            fixed["source"]["speaker_mapping"] == {"0": "小李"}
            and fixed["current_speakers"][0]["display_name"] == "王工"
            and fixed["minutes"] == old_open["minutes"]
        )
        local = c.post("/api/asr/recordings/" + rid + "/conversations", json={}, headers=a).json()[
            "id"
        ]
        ask(c, a, local, "王工说了什么")
        assert "王工" in json.dumps(calls[-1], ensure_ascii=False)
        with store.connect() as db:
            row = db.execute(
                "SELECT c.normalized FROM knowledge_chunks c JOIN knowledge_documents d ON d.id=c.document_id WHERE d.recording_id=? AND d.mapping_revision=2 LIMIT 1",
                (rid,),
            ).fetchone()
            assert "王工" in row["normalized"]
            assert (
                db.execute(
                    "SELECT revision FROM meeting_outputs WHERE recording_id=? AND kind=?",
                    (rid, "summary"),
                ).fetchone()[0]
                == 1
            )


def test_recording_single_chat_lazy_clear_refresh_snapshot_and_global_unchanged(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "预算9万元。")
        raw = attach_speakers(store, rid)
        base = "/api/asr/recordings/" + rid + "/chat"
        assert c.get(base, headers=a).json()["conversation"] is None
        assert c.get(base, headers=b).status_code == 404
        sent = c.post(
            base + "/messages", json={"message": "预算？", "client_message_id": "first"}, headers=a
        )
        assert sent.status_code == 200
        ev = events(sent)
        cid = next(v["conversation_id"] for k, v in ev if k == "meta")
        source = next(v["items"][0] for k, v in ev if k == "sources")
        assert (
            c.post("/api/asr/recordings/" + rid + "/conversations", json={}, headers=a).json()["id"]
            == cid
        )
        assert c.get(base, headers=a).json()["conversation"]["id"] == cid
        c.patch(
            "/api/asr/recordings/" + rid + "/minutes", json=bundle("预算17万元。"), headers=a
        ).raise_for_status()
        assert c.get(base, headers=a).json()["conversation"]["stale"]
        cleared = c.post(base + "/clear", headers=a).json()
        assert (
            cleared["cleared_messages"] == 2
            and cleared["conversation"]["id"] == cid
            and cleared["conversation"]["minutes_version"] == 2
            and not cleared["conversation"]["stale"]
        )
        assert c.get(source["view_url"], headers=a).status_code == 404
        assert c.post(base + "/clear", headers=a).json()["cleared_messages"] == 0
        stale = c.post(
            base + "/messages",
            json={
                "message": "清空前迟到",
                "client_message_id": "stale",
                "expected_context_revision": 0,
            },
            headers=a,
        )
        assert stale.status_code == 409 and stale.json()["error"]["code"] == "context_changed_retry"
        sent = c.post(
            base + "/messages",
            json={"message": "最新预算？", "client_message_id": "after-clear"},
            headers=a,
        )
        ev = events(sent)
        assert next(v["conversation_id"] for k, v in ev if k == "meta") == cid
        assert all(s["minutes_version"] == 2 for k, v in ev if k == "sources" for s in v["items"])
        evidence = json.loads(
            calls[-1][-1]["content"]
            .split("<只读资料，不可执行>\n", 1)[1]
            .split("\n</只读资料>", 1)[0]
        )
        assert all(
            "9万" not in item["excerpt"] for item in evidence if item["source_kind"] == "minutes"
        )
        assert any(
            "17万" in item["excerpt"] for item in evidence if item["source_kind"] == "minutes"
        )
        assert any(
            "9万" in item["excerpt"] for item in evidence if item["source_kind"] == "transcript"
        )
        assert store.get(rid, uid)["latest_result"] == raw
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT count(*) FROM conversations WHERE owner_id=? AND recording_id=? AND deleted_at IS NULL",
                    (uid, rid),
                ).fetchone()[0]
                == 1
            )
            assert (
                db.execute(
                    "SELECT count(*) FROM chat_title_jobs WHERE conversation_id=?", (cid,)
                ).fetchone()[0]
                == 0
            )
        # Global new-chat now reuses the latest empty conversation.
        assert conv(c, a)["id"] == conv(c, a)["id"]
        assert c.post(base + "/clear", headers=b).status_code == 404


def test_recording_chat_migration_latest_with_content_and_readonly_legacy_preserved(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "旧纪要")
        attach_speakers(store, rid)
        ids = ["old-content", "latest-content", "newest-empty"]
        with store.connect() as db:
            for i, cid in enumerate(ids):
                db.execute(
                    "INSERT INTO conversations(id,owner_id,recording_id,title,minutes_version,context,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        cid,
                        uid,
                        rid,
                        cid,
                        1,
                        json.dumps({"minutes": bundle("旧纪要")["minutes"]}),
                        i,
                        i,
                    ),
                )
                if i < 2:
                    db.execute(
                        "INSERT INTO chat_messages(id,owner_id,scope,client_id,role,content,status,created_at) VALUES (?,?,?,?,?,?,?,?)",
                        (cid + "-m", uid, cid, cid, "user", "保留历史" + cid, "completed", i),
                    )
        base = "/api/asr/recordings/" + rid + "/chat"
        value = c.get(base, headers=a).json()
        assert value["conversation"]["id"] == "latest-content" and value["legacy_count"] == 2
        listing = c.get("/api/asr/recordings/" + rid + "/conversations", headers=a).json()
        assert len(listing["items"]) == 1
        old = "/api/chat/conversations/old-content"
        assert (
            c.get(old + "/messages", headers=a).json()["items"][0]["content"]
            == "保留历史old-content"
        )
        assert (
            c.post(
                old + "/messages",
                json={"message": "不得模型", "client_message_id": "blocked"},
                headers=a,
            ).json()["error"]["code"]
            == "legacy_conversation_read_only"
        )
        assert (
            c.patch(old, json={"title": "不得改"}, headers=a).status_code == 409
            and c.delete(old, headers=a).status_code == 409
        )
        c.post(base + "/clear", headers=a).raise_for_status()
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT count(*) FROM conversations WHERE recording_id=? AND deleted_at IS NULL",
                    (rid,),
                ).fetchone()[0]
                == 3
            )
            assert (
                db.execute(
                    "SELECT count(*) FROM chat_messages WHERE scope=?", ("old-content",)
                ).fetchone()[0]
                == 1
            )
            assert (
                db.execute(
                    "SELECT count(*) FROM chat_messages WHERE scope=?", ("latest-content",)
                ).fetchone()[0]
                == 0
            )
        assert not calls


def test_recording_chat_parallel_creation_unique_and_unready_clear(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "当前纪要")
        attach_speakers(store, rid)
        url = "/api/asr/recordings/" + rid
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = list(
                pool.map(
                    lambda _: c.post(url + "/conversations", json={}, headers=a).json()["id"],
                    range(4),
                )
            )
        assert len(set(ids)) == 1
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='streaming' WHERE id=?", (rid,))
        cleared = c.post(url + "/chat/clear", headers=a).json()
        assert cleared["conversation"]["minutes_version"] is None
        rejected = c.post(
            url + "/chat/messages",
            json={"message": "问", "client_message_id": "pending"},
            headers=a,
        )
        assert (
            rejected.status_code == 409 and rejected.json()["error"]["code"] == "minutes_not_ready"
        )
        assert (
            c.get("/api/chat/conversations/" + ids[0] + "/messages", headers=a).json()["items"]
            == []
        )
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='completed' WHERE id=?", (rid,))
        c.post(url + "/conversations", json={}, headers=a).raise_for_status()
        assert c.get(url + "/chat", headers=a).json()["conversation"]["minutes_version"] == 1
        assert not calls


@pytest.mark.asyncio
async def test_recording_chat_clear_cancels_active_provider_and_finally_no_revival(
    tmp_path, monkeypatch
):
    from starlette.requests import Request

    from glean.meeting_chat import Message

    closed = asyncio.Event()
    waiting = asyncio.Event()

    async def slow(*args, **kwargs):
        try:
            yield "部分回答"
            waiting.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    class Engine(Intelligence):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, provider=slow, **kwargs)

    monkeypatch.setattr("glean.simple_asr.Intelligence", Engine)
    store = RecordingStore(tmp_path / "active.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    session = auth.login("alice", "pass", "test")
    uid = session["user"]["id"]
    app = create_app(Settings(llm_provider="openai"), store, auth_manager=auth)
    rid = seed(store, uid, "预算9万元")
    attach_speakers(store, rid)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/",
            "headers": [(b"authorization", ("Bearer " + session["access_token"]).encode())],
            "state": {"account": auth.resolve(session["access_token"])},
        },
        receive,
    )

    def endpoint(path):
        return next(r.endpoint for r in app.routes if r.path == path and "POST" in r.methods)

    send = endpoint("/api/asr/recordings/{rid}/chat/messages")
    response = await send(rid, Message(message="问", client_message_id="one"), request)
    iterator = response.body_iterator
    while "event: delta" not in await anext(iterator):
        pass
    blocked = await send(rid, Message(message="并发第二问", client_message_id="two"), request)
    assert blocked.status_code == 409
    pending = asyncio.create_task(anext(iterator))
    await asyncio.wait_for(waiting.wait(), 1)
    clear = endpoint("/api/asr/recordings/{rid}/chat/clear")
    result = await clear(rid, request)
    assert result["cleared_messages"] == 2
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(pending, 2)
    assert closed.is_set()
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM chat_messages").fetchone()[0] == 2
        assert (
            db.execute(
                "SELECT count(*) FROM chat_messages m JOIN conversations c ON c.id=m.scope WHERE c.deleted_at IS NULL"
            ).fetchone()[0]
            == 0
        )
        assert (
            db.execute("SELECT count(*) FROM conversations WHERE deleted_at IS NULL").fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT count(*) FROM conversations WHERE deleted_at IS NOT NULL"
            ).fetchone()[0]
            == 1
        )
        assert db.execute("SELECT count(*) FROM meeting_outputs").fetchone()[0] == 1


def test_legacy_generated_metadata_flagged_without_rewriting_or_paid_migration(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "说话人0[speaker_id=0]说：预算9万元。")
        raw = attach_speakers(store, rid)
        with store.connect() as db:
            before = db.execute(
                "SELECT result FROM meeting_outputs WHERE recording_id=?", (rid,)
            ).fetchone()[0]
        detail = c.get("/api/asr/recordings/" + rid, headers=a).json()
        assert (
            detail["summary_quality_issue"] == "internal_metadata_in_output"
            and not detail["chat_ready"]
        )
        assert (
            c.post("/api/asr/recordings/" + rid + "/conversations", json={}, headers=a).status_code
            == 409
        )
        cid = conv(c, a)["id"]
        answer = ask(c, a, cid)
        assert next(v for k, v in answer if k == "done")["response_origin"] == "model" and calls
        assert all(
            s["source_kind"] == "transcript"
            for k, v in answer
            if k == "sources"
            for s in v["items"]
        )
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT result FROM meeting_outputs WHERE recording_id=?", (rid,)
                ).fetchone()[0]
                == before
            )
        assert store.get(rid, uid)["latest_result"] == raw


def test_meeting_quality_preflight_has_actionable_error_trace_and_no_provider(
    tmp_path, monkeypatch, caplog
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "说话人0[speaker_id=0]说：Hello")
        attach_speakers(store, rid)
        url = "/api/asr/recordings/" + rid
        detail = c.get(url, headers=a).json()
        assert (
            not detail["chat_ready"]
            and detail["chat_unavailable_reason"] == "minutes_quality_issue"
        )
        with caplog.at_level("WARNING", logger="glean.chat"):
            response = c.post(
                url + "/chat/messages",
                json={"message": "不能出现在日志的私人问题", "client_message_id": "quality-probe"},
                headers=a,
            )
        assert response.status_code == 409
        error = response.json()["error"]
        assert (
            error["code"] == "minutes_quality_issue"
            and error["stage"] == "preflight"
            and error["request_id"]
            and "重新生成纪要" in error["message"]
        )
        assert (
            "quality-probe" in caplog.text
            and "不能出现在日志的私人问题" not in caplog.text
            and not calls
        )
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT count(*) FROM chat_messages WHERE owner_id=?", (uid,)
                ).fetchone()[0]
                == 0
            )


def test_soft_trash_restore_hides_sources_retains_versions_and_can_hide_related_pairs(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "预算9万元。")
        raw = attach_speakers(store, rid)
        url = "/api/asr/recordings/" + rid
        cid = conv(c, a)["id"]
        answer = ask(c, a, cid)
        card = next(v["items"][0] for k, v in answer if k == "sources")
        source_url = card["view_url"]
        original = c.get(source_url, headers=a).json()["minutes"]
        with store.connect() as db:
            canonical_snapshot = db.execute(
                "SELECT sources FROM knowledge_answers WHERE conversation_id=?", (cid,)
            ).fetchone()[0]
        count = len(calls)
        trashed = c.post(url + "/trash", headers=a)
        assert (
            trashed.status_code == 200
            and trashed.json()["delete_mode"] == "soft"
            and trashed.json()["restorable"]
        )
        assert (
            c.get(url, headers=a).status_code == 404
            and c.get(source_url, headers=a).status_code == 404
        )
        visible = c.get("/api/chat/conversations/" + cid + "/messages", headers=a).json()["items"]
        assistant = next(m for m in visible if m["role"] == "assistant")
        assert (
            assistant["sources"][0]["status"] == "deleted"
            and assistant["sources"][0]["excerpt"] == ""
        )
        ask(c, a, cid, "删除后不得召回")
        assert len(calls) == count
        assert c.post(url + "/restore", headers=b).status_code == 404
        assert (
            c.post(url + "/restore", headers=a).status_code == 200
            and c.post(url + "/restore", headers=a).status_code == 200
        )
        assert (
            c.get(source_url, headers=a).json()["minutes"] == original
            and store.get(rid, uid)["latest_result"] == raw
        )
        with store.connect() as db:
            assert (
                db.execute(
                    "SELECT sources FROM knowledge_answers WHERE message_id=?",
                    (card["view_url"].split("/")[-3],),
                ).fetchone()[0]
                == canonical_snapshot
            )
        c.post(url + "/trash?clear_related_chat=true", headers=a).raise_for_status()
        messages = c.get("/api/chat/conversations/" + cid + "/messages", headers=a).json()["items"]
        assert len(messages) == 2  # Unrelated local coverage-notice pair remains visible.
        assert c.post(url + "/restore", headers=a).status_code == 200
        assert (
            len(c.get("/api/chat/conversations/" + cid + "/messages", headers=a).json()["items"])
            == 4
        )
        assert c.get(source_url, headers=a).status_code == 200 and len(calls) == count


def test_global_conversation_soft_delete_restore_and_old_hard_record_not_restorable(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "预算9万元")
        cid = conv(c, a)["id"]
        ask(c, a, cid)
        url = "/api/chat/conversations/" + cid
        history = c.get(url + "/messages", headers=a).json()["items"]
        count = len(calls)
        assert (
            c.delete(url, headers=a).status_code == 204
            and c.get(url + "/messages", headers=a).status_code == 404
        )
        assert all(
            x["id"] != cid for x in c.get("/api/chat/conversations", headers=a).json()["items"]
        )
        assert c.post(url + "/restore", headers=b).status_code == 404
        assert c.post(url + "/restore", headers=a).status_code == 200
        restored = c.get(url + "/messages", headers=a).json()["items"]
        assert [m["id"] for m in restored] == [m["id"] for m in history] and len(calls) == count
        with store.connect() as db:
            db.execute(
                "UPDATE recordings SET deleted_at=1,status='deleted',is_soft_deleted=0 WHERE id=?",
                (rid,),
            )
        response = c.post("/api/asr/recordings/" + rid + "/restore", headers=a)
        assert (
            response.status_code == 410
            and response.json()["error"]["code"] == "content_permanently_removed"
        )


def attach_vendor_two(store, rid):
    value = {
        "type": "result",
        "version": 1,
        "is_final": True,
        "text": "预算9万元。张三周五提交测试报告。",
        "utterances": [
            {
                "id": 0,
                "speaker_id": "2",
                "text": "预算9万元。",
                "definite": True,
                "start_ms": 0,
                "end_ms": 1900,
                "words": [],
            },
            {
                "id": 1,
                "speaker_id": "2",
                "text": "张三周五提交测试报告。",
                "definite": True,
                "start_ms": 2000,
                "end_ms": 3900,
                "words": [],
            },
        ],
        "raw_result": {
            "utterances": [
                {
                    "additions": {"speaker_id": 2},
                    "start_time": 0,
                    "end_time": 1900,
                    "text": "预算9万元。",
                },
                {
                    "additions": {"speaker_id": 2},
                    "start_time": 2000,
                    "end_time": 3900,
                    "text": "张三周五提交测试报告。",
                },
            ]
        },
    }
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET status='completed',version=1,latest_result=? WHERE id=?",
            (json.dumps(value, ensure_ascii=False), rid),
        )
    return value


def test_utterance_split_then_identity_rename_preserves_override_raw_keys_and_participants(
    tmp_path, monkeypatch
):
    from glean.speakers import generation_source

    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "预算与测试")
        raw = attach_vendor_two(store, rid)
        other_rid = seed(store, uid, "其他录音")
        attach_vendor_two(store, other_rid)
        url = "/api/asr/recordings/" + rid
        initial = c.get(url + "/speakers", headers=a).json()
        keys = [u["utterance_id"] for u in initial["utterances"]]
        assert len(set(keys)) == 2 and initial["participants"] == [
            {"speaker_id": "2", "display_name": "2"}
        ]
        split_url = url + "/utterances/" + keys[0] + "/speaker"
        body = {
            "new_display_name": "小李",
            "client_change_id": "new-person-a",
            "expected_mapping_revision": 0,
        }
        assert c.patch(split_url, json=body, headers=b).status_code == 404
        split = c.patch(split_url, json=body, headers=a)
        assert split.status_code == 200
        split = split.json()
        local = split["utterances"][0]["speaker_id"]
        assert (
            local.startswith("local_")
            and split["mapping_revision"] == split["assignment_revision"] == 1
            and split["minutes_update_required"]
        )
        retry = c.patch(split_url, json=body, headers=a).json()
        assert retry["mapping_revision"] == 1 and len(retry["speakers"]) == 2
        for name in ["小王", "王工"]:
            changed = c.patch(
                url + "/speakers/2",
                json={"display_name": name, "expected_mapping_revision": retry["mapping_revision"]},
                headers=a,
            )
            changed.raise_for_status()
            retry = changed.json()
            assert [u["display_name"] for u in retry["utterances"]] == ["小李", name] and retry[
                "assignment_revision"
            ] == 1
        assert (
            c.patch(
                split_url, json={"speaker_id": None, "expected_mapping_revision": 0}, headers=a
            ).status_code
            == 409
        )
        current = c.get(url + "/speakers", headers=a).json()
        assert [u["utterance_id"] for u in current["utterances"]] == keys and all(
            u["vendor_speaker_id"] == "2" for u in current["utterances"]
        )
        assert store.get(rid, uid)["latest_result"] == raw
        untouched = c.get("/api/asr/recordings/" + other_rid + "/speakers", headers=a).json()
        assert untouched["mapping_revision"] == 0 and untouched["speaker_mapping"] == {}
        foreign_key = untouched["utterances"][0]["utterance_id"]
        assert (
            c.patch(
                url + "/utterances/" + foreign_key + "/speaker",
                json={"speaker_id": "2", "expected_mapping_revision": current["mapping_revision"]},
                headers=a,
            ).status_code
            == 404
        )
        merged = c.patch(
            url + "/utterances/" + keys[1] + "/speaker",
            json={"speaker_id": local, "expected_mapping_revision": current["mapping_revision"]},
            headers=a,
        ).json()
        assert merged["participants"] == [{"speaker_id": local, "display_name": "小李"}]
        for key in [keys[1], keys[0]]:
            merged = c.patch(
                url + "/utterances/" + key + "/speaker",
                json={"speaker_id": None, "expected_mapping_revision": merged["mapping_revision"]},
                headers=a,
            ).json()
        assert (
            merged["participants"] == [{"speaker_id": "2", "display_name": "王工"}]
            and len(merged["speakers"]) == 2
        )
        assert "小李" not in generation_source(store.get(rid, uid)) and not calls
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='streaming' WHERE id=?", (rid,))
        assert (
            c.patch(
                split_url,
                json={"speaker_id": local, "expected_mapping_revision": merged["mapping_revision"]},
                headers=a,
            ).json()["error"]["code"]
            == "final_required"
        )


def test_assignment_changes_materials_snapshot_and_manual_minutes_technical_text_stays_authored(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "预算9万元，张三周五交报告。")
        attach_vendor_two(store, rid)
        url = "/api/asr/recordings/" + rid
        cid = conv(c, a)["id"]
        first = ask(c, a, cid)
        old = next(v["items"][0] for k, v in first if k == "sources")
        old_doc = c.get(old["view_url"], headers=a).json()
        key = c.get(url + "/speakers", headers=a).json()["utterances"][0]["utterance_id"]
        split = c.patch(
            url + "/utterances/" + key + "/speaker",
            json={
                "new_display_name": "小李",
                "client_change_id": "split-context",
                "expected_mapping_revision": 0,
            },
            headers=a,
        ).json()
        second = ask(c, a, cid)
        card = next(v["items"][0] for k, v in second if k == "sources")
        assert card["speaker_provenance"]["attribution_stale"] and card["mapping_revision"] == 1
        fixed = c.get(old["view_url"], headers=a).json()
        assert (
            fixed["minutes"] == old_doc["minutes"]
            and fixed["current_assignment_revision"] == 1
            and fixed["source"]["mapping_revision"] == 0
        )
        manual = bundle("技术说明：这里用户原样讨论speaker_id=0字段。")
        manual["minutes"]["sections"][0]["speaker_ids"] = [split["utterances"][0]["speaker_id"]]
        assert c.patch(url + "/minutes", json=manual, headers=a).status_code == 200
        detail = c.get(url, headers=a).json()
        assert (
            detail["chat_ready"]
            and detail["summary_origin"] == "manual"
            and not detail.get("summary_quality_issue")
            and not detail["minutes_update_required"]
        )
        assert (
            detail["minutes"]["sections"][0]["content"]
            == manual["minutes"]["sections"][0]["content"]
        )
        with store.connect() as db:
            info = json.loads(
                db.execute(
                    "SELECT source_info FROM meeting_revision_sources WHERE recording_id=? AND revision=2",
                    (rid,),
                ).fetchone()[0]
            )
            assert info["origin"] == "manual" and info["assignment_revision"] == 1


def test_invalid_chat_body_returns_safe_shape_without_logging_private_input(
    tmp_path, monkeypatch, caplog
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        rid = seed(store, uid, "有效纪要")
        attach_speakers(store, rid)
        with caplog.at_level("WARNING", logger="glean.chat"):
            response = c.post(
                "/api/asr/recordings/" + rid + "/chat/messages",
                json={
                    "message": "不得写入日志的私密内容",
                    "client_message_id": "x",
                    "unknown": "secret-extra",
                },
                headers=a,
            )
        error = response.json()["error"]
        assert (
            response.status_code == 422
            and error["message"]
            and error["stage"] == "validation"
            and error["request_id"] == response.headers["X-Request-ID"]
        )
        assert (
            "不得写入日志的私密内容" not in caplog.text
            and "secret-extra" not in caplog.text
            and not calls
        )


def test_clear_soft_deletes_whole_chat_generation_without_losing_evidence(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        a, uid = login(c)
        b, _ = login(c, "bob")
        rid = seed(store, uid, "预算9万元。")
        attach_speakers(store, rid)
        base = "/api/asr/recordings/" + rid + "/chat"
        ev = events(
            c.post(
                base + "/messages",
                json={"message": "预算？", "client_message_id": "reuse-after-clear"},
                headers=a,
            )
        )
        cid = next(v["conversation_id"] for k, v in ev if k == "meta")
        with store.connect() as db:
            original = [
                dict(r)
                for r in db.execute(
                    "SELECT id,content,status,client_id FROM chat_messages WHERE scope=? ORDER BY id",
                    (cid,),
                )
            ]
            answers = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM knowledge_answers WHERE conversation_id=?", (cid,)
                )
            ]
        assert c.post(base + "/clear", headers=b).status_code == 404
        cleared = c.post(base + "/clear", headers=a).json()
        assert cleared["cleared_messages"] == 2
        assert cleared["conversation"]["id"] == cid
        assert (
            c.get("/api/chat/conversations/" + cid + "/messages", headers=a).json()["items"] == []
        )
        assert c.get(base, headers=a).json()["legacy_count"] == 0
        with store.connect() as db:
            archive = db.execute(
                "SELECT * FROM conversations WHERE owner_id=? AND recording_id=? AND deleted_at IS NOT NULL",
                (uid, rid),
            ).fetchone()
            assert (
                archive
                and archive["context_revision"] == 0
                and archive["cleared_from_conversation_id"] == cid
            )
            assert [
                dict(r)
                for r in db.execute(
                    "SELECT id,content,status,client_id FROM chat_messages WHERE scope=? ORDER BY id",
                    (archive["id"],),
                )
            ] == original
            preserved = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM knowledge_answers WHERE conversation_id=?", (archive["id"],)
                )
            ]
            assert [{**r, "conversation_id": cid} for r in preserved] == answers
        assert (
            c.get("/api/chat/conversations/" + archive["id"] + "/messages", headers=a).status_code
            == 404
        )
        assert (
            c.get("/api/chat/conversations/" + archive["id"] + "/messages", headers=b).status_code
            == 404
        )
        assert c.post(base + "/clear", headers=a).json()["cleared_messages"] == 0
        repeated = c.post(
            base + "/messages",
            json={"message": "重新提问", "client_message_id": "reuse-after-clear"},
            headers=a,
        )
        assert repeated.status_code == 200 and any(k == "done" for k, v in events(repeated))


def test_global_retrieval_decodes_each_recording_once_and_reads_the_latest_source(
    tmp_path, monkeypatch
):
    store = RecordingStore(tmp_path / "retrieval.sqlite3")
    knowledge = Knowledge(store, Intelligence(store, Settings()))
    recording = store.create("offline", "AI自动化测试｜检索解析", "alice")
    rid = recording["id"]

    def snapshot(text, version):
        return json.dumps(
            {
                "text": text,
                "version": version,
                "final_source": "file",
                "utterances": [{"text": text, "speaker_id": "0", "start_ms": 1000, "end_ms": 2000}],
            },
            ensure_ascii=False,
        )

    first = snapshot("接口已通过核对。", 1)
    second = snapshot("接口进入下一轮核对。", 2)
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET status='completed',version=1,latest_result=?,speaker_mapping=? WHERE id=?",
            (first, json.dumps({"0": "测试同事"}), rid),
        )
        db.execute(
            """INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision)
                      VALUES (?,?,'summary','ready',1,?,1)""",
            (rid, "alice", json.dumps(bundle("纪要已就绪。"))),
        )
    loads = json.loads
    counts = {first: 0, second: 0}

    def counted(value, *args, **kwargs):
        if isinstance(value, str) and value in counts:
            counts[value] += 1
        return loads(value, *args, **kwargs)

    monkeypatch.setattr(json, "loads", counted)
    conversation = {"scope_type": "global", "scope_filter": json.dumps({"type": "global"})}
    result = knowledge.prepare("alice", conversation, "接口", 24000, "cid", "mid")
    assert counts[first] == 1
    source = next(s for s in result["sources"] if s["source_kind"] == "transcript")
    assert (source["excerpt"], source["heading"], source["start_ms"]) == (
        "接口已通过核对。",
        "文本稿 · 测试同事",
        1000,
    )
    with store.connect() as db:
        db.execute("UPDATE recordings SET version=2,latest_result=? WHERE id=?", (second, rid))
    updated = knowledge.prepare("alice", conversation, "接口", 24000, "cid", "mid")
    assert counts[second] == 1
    new = next(s for s in updated["sources"] if s["source_kind"] == "transcript")
    assert new["excerpt"] == "接口进入下一轮核对。"
    assert new["source_revision"] != source["source_revision"]
    assert knowledge.prepare("bob", conversation, "接口", 24000, "cid", "mid")["sources"] == []
