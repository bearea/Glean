import asyncio
import base64
import io
import json
import sqlite3
import time
import zipfile
from threading import Event

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from glean.account_auth import AccountAuth, password_hash
from glean.core.config import Settings
from glean.generation_state import source_revision
from glean.rich_content import parse_content, public_fetch
from glean.rich_imports import generation_text
from glean.simple_asr import create_app
from glean.simple_asr_store import RecordingStore
from glean.text_import import ImportFailure
from glean.transcript_evidence import document


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (240, 120), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def data_image():
    return "data:image/png;base64," + base64.b64encode(png()).decode()


def rich_body():
    return "# 图文验证\n\n首段正文。\n\n![趋势图](" + data_image() + ' "变化数据")\n\n末段正文。'


def test_illustrated_import_api_retains_original_and_polls_by_stable_id(
    rich, tmp_path, monkeypatch
):
    client, store, app = rich
    prefix = "/api/import/v1"

    def key(permissions):
        response = client.post(
            "/api/account/api-keys", json={"name": "fixture", "permissions": permissions}
        )
        assert response.status_code == 201
        return {"Authorization": "Bearer " + response.json()["key"]}

    writer = key(["imports:write"])
    reader = key(["knowledge:read"])

    def archive(image_url="images/figure.png"):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as bundle:
            bundle.writestr(
                "document.md",
                f'# 验收\n\n首段正文。\n\n![趋势图]({image_url} "变化数据")\n\n末段正文。',
            )
            bundle.writestr("images/figure.png", png())
        return data.getvalue()

    endpoint = prefix + "/illustrated-documents"
    parameters = {
        "filename": "illustrated.zip",
        "client_import_id": "stable-zip",
        "title": "图文验证",
        "import_date": "2026-10-19",
    }
    from pathlib import Path

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "skills/glean/scripts"))
    from illustrate import pack

    note = tmp_path / "steps.md"
    note.write_text('# 验收\n\n首段正文。\n\n![趋势图](images/figure.png "变化数据")\n\n末段正文。')
    target = tmp_path / "illustrated.zip"
    images = tmp_path / "images"
    images.mkdir()
    with pytest.raises(ValueError):
        pack(note, target)
    private = images / "private.png"
    private.write_bytes(png())
    figure = images / "figure.png"
    figure.symlink_to(private)
    with pytest.raises(ValueError):
        pack(note, target)
    figure.unlink()
    figure.write_bytes(png())
    assert pack(note, target)["references"] == 1
    with zipfile.ZipFile(target) as bundle:
        assert bundle.namelist() == ["document.md", "images/figure.png"]
    raw = target.read_bytes()
    target.unlink()
    pack(note, target)
    assert target.read_bytes() == raw
    for bad in ("../private.png", "https://example.com/p.png", "/private.png"):
        note.write_text(f"![x]({bad})")
        with pytest.raises(ValueError):
            pack(note, tmp_path / "other.zip")
    assert client.post(endpoint, params=parameters, content=raw, headers=reader).status_code == 403
    for image_source in ["missing.png", "https://example.com/figure.png"]:
        response = client.post(
            endpoint, params=parameters, content=archive(image_source), headers=writer
        )
        assert (
            response.status_code == 422 and response.json()["error"]["code"] == "incomplete_images"
        )
    status_url = endpoint + "/status/stable-zip"
    assert client.get(status_url, headers=writer).status_code == 404
    response = client.post(endpoint, params=parameters, content=raw, headers=writer)
    assert response.status_code == 202, response.text
    rid = response.json()["recording_id"]
    status = client.get(status_url, headers=writer).json()
    assert status["recording_id"] == rid
    assert status["image_coverage"]["total"] == 1
    assert status["import_date"] == "2026-10-19"
    import hashlib

    assert status["import_source"] == {
        "filename": "illustrated.zip",
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    assert client.get(f"/api/asr/recordings/{rid}/source-file").content == raw
    for _ in range(200):
        status = client.get(status_url, headers=writer).json()
        if status["import_complete"]:
            break
        time.sleep(0.02)
    assert status["import_complete"] and status["image_coverage"]["complete"]
    with store.connect() as db:
        db.execute("DELETE FROM rich_import_previews")
    assert (
        client.post(endpoint, params=parameters, content=raw, headers=writer).json()["recording_id"]
        == rid
    )
    assert (
        client.post(
            endpoint, params=parameters | {"title": "不同标题"}, content=raw, headers=writer
        ).status_code
        == 409
    )
    AccountAuth(store).bootstrap("other", password_hash("other-password"))
    client.post("/api/auth/logout")
    client.post("/api/auth/login", json={"username": "other", "password": "other-password"})
    other = key(["imports:write"])
    assert client.get(status_url, headers=other).status_code == 404
    assert client.get(prefix + "/recordings/" + rid, headers=other).status_code == 404


@pytest.fixture
def rich(tmp_path):
    store = RecordingStore(tmp_path / "recordings.sqlite3")
    auth = AccountAuth(store)
    auth.bootstrap("fixture", password_hash("fixture-password"))
    app = create_app(
        Settings(
            mode="test",
            llm_provider="openai",
            vision_key="fixture",
            vision_url="https://example.test",
            vision_model="image",
        ),
        store,
        auth_manager=auth,
        secure_cookies=False,
    )

    async def analyze(settings, path, context):
        assert context["caption"] == "变化数据"
        return {
            "ocr_text": "2024: 28%; 2025: 41%; 2026: 63%",
            "description": "占比上升",
            "uncertainties": [],
            "model": "fixture",
            "prompt_version": "fixture",
        }

    app.state.rich_imports.analyze = analyze

    async def complete(instruction, source):
        if "简短主题标题" in instruction:
            return json.dumps(
                {"title": "图文验证", "summary": "图文资料占比上升。", "summary_blocks": []},
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "minutes": {
                    "sections": [
                        {"heading": "图文资料", "content": "图中数据从28%上升至63%。[图 1]"}
                    ],
                    "decisions": [],
                    "action_items": [],
                    "open_questions": [],
                },
                "mindmap": {"label": "图文验证", "children": []},
            },
            ensure_ascii=False,
        )

    app.state.text_imports.engine.complete = complete
    with TestClient(app) as client:
        client.post("/api/auth/login", json={"username": "fixture", "password": "fixture-password"})
        yield client, store, app


