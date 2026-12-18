# -*- coding: utf-8 -*-
"""Bounded hCaptcha runtime helpers shared by Epic login and checkout."""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from typing import Any

from hcaptcha_challenger.agent import AgentV
from hcaptcha_challenger.models import ChallengeSignal
from loguru import logger
from playwright.async_api import TimeoutError as PlaywrightTimeoutError


BUDGET_SLACK = 10.0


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


def detach_agent_listener(page, agent) -> None:
    """Remove the response listener registered by an AgentV instance."""
    handler = getattr(agent, "_task_handler", None)
    if handler is None:
        return
    with suppress(Exception):
        page.remove_listener("response", handler)
