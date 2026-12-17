"""Visibility helpers for login forms whose hidden autofill fields fool Playwright.

Playwright's is_visible() only checks whether an element has a layout box. Epic's email
step can keep a 1x1, transparent, off-screen password field for browser autofill, so use
its rendered geometry and computed styles before deciding which form step is on screen.
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

SHOWN_SCAN_LIMIT = 5

SHOWN_JS = """(element, needEditable) => {
  const rect = element.getBoundingClientRect();
  if (rect.width < 4 || rect.height < 4 || rect.right <= 0 || rect.bottom <= 0) {
    return false;
  }

  for (let current = element; current; current = current.parentElement) {
    const style = window.getComputedStyle(current);
    if (
      style.display === 'none' ||
      style.visibility === 'hidden' ||
      style.visibility === 'collapse' ||
      Number.parseFloat(style.opacity) < 0.1
    ) {
      return false;
    }
  }

  if (
    needEditable &&
    (element.disabled || element.readOnly || element.getAttribute('aria-disabled') === 'true')
  ) {
    return false;
  }

  return true;
}"""


async def locator_is_shown(locator: Any, *, editable: bool = False) -> bool:
    """Return whether a matching element is visible to, and optionally editable by, a user."""
    try:
        return bool(await locator.evaluate(SHOWN_JS, editable, timeout=1000))
    except Exception:
        return False


async def first_shown(page: Any, selectors: tuple[str, ...], *, editable: bool = False):
    """Return the first actually visible matching element, scanning a few duplicates safely."""
    for selector in selectors:
        locator = page.locator(selector)
        with suppress(Exception):
            count = min(await locator.count(), SHOWN_SCAN_LIMIT)
            for index in range(count):
                candidate = locator.nth(index)
                if await locator_is_shown(candidate, editable=editable):
                    return candidate
    return None


async def form_step(page: Any) -> str:
    """Identify Epic's visible email/password step, excluding hidden autofill fields."""
    if await first_shown(page, ("#password",), editable=True) is not None:
        return "password"
    if await first_shown(page, ("#email",), editable=True) is not None:
        return "email"
    return "loading"


async def press_submit(page: Any, selectors: tuple[str, ...]) -> None:
    """Click a visible submit button, falling back to Enter when the form has no button."""
    button = await first_shown(page, selectors)
    if button is not None:
        await button.click(timeout=10000)
    else:
        await page.keyboard.press("Enter")
