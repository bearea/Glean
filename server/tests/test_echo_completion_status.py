"""Source exclusion, optional editorial filtering and metadata-only recovery."""

import asyncio
import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_echo_core import doc

from glean.documents import DocumentService
from glean.echo.completion_recovery import reconcile
from glean.echo.contracts import dump, window
from glean.echo.routes import install_echo
from glean.echo.worker import Worker

DAY = "2026-10-20"


def past_doc(echo):
    d = doc(echo, text="接口方案已确认，预算仍待核对。")
    with echo.store.connect() as db:
        db.execute(
            "UPDATE imported_documents SET ingested_at=? WHERE id=?",
            (window(DAY)[0] + 100, d["id"]),
        )
    return d


async def optional_provider(settings, kind, source, *, messages):
    prompt = messages[0]["content"]
    if "独立事实" in prompt:
        two = len(json.loads(source)["candidate"]["items"]) == 2
        yield dump(
            {
                "supported": not two,
                "unsupported_items": [1] if two else [],
                "reasons": ["可选建议缺乏依据"] if two else [],
            }
        )
    elif "每日回响编辑" in prompt:
        refs = json.loads(source)["facts"][0]["evidence_refs"]
        yield dump(
            {
                "headline": "AI自动化测试｜接口已确认",
                "overview": "接口方案已确认。",
                "items": [
                    {"kind": "progress", "text": "接口方案已确认。", "evidence_refs": refs},
                    {"kind": "suggestion", "text": "可以尝试追加预算。", "evidence_refs": refs},
                ],
            }
        )
    else:
        yield dump({"facts": [{"quote": "接口方案已确认，预算仍待核对。", "kind": "progress"}]})


def generate(echo):
    past_doc(echo)
    echo.queue("a", DAY, {"request_id": "optional"})
    asyncio.run(Worker(echo, optional_provider).once())
    return echo.detail("a", DAY)


def test_deleted_source_and_filtered_suggestion_do_not_make_report_partial(echo):
    gone = past_doc(echo)
    DocumentService(echo).trash("a", gone["id"], {"request_id": "trash"})
    result = generate(echo)
    assert result["state"] == "ready" and result["coverage"]["complete"]
    assert result["coverage"]["eligible"] == result["coverage"]["included"] == 1
    assert result["coverage"]["excluded"] == 1
    assert result["coverage"]["suggestion_items_omitted"] == 1
    assert result["coverage"]["synthesis_items_omitted"] == 1
    assert "synthesis_items_omitted" not in result["coverage"]["reason_codes"]
    assert result["job"]["stage"] == "published" and result["job"]["last_error_code"] is None
    assert len(result["body"]["items"]) == 1
    assert echo.queue("a", DAY, {"request_id": "unchanged"})["unchanged"]


def legacy(echo):
    generate(echo)
    with echo.store.connect() as db:
        row = db.execute(
            "SELECT * FROM echo_revisions WHERE owner_id=? AND echo_id=?", ("a", DAY)
        ).fetchone()
        coverage = json.loads(row["coverage_json"])
        coverage.pop("suggestion_items_omitted")
        coverage["editorial_version"] = "context-editorial-v5"
        coverage["complete"] = False
        coverage["reason_codes"].append("synthesis_items_omitted")
        db.execute(
            "UPDATE echo_revisions SET coverage_json=? WHERE owner_id=? AND echo_id=?",
            (dump(coverage), "a", DAY),
        )
        db.execute("UPDATE echo_days SET state='partial' WHERE owner_id=? AND id=?", ("a", DAY))
        db.execute(
            "UPDATE echo_jobs SET stage='published_partial',last_error_code='synthesis_items_omitted',progress_json=? WHERE owner_id=? AND echo_id=?",
            (
                dump(
                    {
                        "outcome": "partial",
                        "items_published": 1,
                        "items_omitted": 1,
                        "items_removed_by_review": 1,
                    }
                ),
                "a",
                DAY,
            ),
        )
    return hashlib.sha256(row["body_json"].encode()).hexdigest()


