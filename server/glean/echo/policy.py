"""Semantic scope membership; scheduling preferences are not report inputs."""

from .contracts import fail


def normalize_scope(scope):
    if not isinstance(scope, dict) or set(scope) - {
        "source_kinds",
        "folder_ids",
        "excluded_source_ids",
    }:
        fail("invalid_scope", 422)
    if any(
        not isinstance(v, list)
        or len(v) > 2000
        or any(not isinstance(s, str) or len(s) > 128 for s in v)
        for v in scope.values()
    ):
        fail("invalid_scope", 422)
    result = {
        key: sorted(set(scope.get(key, default)))
        for key, default in [
            ("source_kinds", ["recording", "document"]),
            ("folder_ids", []),
            ("excluded_source_ids", []),
        ]
    }
    if set(result["source_kinds"]) - {"recording", "document"}:
        fail("invalid_scope", 422)
    return result


def allows(scope, kind, sid, binding):
    return (
        kind in scope["source_kinds"]
        and (not scope["folder_ids"] or binding.get("folder_id") in scope["folder_ids"])
        and sid not in scope["excluded_source_ids"]
    )
