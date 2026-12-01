"""Material You palette generation from images."""

from __future__ import annotations

from dataclasses import dataclass

from materialyoucolor.dynamiccolor.color_spec import COLOR_NAMES
from materialyoucolor.dynamiccolor.material_dynamic_colors import MaterialDynamicColors
from materialyoucolor.hct import Hct
from materialyoucolor.quantize import ImageQuantizeCelebi
from materialyoucolor.scheme.scheme_content import SchemeContent
from materialyoucolor.scheme.scheme_expressive import SchemeExpressive
from materialyoucolor.scheme.scheme_fidelity import SchemeFidelity
from materialyoucolor.scheme.scheme_fruit_salad import SchemeFruitSalad
from materialyoucolor.scheme.scheme_monochrome import SchemeMonochrome
from materialyoucolor.scheme.scheme_neutral import SchemeNeutral
from materialyoucolor.scheme.scheme_rainbow import SchemeRainbow
from materialyoucolor.scheme.scheme_tonal_spot import SchemeTonalSpot
from materialyoucolor.scheme.scheme_vibrant import SchemeVibrant
from materialyoucolor.score.score import Score, ScoreOptions

DEFAULT_PALETTE_STYLE = "tonal_spot"

#: style id → (display label, short description, scheme class). Order = UI order.
PALETTE_STYLES: dict[str, tuple[str, str, type]] = {
    "tonal_spot": (
        "Tonal spot",
        "Calm, low-saturation accents (Android default). Surfaces are near-grey.",
        SchemeTonalSpot,
    ),
    "vibrant": (
        "Vibrant",
        "Saturated accents and clearly tinted surfaces — strongest wallpaper feel.",
        SchemeVibrant,
    ),
    "content": (
        "Content",
        "Keeps the wallpaper colour's own saturation; containers use the exact seed.",
        SchemeContent,
    ),
    "fidelity": (
        "Fidelity",
        "Like Content, with a tertiary colour picked to stay faithful to the image.",
        SchemeFidelity,
    ),
    "expressive": (
        "Expressive",
        "Playful: shifts hues away from the seed for more colourful combinations.",
        SchemeExpressive,
    ),
    "rainbow": (
        "Rainbow",
        "Colourful accents on neutral grey surfaces.",
        SchemeRainbow,
    ),
    "fruit_salad": (
        "Fruit salad",
        "Rotates the hue for a bold, unexpected accent colour.",
        SchemeFruitSalad,
    ),
    "neutral": (
        "Neutral",
        "Almost greyscale with a faint hint of the wallpaper colour.",
        SchemeNeutral,
    ),
    "monochrome": (
        "Monochrome",
        "Pure greyscale; ignores the wallpaper colour.",
        SchemeMonochrome,
    ),
}


def normalize_palette_style(style: str | None) -> str:
    key = (style or "").strip().lower()
    return key if key in PALETTE_STYLES else DEFAULT_PALETTE_STYLE


@dataclass(frozen=True)
class MaterialPalette:
    """RGB tuples (0–255) keyed by Material dynamic color names."""

    is_dark: bool
    colors: dict[str, tuple[int, int, int]]

    def get(self, name: str) -> tuple[int, int, int]:
        return self.colors[name]

    def as_flat_hex(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in self.colors.items():
            out[f"{k}_hex"] = rgb_to_hex(v)
            out[k] = rgb_to_hex(v)
        return out


def merge_palette_color_overrides(
    pal: MaterialPalette,
    overrides: dict[str, tuple[int, int, int]] | None,
) -> MaterialPalette:
    """Return a palette copy with only known ``pal.colors`` keys replaced (manual swatches)."""
    if not overrides:
        return pal
    colors = dict(pal.colors)
    for key, rgb in overrides.items():
        if key in colors:
            colors[key] = (int(rgb[0]) & 255, int(rgb[1]) & 255, int(rgb[2]) & 255)
    return MaterialPalette(is_dark=pal.is_dark, colors=colors)


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = rgb
    return f"#{r:02x}{g:02x}{b:02x}"


def rgb_tuple_to_argb_u(rgb: tuple[int, int, int]) -> int:
    """Pack opaque RGB into a 32-bit ``0xAARRGGBB`` value (DBus ``u`` / Qt-style)."""
    r, g, b = rgb
    return (255 << 24) | ((r & 255) << 16) | ((g & 255) << 8) | (b & 255)


# Score falls back to this Google blue when no pixel is colourful enough.
_SCORE_FALLBACK = 0xFF4285F4


@dataclass(frozen=True)
class SeedResult:
    argb: int
    #: True when the image had no colourful pixels and the seed is its most
    #: common (low-chroma) colour instead of Material's colourful pick.
    low_chroma: bool = False


def seed_from_image(path: str, quality: int = 4) -> SeedResult:
    """Pick the Material seed colour for an image.

    Material's scorer drops low-chroma colours and, if nothing is left, returns a
    fixed Google blue — so grey / black-and-white wallpapers used to produce a
    blue theme unrelated to the image. In that case fall back to the image's
    dominant colour (unfiltered), which keeps its faint hue.
    """
    result = ImageQuantizeCelebi(path, max(1, int(quality)), 128)
    if not result:
        raise ValueError(f"No colours extracted from {path!r}")
    ranked = Score.score(result, ScoreOptions(fallback_color_argb=_SCORE_FALLBACK))
    if ranked:
        top = int(ranked[0])
        # Only treat the blue as a fallback if it isn't genuinely in the image.
        if top != _SCORE_FALLBACK or _SCORE_FALLBACK in result:
            return SeedResult(top)
    unfiltered = Score.score(result, ScoreOptions(filter=False))
    if unfiltered:
        return SeedResult(int(unfiltered[0]), low_chroma=True)
    dominant = max(result.items(), key=lambda kv: kv[1])[0]
    return SeedResult(int(dominant), low_chroma=True)


def seed_color_from_image(path: str, quality: int = 4) -> int:
    """Return ARGB int suitable for Hct / dynamic scheme."""
    return seed_from_image(path, quality).argb


def build_palette(
    seed_argb: int,
    *,
    dark: bool,
    contrast: float = 0.0,
    style: str = DEFAULT_PALETTE_STYLE,
) -> MaterialPalette:
    """Build a Material palette. ``contrast`` is Material's level (-1 … 1; 0 = standard)."""
    scheme_cls = PALETTE_STYLES[normalize_palette_style(style)][2]
    level = max(-1.0, min(1.0, float(contrast)))
    scheme = scheme_cls(Hct.from_int(seed_argb), bool(dark), level, spec_version="2025")
    mdc = MaterialDynamicColors(spec="2025")
    colors: dict[str, tuple[int, int, int]] = {}
    for name in COLOR_NAMES:
        col = getattr(mdc, name)
        rgba = col.get_rgba(scheme)
        colors[name] = (int(rgba[0]), int(rgba[1]), int(rgba[2]))
    return MaterialPalette(is_dark=dark, colors=colors)
