import asyncio
from types import SimpleNamespace

import pytest

import deploy as deploy_module


def test_collection_timeout_aborts_hung_account(monkeypatch):
    cancelled = []

    async def hang(**_kwargs):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.append(True)

    monkeypatch.setattr(
        deploy_module,
        "settings",
        SimpleNamespace(TASK_TIMEOUT_SECONDS=0.01),
    )
    monkeypatch.setattr(deploy_module, "execute_browser_tasks", hang)

    with pytest.raises(TimeoutError, match="TASK_TIMEOUT_SECONDS=0.01s"):
        asyncio.run(
            deploy_module._execute_browser_tasks_with_timeout(
                headless=True, account_label="masked@example.test"
            )
        )

    assert cancelled == [True]


def test_collection_timeout_can_be_disabled(monkeypatch):
    calls = []

    async def complete(**kwargs):
        calls.append(kwargs)
        return "completed"

    monkeypatch.setattr(
        deploy_module,
        "settings",
        SimpleNamespace(TASK_TIMEOUT_SECONDS=0),
    )
    monkeypatch.setattr(deploy_module, "execute_browser_tasks", complete)

    result = asyncio.run(
        deploy_module._execute_browser_tasks_with_timeout(
            headless=False, collect_summary=True
        )
    )

    assert result == "completed"
    assert calls == [{"headless": False, "collect_summary": True}]
