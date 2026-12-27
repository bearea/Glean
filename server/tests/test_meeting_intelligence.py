import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from report_input_helpers import parse_report

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.meeting_intelligence import Intelligence
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore

TITLE = {"title": "预算评审", "summary": "确认预算9万元，不增加预算，发布日期未定。"}
SUMMARY = {
    "minutes": {
        "sections": [{"heading": "预算", "content": "预算9万元，不增加预算。"}],
        "decisions": ["维持预算9万元"],
        "action_items": [{"task": "交测试报告", "owner": "张三", "due": "周五"}],
        "open_questions": ["发布日期未定"],
    },
    "mindmap": {"label": "预算评审", "children": [{"label": "9万元", "children": []}]},
}


async def provider(settings, kind, source, *, messages):
    system = messages[0]["content"]
    result = json.dumps(TITLE if "标题与摘要" in system else SUMMARY, ensure_ascii=False)
    for part in [result[:20], result[20:]]:
        yield part


def prepare(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    row = store.create("one", "原始标题", "owner")
    store.begin(row["id"])
    store.save(
        row["id"],
        {
            "type": "result",
            "text": "预算9万元，不增加预算。张三周五交测试报告。发布日期未定。",
            "utterances": [],
            "raw_result": {},
            "is_final": True,
        },
    )
    return store, store.get(row["id"])


@pytest.mark.asyncio
async def test_independent_outputs_failure_retry_and_dedup(tmp_path):
    store, row = prepare(tmp_path)
    calls = []

    async def tracked(*args, **kwargs):
        calls.append(kwargs["messages"][0]["content"])
        async for d in provider(*args, **kwargs):
            yield d

    settings = Settings(llm_provider="openai")
    engine = Intelligence(store, settings, tracked)
    assert engine.schedule(row, "title")
    assert not engine.schedule(row, "title")
    assert engine.schedule(row, "summary")
    await asyncio.gather(*engine.tasks)
    f = engine.fields(row["id"])
    assert f["title_status"] == f["summary_status"] == "ready"
    assert f["summary"] == TITLE["summary"] and f["minutes"] == SUMMARY["minutes"]
    assert len(calls) == 2
    assert store.get(row["id"])["latest_result"]["text"] == row["latest_result"]["text"]
    assert f["meeting_info"] is None
    assert not engine.schedule(row, "summary")


@pytest.mark.asyncio
async def test_long_context_covers_every_segment_without_prefix_truncation(tmp_path):
    store, row = prepare(tmp_path)
    seen = []

    async def capture(settings, kind, source, *, messages):
        seen.append(source)
        yield "提要"

    engine = Intelligence(
        store, Settings(llm_provider="openai", llm_max_input_characters=12000), capture
    )
    source = (
        "头部预算9万元。"
        + ("会议资料。" * 2200)
        + "中间不加预算。"
        + ("会议资料。" * 2200)
        + "尾部日期未定。"
    )
    context = await engine.context(source)
    assert "分段事实提要" in context
    assert all(
        any(token in part for part in seen)
        for token in ["头部预算9万元", "中间不加预算", "尾部日期未定"]
    )


@pytest.mark.asyncio
async def test_bad_json_does_not_destroy_transcript_or_other_output(tmp_path):
    store, row = prepare(tmp_path)

    async def bad(*args, **kwargs):
        yield "{"

    engine = Intelligence(store, Settings(llm_provider="openai"), bad)
    engine.schedule(row, "summary")
    await asyncio.gather(*engine.tasks)
    assert engine.fields(row["id"])["summary_status"] == "failed"
    assert store.get(row["id"])["status"] == "completed"
    engine.provider = provider
    assert engine.schedule(row, "summary")
    await asyncio.gather(*engine.tasks)
    assert engine.fields(row["id"])["summary_status"] == "ready"


def test_conversations_owner_crud_and_actual_delta_history(tmp_path, monkeypatch):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    auth.bootstrap("bob", password_hash("pass"))

    async def fake(settings, kind, source, *, messages):
        assert "只读资料" in messages[1]["content"]
        yield "预算"
        yield "9万元"

    import glean.meeting_intelligence as module

    original = module.Intelligence

    class FakeEngine(original):
        def __init__(self, *a, **kw):
            super().__init__(*a, provider=fake, **kw)

    monkeypatch.setattr("glean.simple_asr.Intelligence", FakeEngine)
    app = create_app(
        Settings(llm_provider="openai"), store, auth_manager=auth, secure_cookies=False
    )
    with TestClient(app) as c:

        def login(user):
            return {
                "Authorization": "Bearer "
                + c.post(
                    "/api/auth/login", json={"username": user, "password": "pass", "client": "ios"}
                ).json()["access_token"]
            }

        a = login("alice")
        b = login("bob")
        rid = c.post("/api/asr/recordings", json={"client_recording_id": "one"}, headers=a).json()[
            "recording_id"
        ]
        url = "/api/asr/recordings/" + rid + "/conversations"
        assert c.post(url, json={}, headers=a).status_code == 409
        uid = auth.resolve(a["Authorization"][7:])["user"]["id"]
        with store.connect() as db:
            db.execute(
                "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,error,revision) VALUES (?,?,?,?,?,?,?,?)",
                (rid, uid, "summary", "ready", 1, json.dumps(SUMMARY), None, 1),
            )
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='completed' WHERE id=?", (rid,))
        conv = c.post(url, json={}, headers=a)
        assert conv.status_code == 201
        cid = conv.json()["id"]
        base = "/api/chat/conversations/" + cid
        assert c.get(url, headers=b).status_code == 404
        assert c.get(base + "/messages", headers=b).status_code == 404
        r = c.post(
            base + "/messages", json={"message": "预算多少", "client_message_id": "one"}, headers=a
        )
        assert (
            "event: meta" in r.text
            and r.text.count("event: delta") == 2
            and "event: done" in r.text
        )
        messages = c.get(base + "/messages", headers=a).json()["items"]
        assert messages[-1]["content"] == "预算9万元" and messages[-1]["status"] == "completed"
        assert (
            c.post(
                base + "/messages",
                json={"message": "预算多少", "client_message_id": "one"},
                headers=a,
            ).status_code
            == 409
        )
        assert c.patch(base, json={"title": "预算问答"}, headers=a).status_code == 409
        assert c.delete(base, headers=b).status_code == 404
        assert c.delete(base, headers=a).status_code == 409
        cleared = c.post("/api/asr/recordings/" + rid + "/chat/clear", headers=a)
        assert cleared.status_code == 200
        assert c.get(base + "/messages", headers=a).json()["items"] == []


@pytest.mark.asyncio
async def test_chat_generator_close_preserves_partial_and_cancels_provider(tmp_path, monkeypatch):
    from starlette.requests import Request

    from glean.meeting_chat import Body, Message

    closed = asyncio.Event()

    async def slow(*args, **kwargs):
        try:
            yield "已生成部分"
            await asyncio.Event().wait()
        finally:
            closed.set()

    import glean.meeting_intelligence as module

    class FakeEngine(module.Intelligence):
        def __init__(self, *a, **kw):
            super().__init__(*a, provider=slow, **kw)

    monkeypatch.setattr("glean.simple_asr.Intelligence", FakeEngine)
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    session = auth.login("alice", "pass", "test")
    uid = session["user"]["id"]
    app = create_app(Settings(llm_provider="openai"), store, auth_manager=auth)
    rid = store.create("one", "", uid)["id"]
    with store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision) VALUES (?,?,?,?,?,?,?)",
            (rid, uid, "summary", "ready", 1, json.dumps(SUMMARY), 1),
        )
    with store.connect() as db:
        db.execute("UPDATE recordings SET status='completed' WHERE id=?", (rid,))
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/",
        "headers": [(b"authorization", ("Bearer " + session["access_token"]).encode())],
        "state": {"account": auth.resolve(session["access_token"])},
    }

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    request = Request(scope, receive)
    create = next(
        r.endpoint
        for r in app.routes
        if r.path == "/api/asr/recordings/{rid}/conversations" and "POST" in r.methods
    )
    conv = await create(rid, Body(), request)
    send = next(
        r.endpoint
        for r in app.routes
        if r.path == "/api/chat/conversations/{cid}/messages" and "POST" in r.methods
    )
    response = await send(conv["id"], Message(message="请问预算", client_message_id="one"), request)
    iterator = response.body_iterator
    assert "event: meta" in await anext(iterator)
    while True:
        event = await anext(iterator)
        if "event: delta" in event:
            break
    await iterator.aclose()
    assert closed.is_set()
    with store.connect() as db:
        row = db.execute(
            "SELECT content,status FROM chat_messages WHERE role='assistant'"
        ).fetchone()
    assert row["status"] == "cancelled" and row["content"] == "已生成部分"


