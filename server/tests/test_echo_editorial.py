import asyncio
import json
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from glean.echo.contracts import local_day
from glean.echo.editorial import EDITORIAL_VERSION, low_signal, select_candidates
from glean.echo.routes import install_echo
from glean.echo.worker import Worker
from glean.generation_state import source_revision


def recording(
    editorial_service, text="已确认接口方案。预算仍待核对。", minutes=None, state="ready"
):
    store = editorial_service.store.recordings
    row = store.create(str(time.time_ns()), "合成录音", "a")
    store.begin(row["id"])
    store.save(
        row["id"],
        {"type": "result", "text": text, "utterances": [], "is_final": True, "raw_result": {}},
    )
    row = store.get(row["id"])
    source = source_revision(row)
    content = (
        minutes
        if minutes is not None
        else {
            "sections": [{"heading": "接口", "content": "已确认接口方案。预算仍待核对。"}],
            "decisions": ["已确认接口方案。"],
            "action_items": [],
            "open_questions": ["预算仍待核对。"],
        }
    )
    with store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,result,revision,published_source) VALUES (?,?,?,?,?,?,?,?)",
            (
                row["id"],
                "a",
                "summary",
                state,
                source["asr_version"],
                json.dumps({"minutes": content}, ensure_ascii=False),
                1,
                json.dumps(source),
            ),
        )
    return row["id"]


def test_only_current_completed_valid_minutes_are_ready(editorial_service):
    good = recording(editorial_service)
    waiting = recording(editorial_service, state="generating")
    invalid = recording(editorial_service, minutes={"sections": []})
    with editorial_service.store.connect() as db:
        assert editorial_service.sources.bind(db, "a", "recording", good)["ready_state"] == "ready"
        assert (
            editorial_service.sources.bind(db, "a", "recording", waiting)["ready_state"]
            == "waiting"
        )
        assert (
            editorial_service.sources.bind(db, "a", "recording", invalid)["ready_state"]
            == "waiting"
        )
        db.execute(
            "UPDATE recordings SET edited_text_revision=edited_text_revision+1 WHERE id=?", (good,)
        )
        assert (
            editorial_service.sources.bind(db, "a", "recording", good)["ready_state"] == "waiting"
        )


def test_minutes_first_evidence_and_legacy_transcript_bindings(editorial_service):
    rid = recording(editorial_service, text="已确认接口方案。预算仍待核对。原始试音噪音不进纪要。")
    calls = []

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        calls.append(prompt)
        if "独立事实" in prompt:
            groups = json.loads(source)["original_contexts"]
            assert groups[0]["document_kind"] == "minutes"
            assert "原始试音噪音" not in source
            yield '{"supported":true,"unsupported_items":[]}'
            return
        if prompt.startswith("你是中文每日回响编辑"):
            facts = json.loads(source)["facts"]
            yield json.dumps(
                {
                    "headline": "接口已定，预算待回应",
                    "overview": "接口方案已有了落点，预算仍需进一步核对。",
                    "items": [
                        {
                            "kind": "progress",
                            "text": "已确认接口方案。",
                            "evidence_refs": facts[0]["evidence_refs"],
                        }
                    ],
                },
                ensure_ascii=False,
            )
            return
        assert "原始试音噪音" not in source and "待确认：" in source
        yield '{"facts":[{"quote":"已确认接口方案。","kind":"progress"}]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "minutes-first"})
    asyncio.run(Worker(editorial_service, provider).once())
    day = editorial_service.detail("a", eid)
    assert len(calls) == 3 and day["coverage"]["editorial_version"] == EDITORIAL_VERSION
    ref = day["body"]["items"][0]["evidence_refs"][0]
    app = FastAPI()
    install_echo(
        app, editorial_service.store.recordings, editorial_service.config, lambda request: "a"
    )
    with TestClient(app) as client:
        result = client.get(f"/api/echo/days/{eid}/sources/{ref}")
        assert result.status_code == 200
        assert result.json()["document_kind"] == "minutes" and result.json()["revision"] == 1
        with editorial_service.store.connect() as db:
            body = json.loads(db.execute("SELECT binding_json FROM echo_revisions").fetchone()[0])
            # Existing transcript citations remain readable after the new policy is installed.
            body["legacy"] = dict(
                body[ref],
                document_kind="transcript",
                offset_start=0,
                offset_end=8,
                excerpt="已确认接口方案。",
            )
            db.execute(
                "UPDATE echo_revisions SET binding_json=?", (json.dumps(body, ensure_ascii=False),)
            )
        assert client.get(f"/api/echo/days/{eid}/sources/legacy").status_code == 200
        with editorial_service.store.connect() as db:
            db.execute("UPDATE meeting_outputs SET revision=2 WHERE recording_id=?", (rid,))
        assert client.get(f"/api/echo/days/{eid}/sources/{ref}").status_code == 410


