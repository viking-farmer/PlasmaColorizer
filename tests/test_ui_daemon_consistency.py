"""Step 3: swatch pins, Override path, and UI ↔ daemon consistency."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication

from plasmacolorizer import wallpaper_daemon
from plasmacolorizer.core import apply_pipeline, last_apply
from plasmacolorizer.core.app_settings import AppSettings, load_app_settings, save_app_settings
from plasmacolorizer.core.locks import is_locked_elsewhere, try_acquire_exclusive
from plasmacolorizer.core.palette import MaterialPalette, build_palette
from plasmacolorizer.core.plasma_scheme import DiskApplyResult
from plasmacolorizer.ui.main_window import MainWindow

BASE = build_palette(0xFF5734EC, dark=True)
BASE_PRIMARY = BASE.colors["primary"]


def _make_window() -> MainWindow:
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        return MainWindow()


def _stub_pipeline(monkeypatch: pytest.MonkeyPatch, written: list[MaterialPalette]) -> None:
    monkeypatch.setattr(apply_pipeline, "compute_material_palette_from_wallpaper", lambda **_k: BASE)

    def fake_disk(pal, *_a, **_k):  # noqa: ANN001, ANN002, ANN003
        written.append(pal)
        return DiskApplyResult(scheme_path=Path("/x"), kdeglobals_path=Path("/y"), apply_ok=True)

    monkeypatch.setattr(apply_pipeline.plasma_scheme, "apply_material_palette_to_disk", fake_disk)
    monkeypatch.setattr(
        apply_pipeline.plasma_scheme, "notify_kde_palette_change", lambda *_a, **_k: (True, "ok"),
    )
    monkeypatch.setattr(apply_pipeline, "record_applied_wallpaper_fingerprint", lambda *_a, **_k: None)
    monkeypatch.setattr(apply_pipeline, "apply_lock", contextlib.nullcontext)


# --- pipeline (used by the daemon) -------------------------------------------


def test_pipeline_applies_pins_and_records_base_palette(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    img = tmp_path / "wall.png"
    img.write_bytes(b"x")
    written: list[MaterialPalette] = []
    _stub_pipeline(monkeypatch, written)
    app = AppSettings(palette_swatch_overrides={"primary": [200, 0, 0]})

    res = apply_pipeline.generate_and_apply_from_wallpaper(
        src_path=str(img), app_settings=app, refresh_conky=False,
    )

    assert written[0].colors["primary"] == (200, 0, 0)  # pin reached the disk write
    assert res.base_palette == BASE
    rec = last_apply.read_last_apply()
    assert rec is not None and rec.src == str(img)
    assert rec.base_palette.colors["primary"] == BASE_PRIMARY  # base, not the pin
    assert rec.pid == os.getpid()


def test_pipeline_uses_saved_override_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    img = tmp_path / "pinned.png"
    img.write_bytes(b"x")
    _stub_pipeline(monkeypatch, [])
    monkeypatch.setattr(
        apply_pipeline.wp, "current_wallpaper_image_path",
        lambda *_a, **_k: pytest.fail("should not ask Plasma while an override is set"),
    )
    res = apply_pipeline.generate_and_apply_from_wallpaper(
        app_settings=AppSettings(wallpaper_override_path=str(img)), refresh_conky=False,
    )
    assert res.src == str(img)


# --- daemon ------------------------------------------------------------------


def test_daemon_pauses_while_override_is_set(monkeypatch: pytest.MonkeyPatch) -> None:
    app = AppSettings(
        wallpaper_daemon_enabled=True,
        auto_apply_on_wallpaper_change=True,
        wallpaper_override_path="/some/image.png",
        last_applied_wallpaper_fingerprint="",
    )
    ticks = {"n": 0}

    def fake_sleep(_s: float) -> None:
        ticks["n"] += 1
        if ticks["n"] >= 5:
            wallpaper_daemon._STOP = True

    monkeypatch.setattr(wallpaper_daemon.time, "sleep", fake_sleep)
    monkeypatch.setattr(wallpaper_daemon, "load_app_settings", lambda: app)
    monkeypatch.setattr(wallpaper_daemon, "wallpaper_fingerprint", lambda _m: "fp-new")
    monkeypatch.setattr(
        wallpaper_daemon, "generate_and_apply_from_wallpaper",
        lambda **_k: pytest.fail("daemon applied while an override was set"),
    )
    wallpaper_daemon._STOP = False
    wallpaper_daemon.run_loop(app)


def test_instance_lock_is_exclusive(tmp_path: Path) -> None:
    lock = tmp_path / "daemon.lock"
    first = try_acquire_exclusive(lock)
    assert first is not None
    try:
        assert try_acquire_exclusive(lock) is None
        assert is_locked_elsewhere(lock)
    finally:
        first.close()
    assert not is_locked_elsewhere(lock)


def test_daemon_refuses_second_instance(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(wallpaper_daemon, "pid_dir", lambda: tmp_path)
    holder = try_acquire_exclusive(wallpaper_daemon.instance_lock_path())
    assert holder is not None
    try:
        monkeypatch.setattr(
            wallpaper_daemon, "run_loop", lambda *_a, **_k: pytest.fail("second daemon ran"),
        )
        assert wallpaper_daemon.main(["--foreground"]) == 1
        assert wallpaper_daemon.is_daemon_running()
    finally:
        holder.close()


# --- UI ----------------------------------------------------------------------


def test_swatch_pins_and_override_persist_across_sessions(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    img = tmp_path / "pinned.png"
    img.write_bytes(b"x")
    win = _make_window()
    try:
        win._swatch_overrides["primary"] = (1, 2, 3)
        win._manual_path.setText(str(img))
        win._on_override_path_changed()
    finally:
        win.close()

    disk = load_app_settings()
    assert disk.palette_swatch_overrides == {"primary": [1, 2, 3]}
    assert disk.wallpaper_override_path == str(img)

    win = _make_window()
    try:
        assert win._swatch_overrides == {"primary": (1, 2, 3)}
        assert win._manual_path.text() == str(img)
        # A fresh preview keeps the pins and the base palette separate.
        win._on_preview_worker_finished(BASE)
        assert win._swatch_overrides == {"primary": (1, 2, 3)}
        assert win._last_palette == BASE
        assert win._effective_palette().colors["primary"] == (1, 2, 3)
        # Clearing the override is saved too.
        win._on_clear_override()
        assert load_app_settings().wallpaper_override_path == ""
    finally:
        win.close()


def test_preview_does_not_restart_conky(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    win = _make_window()
    try:
        with patch(
            "plasmacolorizer.ui.main_window.conky_presets.refresh_running_presets",
            side_effect=AssertionError("preview restarted Conky"),
        ):
            win._on_preview_worker_finished(BASE)
    finally:
        win.close()


def test_ui_follows_daemon_apply_but_ignores_its_own(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    save_app_settings(AppSettings())
    win = _make_window()
    try:
        path = last_apply.last_apply_path()
        path.parent.mkdir(parents=True, exist_ok=True)

        def write(pid: int, src: str) -> None:
            path.write_text(json.dumps({
                "src": src, "pid": pid, "timestamp": 1.0, "is_dark": True,
                "colors": {k: list(v) for k, v in BASE.colors.items()},
            }))
            # Make sure the mtime differs from the previous write.
            st = path.stat()
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))

        write(os.getpid(), "/mine.jpg")
        win._on_last_apply_tick()
        assert win._last_palette is None  # our own write: ignored

        write(os.getpid() + 1, "/daemon.jpg")
        win._on_last_apply_tick()
        assert win._last_palette == BASE
        assert win._path_display.text() == "/daemon.jpg"
    finally:
        win.close()