def test_recording_edited_text_and_manual_title_do_not_change_original(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("alice", password_hash("pass"))
    with TestClient(create_app(Settings(), store, auth_manager=auth, secure_cookies=False)) as c:
        c.post("/api/auth/login", json={"username": "alice", "password": "pass"})
        rid = c.post("/api/asr/recordings", json={"client_recording_id": "one"}).json()[
            "recording_id"
        ]
        base = "/api/asr/recordings/" + rid
        assert (
            c.patch(base, json={"title": "人工标题", "edited_text": "独立编辑稿"}).status_code
            == 200
        )
        row = c.get(base).json()
        assert (
            row["title"] == "人工标题"
            and row["edited_text"] == "独立编辑稿"
            and row["latest_result"] is None
        )
        assert c.patch(base, json={}).status_code == 422
        assert c.patch(base, json={"edited_text": None}).json()["edited_text"] is None
        with store.connect() as db:
            assert (
                db.execute("SELECT title_user_set FROM recordings WHERE id=?", (rid,)).fetchone()[0]
                == 1
            )


@pytest.mark.asyncio
async def test_empty_final_never_calls_model_or_becomes_ready(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("empty", "", "owner")["id"]
    store.begin(rid)
    store.save(
        rid, {"type": "result", "text": "", "utterances": [], "raw_result": {}, "is_final": True}
    )

    async def forbidden(*args, **kwargs):
        raise AssertionError("silent recording must not incur model generation")
        yield ""

    engine = Intelligence(store, Settings(llm_provider="openai"), forbidden)
    row = store.get(rid)
    for kind in ["title", "summary"]:
        assert not engine.schedule(row, kind)
    fields = engine.fields(rid)
    assert (
        fields["title_status"] == fields["summary_status"] == "failed"
        and fields["summary_error"] == "empty_transcript"
    )
    assert not engine.tasks and store.get(rid)["status"] == "completed"


@pytest.mark.asyncio
async def test_generation_uses_native_speakers_zero_aliases_times_both_outputs(tmp_path):
    from glean.speakers import fields as speaker_fields

    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("speakers", "", "owner")["id"]
    store.begin(rid)
    raw = {
        "text": "预算9万元。张三负责测试。",
        "utterances": [
            {
                "speaker_id": "0",
                "definite": True,
                "start_ms": 0,
                "end_ms": 1200,
                "text": "预算9万元。",
            },
            {
                "speaker_id": "1",
                "definite": True,
                "start_ms": 1300,
                "end_ms": 2400,
                "text": "张三负责测试。",
            },
        ],
    }
    store.save(
        rid,
        {
            "type": "result",
            **raw,
            "is_final": True,
            "raw_result": {"utterances": [{"additions": {"speaker_id": 0}}]},
        },
    )
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET speaker_mapping=?,mapping_revision=1 WHERE id=?",
            (json.dumps({"0": "小李", "1": "小王"}), rid),
        )
    inputs = []

    async def fake(settings, kind, source, *, messages):
        inputs.append((source, messages))
        yield json.dumps(
            dict(
                TITLE,
                summary_blocks=[
                    {"speaker_ids": ["0"], "text": "预算9万元，不增加预算。"},
                    {"speaker_ids": ["1"], "text": "张三负责测试。"},
                ],
            )
            if "简短主题标题" in messages[0]["content"]
            else SUMMARY,
            ensure_ascii=False,
        )

    engine = Intelligence(store, Settings(llm_provider="openai"), fake)
    row = store.get(rid, "owner")
    assert engine.schedule(row, "title") and engine.schedule(row, "summary")
    await asyncio.gather(*engine.tasks)
    assert len(inputs) == 2
    for text, messages in inputs:
        value = parse_report(text)
        assert (
            "".join(u["text"] for u in value["utterances"]) == raw["text"]
            and value["utterances"][0]["speaker_id"] == "0"
            and value["speaker_mapping"]["0"] == "小李"
            and "start_ms" not in value["utterances"][1]
        )
        assert "不把别名当声纹确认" in messages[0]["content"]
    outputs = engine.fields(rid)
    assert (
        outputs["summary_speaker_mapping_revision"]
        == outputs["title_speaker_mapping_revision"]
        == 1
        and not speaker_fields(store.get(rid, "owner"), outputs)[
            "minutes_regeneration_required_for_body"
        ]
    )
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET mapping_revision=2,speaker_mapping=? WHERE id=?",
            (json.dumps({"0": "王工"}), rid),
        )
    assert speaker_fields(store.get(rid, "owner"), engine.fields(rid))[
        "minutes_regeneration_required_for_body"
    ]


