"""Synthetic mixed-failure regressions; no real account or provider requests."""

import asyncio
import json
import time

import pytest
from test_echo_core import doc

from glean.echo.contracts import local_day
from glean.echo.synthesis import normalize
from glean.echo.worker import Worker


def execute(echo, editor, judge=None, text="甲项目接口边界已确认。乙项目测试数据仍待准备。"):
    doc(echo, text=text)
    calls = {"writes": [], "reviews": []}

    async def provider(settings, kind, source, *, messages):
        prompt = messages[0]["content"]
        if "独立事实" in prompt:
            p = json.loads(source)
            calls["reviews"].append(p)
            result = judge(p, calls) if judge else {"supported": True, "unsupported_items": []}
        elif "每日回响编辑" in prompt:
            p = json.loads(source)
            calls["writes"].append(p)
            result = editor(p, calls)
        else:
            result = {"facts": [{"quote": source, "kind": "observation"}]}
        yield result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)

    day = local_day(time.time())
    echo.queue("a", day, {"request_id": "synthesis-regression"})
    asyncio.run(Worker(echo, provider).once())
    return echo.detail("a", day), calls


def report(payload, bad=None):
    good = {
        "kind": "progress",
        "text": "甲项目接口边界已确认。",
        "evidence_refs": payload["facts"][0]["evidence_refs"],
    }
    return {
        "headline": "项目回顾",
        "overview": "甲项目接口边界已确认，乙项目测试数据仍待准备。",
        "items": [good] + ([] if bad is None else [bad]),
    }


def test_extra_fields_and_long_text_are_presentation_not_factual_errors(echo):
    text = "甲项目接口边界已确认。" * 20

    def editor(p, calls):
        out = report(p)
        out["topic"] = "项目"
        out["items"][0].update(text=text, topic="甲项目", tab="progress")
        return out

    result, calls = execute(echo, editor)
    assert len(calls["writes"]) == 1 and len(calls["reviews"]) == 1
    assert result["body"]["items"][0]["text"] == text  # No truncation of conditions.
    assert "topic" not in calls["reviews"][0]["candidate"]["items"][0]


def test_short_refs_roundtrip_to_exact_immutable_evidence(echo):
    def editor(p, calls):
        assert p["allowed_evidence_refs"] == ["E1"]
        assert "kind" not in p["facts"][0]
        assert p["facts"][0]["source_classification"] == "observation"
        return report(p)

    result, calls = execute(echo, editor)
    ref = result["body"]["items"][0]["evidence_refs"][0]
    assert len(ref) == 24 and ref != "E1"
    assert ref in calls["reviews"][0]["original_contexts"][0]["refs"]
    with echo.store.connect() as db:
        bindings = json.loads(db.execute("SELECT binding_json FROM echo_revisions").fetchone()[0])
        assert bindings[ref]["ref_id"] == ref
        assert bindings[ref]["excerpt"] == "甲项目接口边界已确认。乙项目测试数据仍待准备。"


@pytest.mark.parametrize(
    "bad_kind,bad_refs,code",
    [
        ("follow_up", ["not-an-evidence-id"], "unknown_reference"),
        ("follow_up", [], "expected_nonempty_array"),
        ("observation", ["E1"], "background_kind"),
    ],
)
def test_bad_item_does_not_discard_verified_remainder(echo, bad_kind, bad_refs, code):
    def editor(p, calls):
        if len(calls["writes"]) > 1:
            assert p["validation_errors"] == [
                {
                    "path": "items[1]."
                    + ("kind" if code == "background_kind" else "evidence_refs"),
                    "code": code,
                }
            ]
            assert "invalid_candidate" in p
        return report(
            p, {"kind": bad_kind, "text": "乙项目测试数据仍待准备。", "evidence_refs": bad_refs}
        )

    result, calls = execute(echo, editor)
    assert len(calls["writes"]) == 3 and len(calls["reviews"]) == 1
    assert result["state"] == "partial" and result["job"]["state"] == "succeeded"
    assert len(result["body"]["items"]) == 1
    assert result["coverage"]["synthesis_items_omitted"] == 1
    with echo.store.connect() as db:
        private = json.loads(db.execute("SELECT checkpoint_json FROM echo_jobs").fetchone()[0])
        diagnostics = private["synthesis_diagnostics"]
        assert (
            len(diagnostics) == 3 and diagnostics[-1]["candidate"]["items"][1]["kind"] == bad_kind
        )
        assert diagnostics[-1]["issues"][0]["code"] == code
    assert "synthesis_diagnostics" not in result["job"]["progress"]


