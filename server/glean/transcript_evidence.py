"""Versioned transcript documents; edited text never inherits ASR attribution."""

import hashlib
import json
import math

from .material import is_text
from .speakers import projected_utterances, transcript


def signature(row):
    values = [
        row.get(k)
        for k in (
            "latest_result",
            "edited_text",
            "edited_text_revision",
            "utterance_assignments",
            "assignment_revision",
            "local_speakers",
        )
    ]
    return hashlib.sha256(
        json.dumps(values, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def document(row, *, parsed_result=None):
    raw = transcript(row) if parsed_result is None else parsed_result
    parsed = {**row, "latest_result": raw}
    text_source = is_text(parsed)
    entries = []

    def add(text, turn=None):
        if not text.strip():
            return
        turn = turn or {}
        sid = turn.get("speaker_id")

        def number(value):
            return (
                value
                if type(value) in {int, float} and math.isfinite(value) and value >= 0
                else None
            )

        entries.append(
            {
                "heading": "文本稿"
                if text_source
                else "文本稿 · " + (turn["display_name"] if sid is not None else "说话人未提供"),
                "content": text,
                "speaker_ids": [sid] if sid is not None else [],
                "start_ms": number(turn.get("start_ms")),
                "end_ms": number(turn.get("end_ms")),
                "utterance_id": turn.get("utterance_id"),
                "utterance_index": turn.get("utterance_index"),
            }
        )

    if row.get("edited_text") is not None:
        for text in row["edited_text"].splitlines():
            add(text)
    else:
        text = raw.get("text", "")
        cursor = 0
        if raw.get("rich_document"):
            rich = raw["rich_document"]
            images = {i["id"]: i for i in rich["images"]}
            import re

            from .rich_imports import image_evidence

            parts = re.split(
                r'(!\[(?:[^\]\\]|\\.)*\]\(glean-image:[0-9a-f]+(?:\s+"(?:[^"\\]|\\.)*")?\))', text
            )
            for part in parts:
                match = re.search(r"glean-image:([0-9a-f]+)", part)
                if match and match[1] in images:
                    image = images[match[1]]
                    add(image_evidence({"images": [image]}))
                    entries[-1].update(
                        heading="图 "
                        + str(image["number"])
                        + " · "
                        + (image.get("caption") or image.get("alt") or "图片"),
                        image=image,
                        document_revision=rich["revision"],
                    )
                else:
                    for paragraph in part.splitlines(keepends=True):
                        add(paragraph)
            return {
                "_source_kind": "transcript",
                "_source_revision": signature(row),
                "_edited": rich["revision"] > 1,
                "sections": entries,
                "decisions": [],
                "action_items": [],
                "open_questions": [],
                "image_coverage": rich["coverage"],
            }
        if text_source:
            for paragraph in text.splitlines(keepends=True):
                add(paragraph)
            return (
                {
                    "_source_kind": "transcript",
                    "_source_revision": signature(row),
                    "_edited": False,
                    "sections": entries,
                    "decisions": [],
                    "action_items": [],
                    "open_questions": [],
                }
                if entries
                else None
            )
        for turn in projected_utterances(parsed):
            value = turn["text"]
            if not value.strip():
                continue
            at = text.find(value, cursor)
            if at < 0:
                continue
            add(text[cursor:at])
            add(value, turn)
            cursor = at + len(value)
        add(text[cursor:])
    if not entries:
        return None
    return {
        "_source_kind": "transcript",
        "_source_revision": signature(row),
        "_edited": row.get("edited_text") is not None,
        "sections": entries,
        "decisions": [],
        "action_items": [],
        "open_questions": [],
    }
