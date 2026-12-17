import asyncio
from types import SimpleNamespace

import pytest

import deploy as deploy_module


class FakeScheduler:
    def __init__(self):
        self.jobs = []
        self.started = False
        self.stopped = False

    def add_job(self, function, **kwargs):
        self.jobs.append(SimpleNamespace(id=kwargs["id"], next_run_time=None))

    def start(self):
        self.started = True

    def get_jobs(self):
        return self.jobs

    def shutdown(self, wait=True):
        self.stopped = True


class ImmediateShutdownEvent:
    async def wait(self):
        return None

    def set(self):
        return None


def fake_settings(enable_scheduler):
    return SimpleNamespace(
        model_dump=lambda **kwargs: {},
        llm_configuration_error=None,
        ENABLE_APSCHEDULER=enable_scheduler,
        LLM_PROVIDER="gemini",
        CHALLENGE_CLASSIFIER_MODEL="gemini-test",
        IMAGE_CLASSIFIER_MODEL="gemini-test",
        SPATIAL_POINT_REASONER_MODEL="gemini-test",
        SPATIAL_PATH_REASONER_MODEL="gemini-test",
        BROWSER_BACKEND="camoufox",
        BROWSER_PROXY=None,
    )


def setup_deploy_test(monkeypatch, enabled):
    scheduler = FakeScheduler()
    monkeypatch.setattr(deploy_module, "settings", fake_settings(enabled))
    monkeypatch.setattr(deploy_module, "resolve_headless_mode", lambda: True)
    monkeypatch.setattr(deploy_module, "telegram_notifications_enabled", lambda: False)
    monkeypatch.setattr(deploy_module, "wxpush_notifications_enabled", lambda: False)
    monkeypatch.setattr(deploy_module, "AsyncIOScheduler", lambda: scheduler)
    monkeypatch.setattr(deploy_module.asyncio, "Event", ImmediateShutdownEvent)
    monkeypatch.setattr(deploy_module.signal, "signal", lambda *args: None)

    async def close_client():
        return None

    monkeypatch.setattr(deploy_module, "close_async_client", close_client)
    return scheduler


def test_scheduler_starts_even_when_initial_collection_fails(monkeypatch):
    scheduler = setup_deploy_test(monkeypatch, True)
    async def fail(**kwargs):
        raise RuntimeError("temporary Epic outage")
    monkeypatch.setattr(deploy_module, "_run_accounts", fail)
    asyncio.run(deploy_module.deploy())
    assert scheduler.started is True
    assert len(scheduler.jobs) == 2
    assert scheduler.stopped is True


def test_one_shot_deployment_still_raises_initial_collection_error(monkeypatch):
    setup_deploy_test(monkeypatch, False)
    error = RuntimeError("temporary Epic outage")
    async def fail(**kwargs):
        raise error
    monkeypatch.setattr(deploy_module, "_run_accounts", fail)
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(deploy_module.deploy())
    assert caught.value is error
