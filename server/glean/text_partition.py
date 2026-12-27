"""Bounded text partitions. Every character is assigned exactly once."""

import hashlib
from dataclasses import dataclass

MAX_SOURCE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class TextPart:
    start: int
    end: int
    text: str

    @property
    def sha256(self):
        return hashlib.sha256(self.text.encode()).hexdigest()


def split_exact(text, budget):
    if budget < 256:
        raise ValueError("text partition budget too small")
    parts = []
    start = 0
    size = 0
    last_break = None
    for index, char in enumerate(text):
        encoded = len(char.encode())
        if size + encoded > budget:
            end = last_break if last_break is not None and last_break > start else index
            parts.append(TextPart(start, end, text[start:end]))
            start = end
            size = len(text[start:index].encode())
            last_break = None
        size += encoded
        if char in "\n。！？.!?;；" and size >= budget // 2:
            last_break = index + 1
    if start < len(text):
        parts.append(TextPart(start, len(text), text[start:]))
    assert "".join(p.text for p in parts) == text
    assert all(len(p.text.encode()) <= budget for p in parts)
    return parts
