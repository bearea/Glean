import hashlib

from test_import_api import key, wait


def test_cas_update_preserves_identity_dates_and_replay(imported):
    c, store, app = imported
    headers = key(c, ["imports:write"])
    initial = c.post(
        "/api/import/v1/text",
        headers=headers,
        json={
            "client_import_id": "correction",
            "title": "固定标题",
            "text": "今天讨论交付。",
            "import_date": "2026-10-18",
        },
    ).json()
    rid = initial["recording_id"]
    old = wait(c, rid, headers)
    body = {
        "request_id": "correct-1",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": "今天讨论交付。负责人李明，条件满足后测试。",
    }
    response = c.patch("/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body)
    assert response.status_code == 202, response.text
    new = wait(c, rid, headers)
    assert new["import_complete"], new
    assert new["latest_result"]["text"] == body["text"] and new["latest_result"]["version"] == 2
    for field in [
        "recording_id",
        "created_at",
        "import_received_at",
        "import_date",
        "folder_id",
        "title",
    ]:
        assert new.get(field) == old.get(field)
    replay = c.patch(
        "/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body
    ).json()
    assert replay["text_update"]["replayed"]
    assert (
        c.patch(
            "/api/import/v1/recordings/" + rid + "/text",
            headers=headers,
            json={**body, "text": "今天另一个内容"},
        ).status_code
        == 409
    )
    assert (
        c.patch(
            "/api/import/v1/recordings/" + rid + "/text",
            headers=headers,
            json={**body, "request_id": "stale"},
        ).status_code
        == 409
    )
    same = {**body, "request_id": "same", "expected_text_sha256": new["effective_text_sha256"]}
    assert not c.patch(
        "/api/import/v1/recordings/" + rid + "/text", headers=headers, json=same
    ).json()["text_update"]["changed"]
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM recordings").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM result_versions").fetchone()[0] == 2
    assert (
        c.get("/api/import/v1/text/status/correction", headers=headers).json()["recording_id"]
        == rid
    )


def test_dispatch_failure_is_pending_and_recoverable(imported, monkeypatch):
    c, store, app = imported
    headers = key(c, ["imports:write"])
    rid = c.post(
        "/api/import/v1/text",
        headers=headers,
        json={"client_import_id": "recover", "text": "今天讨论交付。"},
    ).json()["recording_id"]
    old = wait(c, rid, headers)
    schedule = app.state.text_imports.engine.schedule_many

    def fail(*a, **kw):
        raise RuntimeError("fixture")

    monkeypatch.setattr(app.state.text_imports.engine, "schedule_many", fail)
    body = {
        "request_id": "recover-1",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": "今天讨论交付。修订负责人。",
    }
    response = c.patch("/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body)
    assert (
        response.status_code == 202
        and response.json()["text_update_pending"]
        and not response.json()["import_complete"]
    )
    monkeypatch.setattr(app.state.text_imports.engine, "schedule_many", schedule)
    assert (
        c.patch(
            "/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body
        ).status_code
        == 202
    )
    assert wait(c, rid, headers)["import_complete"]


def test_read_key_cannot_update(imported):
    c, _, _ = imported
    headers = key(c, ["knowledge:read"])
    assert (
        c.patch(
            "/api/import/v1/recordings/nope/text",
            headers=headers,
            json={"request_id": "x", "expected_text_sha256": "0" * 64, "text": "今天"},
        ).status_code
        == 403
    )


def test_active_job_conflict_and_original_file_preserved(imported):
    c, store, app = imported
    headers = key(c, ["imports:write"])
    raw = "今天讨论交付。原始文档。".encode()
    preview = c.post(
        "/api/import/v1/documents/preview?filename=work.md&client_preview_id=original",
        headers=headers,
        content=raw,
    ).json()
    rid = c.post(
        "/api/import/v1/text",
        headers=headers,
        json={"client_import_id": "original", "preview_id": preview["preview_id"]},
    ).json()["recording_id"]
    old = wait(c, rid, headers)
    body = {
        "request_id": "document-fix",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": "今天讨论交付。修订正文。",
    }
    with store.connect() as db:
        db.execute(
            "UPDATE meeting_outputs SET state='generating' WHERE recording_id=? AND kind='summary'",
            (rid,),
        )
    assert (
        c.patch(
            "/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body
        ).status_code
        == 409
    )
    with store.connect() as db:
        db.execute(
            "UPDATE meeting_outputs SET state='ready' WHERE recording_id=? AND kind='summary'",
            (rid,),
        )
    assert (
        c.patch(
            "/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body
        ).status_code
        == 202
    )
    assert wait(c, rid, headers)["import_complete"]
    # Immutable upload bytes survive a logical source correction.
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT original FROM text_source_files WHERE recording_id=?", (rid,)
            ).fetchone()[0]
            == raw
        )
    assert (
        c.patch("/api/import/v1/recordings/not-owned/text", headers=headers, json=body).status_code
        == 404
    )