def test_precise_reference_repair_can_succeed_without_omitting_content(echo):
    def editor(p, calls):
        bad = {
            "kind": "follow_up",
            "text": "乙项目测试数据仍待准备。",
            "evidence_refs": ["wrong"]
            if len(calls["writes"]) == 1
            else p["facts"][0]["evidence_refs"],
        }
        if len(calls["writes"]) == 2:
            assert p["validation_errors"][0]["path"] == "items[1].evidence_refs"
            assert p["allowed_evidence_refs"] == ["E1"]
        return report(p, bad)

    result, calls = execute(echo, editor)
    assert len(calls["writes"]) == 2 and len(result["body"]["items"]) == 2
    assert "synthesis_items_omitted" not in result["coverage"]


@pytest.mark.parametrize("broken", ["unknown_ref", "invalid_json", "wrong_shape"])
def test_later_format_failure_preserves_previously_reviewed_remainder(echo, broken):
    def editor(p, calls):
        if len(calls["writes"]) == 1:
            return report(
                p, {"kind": "progress", "text": "乙项目已上线。", "evidence_refs": ["E1"]}
            )
        assert p["previous_candidate"]["items"][0]["text"] == "甲项目接口边界已确认。"
        assert p["previous_candidate"]["items"][0]["evidence_refs"] == ["E1"]
        if broken == "invalid_json":
            return '{"headline":'
        if broken == "wrong_shape":
            return {"headline": "损坏", "items": None}
        return report(p, {"kind": "progress", "text": "乙项目已上线。", "evidence_refs": ["wrong"]})

    def judge(p, calls):
        bad = [i for i, item in enumerate(p["candidate"]["items"]) if "已上线" in item["text"]]
        return {
            "supported": not bad,
            "unsupported_items": bad,
            "reasons": ["乙项目未完成"] if bad else [],
        }

    result, calls = execute(echo, editor, judge)
    assert len(calls["writes"]) == 3 and len(calls["reviews"]) == 2
    assert result["state"] == "partial" and len(result["body"]["items"]) == 1
    assert result["body"]["items"][0]["text"] == "甲项目接口边界已确认。"


def test_remainder_never_bypasses_fact_review(echo):
    def editor(p, calls):
        return report(
            p, {"kind": "follow_up", "text": "乙项目测试数据仍待准备。", "evidence_refs": ["wrong"]}
        )

    result, calls = execute(
        echo,
        editor,
        lambda p, calls: {
            "supported": False,
            "unsupported_items": [0],
            "reasons": ["不支持剩余内容"],
        },
    )
    assert result["state"] == "failed" and result["body"]["items"] == []


def test_later_unparseable_output_keeps_earlier_structurally_valid_subset(echo):
    def editor(p, calls):
        if len(calls["writes"]) > 1:
            return "{broken-json"
        return report(
            p, {"kind": "follow_up", "text": "乙项目测试数据仍待准备。", "evidence_refs": ["wrong"]}
        )

    result, calls = execute(echo, editor)
    assert len(calls["reviews"]) == 1 and result["job"]["state"] == "succeeded"
    assert len(result["body"]["items"]) == 1 and result["coverage"]["synthesis_items_omitted"] == 1


def test_no_fuzzy_reference_matching_or_partial_evidence_removal():
    candidate = {
        "headline": "回顾",
        "overview": "",
        "items": [
            {"kind": "follow_up", "text": "条件仍待确认。", "evidence_refs": ["E1", "almost-E1"]},
            {"kind": "follow_up", "text": "条件仍待确认。", "evidence_refs": [1]},
        ],
    }
    normalized, issues = normalize(candidate, {"E1": "canonical"}, {"canonical"})
    assert normalized["items"] == []
    assert [x["code"] for x in issues] == ["unknown_reference", "unknown_reference"]


@pytest.mark.parametrize("later_broken_json", [False, True])
def test_optional_suggestion_format_failure_is_not_a_factual_coverage_gap(echo, later_broken_json):
    def editor(p, calls):
        if later_broken_json and len(calls["writes"]) > 1:
            return "{broken-json"
        return report(
            p, {"kind": "suggestion", "text": "可以试试核对预算。", "evidence_refs": ["wrong"]}
        )

    result, calls = execute(echo, editor)
    assert result["job"]["state"] == "succeeded" and len(result["body"]["items"]) == 1
    assert (
        result["coverage"]["synthesis_items_omitted"]
        == result["coverage"]["suggestion_items_omitted"]
        == 1
    )
    assert "synthesis_items_omitted" not in result["coverage"]["reason_codes"]


