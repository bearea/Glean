"""Regression: coverage-only membership must never revoke a published body."""

import json
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_echo_core import doc

from glean.documents import DocumentService
from glean.echo.contracts import dump
from glean.echo.migrations import install_triggers
from glean.echo.routes import install_echo
from glean.meeting_intelligence import Intelligence


def publish(echo, eid, sources, *, owner="a", revision=1):
    """Synthetic snapshot with explicit included/coverage-only bindings."""
    with echo.store.connect() as db:
        echo.store.ensure_day(db, owner, eid)
        body = {"headline": "已确认测试边界", "overview": "仅使用实际引用的资料。", "items": []}
        db.execute(
            "INSERT INTO echo_revisions(owner_id,echo_id,revision,input_hash,generation_key,prompt_version,model,body_json,coverage_json,binding_json,created_at) VALUES (?,?,?,?,?,'test','fixture',?,'{}','{}',?)",
            (owner, eid, revision, "fixture", str(revision), dump(body), time.time()),
        )
        for kind, sid, disposition in sources:
            current = echo.sources.bind(db, owner, kind, sid)
            db.execute(
                "INSERT INTO echo_revision_sources VALUES (?,?,?,?,?,?,?,?,0,0)",
                (
                    owner,
                    eid,
                    revision,
                    kind,
                    sid,
                    current["source_stamp"],
                    dump(current["binding"]),
                    disposition,
                ),
            )
        db.execute(
            "UPDATE echo_days SET current_revision=?,state='ready',dirty_at=NULL WHERE owner_id=? AND id=?",
            (revision, owner, eid),
        )


def recording(echo):
    from types import SimpleNamespace

    from glean.folders import FolderService

    FolderService(echo.store.recordings, SimpleNamespace())
    install_triggers(echo.store.recordings)
    r = echo.store.recordings.create(str(time.time_ns()), "合成录音", "a")
    with echo.store.connect() as db:
        echo.sources.sync_one(db, "a", "recording", r["id"])
    return r["id"]


@pytest.mark.parametrize(
    "disposition", ["budget_deferred", "waiting", "failed", "no_content", "excluded", "changed"]
)
@pytest.mark.parametrize("mutation", ["edit", "delete", "sync"])
def test_coverage_only_recording_keeps_body_and_change_feed(echo, disposition, mutation):
    sid = recording(echo)
    eid = "2026-09-17"
    publish(echo, eid, [("recording", sid, disposition)])
    before = echo.detail("a", eid)
    with echo.store.connect() as db:
        if mutation == "edit":
            db.execute("UPDATE recordings SET title='新标题' WHERE id=?", (sid,))
        elif mutation == "delete":
            db.execute("DELETE FROM recordings WHERE id=?", (sid,))
        else:
            echo.store.revoke(db, "a", "recording", sid)
        # Immediate upstream SQL transaction, before outbox processing.
        assert db.execute("SELECT visibility FROM echo_revisions").fetchone()[0] == "visible"
        assert not db.execute("SELECT 1 FROM echo_changes WHERE state='revoked'").fetchone()
    echo.sources.outbox()
    after = echo.detail("a", eid)
    assert after["body"] == before["body"] and after["state"] == "ready"
    assert after["dirty_at"] is None
    assert after["change_seq"] == before["change_seq"]
    assert not after["has_update"]


@pytest.mark.parametrize("mutation", ["edit", "delete", "sync"])
def test_included_source_revokes_only_reports_that_used_it(echo, mutation):
    sid = recording(echo)
    for eid, disposition in [("2026-09-17", "included"), ("2026-09-18", "budget_deferred")]:
        publish(echo, eid, [("recording", sid, disposition)])
    with echo.store.connect() as db:
        if mutation == "edit":
            db.execute("UPDATE recordings SET title='改动标题' WHERE id=?", (sid,))
        elif mutation == "delete":
            db.execute("DELETE FROM recordings WHERE id=?", (sid,))
        else:
            echo.store.revoke(db, "a", "recording", sid)
        assert [
            (r["echo_id"], r["visibility"])
            for r in db.execute("SELECT * FROM echo_revisions ORDER BY echo_id")
        ] == [("2026-09-17", "revoked"), ("2026-09-18", "visible")]
    assert echo.detail("a", "2026-09-17")["body"] is None
    assert echo.detail("a", "2026-09-18")["body"]


def test_old_included_revision_does_not_dirty_current_unrelated_report(echo):
    sid = recording(echo)
    eid = "2026-09-17"
    publish(echo, eid, [("recording", sid, "included")])
    publish(echo, eid, [], revision=2)
    with echo.store.connect() as db:
        db.execute("UPDATE recordings SET title='改动标题' WHERE id=?", (sid,))
    current = echo.detail("a", eid)
    assert current["body"] and current["dirty_at"] is None
    with echo.store.connect() as db:
        assert (
            db.execute("SELECT visibility FROM echo_revisions WHERE revision=1").fetchone()[0]
            == "revoked"
        )
        assert not db.execute(
            "SELECT 1 FROM echo_changes WHERE echo_id=? AND state='revoked'", (eid,)
        ).fetchone()


