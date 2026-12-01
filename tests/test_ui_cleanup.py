"""Step 6: simplified Colorizer tab behaviour."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication, QMessageBox

from plasmacolorizer.core.app_settings import AppSettings, load_app_settings, save_app_settings
from plasmacolorizer.core.palette import build_palette, rgb_to_hex
from plasmacolorizer.ui.main_window import MainWindow
from plasmacolorizer.workers import WorkerResult

PAL = build_palette(0xFF5734EC, dark=True)


@pytest.fixture
def win(qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):  # noqa: ANN201
    monkeypatch.setenv("HOME", str(tmp_path))
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        w = MainWindow()
    yield w
    w.close()


def _tab_names(w: MainWindow) -> list[str]:
    tabs = w.centralWidget()
    return [tabs.tabText(i) for i in range(tabs.count())]


def test_tabs_and_single_apply_button(win: MainWindow) -> None:
    assert _tab_names(win) == ["Colorizer", "Terminal", "Conky", "Troubleshooting", "Log"]
    assert win._apply_btn.text() == "Apply"
    assert not hasattr(win, "_preview_btn") and not hasattr(win, "_apply_plasma_btn")
    assert not win._advanced_box.isVisibleTo(win)
    win._advanced_toggle.setChecked(True)
    assert win._advanced_box.isVisibleTo(win)


@pytest.mark.parametrize(
    ("mode", "auto", "daemon"),
    [("off", False, False), ("app", True, False), ("always", True, True)],
)
def test_auto_mode_combo_drives_settings(win: MainWindow, mode: str, auto: bool, daemon: bool) -> None:
    with patch.object(win, "_ensure_wallpaper_daemon_running"), \
         patch("plasmacolorizer.ui.main_window.wallpaper_daemon.install_autostart"), \
         patch("plasmacolorizer.ui.main_window.wallpaper_daemon.uninstall_autostart"), \
         patch("plasmacolorizer.ui.main_window.wallpaper_daemon.stop_daemon"):
        # Start from a different mode so the change always fires.
        win._set_combo_data(win._auto_mode_combo, "app" if mode != "app" else "off")
        win._set_combo_data(win._auto_mode_combo, mode)
    disk = load_app_settings()
    assert (disk.auto_apply_on_wallpaper_change, disk.wallpaper_daemon_enabled) == (auto, daemon)


def test_auto_mode_combo_loads_from_settings(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    save_app_settings(AppSettings(auto_apply_on_wallpaper_change=False))
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        w = MainWindow()
    try:
        assert w._auto_mode_combo.currentData() == "off"
    finally:
        w.close()


def test_choose_image_and_back_to_plasma(win: MainWindow, tmp_path: Path) -> None:
    img = tmp_path / "pick.png"
    img.write_bytes(b"x")
    assert not win._use_plasma_btn.isEnabled()
    with patch("plasmacolorizer.ui.main_window.QFileDialog.getOpenFileName", return_value=(str(img), "")):
        win._on_choose_override_image()
    assert load_app_settings().wallpaper_override_path == str(img)
    assert win._use_plasma_btn.isEnabled()
    assert "pick.png" in win._override_note.text()
    win._on_use_plasma_wallpaper()
    assert load_app_settings().wallpaper_override_path == ""
    assert not win._use_plasma_btn.isEnabled()
    assert "Following the Plasma wallpaper" in win._override_note.text()


def test_swatches_show_hex_codes(win: MainWindow) -> None:
    win._on_preview_worker_finished(PAL)
    assert win._swatch_hex_labels[0].text() == rgb_to_hex(PAL.colors["primary"])
    assert "Preview ready" in win._apply_status.text()


def test_palette_options_trigger_debounced_preview(win: MainWindow) -> None:
    win._set_combo_data(win._style_combo, "vibrant")
    assert win._preview_debounce.isActive()
    assert load_app_settings().palette_style == "vibrant"


def test_successful_apply_reports_inline_not_popup(win: MainWindow, tmp_path: Path) -> None:
    result = WorkerResult(
        src=str(tmp_path / "w.png"), palette=PAL, scheme_path=tmp_path / "x",
        kdeglobals_path=tmp_path / "y", apply_ok=True, notify_ok=True,
    )
    with patch.object(win, "_ensure_wallpaper_daemon_running"), \
         patch.object(QMessageBox, "information", side_effect=AssertionError("popup")), \
         patch("plasmacolorizer.ui.main_window.plasma_scheme.collect_apply_diagnostics", return_value=[]):
        win._on_worker_finished(result)
    assert win._apply_status.text().startswith("Applied at")


def test_terminal_tab_autosaves(win: MainWindow) -> None:
    from plasmacolorizer.core.terminal_settings import load_terminal_settings

    win._term_opacity.setValue(55)
    assert win._term_autosave_timer.isActive()
    win._term_autosave_timer.timeout.emit()
    assert load_terminal_settings().opacity == pytest.approx(0.55)