def snapshot(echo):
    with echo.store.connect() as db:
        revision = dict(
            db.execute(
                "SELECT * FROM echo_revisions WHERE owner_id=? AND echo_id=?", ("a", DAY)
            ).fetchone()
        )
        revision.pop("coverage_json")
        other = {
            table: [tuple(r) for r in db.execute(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in [
                "echo_revision_sources",
                "echo_feedback",
                "echo_tracking",
                "echo_tracking_events",
                "echo_tracking_jobs",
            ]
        }
        d = dict(
            db.execute("SELECT * FROM echo_days WHERE owner_id=? AND id=?", ("a", DAY)).fetchone()
        )
        d.pop("state")
        d.pop("updated_at")
        return revision, other, d


def test_legacy_status_recovery_keeps_content_versions_read_state_and_jobs(echo):
    sha = legacy(echo)
    before = snapshot(echo)
    preview = reconcile(echo, "a", DAY, expected_revision=1, expected_body_sha256=sha)
    assert preview["state"] == "ready" and not preview["changed"]
    assert echo.detail("a", DAY)["state"] == "partial" and snapshot(echo) == before
    assert reconcile(echo, "a", DAY, expected_revision=1, expected_body_sha256=sha, apply=True)[
        "changed"
    ]
    assert snapshot(echo) == before
    after = echo.detail("a", DAY)
    assert (
        after["state"] == "ready"
        and after["coverage"]["complete"]
        and after["current_revision"] == 1
    )
    assert not after["has_update"]
    assert (
        reconcile(echo, "a", DAY, expected_revision=1, expected_body_sha256=sha, apply=True)[
            "changed"
        ]
        is False
    )
    app = FastAPI()
    install_echo(app, echo.store.recordings, echo.config, lambda request: "a")
    with TestClient(app) as client:
        assert client.get(f"/api/echo/days/{DAY}").json()["state"] == "ready"
        assert (
            next(
                item for item in client.get("/api/echo/days").json()["items"] if item["id"] == DAY
            )["state"]
            == "ready"
        )


@pytest.mark.parametrize(
    "case",
    [
        "body",
        "revision",
        "factual",
        "waiting",
        "active",
        "foreign_owner",
        "unknown_version",
        "day_not_closed",
        "deleted_source",
        "dirty",
    ],
)
def test_recovery_refuses_unsafe_or_incomplete_reports(echo, case):
    sha = legacy(echo)
    revision = 1
    owner = "a"
    with echo.store.connect() as db:
        r = db.execute("SELECT * FROM echo_revisions").fetchone()
        coverage = json.loads(r["coverage_json"])
        if case == "body":
            sha = "0" * 64
        elif case == "revision":
            revision = 2
        elif case == "foreign_owner":
            owner = "b"
        elif case == "factual":
            body = json.loads(r["body_json"])
            body.update(
                headline="这一天的部分回顾",
                overview="以下条目已通过核对；部分内容未通过校验，暂未展示。",
            )
            raw = dump(body)
            sha = hashlib.sha256(raw.encode()).hexdigest()
            db.execute("UPDATE echo_revisions SET body_json=?", (raw,))
        elif case == "waiting":
            coverage["waiting"] = 1
        elif case == "unknown_version":
            coverage["editorial_version"] = "unknown"
        elif case == "day_not_closed":
            coverage["reason_codes"].append("day_not_closed")
        elif case == "active":
            db.execute("UPDATE echo_jobs SET state='queued'")
        elif case == "deleted_source":
            db.execute("UPDATE imported_documents SET deleted_at=1")
        elif case == "dirty":
            db.execute("UPDATE echo_days SET dirty_at=1")
        db.execute("UPDATE echo_revisions SET coverage_json=?", (dump(coverage),))
    before = snapshot(echo)
    with pytest.raises(ValueError):
        reconcile(
            echo, owner, DAY, expected_revision=revision, expected_body_sha256=sha, apply=True
        )
    assert snapshot(echo) == before
    assert echo.detail("a", DAY)["state"] == (
        "invalidated" if case == "deleted_source" else "partial"
    )


def test_filtering_suggestions_does_not_hide_day_not_closed(echo, monkeypatch):
    monkeypatch.setattr("glean.echo.pipeline.local_day", lambda now, zone: DAY)
    result = generate(echo)
    assert result["state"] == "partial"
    assert result["coverage"]["reason_codes"] == ["day_not_closed"]
    assert result["job"]["last_error_code"] is None
