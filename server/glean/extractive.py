"""Deterministic excerpts for installations without a language model."""

import hashlib
import json
import re
import unicodedata


def clipped(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


def outline(record, kind, language="en"):
    raw = record.get("edited_text")
    if raw is None:
        raw = record["latest_result"]["text"]
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    # Quoted material, never assigned a speaker, deadline or decision by guessing.
    first = " ".join(lines[0].lstrip("# ").split()) if lines else ""
    first = first or ("Excerpts" if language == "en" else "原文摘录")
    title = clipped(" ".join((record.get("title") or "").split()) or first, 48)
    if kind == "title":
        excerpt = clipped(" ".join(lines), 230)
        return {"title": title, "summary": excerpt, "summary_blocks": [{"text": excerpt}]}
    groups = []
    for line in lines:
        if len(groups) >= 8:
            break
        groups.append(clipped(line, 340))
    label = (
        "原文摘录" if len(groups) == len(lines) and groups == lines else "开头摘录 · 完整内容见原文"
    )
    if language == "en":
        label = (
            "Transcript"
            if groups == lines
            else "Opening excerpts · see the full transcript for context"
        )
    return {
        "minutes": {
            "sections": [{"heading": label, "content": "\n\n".join(groups)}],
            "action_items": [],
            "decisions": [],
            "open_questions": [],
        },
        "mindmap": {"label": title, "children": [{"label": clipped(part, 72)} for part in groups]},
    }


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold()


def terms(text):
    result = set()
    for part in re.findall(r"[\u3400-\u9fff]+|[\w]+", normalize(text)):
        if re.fullmatch(r"[\u3400-\u9fff]{2,}", part):
            result.update(part[i : i + 2] for i in range(len(part) - 1))
        else:
            result.add(part)
    return result


async def search(
    engine, knowledge, uid, conversation, question, prepared, budget, cid, mid, activity
):
    english = engine.settings.output_language == "en"
    if prepared["notice"]:
        if english:
            prepared["notice"] = (
                "This selection has too little usable evidence, or the request exceeds the reading limit. Try a narrower scope."
            )
        return prepared
    query = normalize(question.strip())
    needles = terms(query)
    hits = []
    for card in prepared["sources"]:
        text = normalize(card["excerpt"])
        overlap = needles & terms(text)
        score = 8 * (query in text) + len(overlap)
        if score:
            hits.append((score, card))
    # Prefer an original transcript to a matching generated paraphrase.
    hits.sort(
        key=lambda hit: (
            hit[1]["source_kind"] == "transcript",
            hit[0],
            hit[1]["start_ms"] is not None,
        ),
        reverse=True,
    )
    cards = []
    for _, item in hits:
        if item["source_kind"] != "transcript" and any(
            c["recording_id"] == item["recording_id"] for c in cards
        ):
            continue
        # Filtering changes the ordinal. The saved ID and its URL must stay paired.
        sid = f"S{len(cards) + 1}"
        cards.append(
            dict(
                item,
                source_id=sid,
                view_url=f"/api/chat/conversations/{cid}/messages/{mid}/sources/{sid}",
            )
        )
        if len(cards) == 6:
            break
    prepared["sources"] = cards
    prepared["sources_version"] = hashlib.sha256(
        json.dumps([(s["document_id"], s["chunk_id"]) for s in cards]).encode()
    ).hexdigest()
    prepared["retrieval_backend"] = "local_keywords"
    if not cards:
        prepared["notice"] = (
            "No matches in the searched passages. Try a word from the original or narrow the scope."
            if english
            else "在本次检索的段落中没有找到匹配的词。请试试原文里的词语，或缩小资料范围。"
        )
    return prepared


def quotations(cards, language="en"):
    parts = [
        "**Matching passages** · Local search"
        if language == "en"
        else "**原文匹配** · 本地关键词检索"
    ]
    for card in cards:
        # User Markdown and source-like markers are data, never citations.
        raw = clipped(" ".join(card["excerpt"].split()), 300)
        safe = re.sub(r"([\\`*_{}\[\]()#+.!|<>~-])", r"\\\1", raw)
        parts.append(f"“{safe}” [{card['source_id']}]")
    return "\n\n".join(parts)
