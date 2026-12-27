import json

import pytest

from glean.generation_json import normalize_terminal_closures


def test_terminal_mismatch_preserves_all_content():
    raw = '{"minutes":{"sections":[{"content":"保留\\"引号和]括号"}]},"mindmap":{"children":[{"label":"要点","children":[]}}}]'
    fixed, repaired = normalize_terminal_closures(raw)
    assert repaired
    assert json.loads(fixed)["minutes"]["sections"][0]["content"] == '保留"引号和]括号'
    assert json.loads(fixed)["mindmap"]["children"][0]["label"] == "要点"


@pytest.mark.parametrize(
    "raw",
    [
        '{"a":',
        '{"a":"未结束',
        '{"a":[1,]}',
        '{"a":[1}正文',
        '{"a":[1}]} trailing',
        '{"a":1} {"b":2}',
        "```json\n{}\n```",
    ],
)
def test_does_not_repair_truncation_values_or_nonterminal_content(raw):
    assert normalize_terminal_closures(raw) == (raw, False)


def test_valid_document_unchanged():
    raw = '{"a":[1,{"b":"}"}]}'
    assert normalize_terminal_closures(raw) == (raw, False)


def test_only_empty_known_envelope_attribution_is_normalized():
    import json

    from glean.generation_json import normalize_empty_report_envelope

    value = {"minutes": {"speaker_ids": [], "sections": [{"content": "条件满足后测试"}]}}
    normalized, changed = normalize_empty_report_envelope(json.dumps(value))
    assert changed and json.loads(normalized) == {
        "minutes": {"sections": [{"content": "条件满足后测试"}]}
    }
    for value in [
        {"minutes": {"speaker_ids": ["someone"]}},
        {"minutes": {"unknown": []}},
        {"minutes": {"speaker_ids": None}},
    ]:
        text = json.dumps(value)
        assert normalize_empty_report_envelope(text) == (text, False)
