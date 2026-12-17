"""Persist a Camoufox device fingerprint alongside each Epic browser profile."""

import json
import os
from dataclasses import asdict
from pathlib import Path
from random import randint, randrange

from loguru import logger


FINGERPRINT_OS = "windows"
FINGERPRINT_FILE = "epic-freebies-helper-fingerprint.json"
FORMAT_VERSION = 1
SCREEN_SIZE = (1920, 1080)

_CAMOUFOX_OS = {"windows": "win", "macos": "mac", "linux": "lin"}


def _generate() -> dict:
    from browserforge.fingerprints import Screen
    from camoufox.fingerprints import generate_fingerprint
    from camoufox.webgl import sample_webgl

    width, height = SCREEN_SIZE
    fingerprint = generate_fingerprint(
        screen=Screen(
            min_width=width,
            max_width=width,
            min_height=height,
            max_height=height,
        ),
        window=SCREEN_SIZE,
        os=FINGERPRINT_OS,
    )
    webgl = sample_webgl(_CAMOUFOX_OS[FINGERPRINT_OS])
    return {
        "version": FORMAT_VERSION,
        "os": FINGERPRINT_OS,
        "fingerprint": asdict(fingerprint),
        "webgl": [webgl["webGl:vendor"], webgl["webGl:renderer"]],
        "config": {
            "window.history.length": randrange(1, 6),
            "fonts:spacing_seed": randint(0, 1_073_741_823),
            "canvas:aaOffset": randint(-50, 50),
        },
    }


def _restore(data: dict):
    """Rebuild Camoufox's typed fingerprint objects and reject incompatible saved data."""
    from browserforge.fingerprints import Fingerprint
    from browserforge.fingerprints.generator import NavigatorFingerprint, VideoCard
    from camoufox.fingerprints import ExtendedScreen
    from camoufox.webgl import sample_webgl

    if data.get("version") != FORMAT_VERSION or data.get("os") != FINGERPRINT_OS:
        raise ValueError("Saved browser fingerprint version or OS is incompatible")

    raw = dict(data["fingerprint"])
    raw["screen"] = ExtendedScreen(**raw["screen"])
    raw["navigator"] = NavigatorFingerprint(**raw["navigator"])
    if raw.get("videoCard") is not None:
        raw["videoCard"] = VideoCard(**raw["videoCard"])

    fingerprint = Fingerprint(**raw)
    if "Windows" not in fingerprint.navigator.userAgent:
        raise ValueError("Saved browser fingerprint does not identify Windows")

    vendor, renderer = data["webgl"]
    sample_webgl(_CAMOUFOX_OS[FINGERPRINT_OS], vendor, renderer)
    config = {
        key: value
        for key, value in data["config"].items()
        if isinstance(value, int) and not isinstance(value, bool)
    }
    return fingerprint, (vendor, renderer), config


def _write(path: Path, data: dict) -> None:
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    temporary_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    os.replace(temporary_path, path)


def profile_fingerprint(profile_dir: Path) -> dict:
    """Return a stable Camoufox fingerprint, creating it once per persistent profile."""
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)
    path = profile_dir / FINGERPRINT_FILE

    data = None
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            fingerprint, webgl, config = _restore(data)
        except Exception as err:
            logger.warning(
                "Saved browser fingerprint is unusable ({}); generating a replacement",
                type(err).__name__,
            )
            data = None

    if data is None:
        data = _generate()
        fingerprint, webgl, config = _restore(data)
        _write(path, data)
        logger.info("Created a persistent {} browser fingerprint for this profile", FINGERPRINT_OS)

    return {
        "os": FINGERPRINT_OS,
        "fingerprint": fingerprint,
        "webgl_config": webgl,
        "config": config,
        "i_know_what_im_doing": True,
    }
