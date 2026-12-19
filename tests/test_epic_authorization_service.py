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

    async def count(self):
        return 1

    def nth(self, index):
        assert index == 0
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

    async def evaluate(self, expression, editable=False, timeout=None):
        visible = await self.is_visible()
        if editable:
            if self.selector == "#email" and self.page.email_readonly:
                return False
            if self.selector == "#password" and self.page.password_readonly:
                return False
        return visible

    async def inner_text(self, timeout=None):
        if self.selector == "#form-error-message":
            return self.page.error_message
        return ""

    async def fill(self, value, timeout=None):
        self.page.filled[self.selector] = value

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
        url="https://www.epicgames.com/id/login/mfa?lang=en-US",
    ):
        self.url = url
        self.email_readonly = False
        self.password_readonly = False
        self.password_visible = password_visible
        self.email_visible = email_visible
        self.continue_visible = continue_visible
        self.password_on_continue = password_on_continue
        self.error_message = error_message
        self.continue_clicks = 0
        self.filled = {}
        self.frames = []

    async def goto(self, url, wait_until=None):
        self.url = url

    def locator(self, selector):
        return FakeLocator(self, selector)

    async def wait_for_timeout(self, milliseconds):
        return None


def _patch_challenge_wait(monkeypatch, waiter):
    async def wait_with_progress(
        agent,
        *,
        context,
        timeout_seconds,
        progressed,
        challenge_visible,
    ):
        return await waiter(agent, context=context, timeout_seconds=timeout_seconds)

    monkeypatch.setattr(
        auth_module, "wait_for_challenge_signal_or_progress", wait_with_progress
    )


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
    _patch_challenge_wait(monkeypatch, solve_email_challenge)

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
    _patch_challenge_wait(monkeypatch, solve_email_challenge)

    asyncio.run(authorization._wait_for_password_or_challenge(object(), timeout_seconds=2))

    assert page.continue_clicks == 1
    assert page.password_visible is True


def test_stale_epic_captcha_banner_requests_a_fresh_login_page():
    page = FakePage(error_message="Incorrect response. Please refresh the page.")
    authorization = EpicAuthorization(page)

    with pytest.raises(EpicLoginRefreshRequiredError, match="refresh the page"):
        asyncio.run(authorization._wait_for_password_or_challenge(object(), timeout_seconds=2))


def test_login_captcha_budget_is_shared_and_success_resets_consecutive_failures(monkeypatch):
    page = FakePage(url="https://www.epicgames.com/id/login?lang=en-US")
    authorization = EpicAuthorization(page)
    signals = [
        ChallengeSignal.FAILURE,
        ChallengeSignal.FAILURE,
        ChallengeSignal.SUCCESS,
        ChallengeSignal.FAILURE,
        ChallengeSignal.FAILURE,
        ChallengeSignal.SUCCESS,
    ]

    async def captcha_is_visible():
        return True

    async def solve_challenge(agent, *, context, timeout_seconds):
        signal = signals.pop(0)
        if not signals:
            authorization._is_login_success_signal.put_nowait({"accountId": "test"})
        return signal

    monkeypatch.setattr(authorization, "_has_visible_hcaptcha", captcha_is_visible)
    _patch_challenge_wait(monkeypatch, solve_challenge)

    asyncio.run(
        authorization._await_login_outcome(
            "https://www.epicgames.com/id/login?lang=en-US",
            object(),
            timeout_seconds=5,
        )
    )

    assert authorization._login_captcha_budget.total_rounds == 6
    assert authorization._login_captcha_budget.consecutive_failures == 0
    assert authorization._login_captcha_budget.can_attempt


def test_login_captcha_budget_stops_after_three_consecutive_failures(monkeypatch):
    page = FakePage(url="https://www.epicgames.com/id/login?lang=en-US")
    authorization = EpicAuthorization(page)
    attempts = 0

    async def captcha_is_visible():
        return True

    async def fail_challenge(agent, *, context, timeout_seconds):
        nonlocal attempts
        attempts += 1
        return ChallengeSignal.FAILURE

    monkeypatch.setattr(authorization, "_has_visible_hcaptcha", captcha_is_visible)
    _patch_challenge_wait(monkeypatch, fail_challenge)

    with pytest.raises(auth_module.PlaywrightTimeoutError, match="3 consecutive unsuccessful"):
        asyncio.run(
            authorization._await_login_outcome(
                "https://www.epicgames.com/id/login?lang=en-US",
                object(),
                timeout_seconds=5,
            )
        )

    assert attempts == 3
    assert authorization._login_captcha_budget.total_rounds == 3
    assert authorization._login_captcha_budget.consecutive_failures == 3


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