def preview(c, text=None, client="p1"):
    r = c.post(
        "/api/asr/rich-imports/preview-content",
        json={"client_preview_id": client, "text": text or rich_body()},
    )
    assert r.status_code == 200, r.text
    return r.json()


def confirm(c, p, client="r1"):
    r = c.post(
        "/api/asr/rich-imports",
        json={"preview_id": p["preview_id"], "client_import_id": client, "title": "图文验证"},
    )
    assert r.status_code == 202, r.text
    return r.json()


def ready(c, rid):
    for _ in range(300):
        r = c.get("/api/asr/recordings/" + rid + "/document").json()
        if r.get("state") in {"ready", "partial"}:
            return r
        time.sleep(0.01)
    raise AssertionError(r)


def test_order_original_persistence_and_image_participates_in_generation(rich):
    c, store, app = rich
    p = preview(c)
    assert len(p["document"]["images"]) == 1
    nodes = p["document"]["blocks"]
    assert nodes[0]["tag"] == "h1"
    assert nodes[2]["children"][0]["type"] == "image"
    r = confirm(c, p)
    rid = r["recording_id"]
    snapshot = ready(c, rid)
    assert snapshot["coverage"] == {
        "total": 1,
        "ready": 1,
        "pending": 0,
        "failed": 0,
        "complete": True,
    }
    asset = snapshot["images"][0]["asset"]
    assert c.get(asset["url"]).content == png()
    record = store.get(rid)
    from glean.report_context import report_source

    source = report_source(record)
    assert "2024: 28%" in source and "占比上升" in source and "原图已保存" not in source
    assert source.index("首段正文") < source.index("2024: 28%") < source.index("末段正文")
    evidence = document(record)
    assert any(
        s.get("image", {}).get("asset", {}).get("id") == asset["id"] for s in evidence["sections"]
    )
    assert source_revision(record)["document_revision"] == 1
    assert confirm(c, p)["recording_id"] == rid
    assert (
        c.post(
            "/api/asr/rich-imports",
            json={"preview_id": p["preview_id"], "client_import_id": "r1", "title": "不同"},
        ).status_code
        == 409
    )
    assert c.get("/api/asr/recordings/" + rid + "/source-file").status_code == 200


