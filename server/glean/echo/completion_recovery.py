"""Correct a proven legacy suggestion-only status without regenerating content."""

import hashlib
import json
import time

from .contracts import day, dump, local_day


def reconcile(service, owner, eid, *, expected_revision, expected_body_sha256, apply=False):
    day(eid)
    with service.store.connect() as db:
        db.execute("BEGIN IMMEDIATE" if apply else "BEGIN")
        current = db.execute(
            "SELECT * FROM echo_days WHERE owner_id=? AND id=? AND deleted_at IS NULL", (owner, eid)
        ).fetchone()
        if not current or current["current_revision"] != expected_revision:
            raise ValueError("revision_conflict")
        revision = db.execute(
            "SELECT * FROM echo_revisions WHERE owner_id=? AND echo_id=? AND revision=?",
            (owner, eid, expected_revision),
        ).fetchone()
        if (
            not revision
            or hashlib.sha256(revision["body_json"].encode()).hexdigest() != expected_body_sha256
        ):
            raise ValueError("body_conflict")
        if current["state"] == "ready":
            return {"state": "ready", "changed": False, "revision": expected_revision}
        coverage = json.loads(revision["coverage_json"])
        body = json.loads(revision["body_json"])
        # The old context-editorial-v5 code unconditionally substituted BOTH of
        # these strings whenever factual items were salvaged on the last repair.
        # A successful omitted-item report retaining both editorial fields can
        # therefore only have used its early, suggestion-only filtering branch.
        legacy_optional = (
            coverage.get("editorial_version") == "context-editorial-v5"
            and revision["prompt_version"] == "context-selection-v3"
            and body.get("headline") != "这一天的部分回顾"
            and body.get("overview") != "以下条目已通过核对；部分内容未通过校验，暂未展示。"
        )
        total = coverage.get("synthesis_items_omitted", 0)
        known_optional = (
            type(total) is int and total > 0 and coverage.get("suggestion_items_omitted") == total
        )
        reasons = set(coverage.get("reason_codes", []))
        if not (known_optional or legacy_optional) or type(total) is not int or total <= 0:
            raise ValueError("omission_kind_unproven")
        if (
            current["state"] != "partial"
            or current["dirty_at"] is not None
            or eid >= local_day(time.time(), service.store.zone)
            or revision["visibility"] != "visible"
            or not body.get("items")
            or not coverage.get("enumeration_complete")
            or not coverage.get("eligible")
            or coverage.get("included") != coverage.get("eligible")
            or coverage.get("chunks_processed") != coverage.get("chunks_total")
            or any(coverage.get(k, 0) for k in ("waiting", "failed", "changed", "budget_deferred"))
            or "synthesis_items_omitted" not in reasons
            or reasons - {"synthesis_items_omitted", "display_items_limited"}
        ):
            raise ValueError("incomplete_or_changed_inputs")
        if not service.sources.safe(
            db, owner, eid, expected_revision
        ) or service.sources.update_reasons(db, owner, eid):
            raise ValueError("source_changed")
        if db.execute(
            "SELECT 1 FROM echo_jobs WHERE owner_id=? AND echo_id=? AND state IN ('queued','leased','retry_wait')",
            (owner, eid),
        ).fetchone():
            raise ValueError("active_job")
        jobs = db.execute(
            "SELECT * FROM echo_jobs WHERE owner_id=? AND echo_id=? AND generation_key=? AND state='succeeded' AND stage='published_partial' AND last_error_code='synthesis_items_omitted'",
            (owner, eid, revision["generation_key"]),
        ).fetchall()
        if len(jobs) != 1:
            raise ValueError("job_provenance_missing")
        job = jobs[0]
        progress = json.loads(job["progress_json"])
        if progress.get("items_omitted") != total or progress.get("items_published") != len(
            body["items"]
        ):
            raise ValueError("job_provenance_conflict")
        coverage.update(complete=True, suggestion_items_omitted=total)
        coverage["reason_codes"] = [
            r for r in coverage["reason_codes"] if r != "synthesis_items_omitted"
        ]
        progress.update(outcome="ready", suggestion_items_omitted=total)
        if apply:
            now = time.time()
            db.execute(
                "UPDATE echo_revisions SET coverage_json=? WHERE owner_id=? AND echo_id=? AND revision=?",
                (dump(coverage), owner, eid, expected_revision),
            )
            db.execute(
                "UPDATE echo_days SET state='ready',updated_at=? WHERE owner_id=? AND id=?",
                (now, owner, eid),
            )
            db.execute(
                "UPDATE echo_jobs SET stage='published',last_error_code=NULL,progress_json=?,updated_at=? WHERE owner_id=? AND id=?",
                (dump(progress), now, owner, job["id"]),
            )
            db.execute(
                "INSERT INTO echo_changes(owner_id,echo_id,revision,state,created_at) VALUES (?,?,?,'ready',?)",
                (owner, eid, expected_revision, now),
            )
        return {
            "state": "ready",
            "changed": bool(apply),
            "eligible": coverage["eligible"],
            "included": coverage["included"],
            "suggestion_items_omitted": total,
            "revision": expected_revision,
            "body_sha256": expected_body_sha256,
        }