def test_accepted_totp_redirect_to_session_invalidated_page_finishes_login(monkeypatch):
    page = FakePage(url="https://www.epicgames.com/account/personal?lang=en-US&sessionInvalidated=true")
    authorization = EpicAuthorization(page)
    authorization._totp_attempts = 1
    authorization._mfa_code_submitted_at = auth_module.time.monotonic() - 3

    async def no_security_check():
        return False

    monkeypatch.setattr(authorization, "_has_visible_hcaptcha", no_security_check)

    asyncio.run(
        authorization._await_login_outcome(
            "https://www.epicgames.com/account/personal?lang=en-US&sessionInvalidated=true",
            object(),
            timeout_seconds=5,
        )
    )



def test_readonly_email_with_visible_password_uses_password_step(monkeypatch):
    from pydantic import SecretStr

    page = FakePage(password_visible=True, email_visible=True)
    page.email_readonly = True
    authorization = EpicAuthorization(page)

    async def no_wait_for_email_form(point_url):
        return None

    async def no_submit_click():
        return None

    async def no_login_outcome(point_url, agent, timeout_seconds=300):
        return None

    async def no_captcha_wait(agent, *, context, timeout_seconds):
        return ChallengeSignal.FAILURE

    monkeypatch.setattr(authorization, "_wait_for_login_form", no_wait_for_email_form)
    monkeypatch.setattr(authorization, "_submit_login_or_accept_challenge", no_submit_click)
    monkeypatch.setattr(authorization, "_await_login_outcome", no_login_outcome)
    _patch_challenge_wait(monkeypatch, no_captcha_wait)
    monkeypatch.setattr(auth_module.settings, "EPIC_EMAIL", "user@example.test")
    monkeypatch.setattr(auth_module.settings, "EPIC_PASSWORD", SecretStr("test-password"))

    asyncio.run(
        authorization._complete_email_password_login("https://example.test/login", object())
    )

    assert page.filled == {"#password": "test-password"}
    assert page.continue_clicks == 0



def test_visible_mfa_captcha_is_not_treated_as_login_progress(monkeypatch):
    page = FakePage(url="https://www.epicgames.com/id/login/mfa?lang=en-US")
    authorization = EpicAuthorization(page)
    authorization._totp_attempts = 1
    progress_checks = []

    async def captcha_is_visible():
        return True

    async def fail_after_checking_progress(
        _agent,
        *,
        context,
        timeout_seconds,
        progressed,
        challenge_visible,
    ):
        progress_checks.append(await progressed())
        assert await challenge_visible()
        raise auth_module.PlaywrightTimeoutError("test CAPTCHA wait timeout")

    monkeypatch.setattr(authorization, "_has_visible_hcaptcha", captcha_is_visible)
    monkeypatch.setattr(
        auth_module,
        "wait_for_challenge_signal_or_progress",
        fail_after_checking_progress,
    )

    with pytest.raises(auth_module.PlaywrightTimeoutError, match="3 consecutive unsuccessful"):
        asyncio.run(
            authorization._await_login_outcome(
                "https://www.epicgames.com/id/login?lang=en-US",
                object(),
                timeout_seconds=5,
            )
        )

    assert progress_checks == [False, False, False]


def test_email_step_progress_cancellation_is_neutral_even_if_frame_remains_visible(monkeypatch):
    page = FakePage()
    authorization = EpicAuthorization(page)

    async def captcha_is_visible():
        return True

    async def cancel_after_epic_progress(
        _agent,
        *,
        context,
        timeout_seconds,
        progressed,
        challenge_visible,
    ):
        authorization._is_login_success_signal.put_nowait({"accountId": "test"})
        assert await progressed()
        assert await challenge_visible()
        return None

    monkeypatch.setattr(authorization, "_has_visible_hcaptcha", captcha_is_visible)
    monkeypatch.setattr(
        auth_module,
        "wait_for_challenge_signal_or_progress",
        cancel_after_epic_progress,
    )

    asyncio.run(
        authorization._wait_for_password_or_challenge(object(), timeout_seconds=2)
    )

    assert authorization._login_captcha_budget.total_rounds == 1
    assert authorization._login_captcha_budget.consecutive_failures == 0
