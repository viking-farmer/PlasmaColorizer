"""The app's own stylesheet follows the generated palette."""

from __future__ import annotations

from unittest.mock import patch

import pytest
from PyQt6.QtWidgets import QApplication

from plasmacolorizer.core.palette import build_palette, rgb_to_hex
from plasmacolorizer.ui import style
from plasmacolorizer.ui.main_window import MainWindow


def _lum(hx: str) -> float:
    def ch(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hx[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_default_stylesheet_is_the_original_dark_skin() -> None:
    assert style.APP_STYLESHEET == style.build_stylesheet()
    assert "#3a8eef" in style.APP_STYLESHEET and "#0f0f14" in style.APP_STYLESHEET
    assert "{" in style.APP_STYLESHEET and "{{" not in style.APP_STYLESHEET


@pytest.mark.parametrize("dark", [True, False])
@pytest.mark.parametrize("seed", [0xFF5734EC, 0xFFC8283C, 0xFF2E7D32, 0xFF888888])
def test_palette_roles_are_readable(seed: int, dark: bool) -> None:
    roles = style.roles_from_palette(build_palette(seed, dark=dark, style="vibrant"))
    assert _contrast(roles["text"], roles["bg"]) >= 4.5
    assert _contrast(roles["text"], roles["card"]) >= 4.5
    assert _contrast(roles["text_strong"], roles["field"]) >= 4.5
    assert _contrast(roles["on_accent"], roles["accent"]) >= 4.5
    assert _contrast(roles["on_secondary"], roles["secondary"]) >= 4.5
    assert _contrast(roles["on_selection"], roles["selection"]) >= 4.5
    # Light palettes give a light app, dark palettes a dark one.
    assert (_lum(roles["bg"]) < 0.2) == dark


def test_window_restyles_from_shown_palette(qapp: QApplication) -> None:
    before = qapp.styleSheet()
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        w = MainWindow()
    try:
        w.show()
        pal = build_palette(0xFFC8283C, dark=False, style="vibrant")
        w._on_preview_worker_finished(pal)
        qss = qapp.styleSheet()
        assert rgb_to_hex(pal.colors["primary"]) in qss  # buttons use the palette accent
        assert rgb_to_hex(pal.colors["surfaceContainerLowest"]) in qss
        # Pinning a swatch restyles too (the app previews the effective palette).
        w._swatch_overrides["primary"] = (1, 2, 3)
        w._refresh_color_previews()
        assert "#010203" in qapp.styleSheet()
    finally:
        w.close()
        qapp.setStyleSheet(before)


def test_hidden_window_does_not_restyle(qapp: QApplication) -> None:
    before = qapp.styleSheet()
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        w = MainWindow()
    try:
        w._on_preview_worker_finished(build_palette(0xFFC8283C, dark=True))
        assert qapp.styleSheet() == before
    finally:
        w.close()