@pytest.mark.asyncio
async def test_participants_and_canonical_summary_labels_rename_without_model_or_rewrite(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("participants", "", "owner")["id"]
    store.begin(rid)
    source = {
        "type": "result",
        "is_final": True,
        "text": "预算9万元。张三负责测试。",
        "utterances": [
            {"speaker_id": "0", "definite": True, "text": "预算9万元。"},
            {"speaker_id": "1", "definite": True, "text": "张三负责测试。"},
            {"speaker_id": "2", "definite": True, "text": ""},
        ],
    }
    store.save(rid, source)
    raw = store.get(rid, "owner")["latest_result"]
    calls = []

    async def fake(settings, kind, source, *, messages):
        calls.append(messages)
        yield json.dumps(
            {
                "title": "预算与测试",
                "summary": "预算9万元，张三负责测试。",
                "summary_blocks": [
                    {"speaker_ids": ["0"], "text": "预算9万元。"},
                    {"speaker_ids": ["1"], "text": "张三负责测试。"},
                ],
            },
            ensure_ascii=False,
        )

    engine = Intelligence(store, Settings(llm_provider="openai"), fake)
    assert engine.schedule(store.get(rid, "owner"), "title")
    await asyncio.gather(*engine.tasks)
    before = engine.fields(rid)
    assert before["title_status"] == "ready" and before["participants"] == [
        {"speaker_id": "0", "display_name": "0"},
        {"speaker_id": "1", "display_name": "1"},
    ]
    assert before["summary_blocks"][0]["speakers"] == [{"speaker_id": "0", "display_name": "0"}]
    with store.connect() as db:
        canonical = db.execute(
            "SELECT result FROM meeting_outputs WHERE recording_id=? AND kind='title'", (rid,)
        ).fetchone()[0]
        db.execute(
            "UPDATE recordings SET speaker_mapping=?,mapping_revision=1 WHERE id=?",
            (json.dumps({"0": "小李"}), rid),
        )
    after = engine.fields(rid)
    assert (
        len(calls) == 1
        and after["participants"][0]["display_name"] == "小李"
        and after["summary_blocks"][0]["speakers"][0]["display_name"] == "小李"
    )
    assert (
        after["summary"] == before["summary"]
        and after["summary_blocks"][1]["text"] == "张三负责测试。"
        and after["summary_blocks"][1]["speakers"][0]["display_name"] == "1"
    )
    assert store.get(rid, "owner")["latest_result"] == raw
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT result FROM meeting_outputs WHERE recording_id=? AND kind='title'", (rid,)
            ).fetchone()[0]
            == canonical
        )
    await engine.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["participant", "block", "mention"])