def test_document_coverage_edit_and_delete_preserve_body_and_hide_removed_titles(echo):
    first = doc(echo)
    second = doc(echo)
    eid = "2026-09-17"
    publish(
        echo,
        eid,
        [("document", first["id"], "budget_deferred"), ("document", second["id"], "waiting")],
    )
    docs = DocumentService(echo)
    docs.write(
        "a",
        {"request_id": "edit", "expected_revision": 1, "content": "新的合成资料。"},
        first["id"],
    )
    docs.trash("a", first["id"], {"request_id": "trash"})
    assert echo.detail("a", eid)["body"]
    app = FastAPI()
    install_echo(app, echo.store.recordings, echo.config, lambda request: "a")
    with TestClient(app) as client:
        response = client.get(f"/api/echo/days/{eid}/sources?limit=1")
        assert response.status_code == 200
        pages = [response.json()]
        if pages[0]["next_cursor"]:
            pages.append(
                client.get(
                    f"/api/echo/days/{eid}/sources",
                    params={"limit": 1, "cursor": pages[0]["next_cursor"]},
                ).json()
            )
        assert [s["source_id"] for page in pages for s in page["items"]] == [second["id"]]
        assert pages[-1]["next_cursor"] is None
        assert first["id"] not in json.dumps([s for page in pages for s in page["items"]])


def test_non_summary_outputs_do_not_invalidate_or_dirty(echo):
    Intelligence(echo.store.recordings, echo.config)
    install_triggers(echo.store.recordings)
    sid = recording(echo)
    eid = "2026-09-17"
    publish(echo, eid, [("recording", sid, "included")])
    with echo.store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,revision) VALUES (?,'a','title','ready',1,1)",
            (sid,),
        )
        db.execute(
            "UPDATE meeting_outputs SET revision=2,state='running' WHERE recording_id=? AND kind='title'",
            (sid,),
        )
    assert echo.detail("a", eid)["body"] and echo.detail("a", eid)["dirty_at"] is None
    with echo.store.connect() as db:
        db.execute(
            "INSERT INTO meeting_outputs(recording_id,owner_id,kind,state,source_version,revision) VALUES (?,'a','summary','ready',1,1)",
            (sid,),
        )
        assert db.execute("SELECT visibility FROM echo_revisions").fetchone()[0] == "revoked"


def test_same_source_id_other_owner_is_untouched(echo):
    first = doc(echo)
    second = doc(echo, owner="b")
    eid = "2026-09-17"
    publish(echo, eid, [("document", first["id"], "included")])
    publish(echo, eid, [("document", second["id"], "included")], owner="b")
    with echo.store.connect() as db:
        echo.store.revoke(db, "a", "document", first["id"])
    assert echo.detail("a", eid)["body"] is None and echo.detail("b", eid)["body"]


def test_folder_only_change_inside_scope_keeps_body_before_and_after_sync(echo):
    sid = recording(echo)
    eid = "2026-09-17"
    publish(echo, eid, [("recording", sid, "included")])
    with echo.store.connect() as db:
        db.execute("UPDATE recordings SET folder_id='classified' WHERE id=?", (sid,))
    assert echo.detail("a", eid)["body"]  # Immediate read before outbox synchronization.
    echo.sources.outbox()
    assert echo.detail("a", eid)["body"]
    assert echo.detail("a", eid)["dirty_at"] is None
    with echo.store.connect() as db:
        assert db.execute("SELECT visibility FROM echo_revisions").fetchone()[0] == "visible"
    with echo.store.connect() as db:
        db.execute(
            "UPDATE recordings SET title='真正修改标题',folder_id='other' WHERE id=?", (sid,)
        )
    assert echo.detail("a", eid)["body"] is None


def test_folder_move_outside_scope_still_revokes_immediately(echo):
    sid = recording(echo)
    eid = "2026-09-17"
    with echo.store.connect() as db:
        db.execute("UPDATE recordings SET folder_id='allowed' WHERE id=?", (sid,))
    echo.sources.outbox()
    publish(echo, eid, [("recording", sid, "included")])
    echo.patch_settings(
        "a",
        {
            "request_id": "folder-scope",
            "expected_settings_version": 1,
            "scope": {"folder_ids": ["allowed"]},
        },
    )
    with echo.store.connect() as db:
        db.execute("UPDATE recordings SET folder_id='denied' WHERE id=?", (sid,))
        assert db.execute("SELECT visibility FROM echo_revisions").fetchone()[0] == "revoked"
    assert echo.detail("a", eid)["body"] is None


@pytest.mark.parametrize("mutation", ["edit", "delete"])
def test_list_hides_title_immediately_after_included_source_mutation(echo, mutation):
    sid = recording(echo)
    eid = "2026-09-17"
    publish(echo, eid, [("recording", sid, "included")])
    assert echo.list_days("a")["items"][0]["headline"] == "已确认测试边界"
    with echo.store.connect() as db:
        if mutation == "edit":
            db.execute("UPDATE recordings SET title='changed' WHERE id=?", (sid,))
        else:
            db.execute("DELETE FROM recordings WHERE id=?", (sid,))
    card = echo.list_days("a")["items"][0]
    assert card["headline"] is None and card["state"] == "invalidated"
