import json

from fastapi.testclient import TestClient
from test_knowledge_chat import login, seed, setup


def fixture(store, uid):
    rid = seed(store, uid, "合成原稿")
    turns = [
        {
            "id": str(i),
            "speaker_id": sid,
            "text": "相同合成句。",
            "definite": True,
            "start_ms": i * 1000,
            "end_ms": i * 1000 + 900,
        }
        for i, sid in enumerate(["0", "0", "1"])
    ]
    raw = {
        "version": 1,
        "is_final": True,
        "text": "相同合成句。" * 3,
        "utterances": turns,
        "raw_result": {"utterances": turns},
    }
    with store.connect() as db:
        db.execute(
            "UPDATE recordings SET status='completed',version=1,latest_result=? WHERE id=?",
            (json.dumps(raw), rid),
        )
    return rid, raw


def test_group_atomic_merge_preserves_split_and_native_and_idempotent(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid, raw = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        initial = c.get(url + "/speakers", headers=h).json()
        keys = [u["utterance_id"] for u in initial["utterances"]]
        split = c.patch(
            url + "/utterances/" + keys[0] + "/speaker",
            json={
                "new_display_name": "小李",
                "client_change_id": "split",
                "expected_mapping_revision": 0,
            },
            headers=h,
        ).json()
        local = split["utterances"][0]["speaker_id"]
        renamed = c.patch(
            url + "/speakers/1",
            json={"display_name": "王工", "expected_mapping_revision": 1},
            headers=h,
        )
        assert renamed.status_code == 200
        body = {"display_name": " 王工 ", "expected_mapping_revision": 2}
        response = c.patch(url + "/speakers/0/assignment", json=body, headers=h)
        assert response.status_code == 200
        merged = response.json()
        assert [u["speaker_id"] for u in merged["utterances"]] == [local, "1", "1"] and [
            u["vendor_speaker_id"] for u in merged["utterances"]
        ] == ["0", "0", "1"]
        assert (
            merged["mapping_revision"] == 3
            and merged["assignment_revision"] == 2
            and merged["minutes_update_required"]
        )
        assert [u["utterance_id"] for u in merged["utterances"]] == keys
        assert len(merged["participants"]) == 2 and len(merged["speakers"]) == 3
        retry = c.patch(url + "/speakers/0/assignment", json=body, headers=h).json()
        assert retry["mapping_revision"] == 3
        assert c.get(url, headers=h).json()["latest_result"] == raw and calls == []


def test_name_reuse_nfc_and_unmatched_group_only_renames(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid, _ = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        key = c.get(url + "/speakers", headers=h).json()["utterances"][0]["utterance_id"]
        c.patch(
            url + "/speakers/1",
            json={"display_name": "É", "expected_mapping_revision": 0},
            headers=h,
        ).raise_for_status()
        body = {
            "new_display_name": " E\u0301 ",
            "client_change_id": "reuse",
            "expected_mapping_revision": 1,
        }
        reused = c.patch(url + "/utterances/" + key + "/speaker", json=body, headers=h).json()
        assert reused["utterances"][0]["speaker_id"] == "1" and len(reused["speakers"]) == 2
        assert (
            c.patch(url + "/utterances/" + key + "/speaker", json=body, headers=h).json()[
                "mapping_revision"
            ]
            == 2
        )
        renamed = c.patch(
            url + "/speakers/1/assignment",
            json={"display_name": "新姓名", "expected_mapping_revision": 2},
            headers=h,
        ).json()
        assert (
            len(renamed["speakers"]) == 2
            and renamed["mapping_revision"] == 3
            and renamed["assignment_revision"] == 1
        )
        assert (
            renamed["utterances"][0]["display_name"] == "新姓名"
            and renamed["utterances"][2]["display_name"] == "新姓名"
            and calls == []
        )


def test_ambiguous_names_cas_owner_zero_and_final_guards(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        other, _ = login(c, "bob")
        rid, _ = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        initial = c.get(url + "/speakers", headers=h).json()
        key = initial["utterances"][0]["utterance_id"]
        no_op = c.patch(
            url + "/speakers/0/assignment",
            json={"display_name": "说话人0", "expected_mapping_revision": 0},
            headers=h,
        ).json()
        assert no_op["mapping_revision"] == 0
        assert (
            c.patch(
                url + "/speakers/0/assignment",
                json={"display_name": "其他", "expected_mapping_revision": 0},
                headers=other,
            ).status_code
            == 404
        )
        assert (
            c.patch(
                url + "/speakers/99/assignment",
                json={"display_name": "其他", "expected_mapping_revision": 0},
                headers=h,
            ).status_code
            == 404
        )
        for sid in ["0", "1"]:
            c.patch(
                url + "/speakers/" + sid, json={"display_name": "同名"}, headers=h
            ).raise_for_status()
        for path, body in [
            ("/speakers/0/assignment", {"display_name": "同名", "expected_mapping_revision": 2}),
            (
                "/utterances/" + key + "/speaker",
                {
                    "new_display_name": "同名",
                    "client_change_id": "ambiguous",
                    "expected_mapping_revision": 2,
                },
            ),
        ]:
            response = c.patch(url + path, json=body, headers=h)
            assert (
                response.status_code == 409
                and response.json()["error"]["code"] == "speaker_name_ambiguous"
            )
        assert c.get(url + "/speakers", headers=h).json()["mapping_revision"] == 2
        response = c.patch(
            url + "/speakers/0/assignment",
            json={"display_name": "新名", "expected_mapping_revision": 0},
            headers=h,
        )
        assert (
            response.status_code == 409
            and response.json()["error"]["code"] == "speaker_mapping_conflict"
        )
        with store.connect() as db:
            db.execute("UPDATE recordings SET status='streaming' WHERE id=?", (rid,))
        assert (
            c.patch(
                url + "/speakers/0/assignment",
                json={"display_name": "新名", "expected_mapping_revision": 2},
                headers=h,
            ).json()["error"]["code"]
            == "final_required"
            and calls == []
        )


def test_explicit_group_target_disambiguates_names_but_forbids_mixed_body(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid, _ = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        for sid in ["0", "1"]:
            c.patch(
                url + "/speakers/" + sid, json={"display_name": "同名"}, headers=h
            ).raise_for_status()
        path = url + "/speakers/0/assignment"
        body = {"speaker_id": "1", "expected_mapping_revision": 2}
        assert c.patch(path, json={**body, "display_name": None}, headers=h).status_code == 422
        assert (
            c.patch(path, json={**body, "speaker_id": "nonexistent"}, headers=h).status_code == 404
        )
        result = c.patch(path, json=body, headers=h)
        assert result.status_code == 200
        value = result.json()
        assert (
            all(u["speaker_id"] == "1" for u in value["utterances"])
            and value["mapping_revision"] == 3
            and len(value["participants"]) == 1
        )
        assert c.patch(path, json=body, headers=h).json()["mapping_revision"] == 3 and calls == []


def test_restore_group_does_not_reverse_merge_single_turn_restores_own_vendor(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid, raw = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        first = c.get(url + "/speakers", headers=h).json()
        key = first["utterances"][0]["utterance_id"]
        assert (
            first["speakers"][0]["default_display_name"] == "说话人0"
            and first["utterances"][0]["can_restore_original"]
        )
        c.patch(url + "/speakers/1", json={"display_name": "王工"}, headers=h).raise_for_status()
        merged = c.patch(
            url + "/speakers/0/assignment",
            json={"speaker_id": "1", "expected_mapping_revision": 1},
            headers=h,
        ).json()
        restored = c.patch(
            url + "/speakers/1/assignment",
            json={"restore": True, "expected_mapping_revision": 2},
            headers=h,
        ).json()
        assert (
            all(u["speaker_id"] == "1" for u in restored["utterances"])
            and restored["assignment_revision"] == merged["assignment_revision"]
        )
        assert (
            next(s for s in restored["speakers"] if s["speaker_id"] == "1")["custom_name"] is None
        )
        one = c.patch(
            url + "/utterances/" + key + "/speaker",
            json={"speaker_id": None, "expected_mapping_revision": 3},
            headers=h,
        ).json()
        assert [u["speaker_id"] for u in one["utterances"]] == ["0", "1", "1"]
        assert c.get(url, headers=h).json()["latest_result"] == raw and calls == []


def test_restore_local_group_and_unknown_vendor_is_explicitly_unavailable(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid, _ = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        with store.connect() as db:
            raw = json.loads(
                db.execute("SELECT latest_result FROM recordings WHERE id=?", (rid,)).fetchone()[0]
            )
            raw["utterances"][0]["speaker_id"] = None
            raw["raw_result"]["utterances"][0]["speaker_id"] = None
            db.execute("UPDATE recordings SET latest_result=? WHERE id=?", (json.dumps(raw), rid))
        value = c.get(url + "/speakers", headers=h).json()
        turn = value["utterances"][0]
        assert not turn["can_restore_original"] and turn["vendor_display_name"] is None
        created = c.patch(
            url + "/utterances/" + turn["utterance_id"] + "/speaker",
            json={
                "new_display_name": "小李",
                "client_change_id": "unknown-vendor",
                "expected_mapping_revision": 0,
            },
            headers=h,
        ).json()
        local = created["utterances"][0]["speaker_id"]
        catalog = next(s for s in created["speakers"] if s["speaker_id"] == local)
        assert not catalog["can_restore_original"] and catalog["default_display_name"] is None
        for path, body in [
            (
                "/speakers/" + local + "/assignment",
                {"restore": True, "expected_mapping_revision": 1},
            ),
            (
                "/utterances/" + turn["utterance_id"] + "/speaker",
                {"speaker_id": None, "expected_mapping_revision": 1},
            ),
        ]:
            response = c.patch(url + path, json=body, headers=h)
            assert (
                response.status_code == 409
                and response.json()["error"]["code"] == "original_speaker_unavailable"
            )
        assert c.get(url + "/speakers", headers=h).json()["mapping_revision"] == 1 and calls == []


def test_normalization_happens_before_name_length_validation(tmp_path, monkeypatch):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid, _ = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        name = "E\u0301" * 32
        changed = c.patch(
            url + "/speakers/1/assignment",
            json={"display_name": " " + name + " ", "expected_mapping_revision": 0},
            headers=h,
        )
        assert changed.status_code == 200
        key = changed.json()["utterances"][0]["utterance_id"]
        value = c.patch(
            url + "/utterances/" + key + "/speaker",
            json={
                "new_display_name": name,
                "client_change_id": "nfc32",
                "expected_mapping_revision": 1,
            },
            headers=h,
        )
        assert (
            value.status_code == 200
            and value.json()["utterances"][0]["speaker_id"] == "1"
            and len(value.json()["speakers"]) == 2
            and calls == []
        )


def test_whole_identity_typo_correction_never_creates_identity_or_moves_split_turns(
    tmp_path, monkeypatch
):
    store, auth, app, calls = setup(tmp_path, monkeypatch)
    with TestClient(app) as c:
        h, uid = login(c)
        rid, raw = fixture(store, uid)
        url = "/api/asr/recordings/" + rid
        key = c.get(url + "/speakers", headers=h).json()["utterances"][0]["utterance_id"]
        split = c.patch(
            url + "/utterances/" + key + "/speaker",
            json={
                "new_display_name": "小李",
                "client_change_id": "before-typo",
                "expected_mapping_revision": 0,
            },
            headers=h,
        ).json()
        ids = [u["speaker_id"] for u in split["utterances"]]
        for revision, name in [(1, "小王"), (2, "小汪")]:
            result = c.patch(
                url + "/speakers/0/assignment",
                json={"display_name": name, "expected_mapping_revision": revision},
                headers=h,
            ).json()
            assert (
                len(result["speakers"]) == 3
                and [u["speaker_id"] for u in result["utterances"]] == ids
                and result["assignment_revision"] == 1
            )
            assert (
                result["utterances"][0]["display_name"] == "小李"
                and result["utterances"][1]["display_name"] == name
            )
        assert c.get(url, headers=h).json()["latest_result"] == raw and calls == []