async def test_generation_rejects_unobserved_participant_and_summary_speaker_ids(tmp_path, invalid):
    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("invalid", "", "owner")["id"]
    store.begin(rid)
    store.save(
        rid,
        {
            "type": "result",
            "is_final": True,
            "text": "张三负责测试。",
            "utterances": [{"speaker_id": "0", "definite": True, "text": "张三负责测试。"}],
        },
    )

    async def fake(*args, **kwargs):
        value = {
            "title": "测试",
            "summary": "张三负责测试。",
            "summary_blocks": [{"speaker_ids": ["0"], "text": "张三负责测试。"}],
        }
        if invalid == "participant":
            value["participants"] = [{"speaker_id": "张三"}]
        if invalid == "block":
            value["summary_blocks"][0]["speaker_ids"] = ["99"]
        if invalid == "mention":
            value["summary_blocks"][0]["text"] = "[speaker_id=99]张三负责测试。"
        yield json.dumps(value, ensure_ascii=False)

    engine = Intelligence(store, Settings(llm_provider="openai"), fake)
    engine.schedule(store.get(rid, "owner"), "title")
    await asyncio.gather(*engine.tasks)
    assert engine.fields(rid)["title_status"] == "failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("place", ["minutes", "map", "summary", "title"])
async def test_internal_metadata_is_rejected_in_generated_human_text(tmp_path, place):
    from copy import deepcopy

    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("leak", "", "owner")["id"]
    store.begin(rid)
    store.save(
        rid,
        {
            "type": "result",
            "is_final": True,
            "text": "Hello, who are you? Goodbye.",
            "utterances": [
                {"speaker_id": "0", "definite": True, "text": "Hello, who are you? Goodbye."}
            ],
        },
    )

    async def bad(*args, **kwargs):
        if place in ["summary", "title"]:
            value = {
                "title": "简短问候",
                "summary": "问候并告别。",
                "summary_blocks": [{"speaker_ids": ["0"], "text": "问候并告别。"}],
            }
            value[place] = "说话人0[speaker_id=0]说：Hello"
        else:
            value = deepcopy(SUMMARY)
            if place == "minutes":
                value["minutes"]["sections"][0]["content"] = "说话人0[speaker_id=0]说：Hello"
            else:
                value["mindmap"]["label"] = "speaker_id=0"
        yield json.dumps(value, ensure_ascii=False)

    engine = Intelligence(store, Settings(llm_provider="openai"), bad)
    kind = "title" if place in ["summary", "title"] else "summary"
    engine.schedule(store.get(rid, "owner"), kind)
    await asyncio.gather(*engine.tasks)
    fields = engine.fields(rid)
    assert (
        fields[kind + "_status"] == "failed"
        and fields[kind + "_error"] == "internal_metadata_in_output"
    )