def test_export_archive_roundtrip(rich):
    c, _, _ = rich
    rid = confirm(c, preview(c))["recording_id"]
    ready(c, rid)
    result = c.get("/api/asr/recordings/" + rid + "/document/export")
    assert result.status_code == 200
    with zipfile.ZipFile(io.BytesIO(result.content)) as archive:
        assert "document.md" in archive.namelist()
        assert len([x for x in archive.namelist() if x.startswith("images/")]) == 1
        assert "glean-image:" not in archive.read("document.md").decode()
    p = c.post(
        "/api/asr/rich-imports/preview?filename=roundtrip.zip&client_preview_id=roundtrip",
        content=result.content,
    )
    assert p.status_code == 200, p.text
    assert len(p.json()["document"]["images"]) == 1


def test_edit_conflict_and_legacy_write_protection(rich):
    c, store, app = rich
    rid = confirm(c, preview(c))["recording_id"]
    old = ready(c, rid)
    request = {
        "expected_revision": 1,
        "client_request_id": "edit1",
        "markdown": old["markdown"].replace("首段正文", "修订正文"),
    }
    changed = c.patch("/api/asr/recordings/" + rid + "/document", json=request)
    assert changed.status_code == 200, changed.text
    assert changed.json()["revision"] == 2
    assert changed.json()["images"][0]["id"] == old["images"][0]["id"]
    assert c.patch("/api/asr/recordings/" + rid + "/document", json=request).json()["revision"] == 2
    assert (
        c.patch(
            "/api/asr/recordings/" + rid + "/document",
            json={**request, "client_request_id": "other"},
        ).status_code
        == 409
    )
    assert (
        c.patch("/api/asr/recordings/" + rid, json={"edited_text": "lost image"}).status_code == 409
    )
    assert (
        c.get("/api/asr/recordings/" + rid + "/document?revision=1").json()["markdown"]
        == old["markdown"]
    )
    assert c.patch("/api/asr/recordings/" + rid, json={"title": "新的人工标题"}).status_code == 200


def test_owner_and_deletion_revoke_original_images(rich):
    c, store, app = rich
    rid = confirm(c, preview(c))["recording_id"]
    snapshot = ready(c, rid)
    url = snapshot["images"][0]["asset"]["url"]
    auth = AccountAuth(store)
    auth.bootstrap("other", password_hash("other-password"))
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"username": "other", "password": "other-password"})
    assert c.get(url).status_code == 404
    assert c.get("/api/asr/recordings/" + rid + "/document").status_code == 404
    c.post("/api/auth/logout")
    c.post("/api/auth/login", json={"username": "fixture", "password": "fixture-password"})
    with store.connect() as db:
        db.execute("UPDATE recordings SET deleted_at=? WHERE id=?", (time.time(), rid))
    assert c.get(url).status_code == 404


def test_partial_failure_and_explicit_retry(rich):
    c, store, app = rich
    original = app.state.rich_imports.analyze

    async def fail(*args):
        raise ValueError("fixture failure")

    app.state.rich_imports.analyze = fail
    rid = confirm(c, preview(c))["recording_id"]
    snapshot = ready(c, rid)
    assert snapshot["state"] == "partial" and snapshot["coverage"]["failed"] == 1
    assert snapshot["images"][0]["asset"] and not snapshot["coverage"]["complete"]
    old_job = snapshot["images"][0]["analysis_id"]
    app.state.rich_imports.analyze = original
    assert (
        c.post(
            "/api/asr/recordings/" + rid + "/images/retry", json={"expected_revision": 1}
        ).status_code
        == 200
    )
    snapshot = ready(c, rid)
    assert snapshot["state"] == "ready" and snapshot["images"][0]["analysis_id"] != old_job
    with store.connect() as db:
        assert (
            db.execute("SELECT state FROM rich_image_jobs WHERE id=?", (old_job,)).fetchone()[0]
            == "failed"
        )


