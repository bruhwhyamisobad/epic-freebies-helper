from extensions.diagnostics import (
    sanitize_diagnostic_html,
    sanitize_diagnostic_text,
)


def test_text_sanitizer_masks_url_secrets_and_email_addresses():
    result = sanitize_diagnostic_text(
        "callback?access_token=secret-value&state=private alice@example.com"
    )

    assert "secret-value" not in result
    assert "alice@example.com" not in result
    assert "access_token=***" in result


def test_html_sanitizer_removes_scripts_styles_form_values_and_state_blobs():
    html = (
        '<html><script>window.sessionToken="secret";</script>'
        '<style>.private { color: red; }</style>'
        '<input name="email" value="alice@example.com">'
        '<div data-testid="checkout" data-state="{\\"token\\":\\"secret\\"}">'
        "Visible checkout content"
        "</div></html>"
    )

    result = sanitize_diagnostic_html(html)

    assert "window.sessionToken" not in result
    assert ".private" not in result
    assert "alice@example.com" not in result
    assert 'data-testid="checkout"' in result
    assert "data-state" not in result
    assert "Visible checkout content" in result


def test_html_sanitizer_discards_content_after_an_unclosed_script():
    result = sanitize_diagnostic_html(
        "<html><body>Useful text<script>unfinished secret payload"
    )

    assert "Useful text" in result
    assert "unfinished secret payload" not in result
