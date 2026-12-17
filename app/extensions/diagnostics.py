# -*- coding: utf-8 -*-
"""Redact sensitive values from persisted checkout diagnostics."""

import re

from utils import redact_sensitive_text


_SECRET_URL_PARAM = re.compile(
    r"""([?&#;][\w.-]*(?:token|session|code|key|ticket|auth|sid|state|"""
    r"""signature|nonce|email)[\w.-]*=)[^&#"'\s<>]*""",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_DROP_BLOCKS = re.compile(
    r"<(script|style|noscript)\b[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL
)
_OPEN_BLOCK = re.compile(r"<(script|style|noscript)\b[^>]*>", re.IGNORECASE)
_TAG = re.compile(r"<[a-zA-Z][^<>]*>")
_ATTR = re.compile(r"""\s([^\s=/>"']+)\s*=\s*("[^"]*"|'[^']*'|[^\s"'>]+)""")
_SECRET_ATTR_NAME = re.compile(r"token|secret|session|nonce|csrf|auth|password|key", re.I)


def sanitize_diagnostic_text(text: str) -> str:
    """Mask URL credentials, email addresses, and configured secrets."""
    if not text:
        return text
    text = _SECRET_URL_PARAM.sub(r"\1***", text)
    text = _EMAIL.sub("***", text)
    return redact_sensitive_text(text)


def _clean_tag(tag: str) -> str:
    is_input = bool(re.match(r"<input\b", tag, re.IGNORECASE))

    def clean_attribute(match: re.Match) -> str:
        name, value = match.group(1), match.group(2)
        lowered = name.lower()
        if is_input and lowered == "value":
            return ""
        if _SECRET_ATTR_NAME.search(lowered) and lowered not in {
            "data-testid",
            "aria-keyshortcuts",
        }:
            return ""
        if lowered.startswith("data-") and (len(value) > 80 or "{" in value):
            return ""
        return match.group(0)

    return _ATTR.sub(clean_attribute, tag)


def sanitize_diagnostic_html(html: str) -> str:
    """Keep useful markup while removing scripts, form values, and embedded state."""
    if not html:
        return html
    html = _DROP_BLOCKS.sub(lambda match: f"<{match.group(1)}></{match.group(1)}>", html)
    opened = list(_OPEN_BLOCK.finditer(html))
    if opened:
        last = opened[-1]
        closing = re.search(rf"</{re.escape(last.group(1))}\s*>", html[last.end():], re.I)
        if closing is None:
            html = html[:last.start()]
    html = _TAG.sub(lambda match: _clean_tag(match.group(0)), html)
    return sanitize_diagnostic_text(html)
