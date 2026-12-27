"""Bounded chunk repairs with owner-private, lease-fenced failure diagnostics."""

import hashlib
import json
import time

import httpx
from pydantic import ValidationError

from glean.core.domain import Problem

from .contracts import dump
from .extraction import InvalidExtraction, validate

CHUNK_ATTEMPTS = 3
DIAGNOSTIC_CHARACTERS = 16000
PROVIDER_FAILURES = (TimeoutError, ConnectionError, httpx.TransportError, Problem)


def provider_failure(exc, raw):
    if isinstance(exc, Problem) and not exc.code.startswith("LLM_"):
        raise exc
    failure = InvalidExtraction(
        exc.code if isinstance(exc, Problem) else type(exc).__name__, [], raw
    )
    failure.error_type = type(exc).__name__
    return failure


def parse_failure(exc, raw):
    if isinstance(exc, ValidationError):
        issues = [
            {"path": ".".join(map(str, e["loc"])), "code": e["type"]}
            for e in exc.errors(include_input=False, include_url=False)
        ]
        return InvalidExtraction("invalid_extraction_schema", issues, raw)
    return InvalidExtraction(
        "invalid_extraction_json",
        [{"path": "$", "code": "invalid_json", "offset": getattr(exc, "pos", None)}],
        raw,
    )


class ChunkRecovery:
    def record_extraction_failure(self, job, source, offset, text, attempt, exc, raw):
        # No private text or provider errors go to public progress or logs.
        code = (
            str(exc)
            if isinstance(exc, InvalidExtraction)
            else exc.code
            if isinstance(exc, Problem)
            else type(exc).__name__
        )
        record = {
            "source_kind": source["source_kind"],
            "source_id": source["source_id"],
            "source_stamp": source["source_stamp"],
            "chunk_id": str(offset),
            "offset": offset,
            "input_characters": len(text),
            "input_sha256": hashlib.sha256(text.encode()).hexdigest(),
            "attempt": attempt,
            "error_type": getattr(exc, "error_type", type(exc).__name__),
            "error_code": code,
            "issues": getattr(exc, "issues", []),
            "raw_output": raw[:DIAGNOSTIC_CHARACTERS],
            "output_characters": len(raw),
            "output_sha256": hashlib.sha256(raw.encode()).hexdigest(),
            "output_truncated": len(raw) > DIAGNOSTIC_CHARACTERS,
            "outcome": "failed" if attempt == CHUNK_ATTEMPTS else "retrying",
            "recorded_at": time.time(),
        }
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.fence(db, job)
            checkpoint = json.loads(row["checkpoint_json"])
            checkpoint.setdefault("extraction_diagnostics", []).append(record)
            db.execute(
                f"UPDATE {self.job_table} SET checkpoint_json=? WHERE owner_id=? AND id=?",
                (dump(checkpoint), job["owner_id"], job["id"]),
            )
        return {"error_code": code, "issues": record["issues"]}

    def resolve_extraction_failure(self, job, source, offset):
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.fence(db, job)
            checkpoint = json.loads(row["checkpoint_json"])
            for record in checkpoint.get("extraction_diagnostics", []):
                if (
                    record["source_kind"],
                    record["source_id"],
                    record["source_stamp"],
                    record["chunk_id"],
                ) == (
                    source["source_kind"],
                    source["source_id"],
                    source["source_stamp"],
                    str(offset),
                ):
                    record["outcome"] = "recovered"
            db.execute(
                f"UPDATE {self.job_table} SET checkpoint_json=? WHERE owner_id=? AND id=?",
                (dump(checkpoint), job["owner_id"], job["id"]),
            )

    async def extract_chunk(self, job, source, offset, text, binding, context):
        feedback = None
        for attempt in range(1, CHUNK_ATTEMPTS + 1):
            raw = ""
            try:
                extracted, raw = await self.call(job, text, context, feedback)
                facts = validate(extracted.facts, text, offset, binding)
            except (
                ValueError,
                TypeError,
                TimeoutError,
                ConnectionError,
                httpx.TransportError,
                Problem,
            ) as exc:
                if isinstance(exc, Problem) and not exc.code.startswith("LLM_"):
                    raise
                if isinstance(exc, ValueError) and str(exc) in {
                    "llm_not_configured",
                    "source_changed",
                }:
                    raise
                raw = getattr(exc, "raw", "") or raw
                feedback = self.record_extraction_failure(
                    job, source, offset, text, attempt, exc, raw
                )
                continue
            if attempt > 1:
                self.resolve_extraction_failure(job, source, offset)
            return extracted, facts, attempt > 1
        return None
