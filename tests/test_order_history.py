import asyncio
import json

import pytest

from services.epic_authorization_service import EpicAuthorization, EpicManualActionRequiredError
from services.epic_games_service import EpicAgent

LOGIN_URL = "https://www.epicgames.com/id/login"
SWITCH_URL = "https://www.epicgames.com/id/login/switch-account"
HISTORY_URL = "https://accounts.epicgames.com/account/v2/payment/ajaxGetOrderHistory"
PAYLOAD = {"orders": [{"orderType": "PURCHASE", "items": []}]}


class FakeAccountCard:
    def __init__(self, page, label):
        self.page = page
        self.label = label
        self.clicked = False

    async def is_visible(self):
        return True

    async def inner_text(self, timeout=None):
        return self.label

    async def click(self, **kwargs):
        self.clicked = True
        self.page.url = HISTORY_URL


class FakeAccountCards:
    def __init__(self, page):
        self.page = page

    @property
    def first(self):
        return self

    async def wait_for(self, state=None, timeout=None):
        return None

    async def count(self):
        return len(self.page.cards)

    async def all(self):
        return self.page.cards


class FakePre:
    def __init__(self, payload):
        self.payload = json.dumps(payload)
        self.reads = 0

    @property
    def first(self):
        return self

    async def text_content(self, timeout=None):
        self.reads += 1
        return self.payload


class FakeHistoryPage:
    def __init__(self, start_url, labels=None, payload=None):
        self.url = start_url
        self.cards = [FakeAccountCard(self, label) for label in (labels or [])]
        self.pre = FakePre(PAYLOAD if payload is None else payload)
        self.wait_count = 0

    async def goto(self, url, wait_until=None, timeout=None):
        return None

    def locator(self, selector):
        if selector == '[role="button"][id^="account-"]':
            return FakeAccountCards(self)
        if selector == "pre":
            return self.pre
        raise AssertionError("Unexpected locator")

    async def wait_for_function(self, expression, timeout=None):
        self.wait_count += 1
        if "/id/login/switch-account" in expression:
            self.url = SWITCH_URL
        elif "accounts.epicgames.com" in expression:
            self.url = HISTORY_URL


@pytest.mark.parametrize(
    ("label", "email", "matches"),
    [
        ("Account\n t***t@example.invalid", "test@example.invalid", True),
        ("Account\n T…T@EXAMPLE.INVALID", "test@example.invalid", True),
        ("Account\n test@example.invalid", "test@example.invalid", True),
        ("Account\n t***x@example.invalid", "test@example.invalid", False),
        ("Account\n t***t@other.invalid", "test@example.invalid", False),
        ("Account without email", "test@example.invalid", False),
        ("Account\n ***@example.invalid", "test@example.invalid", False),
    ],
)
def test_account_hint_matching(label, email, matches):
    assert EpicAuthorization._account_hint_matches(label, email) is matches


def test_store_account_selection_requires_one_matching_visible_account(monkeypatch):
    from services import epic_authorization_service as auth_module
    monkeypatch.setattr(auth_module.settings, "EPIC_EMAIL", "test@example.invalid")
    page = FakeHistoryPage(HISTORY_URL, ["Other\n o***r@other.invalid", "Target\n t***t@example.invalid"])
    auth = EpicAuthorization(page)
    assert asyncio.run(auth._select_store_sign_in_account()) is True
    assert [c.clicked for c in page.cards] == [False, True]


def test_store_account_selection_refuses_an_unmatched_account(monkeypatch):
    from services import epic_authorization_service as auth_module
    monkeypatch.setattr(auth_module.settings, "EPIC_EMAIL", "test@example.invalid")
    page = FakeHistoryPage(SWITCH_URL, ["Other\n o***r@other.invalid"])
    auth = EpicAuthorization(page)
    with pytest.raises(EpicManualActionRequiredError, match="uniquely match"):
        asyncio.run(auth._select_store_sign_in_account())
    assert page.cards[0].clicked is False


def test_order_history_completes_login_and_saved_account_handoff(monkeypatch):
    from services import epic_authorization_service as auth_module
    monkeypatch.setattr(auth_module.settings, "EPIC_EMAIL", "test@example.invalid")
    page = FakeHistoryPage(LOGIN_URL, ["Account\n t***t@example.invalid"])
    auth = EpicAuthorization(page)
    assert asyncio.run(auth._fetch_order_history_payload()) == PAYLOAD
    assert page.url == HISTORY_URL
    assert page.cards[0].clicked is True
    assert page.wait_count == 2
    assert page.pre.reads == 1


def test_order_history_rejects_unexpected_redirect_before_parsing():
    page = FakeHistoryPage("https://www.epicgames.com/id/login/mfa")
    auth = EpicAuthorization(page)
    with pytest.raises(RuntimeError, match="unexpected page"):
        asyncio.run(auth._fetch_order_history_payload())
    assert page.pre.reads == 0


def test_order_history_rejects_invalid_payload():
    page = FakeHistoryPage(HISTORY_URL, payload={"error": "unauthorized"})
    with pytest.raises(ValueError, match="invalid response"):
        asyncio.run(EpicAuthorization(page)._fetch_order_history_payload())


def test_epic_agent_uses_the_validated_history_probe(monkeypatch):
    async def fake_fetch(self):
        return PAYLOAD
    monkeypatch.setattr(EpicAuthorization, "_fetch_order_history_payload", fake_fetch)
    agent = EpicAgent(FakeHistoryPage(HISTORY_URL))
    assert asyncio.run(agent._load_order_history_payload()) == PAYLOAD