def test_missing_image_stays_in_place(rich):
    c, _, _ = rich
    p = preview(c, "段落甲\n\n![丢失的图](relative.png)\n\n段落乙")
    image = p["document"]["images"][0]
    assert image["state"] == "failed" and image["asset"] is None
    assert (
        p["document"]["markdown"].index("段落甲")
        < p["document"]["markdown"].index(image["id"])
        < p["document"]["markdown"].index("段落乙")
    )


def test_html_sanitized_and_inline_order(rich):
    c, _, _ = rich
    html = (
        '<p>前<strong>重点</strong><img src="'
        + data_image()
        + '" alt="中间图">后</p><script>alert(1)</script><iframe src="http://localhost"></iframe>'
    )
    p = c.post(
        "/api/asr/rich-imports/preview-content", json={"client_preview_id": "html", "html": html}
    )
    assert p.status_code == 200, p.text
    doc = p.json()["document"]
    assert len(doc["images"]) == 1
    assert "alert" not in json.dumps(doc["blocks"])
    assert len(doc["blocks"][0]["children"]) == 4


def test_zip_slip_and_bomb_rejected(rich):
    c, _, _ = rich
    for filename, body in [("../evil.md", b"evil"), ("a.md", b"a" * 3_000_000)]:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(filename, body)
        assert c.post(
            "/api/asr/rich-imports/preview?filename=bad.zip&client_preview_id=" + new_id(),
            content=buffer.getvalue(),
        ).status_code in {413, 422}


def new_id():
    import uuid

    return uuid.uuid4().hex


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/image",
        "http://[::1]/image",
        "http://169.254.169.254/meta",
        "file:///etc/passwd",
        "https://user:pass@example.com/image",
    ],
)
def test_ssrf_rejected(url):
    with pytest.raises(ImportFailure):
        public_fetch(url)


def test_invalid_images_rejected(rich):
    c, _, _ = rich
    assert (
        c.post(
            "/api/asr/image-assets", content=b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        ).status_code
        == 422
    )
    assert c.post("/api/asr/image-assets", content=b"x" * (10 * 1024 * 1024 + 1)).status_code == 413


def test_chat_can_open_before_summary_and_image_is_indexed(rich):
    c, store, app = rich
    p = preview(c)
    rid = confirm(c, p)["recording_id"]
    ready(c, rid)
    r = c.post("/api/asr/recordings/" + rid + "/conversations", json={})
    assert r.status_code in {200, 201}, r.text
    with store.connect() as db:
        scope = {
            "type": "global",
            "recording_ids": [rid],
            "folder_ids": [],
            "date_from": None,
            "date_to": None,
        }
        docs, coverage = app.state.text_imports.engine.knowledge.sync(
            db, store.get(rid)["owner_id"], scope
        )
        assert any("2024: 28%" in row[0] for row in db.execute("SELECT text FROM knowledge_chunks"))


def test_correction_and_frozen_image_analysis(rich):
    c, store, app = rich
    rid = confirm(c, preview(c))["recording_id"]
    before = ready(c, rid)
    image = before["images"][0]
    body = {
        "expected_revision": 1,
        "ocr_text": "修订后的文字 28%",
        "description": "人工核对图表",
        "uncertainties": ["指标未知"],
    }
    corrected = c.patch(f"/api/asr/recordings/{rid}/images/{image['id']}/correction", json=body)
    assert corrected.status_code == 200, corrected.text
    current = corrected.json()
    assert current["images"][0]["analysis"]["ocr_text"] == "修订后的文字 28%"
    frozen = c.post(
        f"/api/asr/recordings/{rid}/document/snapshot",
        json={"revision": 1, "analysis_ids": {image["id"]: image["analysis_id"]}},
    )
    assert frozen.status_code == 200, frozen.text
    assert frozen.json()["images"][0]["analysis"]["ocr_text"] == image["analysis"]["ocr_text"]
    assert current["analysis_revision"] > before["analysis_revision"]
    assert (
        c.post(
            f"/api/asr/recordings/{rid}/document/snapshot",
            json={"revision": 1, "analysis_ids": {image["id"]: "forged"}},
        ).status_code
        == 404
    )


