import asyncio
from types import SimpleNamespace

import services.epic_games_service as service
from services.epic_games_service import EpicAgent, EpicGames, PromotionGame


def _promotion(url="https://store.epicgames.com/en-US/p/example"):
    return PromotionGame(
        title="Example",
        id="",
        namespace="",
        description="",
        offerType="",
        url=url,
    )


def test_alternate_product_url_only_changes_known_epic_product_routes():
    product = "https://store.epicgames.com/en-US/p/example"
    bundle = "https://store.epicgames.com/en-US/bundles/example"

    assert service.alternate_product_url(product) == bundle
    assert service.alternate_product_url(bundle) == product
    assert service.alternate_product_url("https://evil.example/en-US/p/example") is None
    assert service.alternate_product_url("https://store.epicgames.com/en-US/free-games") is None


def test_cloudflare_turnstile_detection_ignores_completed_response_token():
    class Locator:
        def __init__(self, *, visible=False, token=False):
            self.visible = visible
            self.token = token

        @property
        def first(self):
            return self

        async def evaluate_all(self, _script):
            return self.token

        async def is_visible(self):
            return self.visible

        async def count(self):
            return 0

        async def inner_text(self, **_kwargs):
            return ""

    class Page:
        frames = []

        def __init__(self, *, active, token=False):
            self.active = active
            self.token = token

        def locator(self, selector):
            if selector == service.TURNSTILE_RESPONSE_SELECTOR:
                return Locator(token=self.token)
            if selector in service.CLOUDFLARE_CHALLENGE_SELECTORS:
                return Locator(visible=self.active)
            return Locator()

    assert asyncio.run(EpicGames._is_cloudflare_turnstile_active(Page(active=True))) is True
    assert asyncio.run(
        EpicGames._is_cloudflare_turnstile_active(Page(active=True, token=True))
    ) is False


def test_expired_epic_session_redirect_triggers_one_reauthentication(monkeypatch):
    page = SimpleNamespace(url="https://www.epicgames.com/id/login/switch-account")
    calls = []

    async def expired_order_history(_self):
        raise RuntimeError("order history redirected to login")

    async def reauthenticate(_self):
        calls.append("reauth")
        page.url = "https://store.epicgames.com/en-US/free-games"
        return True

    monkeypatch.setattr(service.EpicAuthorization, "_fetch_order_history_payload", expired_order_history)
    monkeypatch.setattr(service.EpicAuthorization, "invoke", reauthenticate)

    game = EpicGames(page)
    assert asyncio.run(
        game._ensure_collection_session(page, reason="before the next promotion")
    ) is True
    assert calls == ["reauth"]
    assert game._session_recovered is True
    assert game._session_recovery_failed is False


def test_non_login_order_history_failure_does_not_force_reauthentication(monkeypatch):
    page = SimpleNamespace(
        url="https://www.epicgames.com/account/v2/payment/ajaxGetOrderHistory"
    )

    async def failed_order_history(_self):
        raise RuntimeError("temporary endpoint failure")

    async def unexpected_reauthentication(_self):
        raise AssertionError("a non-login endpoint failure must not force a full login")

    monkeypatch.setattr(service.EpicAuthorization, "_fetch_order_history_payload", failed_order_history)
    monkeypatch.setattr(service.EpicAuthorization, "invoke", unexpected_reauthentication)

    game = EpicGames(page)
    assert asyncio.run(
        game._ensure_collection_session(page, reason="before the next promotion")
    ) is False
    assert game._session_recovery_attempted is False
    assert game._session_recovery_failed is True


def test_turnstile_waits_for_passive_clearance_before_checkbox_click(monkeypatch):
    class Locator:
        def __init__(self, page, selector):
            self.page = page
            self.selector = selector

        @property
        def first(self):
            return self

        async def evaluate_all(self, _script):
            return False

        async def is_visible(self):
            return self.page.active and self.selector in service.CLOUDFLARE_CHALLENGE_SELECTORS

        async def inner_text(self, **_kwargs):
            return ""

    class Page:
        frames = []

        def __init__(self):
            self.active = True

        def locator(self, selector):
            return Locator(self, selector)

        async def wait_for_timeout(self, timeout_ms):
            assert timeout_ms == 500
            self.active = False

    page = Page()
    clicks = []

    async def unexpected_click(_page):
        clicks.append(True)
        return True

    monkeypatch.setattr(
        EpicGames, "_click_cloudflare_turnstile_checkbox", staticmethod(unexpected_click)
    )

    assert asyncio.run(
        EpicGames._handle_cloudflare_turnstile(
            page, "https://store.epicgames.com/en-US/p/example", timeout_seconds=2
        )
    ) is True
    assert clicks == []


