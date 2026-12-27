"""Decode the documented readable report input for lifecycle test providers."""

import json
import re


def parse_report(source):
    lines = source.splitlines()
    result = {"recording_context": json.loads(lines[1]), "speaker_mapping": json.loads(lines[3])}
    if "【用户修订原文，优先使用；不猜测发言归属】\n" in source:
        result["edited_text"] = source.split("【用户修订原文，优先使用；不猜测发言归属】\n", 1)[1]
    elif "【原文，说话人未知】\n" in source:
        result["original_text"] = source.split("【原文，说话人未知】\n", 1)[1]
    else:
        body = source.split("【会议原文，按发言顺序】\n", 1)[1]
        result["utterances"] = [
            {"speaker_id": None if sid == "未知" else sid, "text": text}
            for sid, text in re.findall(
                r"\[发言\d+；说话人ID=([^\]]+)\] [^\n]*：\n(.*?)(?=\n\n\[发言\d+；说话人ID=|\Z)",
                body,
                re.S,
            )
        ]
    return result
