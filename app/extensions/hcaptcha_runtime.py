# -*- coding: utf-8 -*-
"""Bounded hCaptcha runtime helpers shared by Epic login and checkout."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any

from hcaptcha_challenger.agent import AgentV
from hcaptcha_challenger.models import ChallengeSignal
from loguru import logger
from playwright.async_api import TimeoutError as PlaywrightTimeoutError


BUDGET_SLACK = 10.0


class LoginCaptchaBudget:
    """Bound CAPTCHA work across every stage of one Epic sign-in attempt."""

    def __init__(
        self, max_consecutive_failures: int = 3, max_total_rounds: int = 10
    ) -> None:
        if max_consecutive_failures < 1 or max_total_rounds < 1:
            raise ValueError("CAPTCHA budget limits must be positive")
        self.max_consecutive_failures = max_consecutive_failures
        self.max_total_rounds = max_total_rounds
        self.consecutive_failures = 0
        self.total_rounds = 0

    @property
    def can_attempt(self) -> bool:
        """Whether another challenge may be started under both limits."""
        return (
            self.consecutive_failures < self.max_consecutive_failures
            and self.total_rounds < self.max_total_rounds
        )

    @property
    def failure_limit_reached(self) -> bool:
        return self.consecutive_failures >= self.max_consecutive_failures

    def record(
        self, signal: ChallengeSignal | None, *, challenge_gone: bool = False
    ) -> str:
        """Record one solver round; a successful solve resets consecutive failures.

        A challenge that disappears before a result is obtained is neutral. It still
        consumes one total round so a repeatedly disappearing challenge cannot loop
        forever.
        """
        self.total_rounds += 1

        if signal is ChallengeSignal.SUCCESS:
            self.consecutive_failures = 0
            outcome = "solved"
        elif challenge_gone:
            outcome = "gone"
        else:
            self.consecutive_failures += 1
            outcome = "failed"

        logger.info(
            "Login hCaptcha round {}: {} | consecutive_failures={}/{} | total_limit={}",
            self.total_rounds,
            outcome,
            self.consecutive_failures,
            self.max_consecutive_failures,
            self.max_total_rounds,
        )
        return outcome

    def reset_for_new_page(self) -> None:
        """Reset consecutive failures after a fresh sign-in page, retaining total rounds."""
        self.consecutive_failures = 0


def enable_thinking(models) -> list[str]:
    """Enable HIGH thinking for Gemini 3.x models missing from hcaptcha-challenger's list."""
    from hcaptcha_challenger.models import THINKING_LEVEL_MODELS

    added: list[str] = []
    for model in models:
        if (
            isinstance(model, str)
            and model.startswith("gemini-3")
            and model not in THINKING_LEVEL_MODELS
        ):
            THINKING_LEVEL_MODELS.append(model)
            added.append(model)

    if added:
        logger.debug("Gemini HIGH thinking enabled for: {}", ", ".join(added))
    return added


def reset_solver_queues(agent: Any) -> int:
    """Discard stale solver responses and retain only the newest challenge payload."""
    dropped = 0
    responses = getattr(agent, "_captcha_response_queue", None)
    if isinstance(responses, asyncio.Queue):
        while not responses.empty():
            try:
                responses.get_nowait()
            except asyncio.QueueEmpty:
                break
            dropped += 1

    payloads = getattr(agent, "_captcha_payload_queue", None)
    if isinstance(payloads, asyncio.Queue):
        while payloads.qsize() > 1:
            try:
                payloads.get_nowait()
            except asyncio.QueueEmpty:
                break
            dropped += 1

    return dropped


def prepare_challenge_agent(
    agent: AgentV, timeout_seconds: float = 15.0
) -> AgentV:
    """Retry challenge-frame lookup while hCaptcha replaces or recreates its iframe."""
    robotic_arm = agent.robotic_arm
    find_frame = robotic_arm.get_challenge_frame_locator

    async def ready_frame():
        deadline = time.monotonic() + max(0.0, timeout_seconds)
        while time.monotonic() < deadline:
            try:
                frame = await find_frame()
            except PlaywrightTimeoutError:
                frame = None
            if frame is not None:
                return frame
            await agent.page.wait_for_timeout(200)

        raise PlaywrightTimeoutError(
            f"hCaptcha challenge frame did not become ready within {timeout_seconds:g}s"
        )

    robotic_arm.get_challenge_frame_locator = ready_frame
    return agent


def create_challenge_agent(page, agent_config) -> AgentV:
    """Create a solver with the project's model settings and iframe-readiness guard."""
    enable_thinking(
        getattr(agent_config, name, None)
        for name in (
            "CHALLENGE_CLASSIFIER_MODEL",
            "IMAGE_CLASSIFIER_MODEL",
            "SPATIAL_POINT_REASONER_MODEL",
            "SPATIAL_PATH_REASONER_MODEL",
        )
    )
    return prepare_challenge_agent(AgentV(page=page, agent_config=agent_config))


async def wait_for_challenge_signal(
    agent: AgentV, *, context: str, timeout_seconds: float
) -> ChallengeSignal:
    dropped = reset_solver_queues(agent)
    if dropped:
        logger.debug(
            "Discarded {} stale hCaptcha solver item(s) before challenge wait | context={}",
            dropped,
            context,
        )

    try:
        signal = await asyncio.wait_for(agent.wait_for_challenge(), timeout=timeout_seconds)
    except Exception as err:
        logger.warning(
            "hCaptcha challenge wait failed | context={} | timeout={}s | err={!r}",
            context,
            timeout_seconds,
            err,
        )
        raise

    logger.info("hCaptcha challenge result | context={} | signal={}", context, signal.value)
    return signal



async def wait_for_challenge_signal_or_progress(
    agent: AgentV,
    *,
    context: str,
    timeout_seconds: float,
    progressed: Callable[[], Awaitable[bool]],
    challenge_visible: Callable[[], Awaitable[bool]],
    poll_interval_seconds: float = 0.25,
    stable_gone_seconds: float = 4.0,
) -> ChallengeSignal | None:
    """Stop the login solver when Epic advances or the challenge stays hidden.

    A temporarily hidden iframe is not enough to cancel the solver: it must
    remain hidden for stable_gone_seconds. Returning None means Epic progressed
    or the challenge disappeared before the solver returned a result.
    """
    task = asyncio.create_task(
        wait_for_challenge_signal(
            agent, context=context, timeout_seconds=timeout_seconds
        )
    )
    hidden_since: float | None = None
    cancellation_reason: str | None = None

    try:
        while not task.done():
            if await progressed():
                cancellation_reason = "epic_login_progressed"
                break

            if await challenge_visible():
                hidden_since = None
            else:
                now = time.monotonic()
                if hidden_since is None:
                    hidden_since = now
                elif now - hidden_since >= stable_gone_seconds:
                    cancellation_reason = "challenge_stably_hidden"
                    break

            await asyncio.sleep(max(0.01, poll_interval_seconds))

        if task.done():
            return await task

        logger.info(
            "Canceling stale login CAPTCHA solver | context={} | reason={}",
            context,
            cancellation_reason,
        )
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return None
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def detach_agent_listener(page, agent) -> None:
    """Remove the response listener registered by an AgentV instance."""
    handler = getattr(agent, "_task_handler", None)
    if handler is None:
        return
    with suppress(Exception):
        page.remove_listener("response", handler)
