from __future__ import annotations

import argparse
import os
import secrets
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


_FORMAT_MAGIC = b"EFHSS\x01"
_NONCE_SIZE = 12
_TAG_SIZE = 16
_CHUNK_SIZE = 1024 * 1024
_MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
_ASSOCIATED_DATA = b"epic-freebies-helper/session-state/v1"

_EXCLUDED_DIRECTORIES = {
    "cache2",
    "startupcache",
    "thumbnails",
    "shader-cache",
    "offlinecache",
    "safebrowsing",
    "safebrowsing-updating",
    "crashes",
    "minidumps",
    "crash reports",
    "datareporting",
    "saved-telemetry-pings",
    "temporary",
    "to-be-removed",
}
_EXCLUDED_FILES = {"lock", ".parentlock", "parent.lock", "favicons.sqlite"}


class SessionStateError(ValueError):
    """Raised when an encrypted browser-session archive is invalid or unusable."""


def parse_encryption_key(value: str | None) -> bytes:
    """Require a separately generated, 256-bit key represented as 64 hexadecimal characters."""
    if value is None:
        raise SessionStateError("EPIC_SESSION_ENCRYPTION_KEY is not configured")

    value = value.strip()
    if len(value) != 64 or any(char not in "0123456789abcdefABCDEF" for char in value):
        raise SessionStateError(
            "EPIC_SESSION_ENCRYPTION_KEY must contain exactly 64 hexadecimal characters"
        )
    try:
        key = bytes.fromhex(value)
        if len(key) != 32:
            raise ValueError("invalid AES-256 key length")
        return key
    except ValueError as err:
        raise SessionStateError(
            "EPIC_SESSION_ENCRYPTION_KEY must contain exactly 64 hexadecimal characters"
        ) from err


