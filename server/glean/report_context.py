"""Authoritative readable report inputs and lossless bounded partitions."""

import json


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def structured_parts(source, budget):
    try:
        value = json.loads(source)
    except json.JSONDecodeError:
        return None
    if not isinstance(value, dict) or value.get("report_source_version") != "compact-v1":
        return None
    key = next(
        (key for key in ["utterances", "edited_text", "original_text"] if key in value), None
    )
    if key is None:
        return [source]
    base = {k: v for k, v in value.items() if k != key}
    parts = []
    current = []
    entries = value[key] if key == "utterances" else [{"text": value[key]}]

    def render(items):
        return encode(
            {**base, key: items if key == "utterances" else "".join(i["text"] for i in items)}
        )

    for entry in entries:
        remaining = entry["text"]
        while remaining:
            candidate = {**entry, "text": remaining}
            if len(render(current + [candidate]).encode()) <= budget:
                current.append(candidate)
                break
            if current:
                parts.append(render(current))
                current = []
                continue
            low = 0
            high = len(remaining)
            while low < high:
                middle = (low + high + 1) // 2
                if len(render([{**entry, "text": remaining[:middle]}]).encode()) <= budget:
                    low = middle
                else:
                    high = middle - 1
            if not low:
                raise ValueError("context metadata exceeds input budget")
            parts.append(render([{**entry, "text": remaining[:low]}]))
            remaining = remaining[low:]
    if current:
        parts.append(render(current))
    return parts


def report_background(row):
    """Only primary metadata; generated summaries cannot feed back as evidence."""
    from .recording_context import background

    value = background(row)
    value.pop("summary", None)
    return value


def report_source(row):
    """Readable ordered turns; keep compact source's exact authoritative text."""
    from .speakers import generation_source

    value = json.loads(generation_source(row, compact=True))
    aliases = value.get("speaker_mapping", {})
    context = report_background(row)
    header = (
        "【录音背景（只读）】\n" + encode(context) + "\n【说话人映射】\n" + encode(aliases) + "\n"
    )
    if row.get("title_user_set") and row.get("title"):
        header += "【用户命名，仅供识别主题，不作为事实依据】\n" + row["title"] + "\n"
    if "edited_text" in value:
        return header + "【用户修订原文，优先使用；不猜测发言归属】\n" + value["edited_text"]
    if "original_text" in value:
        return header + "【原文，说话人未知】\n" + value["original_text"]
    turns = []
    for index, turn in enumerate(value.get("utterances", []), 1):
        sid = turn.get("speaker_id")
        name = aliases.get(sid, "说话人" + sid if sid is not None else "说话人未知")
        turns.append(
            f"[发言{index:04d}；说话人ID={sid if sid is not None else '未知'}] {name}：\n"
            + turn["text"]
        )
    return header + "【会议原文，按发言顺序】\n" + "\n\n".join(turns)


def readable_parts(source, budget):
    """Repeat primary metadata for long readable inputs without dropping body."""
    if not source.startswith("【录音背景（只读）】\n"):
        return None
    markers = [
        "【会议原文，按发言顺序】\n",
        "【用户修订原文，优先使用；不猜测发言归属】\n",
        "【原文，说话人未知】\n",
    ]
    marker = next((m for m in markers if m in source), None)
    if marker is None:
        return None
    header, body = source.split(marker, 1)
    header += marker
    available = budget - len(header.encode())
    if available < 256:
        raise ValueError("report metadata exceeds partition budget")
    from .text_partition import split_exact

    return [header + part.text for part in split_exact(body, available)]
