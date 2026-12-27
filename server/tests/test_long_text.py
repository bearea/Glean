import random

from glean.text_partition import split_exact


def test_exact_unicode_partitions_include_tail_and_every_repeated_phrase():
    text = (
        "重复的上海项目。数字1234500，日期2026-10-20。\nEnglish Glean API. " * 5000
    ) + "最后一句不能丢🙂"
    parts = split_exact(text, 3072)
    assert "".join(p.text for p in parts) == text
    assert parts[0].start == 0 and parts[-1].end == len(text)
    assert all(a.end == b.start for a, b in zip(parts, parts[1:]))
    assert all(len(p.text.encode()) <= 3072 for p in parts)
    assert len({p.sha256 for p in parts}) > 1


def test_no_punctuation_or_multibyte_boundary_truncation():
    rng = random.Random(10)
    text = "".join(rng.choice("中英🙂abc") for _ in range(50000))
    assert "".join(p.text for p in split_exact(text, 1000)) == text