def test_escaped_alt_and_repeated_occurrence_have_separate_context(rich):
    c, _, _ = rich
    rid = confirm(c, preview(c, rich_body().replace("趋势图", r"趋势\]图")))["recording_id"]
    before = ready(c, rid)
    assert "2024: 28%" in generation_text(before)
    md = before["markdown"] + "\n\n另一个上下文\n\n" + before["markdown"].splitlines()[4]
    after = c.patch(
        "/api/asr/recordings/" + rid + "/document",
        json={"expected_revision": 1, "client_request_id": "duplicate", "markdown": md},
    )
    assert after.status_code == 200, after.text
    images = after.json()["images"]
    assert (
        len(images) == 2
        and images[0]["id"] != images[1]["id"]
        and images[0]["asset"]["id"] == images[1]["asset"]["id"]
    )


def test_private_preview_and_embedded_bytes_not_in_document_tree(rich):
    c, _, _ = rich
    p = preview(c)
    assert "base64," not in json.dumps(p["document"])
    asset = p["document"]["images"][0]["asset"]
    r = c.get(asset["preview_url"])
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/webp")
    with Image.open(io.BytesIO(r.content)) as image:
        assert image.width <= 1280 and image.height <= 1600


def test_standalone_document_shares_images_and_echo_evidence(rich):
    c, store, app = rich
    r = c.post(
        "/api/documents",
        json={
            "title": "图文资料",
            "content": rich_body(),
            "content_type": "text/markdown",
            "request_id": "doc1",
        },
    )
    assert r.status_code in {200, 201}, r.text
    sid = r.json()["id"]
    for _ in range(300):
        doc = c.get("/api/documents/" + sid).json()
        if doc.get("rich_document", {}).get("state") == "ready":
            break
        time.sleep(0.01)
    assert doc["rich_document"]["coverage"]["ready"] == 1
    with store.connect() as db:
        owner = db.execute("SELECT owner_id FROM imported_documents WHERE id=?", (sid,)).fetchone()[
            0
        ]
        source = app.state.echo.sources.bind(db, owner, "document", sid)
        assert "2024: 28%" in json.dumps(source, ensure_ascii=False)
    assert (
        c.patch(
            "/api/documents/" + sid,
            json={"expected_revision": 1, "title": "图文资料改名", "request_id": "doc-title"},
        ).status_code
        == 200
    )
    assert (
        c.get("/api/documents/" + sid).json()["rich_document"]["images"][0]["id"]
        == doc["rich_document"]["images"][0]["id"]
    )
    assert (
        c.post("/api/documents/" + sid + "/trash", json={"request_id": "doc-trash"}).status_code
        == 200
    )
    assert c.get(doc["rich_document"]["images"][0]["asset"]["url"]).status_code == 404


