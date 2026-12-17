import asyncio
from types import SimpleNamespace

import services.epic_games_service as service
from extensions.hcaptcha_runtime import detach_agent_listener
from services.epic_games_service import EpicGames


def test_detach_agent_listener_removes_only_the_agent_response_handler():
    calls = []
    handler = lambda _response: None

    class Page:
        def remove_listener(self, event, callback):
            calls.append((event, callback))

    detach_agent_listener(Page(), SimpleNamespace(_task_handler=handler))

    assert calls == [("response", handler)]


def test_detach_agent_listener_is_safe_when_agent_has_no_handler():
    class Page:
        def remove_listener(self, *_args):
            raise AssertionError("no handler should be removed")

    detach_agent_listener(Page(), SimpleNamespace())


def test_checkout_wait_stops_and_cancels_solver_after_order_confirmation(monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def wait_forever(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def claimed(_page, _url, *, order_submitted):
        assert order_submitted is True
        return started.is_set()

    monkeypatch.setattr(service, "wait_for_challenge_signal", wait_forever)
    monkeypatch.setattr(service, "CAPTCHA_PROGRESS_POLL_INTERVAL", 0.001)

    game = object.__new__(EpicGames)
    game._is_claimed_state = claimed

    async def scenario():
        result = await game._wait_for_challenge_or_claim(
            object(),
            object(),
            "https://store.epicgames.com/en-US/p/example",
            context="checkout-test",
            timeout_seconds=30,
            order_submitted=True,
        )
        return result

    result = asyncio.run(scenario())

    assert result is None
    assert started.is_set()
    assert cancelled.is_set()