def test_noise_can_produce_no_highlights_without_fabrication(editorial_service):
    recording(
        editorial_service,
        text="嗯，好的，收到。",
        minutes={
            "sections": [{"heading": "简短应答", "content": "嗯，好的，收到。"}],
            "decisions": [],
            "action_items": [],
            "open_questions": [],
        },
    )
    calls = []

    async def provider(*args, **kwargs):
        calls.append("extract")
        yield '{"facts":[]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "noise"})
    asyncio.run(Worker(editorial_service, provider).once())
    day = editorial_service.detail("a", eid)
    assert calls == ["extract"] and day["body"]["items"] == []
    assert "no_meaningful_highlights" in day["coverage"]["reason_codes"]
    assert "synthesis_validation_failed" not in day["coverage"]["reason_codes"]


def test_candidates_remove_filler_and_duplicates_without_merging_independent_sources():
    def fact(text, group, ref):
        return {"kind": "follow_up", "text": text, "evidence_refs": [ref], "_source_group": group}

    candidates = select_candidates(
        [
            fact("嗯，好的。", "a", "noise"),
            fact("预算仍待核对。", "a", "a1"),
            fact("预算仍待核对。", "a", "a2"),
            fact("预算仍待核对。", "b", "b1"),
        ]
    )
    assert len(candidates) == 2 and candidates[0]["evidence_refs"] == ["a1", "a2"]
    assert candidates[1]["evidence_refs"] == ["b1"]
    assert low_signal("嗯，好的，收到。") and not low_signal("好的方案已确认。")
    many = [fact(f"事项{i}需要继续核对。", "first", f"f{i}") for i in range(35)] + [
        fact("最后一份资料中的阻碍仍待处理。", "last", "last")
    ]
    assert any(i["evidence_refs"] == ["last"] for i in select_candidates(many))


def test_prompt_policy_invalidates_generation_hash_without_auto_regeneration(editorial_service):
    recording(editorial_service)
    with editorial_service.store.connect() as db:
        editorial_service.sources.sync_missing_day(db, "a", local_day(time.time()))
        first = editorial_service.inputs(db, "a", local_day(time.time()))[0]
        import glean.echo.service as service_module

        old = service_module.EDITORIAL_VERSION
        try:
            service_module.EDITORIAL_VERSION = "older-editorial"
            assert first != editorial_service.inputs(db, "a", local_day(time.time()))[0]
        finally:
            service_module.EDITORIAL_VERSION = old
        assert db.execute("SELECT count(*) FROM echo_jobs").fetchone()[0] == 0


def test_waiting_minutes_do_not_claim_to_have_been_reviewed(editorial_service):
    recording(editorial_service, state="generating")

    async def unexpected(*args, **kwargs):
        raise AssertionError("Waiting material must not reach model")
        yield ""

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "waiting-only"})
    asyncio.run(Worker(editorial_service, unexpected).once())
    day = editorial_service.detail("a", eid)
    assert day["state"] == "waiting_sources" and day["coverage"]["included"] == 0
    assert "尚未准备完成" in day["body"]["overview"]


def test_rejected_suggestion_is_removed_only_after_whole_report_reverification(editorial_service):
    recording(editorial_service)
    stages = []

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            stages.append("verify")
            candidate = json.loads(source)["candidate"]
            if len(candidate["items"]) == 2:
                yield '{"supported":false,"unsupported_items":[1]}'
            else:
                assert len(candidate["items"]) == 1 and candidate["headline"] == "方案有了落点"
                yield '{"supported":true,"unsupported_items":[]}'
            return
        if prompt.startswith("你是中文每日回响编辑"):
            stages.append("write")
            refs = json.loads(source)["facts"][0]["evidence_refs"]
            yield json.dumps(
                {
                    "headline": "方案有了落点",
                    "overview": "接口方案已确认。",
                    "items": [
                        {"kind": "progress", "text": "已确认接口方案。", "evidence_refs": refs},
                        {
                            "kind": "suggestion",
                            "text": "假造的无依据比较操作。",
                            "evidence_refs": refs,
                        },
                    ],
                },
                ensure_ascii=False,
            )
            return
        stages.append("extract")
        yield '{"facts":[{"quote":"已确认接口方案。","kind":"progress"}]}'

    eid = local_day(time.time())
    editorial_service.queue("a", eid, {"request_id": "review-filter"})
    asyncio.run(Worker(editorial_service, provider).once())
    day = editorial_service.detail("a", eid)
    assert stages == ["extract", "write", "verify", "verify"]
    assert len(day["body"]["items"]) == 1 and day["body"]["items"][0]["kind"] == "progress"
    assert "synthesis_validation_failed" not in day["coverage"]["reason_codes"]
    assert day["job"]["progress"]["items_removed_by_review"] == 1
