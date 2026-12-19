import asyncio

from services.playwright_visibility import SHOWN_JS, first_shown, form_step


class FakeLocator:
    def __init__(self, attributes):
        self.attributes = attributes

    async def count(self):
        return 1

    def nth(self, index):
        assert index == 0
        return self

    async def is_visible(self):
        # Deliberately models Playwright's box-only visibility result.
        return self.attributes.get("playwright_visible", False)

    async def evaluate(self, expression, need_editable=False, timeout=None):
        assert expression == SHOWN_JS
        if not self.attributes.get("rendered", False):
            return False
        if need_editable and (
            self.attributes.get("disabled", False)
            or self.attributes.get("readonly", False)
            or self.attributes.get("aria_disabled", False)
        ):
            return False
        return True


class FakePage:
    def __init__(self, **elements):
        self.elements = elements

    def locator(self, selector):
        return FakeLocator(self.elements.get(selector, {}))


def test_epic_hidden_autofill_password_does_not_override_email_step():
    page = FakePage(
        **{
            "#password": {
                "playwright_visible": True,
                "rendered": False,
            },
            "#email": {
                "playwright_visible": True,
                "rendered": True,
            },
        }
    )

    assert asyncio.run(page.locator("#password").is_visible()) is True
    assert asyncio.run(first_shown(page, ("#password",), editable=True)) is None
    assert asyncio.run(form_step(page)) == "email"


def test_readonly_email_does_not_hide_the_real_password_step():
    page = FakePage(
        **{
            "#email": {
                "playwright_visible": True,
                "rendered": True,
                "readonly": True,
            },
            "#password": {
                "playwright_visible": True,
                "rendered": True,
            },
        }
    )

    assert asyncio.run(first_shown(page, ("#email",), editable=True)) is None
    assert asyncio.run(form_step(page)) == "password"


def test_first_shown_scans_duplicate_matching_elements():
    visible = FakeLocator({"playwright_visible": True, "rendered": True})

    class DuplicatePage(FakePage):
        def locator(self, selector):
            if selector == "#password":
                class Duplicates:
                    async def count(self):
                        return 2

                    def nth(self, index):
                        return [FakeLocator({"rendered": False}), visible][index]

                return Duplicates()
            return super().locator(selector)

    candidate = asyncio.run(first_shown(DuplicatePage(), ("#password",), editable=True))
    assert candidate is visible
