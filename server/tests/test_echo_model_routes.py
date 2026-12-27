import asyncio
import time
from dataclasses import replace

import pytest
from test_echo_core import doc, provider

from glean.core.domain import Problem
from glean.echo.contracts import local_day
from glean.echo.model_routes import echo_models
from glean.echo.tracking import MATCH_PROMPT
from glean.echo.tracking_jobs import TrackingWorker
from glean.echo.worker import Worker

PRIMARY = "openai/report-primary"
BACKUP = "report-primary"


def prepare(echo):
    echo.config = replace(echo.config, llm_report_preferred_model=PRIMARY, llm_report_model=BACKUP)
    doc(echo)
    day = local_day(time.time())
    echo.queue("a", day, {"request_id": "AI自动化测试｜回响路由"})
    return day


@pytest.mark.parametrize("failure", ["none", "disconnect", "json", "schema", "timeout"])
def test_all_echo_stages_keep_only_successful_stream(echo, failure):
    day = prepare(echo)
    calls = []

    async def routed(settings, kind, source, *, messages):
        calls.append(settings.llm_model)
        if settings.llm_model == PRIMARY and failure != "none":
            if failure == "timeout":
                raise TimeoutError()
            yield "{}" if failure == "schema" else '{"partial":'
            if failure == "disconnect":
                raise Problem("LLM_INCOMPLETE", "incomplete", 502)
            return
        async for part in provider(settings, kind, source, messages=messages):
            yield part

    assert asyncio.run(Worker(echo, routed).once())
    assert echo.detail("a", day)["body"]["items"]
    assert calls == ([PRIMARY] if failure == "none" else [PRIMARY, BACKUP]) * 3
    with echo.store.connect() as db:
        assert db.execute("SELECT model FROM echo_revisions").fetchone()[0] == calls[-1]
    assert echo.config.llm_model == "fixture"
    assert echo_models(replace(echo.config, llm_report_preferred_model=BACKUP)) == (BACKUP,)


def test_both_unavailable_keep_durable_synthesis_retry(echo):
    day = prepare(echo)
    calls = []

    async def unavailable(settings, kind, source, *, messages):
        if "每日回响编辑" in messages[0]["content"]:
            calls.append(settings.llm_model)
            raise Problem("LLM_UNAVAILABLE", "busy", 503)
        async for part in provider(settings, kind, source, messages=messages):
            yield part

    assert asyncio.run(Worker(echo, unavailable).once())
    assert calls == [PRIMARY, BACKUP]
    assert echo.detail("a", day)["job"]["state"] == "retry_wait"


def test_tracking_invalid_shape_uses_backup(echo):
    with echo.store.connect() as db:
        db.execute(
            "INSERT INTO echo_settings(owner_id,tracking_enabled,updated_at) VALUES ('a',1,0)"
        )
    prepare(echo)
    assert asyncio.run(Worker(echo, provider).once())
    calls = []

    async def tracking(settings, *args, **kwargs):
        calls.append(settings.llm_model)
        yield "{}" if settings.llm_model == PRIMARY else '{"updates":[]}'

    worker = TrackingWorker(echo, tracking)
    payload = {"old_items": [], "today_echo": {"items": []}}
    result = asyncio.run(worker.pipeline.json_call(worker.claim(), MATCH_PROMPT, payload))
    assert result == {"updates": []}
    assert calls == [PRIMARY, BACKUP]