def test_genuine_spoken_technical_literal_not_replaced_and_structured_refs_separate():
    from glean.generation_contract import metadata_issue, validate_refs

    row = {
        "latest_result": {
            "text": "接口文档中字段speaker_id的示例是[speaker_id=0]。",
            "utterances": [],
        },
        "speaker_mapping": "{}",
    }
    value = {
        "minutes": {
            "sections": [
                {
                    "heading": "接口说明",
                    "content": "字段speaker_id的示例是[speaker_id=0]。",
                    "speaker_ids": ["0"],
                }
            ]
        }
    }
    original = json.dumps(value, ensure_ascii=False)
    assert metadata_issue(value, row) is None
    validate_refs(value, {"0"})
    assert json.dumps(value, ensure_ascii=False) == original
    assert metadata_issue({"summary": "mapping_revision=1"}, row) == "internal_metadata_in_output"


@pytest.mark.asyncio
async def test_regenerate_captures_assignments_keeps_old_result_and_stays_stale_after_midflight_change(
    tmp_path,
):
    from glean.speakers import fields as speaker_fields
    from glean.speakers import projected_utterances

    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("revision", "", "owner")["id"]
    store.begin(rid)
    turns = [
        {"speaker_id": "2", "definite": True, "text": "预算9万元。", "start_ms": 0, "end_ms": 1900},
        {
            "speaker_id": "2",
            "definite": True,
            "text": "张三负责测试。",
            "start_ms": 2000,
            "end_ms": 3900,
        },
    ]
    store.save(
        rid,
        {
            "type": "result",
            "is_final": True,
            "text": "预算9万元。张三负责测试。",
            "utterances": turns,
        },
    )
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def fake(settings, kind, source, *, messages):
        value = parse_report(source)
        calls.append(value)
        entered.set()
        await release.wait()
        sections = [
            {"heading": "发言概述", "content": u["text"], "speaker_ids": [u["speaker_id"]]}
            for u in value["utterances"]
        ]
        yield json.dumps(
            {
                "minutes": {
                    "sections": sections,
                    "decisions": [],
                    "action_items": [],
                    "open_questions": [],
                },
                "mindmap": {"label": "预算与测试", "children": []},
            },
            ensure_ascii=False,
        )

    engine = Intelligence(store, Settings(llm_provider="openai"), fake)
    with store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision) VALUES (?,?,?,?,?,?,?)",
            (rid, "owner", "summary", "ready", 1, json.dumps(SUMMARY), 1),
        )
    row = store.get(rid, "owner")
    assert engine.schedule(row, "summary", force=True)
    assert not engine.schedule(row, "summary", force=True)
    await entered.wait()
    old = engine.fields(rid)
    assert (
        old["summary_status"] == "generating"
        and old["minutes"] == SUMMARY["minutes"]
        and old["minutes_version"] == 1
    )
    key = projected_utterances(row)[0]["utterance_id"]
    local = "local_" + "a" * 32
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET local_speakers=?,speaker_mapping=?,utterance_assignments=?,mapping_revision=1,assignment_revision=1 WHERE id=?",
            (
                json.dumps({local: {"default_name": "说话人3"}}),
                json.dumps({local: "小李", "2": "小王"}),
                json.dumps({key: local}),
                rid,
            ),
        )
    release.set()
    await asyncio.gather(*list(engine.tasks))
    generated = engine.fields(rid)
    current = store.get(rid, "owner")
    assert (
        generated["minutes_version"] == 2
        and generated["summary_assignment_revision"] == 0
        and speaker_fields(current, generated)["minutes_update_required"]
        and len(calls) == 1
    )
    assert engine.schedule(current, "summary", force=True)
    await asyncio.gather(*list(engine.tasks))
    latest = engine.fields(rid)
    assert (
        len(calls) == 2
        and calls[-1]["utterances"][0]["speaker_id"] == local
        and "vendor_speaker_id" not in calls[-1]["utterances"][0]
    )
    assert (
        latest["minutes_version"] == 3
        and latest["summary_assignment_revision"] == 1
        and latest["summary_speaker_mapping_revision"] == 1
        and not speaker_fields(current, latest)["minutes_update_required"]
    )
    assert latest["minutes"]["sections"][0]["speaker_ids"] == [local]
    with store.connect() as db:
        snapshots = [
            json.loads(r["source_info"])
            for r in db.execute(
                "SELECT source_info FROM meeting_revision_sources WHERE recording_id=? ORDER BY revision",
                (rid,),
            )
        ]
        assert [r["assignment_revision"] for r in snapshots] == [0, 1]


