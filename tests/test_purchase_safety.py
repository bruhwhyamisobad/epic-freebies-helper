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
