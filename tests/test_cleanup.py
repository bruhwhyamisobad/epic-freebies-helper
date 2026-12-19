import os
import time

from extensions.cleanup import prune_old_files


def _make_file(path, age_days):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    if age_days:
        timestamp = time.time() - age_days * 86_400
        os.utime(path, (timestamp, timestamp))


def test_prune_old_files_removes_stale_files_recursively(tmp_path):
    old = tmp_path / "purchase_debug" / "old.png"
    fresh = tmp_path / "purchase_debug" / "fresh.png"
    _make_file(old, 40)
    _make_file(fresh, 1)

    removed = prune_old_files(tmp_path, retention_days=30)

    assert removed == 1
    assert not old.exists()
    assert fresh.exists()
    assert old.parent.is_dir()


def test_pruning_zero_days_keeps_all_files(tmp_path):
    old = tmp_path / "old.mp4"
    _make_file(old, 999)

    assert prune_old_files(tmp_path, retention_days=0) == 0
    assert old.exists()


def test_pruning_missing_directory_is_a_noop(tmp_path):
    assert prune_old_files(tmp_path / "missing", retention_days=30) == 0


def test_pruning_does_not_follow_or_remove_symlinks(tmp_path):
    target = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    _make_file(target, 999)
    link = tmp_path / "link.txt"
    link.symlink_to(target)

    assert prune_old_files(tmp_path, retention_days=30) == 0
    assert link.is_symlink()
    assert target.exists()
