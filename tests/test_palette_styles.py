"""Palette style / contrast / seed extraction tests."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from PIL import Image

from materialyoucolor.hct import Hct

from plasmacolorizer.core import palette as pal
from plasmacolorizer.core.app_settings import AppSettings

SEED = 0xFF5734EC  # saturated violet


def _chroma(rgb: tuple[int, int, int]) -> float:
    return Hct.from_int(pal.rgb_tuple_to_argb_u(rgb)).chroma


@pytest.mark.parametrize("style", list(pal.PALETTE_STYLES))
def test_every_style_builds_full_palette(style: str) -> None:
    p = pal.build_palette(SEED, dark=True, style=style)
    for key in ("primary", "onPrimary", "surface", "surfaceContainer", "primaryDim", "onSurface"):
        assert key in p.colors


def test_style_actually_changes_output() -> None:
    tonal = pal.build_palette(SEED, dark=True, style="tonal_spot")
    vibrant = pal.build_palette(SEED, dark=True, style="vibrant")
    assert tonal.colors["primary"] != vibrant.colors["primary"]
    # Vibrant keeps far more colour in surfaces and accents than tonal spot.
    assert _chroma(vibrant.colors["surfaceContainer"]) > _chroma(tonal.colors["surfaceContainer"])
    assert _chroma(vibrant.colors["primary"]) > _chroma(tonal.colors["primary"])


def test_contrast_changes_output() -> None:
    std = pal.build_palette(SEED, dark=True, contrast=0.0)
    high = pal.build_palette(SEED, dark=True, contrast=1.0)
    assert std.colors != high.colors


def test_unknown_style_falls_back_to_default() -> None:
    assert pal.normalize_palette_style("bogus") == pal.DEFAULT_PALETTE_STYLE
    assert pal.normalize_palette_style(None) == pal.DEFAULT_PALETTE_STYLE
    assert pal.build_palette(SEED, dark=True, style="bogus") == pal.build_palette(SEED, dark=True)


def test_colourful_image_seed_matches_its_colour(tmp_path: Path) -> None:
    path = tmp_path / "red.png"
    Image.new("RGB", (64, 64), (200, 30, 30)).save(path)
    res = pal.seed_from_image(str(path))
    assert not res.low_chroma
    hue = Hct.from_int(res.argb).hue
    assert hue < 40 or hue > 340  # red, not the Google-blue fallback


def test_grey_image_does_not_become_google_blue(tmp_path: Path) -> None:
    # Varied grey tones (like a B&W photo): Material's scorer filters them all
    # out and would return its Google-blue fallback.
    rng = random.Random(1)
    img = Image.new("RGB", (128, 128))
    img.putdata([(v, v, v + 3) for v in (rng.randint(20, 230) for _ in range(128 * 128))])
    path = tmp_path / "grey.png"
    img.save(path)
    res = pal.seed_from_image(str(path))
    assert res.low_chroma
    assert res.argb != 0xFF4285F4
    assert Hct.from_int(res.argb).chroma < 10


def test_settings_roundtrip_and_legacy_file() -> None:
    s = AppSettings.from_json_dict({"palette_style": "content", "palette_contrast": 0.3})
    assert (s.palette_style, s.palette_contrast) == ("content", 0.3)
    # Old settings.json with only the removed bias key loads with defaults.
    legacy = AppSettings.from_json_dict({"primary_bias_strength": 0.2})
    assert (legacy.palette_style, legacy.palette_contrast) == ("tonal_spot", 0.0)