def test_explicit_failed_generation_retry_is_idempotent(imported):
    c, store, app = imported
    headers = key(c, ["imports:write"])
    rid = c.post(
        "/api/import/v1/text",
        headers=headers,
        json={"client_import_id": "retry", "text": "今天讨论交付。"},
    ).json()["recording_id"]
    old = wait(c, rid, headers)
    with store.connect() as db:
        db.execute(
            "UPDATE meeting_outputs SET state='failed',error='fixture' WHERE recording_id=? AND kind='summary'",
            (rid,),
        )
    body = {
        "request_id": "explicit-retry",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": old["latest_result"]["text"],
        "regenerate": True,
    }
    assert (
        c.patch(
            "/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body
        ).status_code
        == 202
    )
    current = wait(c, rid, headers)
    assert current["import_complete"] and current["latest_result"]["version"] == 1
    revision = current["minutes_version"]
    replay = c.patch(
        "/api/import/v1/recordings/" + rid + "/text", headers=headers, json=body
    ).json()
    assert replay["text_update"]["replayed"] and replay["minutes_version"] == revision


def test_text_and_title_update_atomically_and_replay(imported):
    c, store, app = imported
    h = key(c, ["imports:write"])
    rid = c.post(
        "/api/import/v1/text",
        headers=h,
        json={
            "client_import_id": "title-body",
            "text": "今天讨论交付。",
            "title": "截至21:34",
            "import_date": "2026-10-18",
        },
    ).json()["recording_id"]
    old = wait(c, rid, h)
    body = {
        "request_id": "with-title",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": "今天讨论交付。最新配置已核查。",
        "title": "  截至23:12  ",
    }
    response = c.patch("/api/import/v1/recordings/" + rid + "/text", headers=h, json=body)
    assert response.status_code == 202, response.text
    assert (
        response.json()["title"] == "截至23:12" and response.json()["text_update"]["title_changed"]
    )
    new = wait(c, rid, h)
    assert new["import_complete"] and new["title"] == "截至23:12"
    assert new["latest_result"]["text"] == body["text"]
    for k in ["recording_id", "created_at", "import_date", "import_received_at", "folder_id"]:
        assert new[k] == old[k]
    replay = c.patch("/api/import/v1/recordings/" + rid + "/text", headers=h, json=body).json()
    assert replay["text_update"]["replayed"] and replay["text_update"]["title_changed"]
    assert replay["minutes_version"] == new["minutes_version"]
    conflict = c.patch(
        "/api/import/v1/recordings/" + rid + "/text", headers=h, json=body | {"title": "different"}
    )
    assert conflict.status_code == 409
    assert c.get("/api/import/v1/recordings/" + rid, headers=h).json()["title"] == "截至23:12"


