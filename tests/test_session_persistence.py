import io
import tarfile
from pathlib import Path

import pytest

from services.session_persistence import (
    SessionStateError,
    _encrypt_file,
    pack_profiles,
    parse_encryption_key,
    restore_profiles,
)


KEY = "0123456789abcdef" * 4
WRONG_KEY = "fedcba9876543210" * 4


def create_profile(root: Path, name: str = "player@example.com.camoufox") -> Path:
    profile = root / name
    profile.mkdir(parents=True)
    (profile / "cookies.sqlite").write_bytes(b"epic-auth-cookie-secret")
    (profile / "prefs.js").write_text('user_pref("browser.startup.homepage", "https://store.epicgames.com");')
    (profile / "epic-freebies-helper-fingerprint.json").write_text('{"version": 1}')
    return profile


def test_parse_encryption_key_requires_256_bit_hex():
    assert parse_encryption_key(KEY) == bytes.fromhex(KEY)

    for invalid in (None, "", "short", "g" * 64, "a" * 63, ("a " * 32)) :
        with pytest.raises(SessionStateError):
            parse_encryption_key(invalid)


def test_encrypted_profiles_round_trip_and_exclude_caches(tmp_path):
    source = tmp_path / "user_data"
    profile = create_profile(source)
    (profile / "cache2").mkdir()
    (profile / "cache2" / "large-cache.bin").write_bytes(b"disposable cache")
    output = tmp_path / "state.enc"

    assert pack_profiles(source, output, parse_encryption_key(KEY)) is True
    encrypted = output.read_bytes()
    assert encrypted.startswith(b"EFHSS\x01")
    assert b"epic-auth-cookie-secret" not in encrypted
    assert b"browser.startup.homepage" not in encrypted

    profile.rename(tmp_path / "removed-profile")
    restore_profiles(output, source, parse_encryption_key(KEY))

    restored = source / profile.name
    assert (restored / "cookies.sqlite").read_bytes() == b"epic-auth-cookie-secret"
    assert (restored / "prefs.js").exists()
    assert (restored / "epic-freebies-helper-fingerprint.json").exists()
    assert not (restored / "cache2").exists()


def test_all_account_profiles_are_persisted(tmp_path):
    source = tmp_path / "user_data"
    create_profile(source, "first@example.com.camoufox")
    create_profile(source, "second@example.com.playwright")
    output = tmp_path / "state.enc"

    assert pack_profiles(source, output, parse_encryption_key(KEY))
    (source / "first@example.com.camoufox").rename(tmp_path / "first")
    (source / "second@example.com.playwright").rename(tmp_path / "second")
    restore_profiles(output, source, parse_encryption_key(KEY))

    assert sorted(item.name for item in source.iterdir()) == [
        "first@example.com.camoufox",
        "second@example.com.playwright",
    ]


def test_no_profile_directories_produces_no_state(tmp_path):
    source = tmp_path / "user_data"
    source.mkdir()
    (source / "not-a-profile.txt").write_text("ignored")
    output = tmp_path / "state.enc"

    assert pack_profiles(source, output, parse_encryption_key(KEY)) is False
    assert not output.exists()


def test_wrong_key_does_not_replace_existing_profile(tmp_path):
    source = tmp_path / "user_data"
    create_profile(source, "existing-profile")
    output = tmp_path / "state.enc"
    assert pack_profiles(source, output, parse_encryption_key(KEY))

    existing = source / "existing-profile"
    (existing / "cookies.sqlite").write_bytes(b"currently-valid-profile")
    with pytest.raises(SessionStateError, match="authentication check"):
        restore_profiles(output, source, parse_encryption_key(WRONG_KEY))

    assert (existing / "cookies.sqlite").read_bytes() == b"currently-valid-profile"


def test_tampered_ciphertext_does_not_restore(tmp_path):
    source = tmp_path / "user_data"
    create_profile(source)
    output = tmp_path / "state.enc"
    assert pack_profiles(source, output, parse_encryption_key(KEY))

    data = bytearray(output.read_bytes())
    data[len(data) // 2] ^= 0x01
    output.write_bytes(data)

    with pytest.raises(SessionStateError, match="authentication check"):
        restore_profiles(output, source, parse_encryption_key(KEY))


def test_unsafe_archive_path_is_rejected_before_replacing_profile(tmp_path):
    archive_path = tmp_path / "malicious.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        payload = b"not allowed"
        member = tarfile.TarInfo("user_data/../../outside.txt")
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    encrypted = tmp_path / "malicious.enc"
    _encrypt_file(archive_path, encrypted, parse_encryption_key(KEY))

    destination = tmp_path / "user_data"
    existing = create_profile(destination, "keep-this-profile")
    with pytest.raises(SessionStateError, match="unsafe file path"):
        restore_profiles(encrypted, destination, parse_encryption_key(KEY))

    assert (existing / "cookies.sqlite").read_bytes() == b"epic-auth-cookie-secret"
    assert not (tmp_path / "outside.txt").exists()


def test_profile_symlinks_are_not_included(tmp_path):
    source = tmp_path / "user_data"
    profile = create_profile(source)
    external = tmp_path / "outside-secret.txt"
    external.write_text("must not be archived")
    (profile / "external-link").symlink_to(external)
    output = tmp_path / "state.enc"

    assert pack_profiles(source, output, parse_encryption_key(KEY))
    (profile / "cookies.sqlite").unlink()
    restore_profiles(output, source, parse_encryption_key(KEY))

    restored = source / profile.name
    assert not (restored / "external-link").exists()
    assert not (restored / "external-link").is_symlink()