def _encrypt_file(source: Path, destination: Path, key: bytes) -> None:
    nonce = secrets.token_bytes(_NONCE_SIZE)
    encryptor = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    encryptor.authenticate_additional_data(_ASSOCIATED_DATA)

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(6)}.tmp")
    try:
        with source.open("rb") as input_file, temporary.open("xb") as output_file:
            output_file.write(_FORMAT_MAGIC)
            output_file.write(nonce)
            while chunk := input_file.read(_CHUNK_SIZE):
                output_file.write(encryptor.update(chunk))
            output_file.write(encryptor.finalize())
            output_file.write(encryptor.tag)
            output_file.flush()
            os.fsync(output_file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _decrypt_file(source: Path, destination: Path, key: bytes) -> None:
    header_size = len(_FORMAT_MAGIC) + _NONCE_SIZE
    file_size = source.stat().st_size
    if file_size <= header_size + _TAG_SIZE:
        raise SessionStateError("Saved browser session is empty or truncated")

    temporary = destination.with_name(f".{destination.name}.{secrets.token_hex(6)}.tmp")
    try:
        with source.open("rb") as input_file:
            if input_file.read(len(_FORMAT_MAGIC)) != _FORMAT_MAGIC:
                raise SessionStateError("Saved browser session has an unknown format")
            nonce = input_file.read(_NONCE_SIZE)
            input_file.seek(-_TAG_SIZE, os.SEEK_END)
            tag = input_file.read(_TAG_SIZE)
            if len(nonce) != _NONCE_SIZE or len(tag) != _TAG_SIZE:
                raise SessionStateError("Saved browser session is truncated")

            ciphertext_size = file_size - header_size - _TAG_SIZE
            input_file.seek(header_size)
            decryptor = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
            decryptor.authenticate_additional_data(_ASSOCIATED_DATA)

            destination.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("xb") as output_file:
                remaining = ciphertext_size
                while remaining:
                    chunk = input_file.read(min(_CHUNK_SIZE, remaining))
                    if not chunk:
                        raise SessionStateError("Saved browser session is truncated")
                    remaining -= len(chunk)
                    output_file.write(decryptor.update(chunk))
                try:
                    output_file.write(decryptor.finalize())
                except InvalidTag as err:
                    raise SessionStateError(
                        "Saved browser session failed its authentication check"
                    ) from err
                output_file.flush()
                os.fsync(output_file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _archive_filter(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Omit disposable browser caches and filesystem objects that should not be restored."""
    parts = PurePosixPath(member.name).parts
    if any(
        part.lower() in _EXCLUDED_DIRECTORIES or part.lower().startswith("gmp-")
        for part in parts
    ):
        return None

    name = parts[-1].lower() if parts else ""
    if name in _EXCLUDED_FILES or name.endswith(".tmp"):
        return None

    # Browser profiles should contain ordinary files and directories only. Never
    # serialize symlinks, hard links, sockets, devices, or other special entries.
    if member.issym() or member.islnk() or member.isdev():
        return None
    if not (member.isdir() or member.isfile()):
        return None
    return member


def _create_archive(source_dir: Path, archive_path: Path) -> bool:
    if not source_dir.is_dir() or source_dir.is_symlink():
        return False

    profiles = sorted(
        entry
        for entry in source_dir.iterdir()
        if entry.is_dir() and not entry.is_symlink()
    )
    if not profiles:
        return False

    with tarfile.open(archive_path, mode="w:gz", compresslevel=6) as archive:
        for profile in profiles:
            archive.add(
                profile,
                arcname=str(PurePosixPath("user_data") / profile.name),
                recursive=True,
                filter=_archive_filter,
            )

    with tarfile.open(archive_path, mode="r:gz") as archive:
        has_profile_files = any(member.isfile() for member in archive)
    if not has_profile_files:
        archive_path.unlink(missing_ok=True)
        return False
    return archive_path.is_file() and archive_path.stat().st_size > 0


def pack_profiles(source_dir: Path, output_file: Path, key: bytes) -> bool:
    """Compress all per-account browser profiles and encrypt the archive with AES-256-GCM."""
    source_dir = Path(source_dir)
    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    output_file.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="epic-session-pack-") as work_dir:
        archive_path = Path(work_dir) / "session.tar.gz"
        if not _create_archive(source_dir, archive_path):
            return False
        _encrypt_file(archive_path, output_file, key)

    return output_file.is_file() and output_file.stat().st_size > (
        len(_FORMAT_MAGIC) + _NONCE_SIZE + _TAG_SIZE
    )


def _validated_members(archive: tarfile.TarFile) -> list[tarfile.TarInfo]:
    members = archive.getmembers()
    if not members:
        raise SessionStateError("Saved browser session contains no profile data")

    seen: set[str] = set()
    total_size = 0
    regular_files = 0
    for member in members:
        name = member.name
        path = PurePosixPath(name)
        parts = path.parts
        if (
            path.is_absolute()
            or "\\" in name
            or len(parts) < 2
            or parts[0] != "user_data"
            or any(part in {"", ".", ".."} for part in parts)
        ):
            raise SessionStateError("Saved browser session contains an unsafe file path")
        if name in seen:
            raise SessionStateError("Saved browser session contains duplicate file paths")
        seen.add(name)

        if not (member.isdir() or member.isfile()):
            raise SessionStateError("Saved browser session contains an unsupported file type")
        if member.isfile():
            if member.size < 0:
                raise SessionStateError("Saved browser session contains an invalid file size")
            total_size += member.size
            regular_files += 1
            if total_size > _MAX_ARCHIVE_BYTES:
                raise SessionStateError("Saved browser session exceeds the extraction size limit")

    if regular_files == 0:
        raise SessionStateError("Saved browser session contains no profile files")
    return members


def _extract_archive(archive_path: Path, destination: Path) -> None:
    destination = Path(destination)
    if destination.is_symlink():
        raise SessionStateError("Browser profile destination must not be a symbolic link")
    if destination.exists() and not destination.is_dir():
        raise SessionStateError("Browser profile destination must be a directory")
    destination.parent.mkdir(parents=True, exist_ok=True)

    # Extract to a sibling directory so the final directory swap stays on one filesystem.
    with tempfile.TemporaryDirectory(
        prefix=".epic-session-restore-", dir=destination.parent
    ) as work_dir:
        work = Path(work_dir)
        staging_root = work / "user_data"
        with tarfile.open(archive_path, mode="r:gz") as archive:
            members = _validated_members(archive)
            for member in members:
                relative_path = PurePosixPath(*PurePosixPath(member.name).parts[1:])
                target = staging_root.joinpath(*relative_path.parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    os.chmod(target, 0o700)
                    continue

                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise SessionStateError("Saved browser session contains an unreadable file")
                with extracted, target.open("xb") as output_file:
                    shutil.copyfileobj(extracted, output_file, length=_CHUNK_SIZE)
                os.chmod(target, 0o600)

        if not staging_root.is_dir():
            raise SessionStateError("Saved browser session does not contain a user_data directory")

        backup = destination.with_name(
            f".{destination.name}.previous-{secrets.token_hex(6)}"
        )
        moved_old = False
        try:
            if destination.exists():
                os.replace(destination, backup)
                moved_old = True
            os.replace(staging_root, destination)
        except Exception:
            if moved_old and backup.exists() and not destination.exists():
                os.replace(backup, destination)
            raise
        else:
            if moved_old:
                shutil.rmtree(backup, ignore_errors=True)


def restore_profiles(input_file: Path, destination_dir: Path, key: bytes) -> None:
    """Authenticate, validate, then replace the local browser profile directory."""
    input_file = Path(input_file)
    destination_dir = Path(destination_dir)
    if not input_file.is_file():
        raise SessionStateError("Saved browser-session file does not exist")

    destination_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="epic-session-unpack-") as work_dir:
        archive_path = Path(work_dir) / "session.tar.gz"
        _decrypt_file(input_file, archive_path, key)
        _extract_archive(archive_path, destination_dir)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Encrypt or restore Epic browser profiles")
    subparsers = parser.add_subparsers(dest="command", required=True)

    pack_parser = subparsers.add_parser("pack", help="compress and encrypt browser profiles")
    pack_parser.add_argument("--source", type=Path, required=True)
    pack_parser.add_argument("--output", type=Path, required=True)

    restore_parser = subparsers.add_parser("restore", help="decrypt and restore browser profiles")
    restore_parser.add_argument("--input", type=Path, required=True)
    restore_parser.add_argument("--destination", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        key = parse_encryption_key(os.getenv("EPIC_SESSION_ENCRYPTION_KEY"))
        if args.command == "pack":
            if not pack_profiles(args.source, args.output, key):
                print("No browser profiles were found; no session state was packed.")
                return 0
            print("Browser profiles were compressed and encrypted.")
            return 0

        restore_profiles(args.input, args.destination, key)
        print("Saved browser profiles were authenticated and restored.")
        return 0
    except (OSError, SessionStateError, tarfile.TarError) as err:
        print(f"Browser-session persistence warning: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