class _NotFoundLocator:
    def __init__(self, visible=False):
        self.visible = visible

    @property
    def first(self):
        return self

    async def is_visible(self):
        return self.visible


class _NavigationResponse:
    def __init__(self, status):
        self.status = status


class _ProductPage:
    def __init__(self, responses, not_found=None):
        self.responses = list(responses)
        self.not_found = list(not_found or [False] * len(responses))
        self.urls = []
        self.url = ""

    async def goto(self, url, **_kwargs):
        self.urls.append(url)
        self.url = url
        return _NavigationResponse(self.responses.pop(0))

    async def wait_for_load_state(self, *_args, **_kwargs):
        return None

    async def title(self):
        return "Epic Games Store"

    def locator(self, selector):
        assert selector == service.SEL_PAGE_NOT_FOUND
        return _NotFoundLocator(self.not_found.pop(0))


def test_product_navigation_tries_alternate_route_after_http_404(monkeypatch):
    page = _ProductPage([404, 200])
    game = EpicGames(page)

    async def no_debug(*_args, **_kwargs):
        raise AssertionError("successful fallback must not write a failure snapshot")

    monkeypatch.setattr(game, "_capture_purchase_debug", no_debug)

    loaded = asyncio.run(
        game._goto_product_page(
            page,
            "https://store.epicgames.com/en-US/p/example",
            "Example",
        )
    )

    assert loaded is True
    assert page.urls == [
        "https://store.epicgames.com/en-US/p/example",
        "https://store.epicgames.com/en-US/bundles/example",
    ]


def test_product_navigation_tries_alternate_route_after_page_not_found(monkeypatch):
    page = _ProductPage([200, 200], not_found=[True, False])
    game = EpicGames(page)

    async def no_debug(*_args, **_kwargs):
        raise AssertionError("successful fallback must not write a failure snapshot")

    monkeypatch.setattr(game, "_capture_purchase_debug", no_debug)

    loaded = asyncio.run(
        game._goto_product_page(
            page,
            "https://store.epicgames.com/en-US/bundles/example",
            "Example",
        )
    )

    assert loaded is True
    assert page.urls == [
        "https://store.epicgames.com/en-US/bundles/example",
        "https://store.epicgames.com/en-US/p/example",
    ]


class _FakeCard:
    def __init__(self, href, text):
        self.href = href
        self.text = text

    async def get_attribute(self, name):
        assert name == "href"
        return self.href

    async def inner_text(self, **_kwargs):
        return self.text


class _FakeCards:
    def __init__(self, cards):
        self.cards = cards

    @property
    def last(self):
        return self

    async def wait_for(self, **_kwargs):
        return None

    async def all(self):
        return self.cards


class _FreeGamesPage:
    def __init__(self, cards):
        self.cards = _FakeCards(cards)

    def locator(self, selector):
        assert selector == service.SEL_FREE_NOW_CARD
        return self.cards


def test_free_now_scraper_keeps_only_epic_product_urls():
    page = _FreeGamesPage(
        [
            _FakeCard("/en-US/p/game-one", "Free Now\nExample Game"),
            _FakeCard("https://store.epicgames.com/en-US/bundles/game-two", "Free Now\nExample Pack"),
            _FakeCard("https://evil.example/en-US/p/not-epic", "Free Now\nNot Epic"),
        ]
    )
    agent = EpicAgent(page)

    async def no_navigation():
        return None

    agent._goto_claim_page = no_navigation

    promotions = asyncio.run(agent._scrape_free_now())

    assert [(item.title, item.url) for item in promotions] == [
        ("Example Game", "https://store.epicgames.com/en-US/p/game-one"),
        ("Example Pack", "https://store.epicgames.com/en-US/bundles/game-two"),
    ]
    assert all(not item.id and not item.namespace for item in promotions)


def test_order_discovery_uses_free_now_fallback_when_api_is_empty(monkeypatch):
    page = object()
    agent = EpicAgent(page)
    fallback = [_promotion()]

    async def synced_orders():
        return True

    async def scrape():
        return fallback

    monkeypatch.setattr(agent, "_sync_order_history", synced_orders)
    monkeypatch.setattr(agent, "_scrape_free_now", scrape)
    async def get_promotions():
        return []

    monkeypatch.setattr(service, "get_promotions", get_promotions)
    monkeypatch.setattr(service, "append_mobile_promotions", None)

    asyncio.run(agent._check_orders())

    assert agent._promotions == fallback
