import time

from test_echo_editorial import recording
from test_echo_source_impact import publish

from glean.documents import DocumentService
from glean.echo.recovery import reconcile


def test_waiting_becomes_ready_supplements_without_revoking(editorial_service):
    sid = recording(editorial_service, state="generating")
    with editorial_service.store.connect() as db:
        editorial_service.sources.sync_one(db, "a", "recording", sid)
    day = "2026-09-17"
    publish(editorial_service, day, [("recording", sid, "waiting")])
    with editorial_service.store.connect() as db:
        db.execute(
            "UPDATE meeting_outputs SET state='ready',revision=2 WHERE recording_id=?", (sid,)
        )
    assert editorial_service.detail("a", day)["dirty_at"] is None  # outbox decides availability
    editorial_service.sources.outbox()
    d = editorial_service.detail("a", day)
    assert d["dirty_at"] and d["has_update"] and d["body"]
    with editorial_service.store.connect() as db:
        assert editorial_service.sources.update_reasons(db, "a", day) == ["supplement_available"]


def test_new_ready_document_marks_own_day_only(editorial_service):
    from glean.echo.contracts import local_day

    today = local_day(time.time())
    publish(editorial_service, today, [])
    publish(editorial_service, "2026-09-17", [])
    DocumentService(editorial_service).write(
        "a", {"request_id": "new", "title": "合成新文稿", "content": "已确认接口边界。"}
    )
    assert editorial_service.detail("a", today)["has_update"]
    assert not editorial_service.detail("a", "2026-09-17")["has_update"]


def test_new_revision_unread_is_not_a_regeneration_request(editorial_service):
    publish(editorial_service, "2026-09-17", [], revision=2)
    day = editorial_service.detail("a", "2026-09-17")
    assert day["unread"] and not day["has_update"] and day["next_action"] is None


def test_recovery_preserves_real_changes_unread_and_other_owners(editorial_service, tmp_path):
    pending = recording(editorial_service, state="generating")
    used = recording(editorial_service)
    with editorial_service.store.connect() as db:
        for sid in (pending, used):
            editorial_service.sources.sync_one(db, "a", "recording", sid)
    for day, source, disposition in [
        ("2026-09-17", pending, "waiting"),
        ("2026-09-18", used, "included"),
        ("2026-09-19", pending, "waiting"),
    ]:
        publish(editorial_service, day, [("recording", source, disposition)])
    now = time.time()
    with editorial_service.store.connect() as db:
        db.execute("UPDATE recordings SET title='真实正文依据变更' WHERE id=?", (used,))
        for day in ("2026-09-17", "2026-09-18", "2026-09-19"):
            db.execute(
                "UPDATE echo_days SET dirty_at=?,change_seq=12,read_change_seq=? WHERE owner_id=? AND id=?",
                (now, 10 if day == "2026-09-17" else 8, "a", day),
            )
            for _ in range(2):
                db.execute(
                    "INSERT INTO echo_changes(owner_id,echo_id,revision,state,created_at) VALUES ('a',?,1,'ready',?)",
                    (day, now),
                )
    start, end = now - 0.1, now + 0.1
    plan = reconcile(editorial_service.store.path, "a", start, end)
    assert len(plan["restored"]) == 2 and len(plan["preserved"]) == 1
    assert editorial_service.detail("a", "2026-09-17")["dirty_at"]
    result = reconcile(
        editorial_service.store.path,
        "a",
        start,
        end,
        apply=True,
        backup=tmp_path / "backup.sqlite3",
    )
    assert result["immutable_content_preserved"]
    a = editorial_service.detail("a", "2026-09-17")
    b = editorial_service.detail("a", "2026-09-19")
    assert not a["has_update"] and a["read_change_seq"] == 12
    assert not b["has_update"] and b["read_change_seq"] == 8 and b["unread"]
    assert editorial_service.detail("a", "2026-09-18")["dirty_at"]
    assert reconcile(editorial_service.store.path, "a", start, end)["restored"] == []
