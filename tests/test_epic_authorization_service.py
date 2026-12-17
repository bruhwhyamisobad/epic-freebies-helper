import asyncio
import io

import pytest
from hcaptcha_challenger.models import ChallengeSignal
from loguru import logger

from services import epic_authorization_service as auth_module
from services.epic_authorization_service import (
    EpicAuthorization,
    EpicLoginRefreshRequiredError,
)


class FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector

    @property
    def first(self):
        return self

    async def is_visible(self):
        if self.selector == "#password":
            return self.page.password_visible
        if self.selector == "#email":
            return self.page.email_visible
        if self.selector == "#continue":
            return self.page.continue_visible
        if self.selector == "#form-error-message":
            return bool(self.page.error_message)
        return False

    async def inner_text(self, timeout=None):
        if self.selector == "#form-error-message":
            return self.page.error_message
        return ""

    async def click(self, timeout=None):
        self.page.continue_clicks += 1
        if self.page.password_on_continue:
            self.page.password_visible = True


class FakePage:
    def __init__(
        self,
        *,
        password_visible=False,
        email_visible=False,
        continue_visible=False,
        password_on_continue=False,
        error_message="",
    ):
        self.password_visible = password_visible
        self.email_visible = email_visible
        self.continue_visible = continue_visible
        self.password_on_continue = password_on_continue
        self.error_message = error_message
        self.continue_clicks = 0
        self.frames = []

    def locator(self, selector):
        return FakeLocator(self, selector)

    async def wait_for_timeout(self, milliseconds):
        return None


def test_email_step_hcaptcha_is_solved_before_waiting_for_password(monkeypatch):
    page = FakePage()
    authorization = EpicAuthorization(page)
    challenge_contexts = []

    async def captcha_is_visible():
        return True

    async def solve_email_challenge(agent, *, context, timeout_seconds):
        challenge_contexts.append(context)
        page.password_visible = True
        return ChallengeSignal.SUCCESS

    monkeypatch.setattr(authorization, "_has_visible_hcaptcha", captcha_is_visible)
    monkeypatch.setattr(auth_module, "wait_for_challenge_signal", solve_email_challenge)

    asyncio.run(authorization._wait_for_password_or_challenge(object(), timeout_seconds=2))

    assert challenge_contexts == ["login_after_email:1"]
    assert page.password_visible is True


def test_email_form_is_resubmitted_after_captcha_clears(monkeypatch):
    page = FakePage(email_visible=True, continue_visible=True, password_on_continue=True)
    authorization = EpicAuthorization(page)

    visibility_checks = 0

    async def captcha_is_visible():
        nonlocal visibility_checks
        visibility_checks += 1
        return visibility_checks == 1

    async def solve_email_challenge(agent, *, context, timeout_seconds):
        return ChallengeSignal.SUCCESS

    monkeypatch.setattr(authorization, "_has_visible_hcaptcha", captcha_is_visible)
    monkeypatch.setattr(auth_module, "wait_for_challenge_signal", solve_email_challenge)

    asyncio.run(authorization._wait_for_password_or_challenge(object(), timeout_seconds=2))

    assert page.continue_clicks == 1
    assert page.password_visible is True


def test_stale_epic_captcha_banner_requests_a_fresh_login_page():
    page = FakePage(error_message="Incorrect response. Please refresh the page.")
    authorization = EpicAuthorization(page)

    with pytest.raises(EpicLoginRefreshRequiredError, match="refresh the page"):
        asyncio.run(authorization._wait_for_password_or_challenge(object(), timeout_seconds=2))


def test_login_api_errors_log_only_the_error_code():
    private_email = "private-account@example.test"
    private_detail = "private-account-session-detail"
    captured = io.StringIO()
    sink_id = logger.add(captured, level="ERROR", format="{message}")

    class Request:
        method = "POST"
        url = "https://www.epicgames.com/id/api/login"

    class Response:
        request = Request()
        url = Request.url

        async def json(self):
            return {
                "errorCode": "errors.com.epicgames.accountportal.invalid_credentials",
                "email": private_email,
                "accountId": private_detail,
            }

    try:
        authorization = EpicAuthorization(page=None)
        asyncio.run(authorization._on_response_anything(Response()))
    finally:
        logger.remove(sink_id)

    output = captured.getvalue()
    assert "errors.com.epicgames.accountportal.invalid_credentials" in output
    assert private_email not in output
    assert private_detail not in output