@pytest.mark.asyncio
async def test_explicit_regenerate_uses_user_edited_text_without_rewriting_raw(tmp_path):
    store = RecordingStore(tmp_path / "r.sqlite3")
    rid = store.create("edited", "", "owner")["id"]
    store.begin(rid)
    store.save(
        rid,
        {
            "type": "result",
            "is_final": True,
            "text": "原稿预算9万元",
            "utterances": [{"speaker_id": "0", "definite": True, "text": "原稿预算9万元"}],
        },
    )
    raw = store.get(rid, "owner")["latest_result"]
    seen = []

    async def fake(settings, kind, source, *, messages):
        seen.append((parse_report(source), messages))
        yield json.dumps(SUMMARY, ensure_ascii=False)

    engine = Intelligence(store, Settings(llm_provider="openai"), fake)
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET edited_text=? WHERE id=?",
            ("用户修订：预算17万元，发布日期未定。", rid),
        )
    assert engine.schedule(store.get(rid, "owner"), "summary")
    await asyncio.gather(*list(engine.tasks))
    assert (
        seen[0][0]["edited_text"] == "用户修订：预算17万元，发布日期未定。"
        and "original_text" not in seen[0][0]
        and "utterances" not in seen[0][0]
    )
    assert (
        "内容以它优先" in seen[0][1][0]["content"]
        and store.get(rid, "owner")["latest_result"] == raw
    )


@pytest.mark.asyncio
async def test_every_meeting_stage_omits_token_cap_without_mutating_shared_settings(tmp_path):
    store, row = prepare(tmp_path)
    seen = []

    async def inspect(settings, kind, source, *, messages):
        assert settings.llm_max_tokens is None
        seen.append(messages[0]["content"])
        yield "合成提要"

    original = Settings(llm_provider="openai", llm_max_tokens=4096, llm_max_input_characters=12000)
    engine = Intelligence(store, original, inspect)
    from glean.meeting_intelligence import SUMMARY, TITLE

    await engine.context("合成原稿。" * 4000)
    await engine.complete(TITLE, "合成提要")
    await engine.complete(SUMMARY, "合成提要")
    assert len(seen) > 2 and original.llm_max_tokens == 4096


