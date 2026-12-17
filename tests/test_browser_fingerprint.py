import json

import services.browser_fingerprint as fingerprint


def _fake_data():
    return {
        "version": fingerprint.FORMAT_VERSION,
        "os": fingerprint.FINGERPRINT_OS,
        "fingerprint": {"stable": True},
        "webgl": ["Example Vendor", "Example Renderer"],
        "config": {"window.history.length": 3},
    }


def test_profile_fingerprint_is_saved_and_reused(monkeypatch, tmp_path):
    generated = []
    restored = []

    def generate():
        generated.append(True)
        return _fake_data()

    def restore(data):
        restored.append(data)
        return "fingerprint-object", ("Example Vendor", "Example Renderer"), {
            "window.history.length": 3
        }

    monkeypatch.setattr(fingerprint, "_generate", generate)
    monkeypatch.setattr(fingerprint, "_restore", restore)

    first = fingerprint.profile_fingerprint(tmp_path)
    second = fingerprint.profile_fingerprint(tmp_path)

    path = tmp_path / fingerprint.FINGERPRINT_FILE
    assert path.exists()
    assert json.loads(path.read_text("utf-8")) == _fake_data()
    assert len(generated) == 1
    assert len(restored) == 2
    assert first == second
    assert first["os"] == "windows"
    assert first["fingerprint"] == "fingerprint-object"
    assert not path.with_suffix(path.suffix + ".tmp").exists()


def test_invalid_saved_fingerprint_is_replaced(monkeypatch, tmp_path):
    path = tmp_path / fingerprint.FINGERPRINT_FILE
    path.write_text('{"version": -1}', encoding="utf-8")
    generated = []

    def generate():
        generated.append(True)
        return _fake_data()

    def restore(data):
        if data.get("version") != fingerprint.FORMAT_VERSION:
            raise ValueError("invalid saved fingerprint")
        return "recovered", ("Example Vendor", "Example Renderer"), {}

    monkeypatch.setattr(fingerprint, "_generate", generate)
    monkeypatch.setattr(fingerprint, "_restore", restore)

    result = fingerprint.profile_fingerprint(tmp_path)

    assert len(generated) == 1
    assert result["fingerprint"] == "recovered"
    assert json.loads(path.read_text("utf-8")) == _fake_data()


def test_camoufox_launch_options_use_profile_persistent_fingerprint(monkeypatch, tmp_path):
    import browserforge.fingerprints
    import services.browser_context as browser_context

    monkeypatch.setattr(
        browserforge.fingerprints,
        "Screen",
        lambda **kwargs: kwargs,
    )
    monkeypatch.setattr(
        type(browser_context.settings),
        "user_data_dir_for",
        lambda _self, backend: tmp_path if backend == "camoufox" else None,
    )
    seen = []

    def profile(path):
        seen.append(path)
        return {
            "os": "windows",
            "fingerprint": "stable-device",
            "webgl_config": ("Vendor", "Renderer"),
            "config": {"window.history.length": 3},
            "i_know_what_im_doing": True,
        }

    monkeypatch.setattr(browser_context, "profile_fingerprint", profile)

    options = browser_context._camoufox_launch_options(True, None)

    assert seen == [tmp_path]
    assert options["user_data_dir"] == tmp_path
    assert options["fingerprint"] == "stable-device"
    assert options["webgl_config"] == ("Vendor", "Renderer")
    assert options["os"] == "windows"