def test_multimodal_chat_keeps_text_response_and_frozen_sources(rich):
    c, store, app = rich
    rid = confirm(c, preview(c))["recording_id"]
    doc = ready(c, rid)

    async def provider(settings, kind, source, *, messages=None):
        assert any(
            isinstance(m["content"], list) and any(p["type"] == "image_url" for p in m["content"])
            for m in messages
        )
        yield "图片中为28%、41%、63%，增加35个百分点。[S1]"

    app.state.text_imports.engine.provider = provider
    conversation = c.post("/api/asr/recordings/" + rid + "/conversations", json={}).json()
    response = c.post(
        "/api/chat/conversations/" + conversation["id"] + "/messages",
        json={
            "message": "请核对图片数字",
            "client_message_id": "multimodal1",
            "image_context": {"recording_id": rid, "occurrence_id": doc["images"][0]["id"]},
        },
    )
    assert "event: done" in response.text, response.text[-1000:]
    events = [
        json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")
    ]
    mid = next(e["message_id"] for e in events if "message_id" in e)
    with store.connect() as db:
        row = db.execute("SELECT content,status FROM chat_messages WHERE id=?", (mid,)).fetchone()
        assert isinstance(row["content"], str) and row["status"] == "completed"
        answer = db.execute(
            "SELECT sources FROM knowledge_answers WHERE message_id=?", (mid,)
        ).fetchone()
        sources = json.loads(answer["sources"])
        image = next(s for s in sources if s.get("image"))
        assert "original_src" not in image["image"] and "analysis" not in image["image"]
    source = c.get(image["view_url"])
    assert source.status_code == 200 and source.json()["source"]["image"]["analysis"]["ocr_text"]


def test_word_inline_image_reading_order_and_original_file(rich):
    c, _, _ = rich
    xml = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><w:body><w:p><w:r><w:t>图前段落</w:t></w:r></w:p><w:p><w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>图后表格</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("word/document.xml", xml)
        archive.writestr(
            "word/_rels/document.xml.rels",
            '<Relationships><Relationship Id="rId1" Target="media/image1.png"/></Relationships>',
        )
        archive.writestr("word/media/image1.png", png())
    preview = c.post(
        "/api/asr/rich-imports/preview?filename=fixture.docx&client_preview_id=word",
        content=buffer.getvalue(),
    )
    assert preview.status_code == 200, preview.text
    doc = preview.json()["document"]
    assert len(doc["images"]) == 1
    assert (
        doc["markdown"].index("图前段落")
        < doc["markdown"].index("glean-image:")
        < doc["markdown"].index("图后表格")
    )


def test_claim_recovers_expired_lease_and_ignores_deleted_source(rich):
    c, store, app = rich
    rid = confirm(c, preview(c))["recording_id"]
    doc = ready(c, rid)
    job = doc["images"][0]["analysis_id"]
    service = app.state.rich_imports
    # Pause only this isolated fixture scheduler, then exercise the durable claim transaction.
    service.task.cancel()
    with store.connect() as db:
        db.execute(
            "UPDATE rich_image_jobs SET state='running',lease_until=? WHERE id=?",
            (time.time() - 1, job),
        )
    recovered = service.claim()
    assert recovered["id"] == job
    with store.connect() as db:
        db.execute("UPDATE rich_image_jobs SET state='pending',lease_until=NULL WHERE id=?", (job,))
        db.execute("UPDATE recordings SET deleted_at=? WHERE id=?", (time.time(), rid))
    assert service.claim() is None


@pytest.mark.parametrize("operation", ["claim", "cleanup_previews"])
def test_image_worker_recovers_after_database_contention(rich, monkeypatch, operation):
    client, store, app = rich
    service = app.state.rich_imports
    original = getattr(service, operation)
    failed = Event()

    def fail_once():
        if failed.is_set():
            return original()
        failed.set()
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(service, operation, fail_once)
    service.next_cleanup = 0
    assert failed.wait(3), f"worker never called {operation}"

    recording_id = confirm(client, preview(client))["recording_id"]
    deadline = time.monotonic() + 5
    outputs = {}
    while time.monotonic() < deadline:
        with store.connect() as db:
            outputs = dict(
                db.execute(
                    "SELECT kind,state FROM meeting_outputs WHERE recording_id=? AND kind IN ('title','summary')",
                    (recording_id,),
                ).fetchall()
            )
        if outputs == {"title": "ready", "summary": "ready"}:
            break
        time.sleep(0.05)
    status = client.get(f"/api/asr/recordings/{recording_id}/document").json()
    assert status["coverage"]["complete"], status["coverage"]
    assert outputs == {"title": "ready", "summary": "ready"}


