"""Regression tests: UI settings saves must not clobber disk state the daemon relies on."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication

from plasmacolorizer.core import kde_prefs
from plasmacolorizer.core.app_settings import AppSettings, load_app_settings, save_app_settings
from plasmacolorizer.ui.main_window import MainWindow


def _make_window() -> MainWindow:
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        return MainWindow()


def test_opening_window_does_not_overwrite_saved_settings(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    save_app_settings(AppSettings(
        apply_konsole_scheme=False,
        dolphin_follow_system_colorscheme=False,
        wallpaper_monitor=1,
        dark_mode="light",
        scheme_accent="tertiary",
        palette_style="vibrant",
        palette_contrast=0.5,
        quantizer_quality=7,
        wallpaper_daemon_enabled=False,
        last_applied_wallpaper_fingerprint="abc",
    ))
    win = _make_window()
    try:
        disk = load_app_settings()
        assert disk.apply_konsole_scheme is False
        assert disk.dolphin_follow_system_colorscheme is False
        assert disk.wallpaper_monitor == 1
        assert disk.dark_mode == "light"
        assert disk.scheme_accent == "tertiary"
        assert disk.palette_style == "vibrant"
        assert disk.palette_contrast == 0.5
        assert disk.quantizer_quality == 7
        assert disk.wallpaper_daemon_enabled is False
        assert disk.last_applied_wallpaper_fingerprint == "abc"
        # UI reflects disk too.
        assert not win._wallpaper_daemon.isChecked()
        assert not win._apply_konsole_scheme.isChecked()
        assert win._style_combo.currentData() == "vibrant"
        assert win._contrast_slider.value() == 50
    finally:
        win.close()


def test_ui_save_preserves_applied_fingerprint(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    save_app_settings(AppSettings(last_applied_wallpaper_fingerprint="/img.jpg|1|2"))
    win = _make_window()
    try:
        win._apply_konsole_scheme.toggle()  # triggers a UI save
        win._save_app_settings_from_ui()
        assert load_app_settings().last_applied_wallpaper_fingerprint == "/img.jpg|1|2"
    finally:
        win.close()


def test_generate_re_detects_wallpaper_instead_of_stale_path(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    old = tmp_path / "old.png"
    new = tmp_path / "new.png"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    win = _make_window()
    try:
        win._path_display.setText(str(old))
        with patch(
            "plasmacolorizer.ui.main_window.wp.current_wallpaper_image_path",
            return_value=str(new),
        ):
            assert win._resolve_wallpaper_path(silent=True) == str(new)
        # An explicit override still wins.
        win._manual_path.setText(str(old))
        assert win._resolve_wallpaper_path(silent=True) == str(old)
    finally:
        win.close()


@pytest.mark.parametrize(
    ("kdeglobals", "expected"),
    [
        # Our own scheme name must not decide; fall through to the Global Theme.
        ("[General]\nColorScheme=PlasmaColorizer\n[KDE]\nLookAndFeelPackage=org.kde.breeze.desktop\n", False),
        ("[General]\nColorScheme=PlasmaColorizer\n[KDE]\nLookAndFeelPackage=org.kde.breezedark.desktop\n", True),
        ("[General]\nColorScheme=PlasmaColorizer\n[KDE]\nLookAndFeelPackage=org.manjaro.breath-dark.desktop\n", True),
        # A third-party scheme with an explicit hint wins over the Global Theme.
        ("[General]\nColorScheme=BreezeLight\n[KDE]\nLookAndFeelPackage=org.kde.breezedark.desktop\n", False),
        ("[General]\nColorScheme=BreezeDark\n", True),
        # Nothing to go on → dark.
        ("[General]\nColorScheme=PlasmaColorizer\n", True),
    ],
)
def test_dark_preference_detection(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kdeglobals: str, expected: bool,
) -> None:
    path = tmp_path / "kdeglobals"
    path.write_text(kdeglobals, encoding="utf-8")
    monkeypatch.setattr(kde_prefs, "kdeglobals_path", lambda: str(path))
    assert kde_prefs.is_plasma_dark_scheme_preferred() is expected