def test_salvaged_overview_does_not_ask_sources_to_prove_pipeline_status(echo):
    def editor(p, calls):
        return report(p, {"kind": "progress", "text": "乙项目已上线。", "evidence_refs": ["E1"]})

    def judge(p, calls):
        candidate = p["candidate"]
        if "已通过核对" in candidate["overview"] or "未通过校验" in candidate["overview"]:
            return {
                "supported": False,
                "unsupported_items": [],
                "reasons": ["原文没有程序校验状态"],
            }
        bad = [i for i, item in enumerate(candidate["items"]) if "已上线" in item["text"]]
        return {
            "supported": not bad,
            "unsupported_items": bad,
            "reasons": ["乙项目未上线"] if bad else [],
        }

    result, calls = execute(echo, editor, judge)
    assert result["job"]["state"] == "succeeded" and len(result["body"]["items"]) == 1
    assert result["body"]["overview"] == ""
    assert result["coverage"]["synthesis_items_omitted"] == 1
    assert calls["reviews"][-1]["candidate"]["items"][0]["text"] == "甲项目接口边界已确认。"


@pytest.mark.parametrize("field", ["headline", "overview", "item"])
def test_role_scoped_identity_terms_reach_contextual_fact_review(echo, field):
    source = "客户经理仅可查看本人管户，横向权限仍待确认。迷你程序接口边界已确认。"

    def editor(p, calls):
        out = report(p)
        if field == "item":
            out["items"][0]["text"] = source
        else:
            out[field] = source
        return out

    def judge(p, calls):
        assert source in p["original_contexts"][0]["intervals"][0]["original_text"]
        return {"supported": True, "unsupported_items": []}

    result, calls = execute(echo, editor, judge, text=source)
    assert result["job"]["state"] == "succeeded"
    assert len(calls["writes"]) == len(calls["reviews"]) == 1
    actual = result["body"]["items"][0]["text"] if field == "item" else result["body"][field]
    assert actual == source


def test_unsupported_user_identity_is_repaired_or_omitted_after_fact_review(echo):
    def editor(p, calls):
        if len(calls["writes"]) > 1:
            assert p["review"]["unsupported_items"] == [1]
            assert "当前用户" in p["review"]["reasons"][0]
        return report(
            p, {"kind": "progress", "text": "你本人已完成乙项目上线。", "evidence_refs": ["E1"]}
        )

    def judge(p, calls):
        bad = [i for i, item in enumerate(p["candidate"]["items"]) if "你本人" in item["text"]]
        return {
            "supported": not bad,
            "unsupported_items": bad,
            "reasons": ["原文不支持当前用户身份和上线结论"] if bad else [],
        }

    result, calls = execute(echo, editor, judge)
    assert result["job"]["state"] == "succeeded"
    assert len(calls["writes"]) == 3 and len(calls["reviews"]) == 4
    assert [item["text"] for item in result["body"]["items"]] == ["甲项目接口边界已确认。"]
    assert result["coverage"]["synthesis_items_omitted"] == 1
    with echo.store.connect() as db:
        private = json.loads(db.execute("SELECT checkpoint_json FROM echo_jobs").fetchone()[0])
    assert private["synthesis_diagnostics"][0]["review"]["unsupported_items"] == [1]


@pytest.mark.parametrize("field", ["headline", "overview", "item"])
def test_unsubstantiated_identity_never_bypasses_fact_review(echo, field):
    def editor(p, calls):
        out = report(p)
        if field == "item":
            out["items"][0]["text"] = "你本人已完成上线。"
        else:
            out[field] = "你本人已完成上线。"
        return out

    def judge(p, calls):
        return {
            "supported": False,
            "unsupported_items": [0] if field == "item" else [],
            "reasons": ["原文不支持将参与者等同当前用户或完成上线"],
        }

    result, calls = execute(echo, editor, judge)
    assert result["state"] == "failed" and result["body"]["items"] == []
    assert len(calls["reviews"]) == 3
    assert result["job"]["last_error_code"] == "unsupported_synthesis"
