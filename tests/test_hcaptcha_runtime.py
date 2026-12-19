import asyncio

import pytest
from hcaptcha_challenger.models import ChallengeSignal
from types import SimpleNamespace

import services.epic_games_service as service
import extensions.hcaptcha_runtime as hcaptcha_runtime
from extensions.hcaptcha_runtime import (
    LoginCaptchaBudget,
    detach_agent_listener,
    enable_thinking,
    prepare_challenge_agent,
    reset_solver_queues,
    wait_for_challenge_signal_or_progress,
)
from services.epic_games_service import EpicGames


def test_detach_agent_listener_removes_only_the_agent_response_handler():
    calls = []
    def handler(_response):
        return None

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


def test_login_captcha_budget_resets_failures_after_success():
    budget = LoginCaptchaBudget()

    assert budget.record(ChallengeSignal.FAILURE) == "failed"
    assert budget.record(ChallengeSignal.FAILURE) == "failed"
    assert budget.consecutive_failures == 2

    assert budget.record(ChallengeSignal.SUCCESS) == "solved"
    assert budget.consecutive_failures == 0
    assert budget.total_rounds == 3
    assert budget.can_attempt


def test_login_captcha_budget_treats_vanished_challenge_as_neutral():
    budget = LoginCaptchaBudget()

    assert budget.record(ChallengeSignal.FAILURE, challenge_gone=True) == "gone"
    assert budget.consecutive_failures == 0
    assert budget.total_rounds == 1


def test_login_captcha_budget_resets_failures_but_keeps_total_on_new_page():
    budget = LoginCaptchaBudget()
    budget.record(ChallengeSignal.FAILURE)
    budget.reset_for_new_page()

    assert budget.consecutive_failures == 0
    assert budget.total_rounds == 1

    for _ in range(budget.max_total_rounds - budget.total_rounds):
        budget.record(ChallengeSignal.SUCCESS)

    assert budget.total_rounds == budget.max_total_rounds
    assert not budget.can_attempt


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



def test_reset_solver_queues_discards_stale_responses_and_keeps_newest_payload():
    agent = SimpleNamespace(
        _captcha_response_queue=asyncio.Queue(),
        _captcha_payload_queue=asyncio.Queue(),
    )
    agent._captcha_response_queue.put_nowait("stale-pass")
    agent._captcha_response_queue.put_nowait("stale-failure")
    for payload in ("old", "older", "newest"):
        agent._captcha_payload_queue.put_nowait(payload)

    assert reset_solver_queues(agent) == 4
    assert agent._captcha_response_queue.empty()
    assert agent._captcha_payload_queue.get_nowait() == "newest"
    assert agent._captcha_payload_queue.empty()


def test_prepare_challenge_agent_retries_until_replacement_frame_is_ready():
    calls = []
    replacement_frame = object()

    class Page:
        async def wait_for_timeout(self, _milliseconds):
            return None

    class RoboticArm:
        async def get_challenge_frame_locator(self):
            calls.append(len(calls) + 1)
            return replacement_frame if len(calls) == 2 else None

    agent = SimpleNamespace(page=Page(), robotic_arm=RoboticArm())
    assert prepare_challenge_agent(agent, timeout_seconds=1) is agent

    frame = asyncio.run(agent.robotic_arm.get_challenge_frame_locator())

    assert frame is replacement_frame
    assert len(calls) == 2


def test_prepare_challenge_agent_fails_after_bounded_frame_wait():
    class Page:
        async def wait_for_timeout(self, _milliseconds):
            return None

    class RoboticArm:
        async def get_challenge_frame_locator(self):
            return None

    agent = SimpleNamespace(page=Page(), robotic_arm=RoboticArm())
    prepare_challenge_agent(agent, timeout_seconds=0)

    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    with pytest.raises(PlaywrightTimeoutError, match="challenge frame did not become ready"):
        asyncio.run(agent.robotic_arm.get_challenge_frame_locator())


def test_enable_thinking_registers_unknown_gemini_three_models_idempotently():
    from hcaptcha_challenger.models import THINKING_LEVEL_MODELS

    original = list(THINKING_LEVEL_MODELS)
    model = "gemini-3.8-flash"
    try:
        added = enable_thinking([model, "gemini-2.5-flash", None])
        assert added == ([model] if model not in original else [])
        assert enable_thinking([model]) == []
        assert model in THINKING_LEVEL_MODELS
    finally:
        THINKING_LEVEL_MODELS[:] = original



def test_login_captcha_wait_cancels_solver_when_epic_reports_progress(monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def wait_forever(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def progressed():
        await started.wait()
        return True

    async def challenge_visible():
        return True

    monkeypatch.setattr(hcaptcha_runtime, "wait_for_challenge_signal", wait_forever)

    result = asyncio.run(
        wait_for_challenge_signal_or_progress(
            object(),
            context="login-progress-test",
            timeout_seconds=30,
            progressed=progressed,
            challenge_visible=challenge_visible,
            poll_interval_seconds=0.001,
        )
    )

    assert result is None
    assert started.is_set()
    assert cancelled.is_set()


def test_login_captcha_wait_cancels_after_challenge_is_stably_hidden(monkeypatch):
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def wait_forever(*_args, **_kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def progressed():
        return False

    async def challenge_visible():
        return False

    monkeypatch.setattr(hcaptcha_runtime, "wait_for_challenge_signal", wait_forever)

    result = asyncio.run(
        wait_for_challenge_signal_or_progress(
            object(),
            context="hidden-challenge-test",
            timeout_seconds=30,
            progressed=progressed,
            challenge_visible=challenge_visible,
            poll_interval_seconds=0.001,
            stable_gone_seconds=0.005,
        )
    )

    assert result is None
    assert started.is_set()
    assert cancelled.is_set()


def test_login_captcha_wait_does_not_cancel_on_transient_iframe_blink(monkeypatch):
    cancelled = asyncio.Event()
    solved = asyncio.Event()
    visibility_checks = 0

    async def solve_after_iframe_returns(*_args, **_kwargs):
        try:
            await solved.wait()
            return ChallengeSignal.SUCCESS
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def progressed():
        return False

    async def challenge_visible():
        nonlocal visibility_checks
        visibility_checks += 1
        if visibility_checks == 1:
            return False
        solved.set()
        return True

    monkeypatch.setattr(
        hcaptcha_runtime, "wait_for_challenge_signal", solve_after_iframe_returns
    )

    result = asyncio.run(
        wait_for_challenge_signal_or_progress(
            object(),
            context="iframe-blink-test",
            timeout_seconds=30,
            progressed=progressed,
            challenge_visible=challenge_visible,
            poll_interval_seconds=0.001,
            stable_gone_seconds=0.02,
        )
    )

    assert result is ChallengeSignal.SUCCESS
    assert visibility_checks >= 2
    assert not cancelled.is_set()
