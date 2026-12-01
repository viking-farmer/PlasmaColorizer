"""Cross-process locks shared by the UI, the apply pipeline and the daemon."""

from __future__ import annotations

import fcntl
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import IO


def cache_dir() -> Path:
    return Path(os.path.expanduser("~/.cache/plasmacolorizer"))


def apply_lock_path() -> Path:
    return cache_dir() / "apply.lock"


@contextmanager
def apply_lock() -> Iterator[None]:
    """Serialize scheme writes (kdeglobals, .colors, theme) between processes."""
    path = apply_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


def try_acquire_exclusive(path: Path) -> IO[str] | None:
    """Non-blocking exclusive flock on ``path``.

    Returns the open file (keep it open to hold the lock; the kernel releases it
    when the process exits, even on a crash) or ``None`` if another process holds it.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def is_locked_elsewhere(path: Path) -> bool:
    """True when another process holds an exclusive flock on ``path``."""
    if not path.exists():
        return False
    fh = try_acquire_exclusive(path)
    if fh is None:
        return True
    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    fh.close()
    return False
