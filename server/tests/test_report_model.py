import asyncio
import json

from test_meeting_intelligence import SUMMARY, TITLE, prepare

from glean.core.config import Settings
from glean.meeting_intelligence import Intelligence


async def test_report_model_routes_calls_and_published_diagnostics_without_mutating_default(
    tmp_path,
):
    store, row = prepare(tmp_path)
    seen = []

    async def provider(settings, kind, source, *, messages):
        seen.append(settings.llm_model)
        yield json.dumps(TITLE if "标题与摘要" in messages[0]["content"] else SUMMARY)

    settings = Settings(
        llm_provider="openai", llm_model="general-model", llm_report_model="report-model"
    )
    engine = Intelligence(store, settings, provider)
    engine.schedule_many(row, ["title", "summary"])
    await asyncio.gather(*list(engine.tasks))
    assert seen == ["report-model", "report-model"]
    assert settings.llm_model == "general-model" and engine.settings is settings
    assert engine.fields(row["id"])["ai_update"]["state"] == "current"
    with store.connect() as db:
        assert {r[0] for r in db.execute("SELECT requested_model FROM meeting_outputs")} == {
            "report-model"
        }


async def test_unset_report_model_reuses_existing_model(tmp_path):
    store, row = prepare(tmp_path)
    seen = []

    async def provider(settings, kind, source, *, messages):
        seen.append(settings.llm_model)
        yield json.dumps(SUMMARY)

    engine = Intelligence(
        store, Settings(llm_provider="openai", llm_model="existing-model"), provider
    )
    engine.schedule(row, "summary")
    await asyncio.gather(*list(engine.tasks))
    assert seen == ["existing-model"]


def test_report_model_environment_is_optional_and_whitespace_is_empty(monkeypatch):
    # Do not depend on the developer's private .env.
    monkeypatch.setattr("glean.core.environment.load_project_env", lambda: None)
    monkeypatch.delenv("GLEAN_LLM_REPORT_MODEL", raising=False)
    assert Settings.from_env().llm_report_model is None
    monkeypatch.setenv("GLEAN_LLM_REPORT_MODEL", "candidate")
    assert Settings.from_env().llm_report_model == "candidate"
    monkeypatch.setenv("GLEAN_LLM_REPORT_MODEL", "  ")
    assert Settings.from_env().llm_report_model is None


async def test_report_preference_and_single_fallback(tmp_path, monkeypatch):
    from glean.core.domain import Problem

    monkeypatch.setattr("glean.core.environment.load_project_env", lambda: None)
    monkeypatch.setenv("GLEAN_LLM_PROVIDER", "openai")
    monkeypatch.setenv("GLEAN_LLM_REPORT_PREFERRED_MODEL", "openai/report-primary")
    monkeypatch.setenv("GLEAN_LLM_REPORT_MODEL", "report-primary")
    settings = Settings.from_env()
    first, backup = settings.llm_report_preferred_model, settings.llm_report_model
    assert first == "openai/report-primary"
    for scenario, expected, state in [
        ("success", [first], "ready"),
        ("broken", [first, backup], "ready"),
        ("invalid", [first, backup], "ready"),
        ("both", [first, backup], "failed"),
        ("cancel", [first], "failed"),
        ("input", [first], "failed"),
    ]:
        folder = tmp_path / scenario
        folder.mkdir()
        store, row = prepare(folder)
        seen = []

        async def provider(settings, kind, source, *, messages):
            seen.append(settings.llm_model)
            if scenario == "cancel":
                raise asyncio.CancelledError
            if scenario == "input":
                raise Problem("LLM_INPUT_LIMIT", "limit", 413)
            if scenario == "both" or (len(seen) == 1 and scenario == "broken"):
                yield "partial"
                raise Problem("LLM_INCOMPLETE", "broken", 502)
            yield "{}" if len(seen) == 1 and scenario == "invalid" else json.dumps(SUMMARY)

        engine = Intelligence(store, settings, provider)
        engine.schedule(row, "summary")
        await asyncio.gather(*list(engine.tasks), return_exceptions=True)
        assert seen == expected
        with store.connect() as db:
            job = db.execute(
                "SELECT state,requested_model,revision FROM meeting_outputs"
            ).fetchone()
            assert job["state"] == state
            if state == "ready":
                assert job["requested_model"] == seen[-1] and job["revision"] == 1
