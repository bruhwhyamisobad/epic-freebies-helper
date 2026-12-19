import asyncio

import pytest

import services.epic_games_service as service
from services.epic_games_service import EpicGames


@pytest.mark.parametrize(
    "label, expected",
    [
        ("Get", "free"),
        ("Get Now", "free"),
        ("Get it", "free"),
        ("Get Free", "free"),
        ("Add to Library", "free"),
        ("Add to Cart", "add_to_cart"),
        ("In Cart", "in_cart"),
        ("View in Cart", "in_cart"),
        ("In Library", "owned"),
        ("Already Owned", "owned"),
        ("Coming Soon", "coming_soon"),
        ("Pre-register", "coming_soon"),
        ("Unavailable", "unavailable"),
        ("Requires Base Game", "requires_base_game"),
        ("Buy Now", "paid"),
        ("Subscribe", "paid"),
        ("Pre-order", "paid"),
        ("$19.99", "paid"),
        ("Own this game", "unknown"),
        ("Mystery action", "unknown"),
        ("", "unknown"),
    ],
)
def test_purchase_cta_classifier_requires_a_known_free_label(label, expected):
    assert service.classify_purchase_cta(label) == expected


class _Locator:
    def __init__(self, *, visible=False, text=""):
        self.visible = visible
        self.text = text

    @property
    def first(self):
        return self

    async def is_visible(self):
        return self.visible

    async def inner_text(self, **_kwargs):
        return self.text


class _Frame:
    def __init__(self, *, pin=False, payment=False, payment_text="", body=""):
        self.pin = _Locator(visible=pin)
        self.payment = _Locator(visible=payment, text=payment_text)
        self.body = _Locator(visible=True, text=body)

    def locator(self, selector):
        if selector == service.SEL_PARENTAL_PIN:
            return self.pin
        if selector == service.SEL_PAYMENT_ERROR:
            return self.payment
        if selector == "body":
            return self.body
        raise AssertionError(f"Unexpected selector: {selector}")


class _Page:
    def __init__(self, frame):
        self.frames = [frame]


@pytest.mark.parametrize(
    "frame, expected",
    [
        (
            _Frame(payment=True, payment_text="Your payment method was declined."),
            "Your payment method was declined.",
        ),
        (
            _Frame(body="This product is unavailable in your region."),
            "This product is unavailable in your region",
        ),
        (
            _Frame(body="We couldn't confirm your purchase. Please try again."),
            "Epic checkout error: We couldn't confirm your purchase",
        ),
        (
            _Frame(pin=True),
            "Epic requires a parental-control PIN to complete this purchase",
        ),
    ],
)
def test_checkout_error_detector_reports_visible_epic_blocks(frame, expected):
    assert asyncio.run(EpicGames._checkout_error_reason(_Page(frame))) == expected


def test_checkout_error_detector_ignores_hidden_payment_templates():
    frame = _Frame(payment=False, payment_text="Card declined", body="Checkout is ready")
    assert asyncio.run(EpicGames._checkout_error_reason(_Page(frame))) is None



@pytest.mark.parametrize(
    "label, expected_failed_urls",
    [
        ("Buy Now", []),
        ("Coming Soon", []),
        ("Mystery action", ["https://store.epicgames.com/en-US/p/example"]),
    ],
)
def test_add_to_cart_flow_never_clicks_paid_or_unknown_ctas(
    monkeypatch, label, expected_failed_urls
):
    promotion = service.PromotionGame(
        title="Example",
        id="offer-id",
        namespace="namespace-id",
        description="",
        offerType="BASE_GAME",
        url="https://store.epicgames.com/en-US/p/example",
    )

    class ProductPage:
        async def title(self):
            return "Example | Epic Games Store"

        def locator(self, _selector):
            return _Locator(visible=False)

    page = ProductPage()
    game = EpicGames(page)
    button = _Locator(visible=True, text=label)

    async def goto_ok(*_args, **_kwargs):
        return True

    async def find_button(*_args, **_kwargs):
        return button

    async def read_button(*_args, **_kwargs):
        return label, "", None, None

    async def no_debug(*_args, **_kwargs):
        return None

    async def must_not_click(*_args, **_kwargs):
        pytest.fail("paid or unknown product CTAs must never be clicked")

    monkeypatch.setattr(game, "_goto_product_page", goto_ok)
    monkeypatch.setattr(game, "_find_purchase_cta", find_button)
    monkeypatch.setattr(game, "_log_purchase_button_context", read_button)
    monkeypatch.setattr(game, "_capture_purchase_debug", no_debug)
    monkeypatch.setattr(game, "_click_purchase_button", must_not_click)

    has_cart, instant_claimed, failed_urls = asyncio.run(
        game.add_promotion_to_cart(page, [promotion])
    )

    assert has_cart is False
    assert instant_claimed == 0
    assert failed_urls == expected_failed_urls



@pytest.mark.parametrize("message", ["", "TRY AGAIN"])
def test_checkout_error_detector_ignores_empty_payment_error_templates(message):
    frame = _Frame(payment=True, payment_text=message, body="Checkout is ready")
    assert asyncio.run(EpicGames._checkout_error_reason(_Page(frame))) is None