def test_full_image_understanding_and_bounded_reread_cover_bottom(tmp_path):
    from glean.image_understanding import reread_tiles, tiles, understand

    path = tmp_path / "long.png"
    Image.new("RGB", (400, 5200), "white").save(path)
    boxes = [x["bbox"] for x in tiles(path)]
    assert boxes[-1][3] == 5200 and boxes[0][1] == 0
    reread = list(reread_tiles(path))
    assert len(reread) <= 4 and reread[0]["overview"] and reread[-1]["bbox"][3] == 5200
    calls = []

    async def provider(settings, kind, source, *, messages=None):
        calls.append(messages)
        yield json.dumps(
            {"ocr_text": "区域文字", "description": "区域说明", "uncertainties": []},
            ensure_ascii=False,
        )

    result = asyncio.run(
        understand(
            Settings(
                llm_provider="openai",
                llm_model="fixture",
                vision_key="fixture",
                vision_model="fixture",
                vision_url="https://example.test",
            ),
            path,
            {},
            provider,
        )
    )
    assert sum(len(r["regions"]) for r in result["regions"]) == len(boxes)


def test_abandoned_preview_cleanup_preserves_saved_originals(rich):
    c, store, app = rich
    rid = confirm(c, preview(c))["recording_id"]
    doc = ready(c, rid)
    service = app.state.rich_imports
    from pathlib import Path

    asset = doc["images"][0]["asset"]
    owner = store.get(rid)["owner_id"]
    _, path = service.assets.get(owner, asset["id"])
    stale = time.time() - 90000
    with store.connect() as db:
        db.execute("UPDATE rich_import_previews SET created_at=?", (stale,))
        db.execute("UPDATE document_image_assets SET created_at=?", (stale,))
        original = Path(db.execute("SELECT original_path FROM rich_import_previews").fetchone()[0])
    import os

    os.utime(original, (stale, stale))
    service.cleanup_previews()
    assert path.exists() and original.exists() and c.get(asset["url"]).status_code == 200
    assert c.get("/api/asr/recordings/" + rid + "/source-file").status_code == 200


def test_knowledge_read_key_can_read_image_but_not_upload(rich):
    c, store, app = rich
    rid = confirm(c, preview(c))["recording_id"]
    doc = ready(c, rid)
    image = doc["images"][0]["asset"]
    key = c.post("/api/account/api-keys", json={"name": "image-evidence", "expires_in_days": 7})
    assert key.status_code == 201, key.text
    headers = {"Authorization": "Bearer " + key.json()["key"]}
    c.cookies.clear()
    result = c.get(image["api_url"], headers=headers)
    assert result.status_code == 200 and result.content == png()
    assert c.post("/api/asr/image-assets", content=png(), headers=headers).status_code == 403
    with store.connect() as db:
        db.execute("UPDATE recordings SET deleted_at=? WHERE id=?", (time.time(), rid))
    assert c.get(image["api_url"], headers=headers).status_code == 404