@pytest.mark.asyncio
async def test_meeting_jobs_publish_through_uncapped_http_sse(tmp_path, monkeypatch):
    import httpx

    store, row = prepare(tmp_path)
    requests = []

    def upstream(request):
        body = json.loads(request.content)
        requests.append(body)
        assert not ({"max_tokens", "max_completion_tokens", "max_output_tokens"} & body.keys())
        value = TITLE if "标题与摘要" in body["messages"][0]["content"] else SUMMARY
        output = json.dumps(value, ensure_ascii=False)
        frame = {"choices": [{"delta": {"content": output}, "finish_reason": "stop"}]}
        return httpx.Response(
            200,
            text="data: " + json.dumps(frame) + "\n\ndata: [DONE]\n\n",
            headers={"content-type": "text/event-stream"},
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(upstream), **kwargs),
    )
    settings = Settings(
        llm_provider="openai",
        llm_url="https://synthetic.invalid/v1",
        llm_model="synthetic",
        llm_key="synthetic",
    )
    engine = Intelligence(store, settings)
    engine.schedule_many(row, ["title", "summary"])
    await asyncio.gather(*engine.tasks)
    fields = engine.fields(row["id"])
    assert fields["title_status"] == fields["summary_status"] == "ready"
    assert fields["minutes"] == SUMMARY["minutes"] and fields["minutes_version"] == 1
    assert len(requests) == 2 and settings.llm_max_tokens == 4096


@pytest.mark.asyncio
async def test_validation_diagnostics_report_limits_without_private_content(tmp_path):
    store, row = prepare(tmp_path)
    candidate = json.loads(json.dumps(SUMMARY))
    candidate["mindmap"]["label"] = "私密内容" * 100

    async def invalid(*args, **kwargs):
        yield json.dumps(candidate, ensure_ascii=False)

    engine = Intelligence(store, Settings(llm_provider="openai"), invalid)
    engine.schedule(row, "summary")
    await asyncio.gather(*engine.tasks)
    with store.connect() as db:
        diagnostic = json.loads(
            db.execute(
                "SELECT payload FROM generation_diagnostics WHERE recording_id=?", (row["id"],)
            ).fetchone()[0]
        )
    stage = next(x for x in diagnostic["stages"] if x["stage"] == "parse_validate")
    assert stage["validation_errors"] == [
        {
            "path": ["mindmap", "label"],
            "type": "string_too_long",
            "limits": {"max_length": 300},
            "actual_length": 400,
        }
    ]
    assert "私密内容" not in json.dumps(diagnostic, ensure_ascii=False)
    assert stage["output_characters"] > 300


@pytest.mark.asyncio
async def test_validation_diagnostics_redact_unknown_keys_and_json_error_input(tmp_path):
    store, row = prepare(tmp_path)
    for value in [
        "```json\n私密正文\n```",
        json.dumps({**SUMMARY, "私密字段": "私密正文"}, ensure_ascii=False),
    ]:

        async def invalid(*args, **kwargs):
            yield value

        engine = Intelligence(store, Settings(llm_provider="openai"), invalid)
        engine.schedule(row, "summary", force=True)
        await asyncio.gather(*engine.tasks)
        with store.connect() as db:
            diagnostics = [
                r[0]
                for r in db.execute(
                    "SELECT payload FROM generation_diagnostics WHERE recording_id=?", (row["id"],)
                )
            ]
        assert all("私密" not in item for item in diagnostics)
        assert any("validation_errors" in item for item in diagnostics)


@pytest.mark.asyncio
async def test_terminal_json_recovery_publishes_through_all_validators(tmp_path):
    store, row = prepare(tmp_path)
    valid = json.dumps(SUMMARY, ensure_ascii=False, separators=(",", ":"))
    assert valid.endswith("}]}}")
    raw = valid[:-3] + "}}]"

    async def malformed(*args, **kwargs):
        yield raw

    engine = Intelligence(store, Settings(llm_provider="openai"), malformed)
    engine.schedule(row, "summary")
    await asyncio.gather(*engine.tasks)
    fields = engine.fields(row["id"])
    assert fields["summary_status"] == "ready"
    assert fields["minutes"] == SUMMARY["minutes"] and fields["mindmap"] == SUMMARY["mindmap"]
