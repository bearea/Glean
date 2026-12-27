import asyncio
import json

import pytest

from glean.core.config import Settings
from glean.meeting_intelligence import Intelligence
from glean.report_context import structured_parts
from glean.simple_asr_store import RecordingStore
from glean.speakers import generation_source


def row(text, turns, edited=None):
    return {
        "id": "fixture",
        "latest_result": {"version": 1, "text": text, "utterances": turns},
        "speaker_mapping": {"0": "甲"},
        "mapping_revision": 3,
        "edited_text": edited,
    }


def test_compact_conserves_gaps_and_does_not_guess_nonmatching_attribution():
    source = row(
        "前言。预算9万。尾声。",
        [{"speaker_id": "0", "text": "预算9万。"}, {"speaker_id": "1", "text": "不存在的句子"}],
    )
    compact = json.loads(generation_source(source, compact=True))
    assert "".join(u["text"] for u in compact["utterances"]) == source["latest_result"]["text"]
    assert [u["speaker_id"] for u in compact["utterances"]] == [None, "0", None]
    assert all(set(u) == {"speaker_id", "text"} for u in compact["utterances"])
    assert "original_text" not in compact
    # Shared chat/history generation source remains fully backward compatible.
    legacy = json.loads(generation_source(source))
    assert legacy["original_text"] == source["latest_result"]["text"]
    assert "utterance_id" in legacy["utterances"][0]


def test_edited_source_cannot_resurrect_old_facts():
    value = json.loads(
        generation_source(
            row("旧预算9万", [{"speaker_id": "0", "text": "旧预算9万"}], "预算改17万"), compact=True
        )
    )
    assert value["edited_text"] == "预算改17万"
    assert "旧预算9万" not in json.dumps(value, ensure_ascii=False)
    assert "utterances" not in value and "original_text" not in value


@pytest.mark.parametrize("edited", [False, True])
def test_long_partitions_are_valid_json_and_cover_all_text_with_metadata(edited):
    original = "头部。" + ('中间"\\\n资料。' * 1200) + "尾部。"
    source = row(original, [{"speaker_id": "0", "text": original}], original if edited else None)
    rendered = generation_source(source, compact=True)
    parts = structured_parts(rendered, 1500)
    values = [json.loads(part) for part in parts]
    assert len(parts) > 2 and all(len(p.encode()) <= 1500 for p in parts)
    texts = [
        v["edited_text"] if edited else "".join(u["text"] for u in v["utterances"]) for v in values
    ]
    assert "".join(texts) == original
    assert all(v["speaker_mapping"] == {"0": "甲"} for v in values)
    assert all(v["recording_context"] == values[0]["recording_context"] for v in values)


@pytest.mark.asyncio
async def test_short_hundred_turn_report_uses_one_call_per_product_and_records_safe_timings(
    tmp_path,
):
    store = RecordingStore(tmp_path / "r.sqlite3")
    record = store.create("fixture", "", owner_id="owner")
    rid = record["id"]
    store.begin(rid)
    turns = [
        {
            "speaker_id": "0",
            "text": f"预算{i}万元，日期未定。",
            "definite": True,
            "start_ms": i * 1000,
            "end_ms": i * 1000 + 900,
        }
        for i in range(100)
    ]
    text = "".join(u["text"] for u in turns)
    store.save(
        rid,
        {
            "type": "result",
            "text": text,
            "utterances": turns,
            "raw_result": {"private": "never model input"},
            "is_final": True,
        },
    )
    calls = []

    async def fake(settings, kind, source, *, messages):
        calls.append(source)
        if "简短主题标题" in messages[0]["content"]:
            value = {
                "title": "预算讨论",
                "summary": "日期未定",
                "summary_blocks": [{"text": "日期未定", "speaker_ids": ["0"]}],
            }
        else:
            value = {
                "minutes": {
                    "sections": [{"heading": "预算", "content": "日期未定", "speaker_ids": ["0"]}],
                    "decisions": [],
                    "action_items": [],
                    "open_questions": [],
                },
                "mindmap": {"label": "预算", "children": []},
            }
        yield json.dumps(value)

    engine = Intelligence(store, Settings(llm_provider="openai"), fake)
    engine.schedule_many(store.get(rid), ["title", "summary"])
    await asyncio.gather(*list(engine.tasks))
    assert len(calls) == 2 and all(len(source.encode()) < 12000 for source in calls)
    assert all("never model input" not in source for source in calls)
    with store.connect() as db:
        diagnostics = [
            json.loads(r["payload"])
            for r in db.execute("SELECT payload FROM generation_diagnostics")
        ]
    assert len(diagnostics) == 2 and all(
        d["state"] == "ready" and d["call_count"] == 1 for d in diagnostics
    )
    assert all(d["calls"][0]["phase"] == "final_generation" for d in diagnostics)
    assert "预算" not in json.dumps(diagnostics, ensure_ascii=False)


@pytest.mark.asyncio
async def test_diagnostic_database_and_log_failures_cannot_fail_published_output(
    tmp_path, monkeypatch
):
    import logging
    from contextlib import contextmanager

    class Store(RecordingStore):
        @contextmanager
        def connect(self):
            with super().connect() as db:

                class Proxy:
                    def execute(self, sql, *args):
                        if sql.startswith("INSERT OR REPLACE INTO generation_diagnostics"):
                            raise OSError("private-diagnostic-disk-path")
                        return db.execute(sql, *args)

                    def __getattr__(self, name):
                        return getattr(db, name)

                yield Proxy()

    store = Store(tmp_path / "r.sqlite3")
    rid = store.create("fixture", "", owner_id="owner")["id"]
    store.begin(rid)
    store.save(rid, {"type": "result", "text": "日期未知", "utterances": [], "is_final": True})

    async def fake(*args, **kwargs):
        yield json.dumps(
            {
                "minutes": {
                    "sections": [{"heading": "事项", "content": "日期未知"}],
                    "decisions": [],
                    "action_items": [],
                    "open_questions": [],
                },
                "mindmap": {"label": "事项", "children": []},
            }
        )

    engine = Intelligence(store, Settings(llm_provider="openai"), fake)

    def broken_log(*args, **kwargs):
        raise OSError("private-log-path")

    monkeypatch.setattr(logging.Logger, "warning", broken_log)
    engine.schedule(store.get(rid), "summary")
    await asyncio.gather(*list(engine.tasks))
    value = engine.fields(rid)
    assert value["summary_status"] == "ready" and value["minutes_version"] == 1
