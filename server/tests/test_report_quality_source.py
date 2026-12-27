import json

import pytest
from report_input_helpers import parse_report
from test_meeting_intelligence import prepare
from test_report_compact_context import row

from glean.core.config import Settings
from glean.meeting_intelligence import Intelligence
from glean.report_context import report_background, report_source
from glean.speakers import generation_source


def test_readable_source_conserves_turns_gaps_newlines_and_current_aliases():
    value = row(
        "前言。预算9万。\n不加预算。尾声。", [{"speaker_id": "0", "text": "预算9万。\n不加预算。"}]
    )
    value["summary_search"] = "旧摘要错误预算99万"
    text = report_source(value)
    parsed = parse_report(text)
    assert "旧摘要" not in text and "summary" not in report_background(value)
    assert "".join(u["text"] for u in parsed["utterances"]) == value["latest_result"]["text"]
    assert "[发言0002；说话人ID=0] 甲：\n预算9万。\n不加预算。" in text
    assert parsed["utterances"][0]["speaker_id"] is None
    # Other consumers retain the existing JSON source contract.
    assert "utterances" in json.loads(generation_source(value, compact=True))


def test_edited_source_cannot_restore_old_words_or_false_attribution():
    value = row(
        "旧预算9万", [{"speaker_id": "0", "text": "旧预算9万"}], edited="新预算17万\n负责人未定"
    )
    text = report_source(value)
    assert "旧预算9万" not in text and "[发言" not in text
    assert parse_report(text)["edited_text"] == value["edited_text"]


@pytest.mark.asyncio
async def test_full_chinese_source_over_old_byte_threshold_skips_map(tmp_path):
    store, _ = prepare(tmp_path)

    async def forbidden(*a, **kw):
        raise AssertionError("Unnecessary model reduction")
        yield ""

    engine = Intelligence(
        store, Settings(llm_provider="openai", llm_max_input_characters=50000), forbidden
    )
    source = "完整中文会议原文。" * 3000
    assert len(source.encode()) > 12000 and await engine.context(source) == source


@pytest.mark.asyncio
async def test_oversized_source_still_covers_tail_under_configured_limit(tmp_path):
    store, _ = prepare(tmp_path)
    seen = []

    async def summarize(settings, kind, source, *, messages):
        seen.append(source)
        yield "压缩事实"

    engine = Intelligence(
        store, Settings(llm_provider="openai", llm_max_input_characters=2000), summarize
    )
    await engine.context("头部。" + "中文内容。" * 2000 + "最后不得增加预算。")
    assert any("最后不得增加预算" in source for source in seen)
    assert all(len(source) <= 2000 for source in seen)


def test_long_readable_parts_keep_metadata_and_exact_body():
    from glean.report_context import readable_parts

    value = row("完整正文。" * 1000, [{"speaker_id": "0", "text": "完整正文。" * 1000}])
    source = report_source(value)
    parts = readable_parts(source, 2000)
    marker = "【会议原文，按发言顺序】\n"
    assert "".join(p.split(marker, 1)[1] for p in parts) == source.split(marker, 1)[1]
    assert all('"0":"甲"' in p and len(p.encode()) <= 2000 for p in parts)