def test_live_article_share_exposes_only_current_article_and_revokes(rich):
    client, store, app = rich
    recording_id = confirm(client, preview(client))["recording_id"]
    owner_path = f"/api/asr/recordings/{recording_id}/share-link"
    # Link creation is available even when report generation is disabled for this import.
    with store.connect() as db:
        db.execute("UPDATE rich_documents SET auto_generate=0 WHERE source_id=?", (recording_id,))
        db.execute("DELETE FROM meeting_revisions WHERE recording_id=?", (recording_id,))
    assert client.get(owner_path).json() == {"path": None, "can_create": True}
    link = client.post(owner_path)
    doc = ready(client, recording_id)
    assert link.status_code == 200, link.text
    assert client.post(owner_path).json() == link.json()
    path = "/api/share/v1/" + link.json()["path"].rsplit("/", 1)[1]

    guest = TestClient(app)
    assert guest.get(owner_path).status_code == 401
    assert guest.post(path).status_code == 401
    page = guest.get(path)
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["referrer-policy"] == "no-referrer"
    content = page.json()
    assert "首段正文" in json.dumps(content["document"]["blocks"], ensure_ascii=False)
    assert set(content) == {"title", "text", "document"}
    image = content["document"]["images"][0]
    image_url = image["asset"]["url"]
    assert "analysis" not in image
    assert guest.get(image_url).content == png()
    assert guest.get(image["asset"]["preview_url"]).headers["content-type"] == "image/webp"
    assert guest.get(doc["images"][0]["asset"]["url"]).status_code == 401

    # Knowing an unrelated image ID from this owner grants no access.
    raw = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(raw, format="PNG")
    owner = store.get(recording_id)["owner_id"]
    unrelated = app.state.rich_imports.assets.put(owner, raw.getvalue())
    assert guest.get(path + "/images/" + unrelated["id"]).status_code == 404

    other = AccountAuth(store)
    other.bootstrap("other-share-owner", password_hash("fixture-password"))
    guest.post(
        "/api/auth/login", json={"username": "other-share-owner", "password": "fixture-password"}
    )
    assert guest.get(owner_path).status_code == 404
    assert guest.post(owner_path).status_code == 404
    assert guest.delete(owner_path).status_code == 204
    assert guest.get(path).status_code == 200
    guest.cookies.clear()

    updated = client.patch(
        f"/api/asr/recordings/{recording_id}/document",
        json={
            "expected_revision": 1,
            "client_request_id": "edit-shared-article",
            "markdown": "# 新正文\n\n修订后的正文",
        },
    )
    assert updated.status_code == 200, updated.text
    assert "修订后的正文" in json.dumps(
        guest.get(path).json()["document"]["blocks"], ensure_ascii=False
    )
    assert guest.get(image_url).status_code == 404

    assert client.delete(owner_path).status_code == 204
    assert guest.get(path).status_code == 404
    reopened = client.post(owner_path).json()["path"]
    assert reopened != link.json()["path"]
    reopened = "/api/share/v1/" + reopened.rsplit("/", 1)[1]
    assert guest.get(reopened).status_code == 200
    assert client.post(f"/api/asr/recordings/{recording_id}/trash").status_code == 200
    assert guest.get(reopened).status_code == 404
    assert client.post(f"/api/asr/recordings/{recording_id}/restore").status_code == 200
    assert guest.get(reopened).status_code == 404


def test_import_normalizes_bare_article_links_and_preserves_destinations(rich):
    client, _, _ = rich
    article = "https://example.com/article?source=a&lang=zh"
    figure = "https://example.com/figure_(2026).png?format=png"
    named = "https://example.com/guide"
    raw = (
        f"# 图文验证\n\n原文地址：<{article}>\n\n"
        f"图注（原图来源：{figure}）。\n\n"
        f"另见[详细说明]({named})，以及 `curl {article}`。\n\n"
        f'![趋势图]({data_image()} "变化数据")'
    )
    uploaded = preview(client, raw, "compact-links")
    document = uploaded["document"]
    assert f"[查看原文](<{article}>)" in document["markdown"]
    assert f"[打开原图](<{figure}>)）" in document["markdown"]
    assert f"[详细说明](<{named}>)" in document["markdown"]
    assert f"`curl {article}`" in document["markdown"]
    parsed = parse_content(document["markdown"], lambda _: document["images"][0]["asset"])
    assert (
        parsed["markdown"].replace(parsed["images"][0]["id"], document["images"][0]["id"])
        == document["markdown"]
    )
    recording_id = confirm(client, uploaded, "compact-links")["recording_id"]
    assert client.get(f"/api/asr/recordings/{recording_id}/source-file").content == raw.encode()


@pytest.mark.parametrize("format_name", ["JPEG", "PNG", "WEBP", "GIF", "BMP"])
def test_document_decoder_uses_only_supported_formats(format_name):
    from PIL import UnidentifiedImageError

    from glean.document_images import open_document_image

    data = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(data, format=format_name)
    data.seek(0)
    if format_name == "BMP":
        with pytest.raises(UnidentifiedImageError):
            open_document_image(data)
    else:
        with open_document_image(data) as image:
            image.load()
            assert image.format == format_name
            assert image.size == (40, 30)
