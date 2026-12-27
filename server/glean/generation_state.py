"""Authoritative product freshness and independent persisted generation jobs."""

import json


def source_revision(row):
    source = row.get("latest_result") or {}
    if isinstance(source, str):
        source = json.loads(source)
    rich = source.get("rich_document")
    extra = (
        {
            "document_revision": rich["revision"],
            "image_analysis_revision": rich.get("analysis_revision", 0),
            "image_manifest": {
                i["id"]: i["analysis_id"] for i in rich.get("images", []) if i.get("analysis_id")
            },
        }
        if rich
        else {}
    )
    return {
        **extra,
        "asr_version": source.get("version", row.get("version", 0)),
        "mapping_revision": row.get("mapping_revision", 0),
        "assignment_revision": row.get("assignment_revision", 0),
        "context_metadata_revision": row.get("context_metadata_revision", 0),
        "edited_text_revision": row.get("edited_text_revision", 0),
    }


def legacy_source(row):
    return {
        "asr_version": row["source_version"] or 0,
        "mapping_revision": row["speaker_mapping_revision"],
        "assignment_revision": row["assignment_revision"],
        "context_metadata_revision": row["context_metadata_revision"],
        "edited_text_revision": 0,
    }


def product(row, output, quality_issue=None, generated_at=None):
    current = source_revision(row)
    published = None
    reasons = []
    if output and output["result"] and output["revision"] > 0:
        captured = (
            json.loads(output["published_source"])
            if output.get("published_source")
            else legacy_source(output)
        )
        published = {
            "revision": output["revision"],
            "source": captured,
            "quality_issue": quality_issue,
            "generated_at": generated_at,
            "generated_at_basis": "published_revision" if generated_at is not None else "unknown",
        }
        reasons = [key + "_changed" for key in current if current[key] != captured.get(key, 0)]
        if quality_issue:
            reasons.append("quality_issue")
    job = {
        "operation_id": output["operation_id"] if output else None,
        "state": output["state"] if output else "pending",
        "captured_source": json.loads(output["captured_source"])
        if output and output.get("captured_source")
        else None,
        "started_at": output["started_at"] if output else None,
        "finished_at": output["finished_at"] if output else None,
        "error": output["error"] if output else None,
        "published_revision": published["revision"]
        if published and output["state"] == "ready"
        else None,
    }
    state = (
        job["state"]
        if job["state"] in {"queued", "generating", "failed"}
        else "missing"
        if published is None
        else "stale"
        if reasons
        else "current"
    )
    return {
        "state": state,
        "update_required": bool(reasons) or published is None,
        "stale_reasons": reasons,
        "has_published": published is not None,
        "current_source": current,
        "published": published,
        "job": job,
    }
