# -*- coding: utf-8 -*-
"""Fail-soft retention cleanup for disposable runtime artifacts."""

from __future__ import annotations

import time
from pathlib import Path

from loguru import logger

_SECONDS_PER_DAY = 86_400


def prune_old_files(directory: Path, retention_days: int) -> int:
    """Remove old files below a runtime-artifact directory without following symlinks.

    A non-positive retention period disables pruning. Directory roots are retained
    because the browser recorder and hCaptcha runtime expect them to exist.
    Cleanup is best-effort and never intentionally interrupts a collection run.
    """
    if retention_days <= 0:
        return 0

    root = Path(directory)
    try:
        if not root.is_dir():
            return 0
    except OSError:
        return 0

    cutoff = time.time() - retention_days * _SECONDS_PER_DAY
    removed = 0
    try:
        for path in root.rglob("*"):
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if path.stat(follow_symlinks=False).st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
    except OSError as err:
        logger.debug("Artifact cleanup stopped early under {}: {!r}", root, err)

    if removed:
        logger.debug("Pruned {} file(s) older than {} day(s) under {}", removed, retention_days, root)
    return removed
