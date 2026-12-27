import json
import time
from dataclasses import replace

from fastapi.testclient import TestClient
from test_knowledge_chat import ask, conv, login, seed, setup

from glean.transcript_evidence import document


def attach_raw(store, rid, texts=None):
    texts = texts or [
        ("合同价钱是谁说的？", "0"),
        ("报价是九万元，合同条款需要修改。", "1"),
        ("好的，我先记下来。", "0"),
    ]
    text = "".join(t for t, _ in texts)
    store.begin(rid)
    store.save(
        rid,
        {
            "type": "result",
            "is_final": True,
            "text": text,
            "utterances": [
                {
                    "text": t,
                    "speaker_id": sid,
                    "start_ms": i * 4000,
                    "end_ms": i * 4000 + 3000,
                    "definite": True,
                }
                for i, (t, sid) in enumerate(texts)
            ],
        },
    )
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET speaker_mapping=? WHERE id=?",
            (json.dumps({"0": "客户", "1": "顾问"}), rid),
        )


def test_key_owner_read_only_revocation_and_no_secret_retrieval(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "合同咨询")
        attach_raw(store, rid)
        secret_rid = seed(store, other, "其他账号机密")
        attach_raw(store, secret_rid)
        created = c.post(
            "/api/account/api-keys", json={"name": "Codex", "expires_in_days": 7}, headers=h
        )
        assert created.status_code == 201, created.text
        key = created.json()
        kh = {"Authorization": "Bearer " + key["key"]}
        assert key["key"] not in c.get("/api/account/api-keys", headers=h).text
        assert c.get("/api/asr/recordings", headers=kh).status_code == 403
        assert (
            c.patch(
                "/api/asr/recordings/" + rid, json={"title": "不能修改"}, headers=kh
            ).status_code
            == 403
        )
        assert (
            c.post("/api/account/api-keys", json={"name": "nested"}, headers=kh).status_code == 403
        )
        scope = c.post("/api/knowledge/v1/scopes", json={}, headers=kh)
        assert scope.status_code == 201, scope.text
        sid = scope.json()["scope_id"]
        items = c.get("/api/knowledge/v1/items", params={"scope_id": sid}, headers=kh).json()
        assert [x["item_id"] for x in items["items"]] == [rid]
        found = c.post(
            "/api/knowledge/v1/search", json={"scope_id": sid, "query": "合同报价"}, headers=kh
        )
        assert found.status_code == 200, found.text
        evidence = found.json()["items"]
        raw = next(
            x for x in evidence if x["source_kind"] == "transcript" and "九万元" in x["excerpt"]
        )
        assert (
            raw["speaker_ids"] == ["1"]
            and raw["speaker_mapping"]["1"] == "顾问"
            and raw["start_ms"] == 4000
        )
        read = c.post(
            "/api/knowledge/v1/read",
            json={"evidence_ids": [raw["evidence_id"]], "before": 1, "after": 1},
            headers=kh,
        )
        assert read.status_code == 200
        assert len(read.json()["items"]) == 3
        assert (
            c.get("/api/knowledge/v1/evidence/" + raw["evidence_id"], headers=b).status_code == 404
        )
        spec = c.get("/api/knowledge/v1/openapi.json", headers=kh)
        assert (
            spec.status_code == 200
            and "/api/knowledge/v1/search" in spec.json()["paths"]
            and "HTTPBearer" in spec.json()["components"]["securitySchemes"]
        )
        assert c.delete("/api/account/api-keys/" + key["id"], headers=b).status_code == 404
        assert c.delete("/api/account/api-keys/" + key["id"], headers=h).status_code == 200
        assert c.get("/api/knowledge/v1/capabilities", headers=kh).status_code == 401


