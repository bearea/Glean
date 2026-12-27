"""Conservative repair of mismatched terminal JSON closures, never content."""

import json


def normalize_terminal_closures(raw):
    try:
        json.loads(raw)
        return raw, False
    except json.JSONDecodeError:
        pass
    stack = []
    quoted = False
    escaped = False
    for index, char in enumerate(raw):
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "{[":
            stack.append(char)
        elif char in "}]":
            expected = "{" if char == "}" else "["
            if not stack or stack[-1] != expected:
                # Only existing terminal closures may be reordered. EOF, missing
                # values, trailing commas and any suffix containing content fail.
                if not stack or any(c not in "}] \t\r\n" for c in raw[index:]):
                    return raw, False
                repaired = raw[:index] + "".join("}" if c == "{" else "]" for c in reversed(stack))
                try:
                    json.loads(repaired)
                except json.JSONDecodeError:
                    return raw, False
                return repaired, True
            stack.pop()
    return raw, False


def normalize_empty_report_envelope(raw):
    """Drop only a known, empty attribution field at the minutes envelope."""
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return raw, False
    if (
        isinstance(value, dict)
        and isinstance(value.get("minutes"), dict)
        and value["minutes"].get("speaker_ids") == []
    ):
        del value["minutes"]["speaker_ids"]
        return json.dumps(value, ensure_ascii=False), True
    return raw, False
