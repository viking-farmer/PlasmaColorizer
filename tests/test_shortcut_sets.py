"""Shortcuts widget: Plasma (KDE) vs Konveyor shortcut sets with a quick switch."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication

from plasmacolorizer.conky import presets
from plasmacolorizer.conky.settings_store import (
    ConkySettings,
    ConkyShortcut,
    default_conky_shortcuts,
    default_konveyor_shortcuts,
    load_conky_settings,
    save_conky_settings,
)
from plasmacolorizer.core.palette import build_palette
from plasmacolorizer.ui.main_window import MainWindow

PAL = build_palette(0xFF5734EC, dark=True)


def test_legacy_settings_keep_plasma_rows_and_get_konveyor_defaults() -> None:
    s = ConkySettings.from_json_dict({"conky_shortcuts": [{"label": "Mine", "keys": "Meta+M"}]})
    assert s.conky_shortcut_set == "plasma"
    assert s.active_shortcuts() == [ConkyShortcut("Mine", "Meta+M")]
    assert s.shortcuts_for("konveyor") == default_konveyor_shortcuts()


def test_sets_roundtrip_and_unknown_set_falls_back() -> None:
    s = ConkySettings()
    s.set_shortcuts_for("konveyor", [ConkyShortcut("K", "Meta+K")])
    s.conky_shortcut_set = "konveyor"
    save_conky_settings(s)
    back = load_conky_settings()
    assert back.active_shortcuts() == [ConkyShortcut("K", "Meta+K")]
    assert back.shortcuts_for("plasma") == default_conky_shortcuts()
    assert ConkySettings.from_json_dict({"conky_shortcut_set": "bogus"}).conky_shortcut_set == "plasma"


@pytest.mark.parametrize(("set_id", "expect", "absent"), [
    ("plasma", "Launcher", "Cheat sheet"),
    ("konveyor", "Cheat sheet", "Launcher"),
])
def test_panel_renders_active_set(set_id: str, expect: str, absent: str) -> None:
    s = ConkySettings()
    s.conky_shortcut_set = set_id
    save_conky_settings(s)
    body = presets.render_preset("shortcuts", PAL).read_text(encoding="utf-8")
    assert f"${{color1}}{expect}${{alignr}}" in body
    assert absent not in body


@pytest.fixture
def win(qapp: QApplication):  # noqa: ANN201
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        w = MainWindow()
    yield w
    w.close()


def _labels(w: MainWindow) -> list[str]:
    return [sc.label for sc in w._shortcuts_from_table()]


def test_quick_switch_swaps_table_saves_and_refreshes(win: MainWindow) -> None:
    assert win._conky_shortcut_set_combo.currentData() == "plasma"
    assert _labels(win)[0] == "Launcher"
    with patch.object(win, "_refresh_shortcuts_panel") as refresh:
        win._set_combo_data(win._conky_shortcut_set_combo, "konveyor")
    refresh.assert_called_once()
    assert _labels(win)[0] == "Cheat sheet"
    assert load_conky_settings().conky_shortcut_set == "konveyor"


def test_unsaved_edits_survive_switching_back(win: MainWindow) -> None:
    win._conky_shortcut_append("Draft row", "Meta+D")
    with patch.object(win, "_refresh_shortcuts_panel"):
        win._set_combo_data(win._conky_shortcut_set_combo, "konveyor")
        win._set_combo_data(win._conky_shortcut_set_combo, "plasma")
    assert "Draft row" in _labels(win)
    # Not saved to disk until Save shortcuts.
    assert all(sc.label != "Draft row" for sc in load_conky_settings().shortcuts_for("plasma"))


def test_save_and_reset_only_touch_the_selected_set(win: MainWindow) -> None:
    with patch.object(win, "_refresh_shortcuts_panel"):
        win._set_combo_data(win._conky_shortcut_set_combo, "konveyor")
        win._conky_shortcut_append("Extra", "Meta+X")
        win._conky_shortcuts_save_clicked()
    s = load_conky_settings()
    assert s.shortcuts_for("konveyor")[-1] == ConkyShortcut("Extra", "Meta+X")
    assert s.shortcuts_for("plasma") == default_conky_shortcuts()
    win._conky_shortcut_reset_defaults()
    assert _labels(win) == [sc.label for sc in default_konveyor_shortcuts()]