def test_scan_pagination_scope_and_version_invalidation(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "合同咨询")
        attach_raw(store, rid)
        sid = c.post("/api/knowledge/v1/scopes", json={}, headers=h).json()["scope_id"]
        cursor = None
        seen = []
        for _ in range(20):
            r = c.post(
                "/api/knowledge/v1/scan",
                json={"scope_id": sid, "limit": 1, "cursor": cursor},
                headers=h,
            )
            assert r.status_code == 200, r.text
            data = r.json()
            seen.extend(x["evidence_id"] for x in data["items"])
            cursor = data["next_cursor"]
            if not cursor:
                assert data["scan_complete"]
                break
        assert len(seen) == 4 and len(set(seen)) == 4 and not cursor
        c.patch(
            "/api/asr/recordings/" + rid,
            json={"edited_text": "修订后的合同费用待确认。"},
            headers=h,
        )
        assert (
            c.post(
                "/api/knowledge/v1/search", json={"scope_id": sid, "query": "费用"}, headers=h
            ).status_code
            == 409
        )
        fresh = c.post("/api/knowledge/v1/scopes", json={}, headers=h).json()["scope_id"]
        found = c.post(
            "/api/knowledge/v1/search", json={"scope_id": fresh, "query": "费用"}, headers=h
        ).json()
        draft = next(s for s in found["items"] if s["source_kind"] == "transcript")
        assert draft["edited"] and draft["speaker_ids"] == [] and draft["start_ms"] is None
        assert "报价是九万元" not in draft["excerpt"]
        assert (
            c.post(
                "/api/knowledge/v1/scan", json={"scope_id": fresh, "cursor": "bad"}, headers=h
            ).status_code
            == 422
        )