def test_title_only_avoids_generation_and_source_version(imported, monkeypatch):
    c, store, app = imported
    h = key(c, ["imports:write"])
    rid = c.post(
        "/api/import/v1/text",
        headers=h,
        json={"client_import_id": "title-only", "text": "今天讨论交付。", "title": "旧标题"},
    ).json()["recording_id"]
    old = wait(c, rid, h)
    calls = []
    monkeypatch.setattr(
        app.state.text_imports.engine, "schedule_many", lambda *a, **k: calls.append((a, k))
    )
    body = {
        "request_id": "rename-only",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": old["latest_result"]["text"],
        "title": "新标题",
    }
    r = c.patch("/api/import/v1/recordings/" + rid + "/text", headers=h, json=body)
    assert r.status_code == 202, r.text
    new = r.json()
    assert new["import_complete"] and new["title"] == "新标题"
    assert (
        new["latest_result"]["version"] == old["latest_result"]["version"]
        and new["minutes_version"] == old["minutes_version"]
    )
    assert calls == [] and not new["text_update_pending"]
    assert new["text_update"]["changed"] and new["text_update"]["title_changed"]
    assert c.patch("/api/import/v1/recordings/" + rid + "/text", headers=h, json=body).json()[
        "text_update"
    ]["replayed"]
    r = c.patch(
        "/api/import/v1/recordings/" + rid + "/text",
        headers=h,
        json=body | {"request_id": "rename-same"},
    ).json()
    assert not r["text_update"]["changed"] and calls == []


def test_title_validation_and_stale_text_leave_title_untouched(imported):
    c, store, app = imported
    h = key(c, ["imports:write"])
    rid = c.post(
        "/api/import/v1/text",
        headers=h,
        json={"client_import_id": "rename-invalid", "text": "今天讨论交付。", "title": "旧标题"},
    ).json()["recording_id"]
    old = wait(c, rid, h)
    body = {
        "request_id": "invalid",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": "今天讨论新交付。",
        "title": "新标题",
    }
    for title in ["", "   ", "bad\nname", "a" * 257]:
        assert (
            c.patch(
                "/api/import/v1/recordings/" + rid + "/text",
                headers=h,
                json=body | {"title": title},
            ).status_code
            == 422
        )
    assert (
        c.patch(
            "/api/import/v1/recordings/" + rid + "/text",
            headers=h,
            json=body | {"expected_text_sha256": "0" * 64},
        ).status_code
        == 409
    )
    with store.connect() as db:
        db.execute(
            "UPDATE meeting_outputs SET state='generating' WHERE recording_id=? AND kind='summary'",
            (rid,),
        )
    assert (
        c.patch("/api/import/v1/recordings/" + rid + "/text", headers=h, json=body).status_code
        == 409
    )
    new = c.get("/api/import/v1/recordings/" + rid, headers=h).json()
    assert new["title"] == old["title"] and new["latest_result"] == old["latest_result"]
    assert (
        c.patch("/api/import/v1/recordings/no-other-account/text", headers=h, json=body).status_code
        == 404
    )
    schema = c.get("/api/import/v1/openapi.json", headers=h).json()
    assert (
        schema["components"]["schemas"]["TextCorrection"]["properties"]["title"]["anyOf"][0][
            "maxLength"
        ]
        == 256
    )
    assert (
        c.get("/api/import/v1/capabilities", headers=h).json()["text_update"]["optional_title"]
        is True
    )


def test_pre_title_requests_keep_the_same_hash(imported):
    import json

    c, store, app = imported
    h = key(c, ["imports:write"])
    rid = c.post(
        "/api/import/v1/text",
        headers=h,
        json={"client_import_id": "legacy-title", "text": "今天讨论交付。"},
    ).json()["recording_id"]
    old = wait(c, rid, h)
    body = {
        "request_id": "legacy",
        "expected_text_sha256": old["effective_text_sha256"],
        "text": old["latest_result"]["text"],
    }
    expected = hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    assert (
        c.patch("/api/import/v1/recordings/" + rid + "/text", headers=h, json=body).status_code
        == 202
    )
    with store.connect() as db:
        assert (
            db.execute(
                "SELECT request_hash FROM text_import_updates WHERE request_id=?", ("legacy",)
            ).fetchone()[0]
            == expected
        )
    assert c.patch(
        "/api/import/v1/recordings/" + rid + "/text", headers=h, json=body | {"title": None}
    ).json()["text_update"]["replayed"]
