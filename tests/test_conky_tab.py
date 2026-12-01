"""Conky tab: grouped layout, autosave, targeted panel refresh."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication, QPushButton, QScrollArea

from plasmacolorizer.conky.settings_store import ConkySettings, load_conky_settings, save_conky_settings
from plasmacolorizer.ui.main_window import MainWindow


@pytest.fixture
def win(qapp: QApplication):  # noqa: ANN201
    save_conky_settings(ConkySettings())
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        w = MainWindow()
    yield w
    w.close()


def _fire(w: MainWindow) -> set[str]:
    """Run the pending autosave now; return which panels it asked to refresh."""
    assert w._conky_autosave_timer.isActive()
    with patch.object(w, "_refresh_conky_panels") as refresh:
        w._conky_autosave_timer.stop()
        w._run_conky_autosave()
    return refresh.call_args.args[0]


def test_layout_is_scrollable_and_recover_lives_on_troubleshooting(win: MainWindow) -> None:
    conky_page = win.centralWidget().widget(2)
    assert conky_page.findChild(QScrollArea) is not None
    texts = [b.text() for b in conky_page.findChildren(QPushButton)]
    assert "Recover Plasma desktop" not in texts
    assert "Save Conky settings" not in texts
    trouble = win.centralWidget().widget(3)
    assert "Recover Plasma desktop" in [b.text() for b in trouble.findChildren(QPushButton)]
    assert not win._conky_adv_box.isVisibleTo(win)


def test_loading_does_not_autosave(win: MainWindow) -> None:
    assert not getattr(win, "_conky_autosave_timer", None) or not win._conky_autosave_timer.isActive()


def test_theme_change_saves_and_refreshes_all_panels(win: MainWindow) -> None:
    combo = win._conky_theme_combo
    idx = (combo.currentIndex() + 1) % combo.count()
    win._conky_theme_combo.setCurrentIndex(idx)
    targets = _fire(win)
    assert targets == {"system", "shortcuts", "verse", "weather"}
    assert load_conky_settings().conky_theme_id == win._conky_theme_combo.itemData(idx)


def test_position_change_refreshes_only_that_panel(win: MainWindow) -> None:
    combo = win._conky_position_combos["verse"]
    combo.setCurrentIndex((combo.currentIndex() + 1) % combo.count())
    assert _fire(win) == {"verse"}
    assert load_conky_settings().conky_preset_positions["verse"] == combo.currentData()


def test_weather_and_esv_refresh_their_panels(win: MainWindow) -> None:
    win._conky_weather_city.setText("Oslo")
    win._conky_weather_city.editingFinished.emit()
    win._conky_esv_key.setText("abc123")
    win._conky_esv_key.editingFinished.emit()
    assert _fire(win) == {"weather", "verse"}
    s = load_conky_settings()
    assert (s.weather_city, s.esv_api_key) == ("Oslo", "abc123")