def test_current_attribution_and_activity_history(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid = seed(store, uid, "讨论合同咨询，无具体报价发言人。")
        attach_raw(store, rid)
        cid = conv(c, h, {"type": "global", "recording_ids": [rid]})["id"]
        events = ask(c, h, cid, "是谁告诉我合同报价的？")
        done = next(v for k, v in events if k == "done")
        assert done["activity"][-1]["status"] == "completed"
        assert [v["step"]["stage"] for k, v in events if k == "activity"].count("read") == 2
        sources = next(v["items"] for k, v in events if k == "sources")
        raw = next(
            s for s in sources if s.get("source_kind") == "transcript" and "九万元" in s["excerpt"]
        )
        assert raw["speaker_ids"] == ["1"] and raw["start_ms"] == 4000
        assert any(
            "九万元" in m["content"] and '"speaker_ids": ["1"]' in m["content"]
            for call in calls
            for m in call
        )
        history = c.get("/api/chat/conversations/" + cid + "/messages", headers=h).json()
        msg = next(m for m in history["items"] if m["role"] == "assistant")
        assert (
            msg["activity"] == done["activity"] and len(json.dumps(msg["activity"]).encode()) < 8192
        )
        with store.connect() as db:
            db.execute(
                "UPDATE recordings SET speaker_mapping=?,mapping_revision=mapping_revision+1 WHERE id=?",
                (json.dumps({"0": "客户", "1": "新顾问"}), rid),
            )
        refreshed = c.post("/api/knowledge/v1/scopes", json={}, headers=h).json()["scope_id"]
        r = c.post(
            "/api/knowledge/v1/search", json={"scope_id": refreshed, "query": "报价"}, headers=h
        ).json()
        assert any(s.get("speaker_mapping", {}).get("1") == "新顾问" for s in r["items"])


def test_unmatched_and_edited_text_never_guess_speaker():
    row = {
        "id": "r",
        "version": 1,
        "latest_result": {
            "text": "正文并不匹配。",
            "utterances": [{"text": "错误段落", "speaker_id": "0", "start_ms": 1}],
        },
        "edited_text": None,
    }
    doc = document(row)
    assert doc["sections"][0]["speaker_ids"] == [] and doc["sections"][0]["start_ms"] is None
    row["edited_text"] = "用户修改正文"
    doc = document(row)
    assert doc["_edited"] and doc["sections"][0]["speaker_ids"] == []


def test_progressive_planner_is_bounded_and_cannot_change_scope(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    engine = app.state.library.k.engine
    engine.settings = replace(engine.settings, chat_progressive_enabled=True)
    plans = []
    final = []

    async def planner(settings, kind, source, *, messages):
        if kind == "title":
            yield '{"title":"合同问答"}'
            return
        if kind == "research_plan":
            plans.append(source)
            if len(plans) == 1:
                yield json.dumps(
                    {"action": "search", "query": "条款修改", "scope": "other-account"}
                )
            elif len(plans) == 2:
                yield json.dumps({"action": "read", "source_ids": ["S1"], "before": 1, "after": 1})
            else:
                yield '{"action":"answer"}'
        else:
            final.append(messages)
            yield "顾问提到了报价[S1]。"

    engine.provider = planner
    with TestClient(app) as c:
        h, uid = login(c)
        b, other = login(c, "bob")
        rid = seed(store, uid, "合同咨询")
        attach_raw(store, rid)
        secret = seed(store, other, "绝不可见的条款修改机密")
        attach_raw(store, secret, [("绝不可见的机密报价", "0")])
        cid = conv(c, h, {"type": "global", "recording_ids": [rid]})["id"]
        ev = ask(c, h, cid, "谁说明合同价钱")
        done = next(v for k, v in ev if k == "done")
        assert done["coverage"]["search_rounds"] == 2 and done["coverage"]["read_rounds"] >= 1
        assert len(plans) == 3 and len(final) == 1
        assert "绝不可见" not in json.dumps(final, ensure_ascii=False)
        assert all(s["recording_id"] == rid for k, v in ev if k == "sources" for s in v["items"])
        assert all(s["status"] == "completed" for s in done["activity"])


def test_key_expiry_cross_owner_scope_and_empty_scope(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        b, other = login(c, "bob")
        other_rid = seed(store, other, "机密")
        key = c.post("/api/account/api-keys", json={"name": "limited"}, headers=h).json()
        kh = {"Authorization": "Bearer " + key["key"]}
        denied = c.post(
            "/api/knowledge/v1/scopes",
            json={"scope": {"type": "global", "recording_ids": [other_rid]}},
            headers=kh,
        )
        assert denied.status_code == 404 and other_rid not in denied.text
        empty = c.post("/api/knowledge/v1/scopes", json={}, headers=kh).json()
        assert empty["item_count"] == 0
        result = c.post(
            "/api/knowledge/v1/search",
            json={"scope_id": empty["scope_id"], "query": "机密"},
            headers=kh,
        )
        assert result.status_code == 200 and result.json()["items"] == []
        with store.connect() as db:
            row = db.execute("SELECT * FROM library_api_keys WHERE id=?", (key["id"],)).fetchone()
            assert row["token_hash"] != key["key"] and len(row["token_hash"]) == 64
            db.execute(
                "UPDATE library_api_keys SET expires_at=? WHERE id=?", (time.time() - 1, key["id"])
            )
        assert c.get("/api/knowledge/v1/capabilities", headers=kh).status_code == 401


def test_optional_key_expiry_permanent_and_revocable(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        for body in (
            {"name": "permanent default"},
            {"name": "permanent explicit", "expires_in_days": None},
        ):
            created = c.post("/api/account/api-keys", json=body, headers=h)
            assert created.status_code == 201
            key = created.json()
            assert key["expires_at"] is None
            kh = {"Authorization": "Bearer " + key["key"]}
            assert c.get("/api/knowledge/v1/capabilities", headers=kh).status_code == 200
            listed = c.get("/api/account/api-keys", headers=h).json()["items"]
            assert next(x for x in listed if x["id"] == key["id"])["expires_at"] is None
            assert c.delete("/api/account/api-keys/" + key["id"], headers=h).status_code == 200
            assert c.get("/api/knowledge/v1/capabilities", headers=kh).status_code == 401
        timed = c.post(
            "/api/account/api-keys", json={"name": "7 days", "expires_in_days": 7}, headers=h
        ).json()
        assert 6.99 * 86400 < timed["expires_at"] - time.time() <= 7 * 86400
