"""Normalize editorial presentation without weakening evidence validation."""

from copy import deepcopy


class InvalidSynthesis(ValueError):
    def __init__(self, candidate, issues, usable=None):
        super().__init__("invalid_synthesis_items")
        self.candidate = deepcopy(candidate)
        self.issues = issues
        self.usable = deepcopy(usable)


def omission_counts(candidate, issues):
    indexes = {
        int(issue["path"].split("]", 1)[0][6:])
        for issue in issues
        if issue["path"].startswith("items[")
    }
    optional = sum(
        isinstance(candidate["items"][i], dict)
        and candidate["items"][i].get("kind") == "suggestion"
        for i in indexes
    )
    return len(indexes), optional


def normalize(candidate, aliases, allowed):
    """Return usable items and precise issues; never infer a kind or a reference.

    Display lengths and extra model fields are not factual validation errors.
    A mixed valid/invalid reference list rejects the entire item: silently dropping
    a reference could remove the very evidence a statement requires.
    """
    issues = []
    if not isinstance(candidate, dict):
        raise InvalidSynthesis(candidate, [{"path": "$", "code": "expected_object"}])
    for key in ("headline", "overview"):
        if (
            not isinstance(candidate.get(key), str)
            or key == "headline"
            and not candidate[key].strip()
        ):
            issues.append({"path": key, "code": "expected_text"})
    if not isinstance(candidate.get("items"), list):
        issues.append({"path": "items", "code": "expected_array"})
    if issues:
        raise InvalidSynthesis(candidate, issues)
    items = []
    for index, item in enumerate(candidate["items"]):
        errors = []
        if not isinstance(item, dict):
            issues.append({"path": f"items[{index}]", "code": "expected_object"})
            continue
        kind = item.get("kind")
        if kind not in ("progress", "follow_up", "suggestion"):
            errors.append(("kind", "background_kind" if kind == "observation" else "invalid_kind"))
        text = item.get("text")
        if not isinstance(text, str) or not text.strip():
            errors.append(("text", "expected_nonempty_text"))
        refs = item.get("evidence_refs")
        resolved = []
        if not isinstance(refs, list) or not refs:
            errors.append(("evidence_refs", "expected_nonempty_array"))
        else:
            for ref in refs:
                value = aliases.get(ref.strip(), ref.strip()) if isinstance(ref, str) else None
                if value not in allowed:
                    errors.append(("evidence_refs", "unknown_reference"))
                    break
                if value not in resolved:
                    resolved.append(value)
        issues.extend({"path": f"items[{index}].{field}", "code": code} for field, code in errors)
        if not errors:
            items.append({"kind": kind, "text": text, "evidence_refs": resolved})
    return {key: candidate[key] for key in ("headline", "overview")} | {"items": items}, issues
