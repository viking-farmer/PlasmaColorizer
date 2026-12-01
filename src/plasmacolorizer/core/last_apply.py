"""Record of the most recent pipeline apply, so the UI can follow daemon applies.

The daemon writes ``~/.cache/plasmacolorizer/last_apply.json`` after each
successful apply. The UI polls its mtime and, when another process wrote it,
loads the *base* palette (before manual swatch pins) so its swatches, path and
"Apply" button never push a stale palette back over the daemon's result.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from plasmacolorizer.core.locks import cache_dir
from plasmacolorizer.core.palette import MaterialPalette


def last_apply_path() -> Path:
    return cache_dir() / "last_apply.json"


@dataclass(frozen=True)
class LastApply:
    src: str
    base_palette: MaterialPalette
    pid: int
    timestamp: float


def write_last_apply(src: str, base_palette: MaterialPalette) -> Path:
    path = last_apply_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "src": src,
        "pid": os.getpid(),
        "timestamp": time.time(),
        "is_dark": base_palette.is_dark,
        "colors": {k: list(v) for k, v in base_palette.colors.items()},
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def read_last_apply() -> LastApply | None:
    try:
        data = json.loads(last_apply_path().read_text(encoding="utf-8"))
        colors = {
            str(k): (int(v[0]) & 255, int(v[1]) & 255, int(v[2]) & 255)
            for k, v in data["colors"].items()
        }
        return LastApply(
            src=str(data["src"]),
            base_palette=MaterialPalette(is_dark=bool(data["is_dark"]), colors=colors),
            pid=int(data["pid"]),
            timestamp=float(data["timestamp"]),
        )
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return None


def last_apply_mtime_ns() -> int | None:
    try:
        return last_apply_path().stat().st_mtime_ns
    except OSError:
        return None
