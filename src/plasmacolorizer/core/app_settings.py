"""App-wide settings (Plasma shell / panel) stored in ~/.config/plasmacolorizer/settings.json."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from plasmacolorizer.conky.settings_store import config_dir, settings_path


@dataclass
class AppSettings:
    # Plasma Style to inherit SVG assets from (captured before first PlasmaColorizer apply).
    plasma_fallback_theme_id: str = ""
    # KDE taskbar/panel opacity mode: opaque | adaptive | translucent (Plasma 6 integer enum).
    plasma_panel_opacity_mode: str = "opaque"
    # Tint panel backgrounds toward primaryContainer for stronger visible accent.
    plasma_strong_panel_tint: bool = False
    # Optional per-component KDE color overrides (component_id → override dict).
    plasma_component_colors: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Write PlasmaColorizer.colorscheme and patch the default Konsole profile on apply.
    apply_konsole_scheme: bool = True
    # Set dolphinrc ColorScheme=* so Dolphin follows the global Plasma scheme.
    dolphin_follow_system_colorscheme: bool = True
    # Re-run generate+apply when the Plasma wallpaper changes (while app is open).
    auto_apply_on_wallpaper_change: bool = True
    # Background login daemon that watches wallpaper even when the UI is closed.
    # Default off: soft-apply churn at login has destabilized plasmashell.
    wallpaper_daemon_enabled: bool = False
    wallpaper_daemon_poll_interval_s: float = 3.0
    wallpaper_monitor: int = 0
    # Persisted Colorizer tab generation options (used by daemon + next UI session).
    quantizer_quality: int = 4
    # Material scheme variant (see core.palette.PALETTE_STYLES) and contrast level.
    palette_style: str = "tonal_spot"
    palette_contrast: float = 0.0
    # Manual swatch pins: Material token → [r, g, b]. Applied on top of every
    # generated palette (UI and daemon) until reset.
    palette_swatch_overrides: dict[str, list[int]] = field(default_factory=dict)
    # Explicit image to use instead of the Plasma wallpaper. While set, the
    # wallpaper daemon / in-app watcher pause so they don't revert it.
    wallpaper_override_path: str = ""
    dark_mode: str = "follow"  # follow | dark | light
    scheme_accent: str = "primary"
    scheme_emphasis: str = "secondary"
    scheme_links: str = ""
    # Full plasmashell restart after apply (UI only). Default off: soft DBus /
    # plasma-apply-* refresh is safer; kquitapp has left the desktop dead when
    # systemd's plasma-plasmashell.service (--no-respawn) did not come back.
    restart_plasma_after_apply: bool = False
    # Fingerprint of the wallpaper image last written to disk (daemon sync).
    last_applied_wallpaper_fingerprint: str = ""

    def to_json_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json_dict(cls, data: dict[str, Any] | None) -> AppSettings:
        if not data:
            return cls()
        mode = _resolve_panel_opacity_mode(data)
        raw_comp = data.get("plasma_component_colors")
        comp: dict[str, dict[str, Any]] = {}
        if isinstance(raw_comp, dict):
            for k, v in raw_comp.items():
                if isinstance(k, str) and isinstance(v, dict):
                    comp[k] = dict(v)
        return cls(
            plasma_fallback_theme_id=str(data.get("plasma_fallback_theme_id") or "").strip(),
            plasma_panel_opacity_mode=mode,
            plasma_strong_panel_tint=_opt_bool(
                data.get("plasma_strong_panel_tint"), default=False,
            ),
            plasma_component_colors=comp,
            apply_konsole_scheme=_opt_bool(data.get("apply_konsole_scheme"), default=True),
            dolphin_follow_system_colorscheme=_opt_bool(
                data.get("dolphin_follow_system_colorscheme"), default=True,
            ),
            auto_apply_on_wallpaper_change=_opt_bool(
                data.get("auto_apply_on_wallpaper_change"), default=True,
            ),
            wallpaper_daemon_enabled=_opt_bool(
                data.get("wallpaper_daemon_enabled"), default=False,
            ),
            wallpaper_daemon_poll_interval_s=_opt_positive_float(
                data.get("wallpaper_daemon_poll_interval_s"), default=3.0,
            ),
            wallpaper_monitor=_opt_int_range(data.get("wallpaper_monitor"), default=0, minimum=0),
            quantizer_quality=_opt_int_range(
                data.get("quantizer_quality"), default=4, minimum=1, maximum=10,
            ),
            palette_style=_opt_str(data.get("palette_style"), default="tonal_spot"),
            palette_contrast=_opt_float_range(data.get("palette_contrast"), default=0.0),
            palette_swatch_overrides=_parse_swatch_overrides(data.get("palette_swatch_overrides")),
            wallpaper_override_path=str(data.get("wallpaper_override_path") or "").strip(),
            dark_mode=_opt_str(data.get("dark_mode"), default="follow"),
            scheme_accent=_opt_str(data.get("scheme_accent"), default="primary"),
            scheme_emphasis=_opt_str(data.get("scheme_emphasis"), default="secondary"),
            scheme_links=_opt_str(data.get("scheme_links"), default=""),
            restart_plasma_after_apply=_opt_bool(
                data.get("restart_plasma_after_apply"), default=False,
            ),
            last_applied_wallpaper_fingerprint=str(
                data.get("last_applied_wallpaper_fingerprint") or "",
            ).strip(),
        )


def swatch_overrides_to_tuples(
    raw: dict[str, list[int]] | None,
) -> dict[str, tuple[int, int, int]]:
    return {k: (int(v[0]), int(v[1]), int(v[2])) for k, v in (raw or {}).items()}


def swatch_overrides_from_tuples(
    overrides: dict[str, tuple[int, int, int]] | None,
) -> dict[str, list[int]]:
    return {k: [int(c) & 255 for c in v[:3]] for k, v in (overrides or {}).items()}


def _parse_swatch_overrides(raw: Any) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        if isinstance(key, str) and isinstance(val, (list, tuple)) and len(val) >= 3:
            try:
                out[key] = [int(val[0]) & 255, int(val[1]) & 255, int(val[2]) & 255]
            except (TypeError, ValueError):
                continue
    return out


def _resolve_panel_opacity_mode(data: dict[str, Any]) -> str:
    raw = data.get("plasma_panel_opacity_mode")
    if isinstance(raw, str) and raw.strip().lower() in ("opaque", "adaptive", "translucent"):
        return raw.strip().lower()
    # Migrate legacy float slider settings.
    enabled = _opt_bool(data.get("plasma_panel_transparency_enabled"), default=False)
    if not enabled:
        return "opaque"
    trans = _opt_float_range(data.get("plasma_panel_transparency"), default=0.0)
    if trans > 0.5:
        return "translucent"
    if trans > 0.0:
        return "adaptive"
    return "opaque"


def _opt_bool(v: Any, *, default: bool) -> bool:
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes", "on")
    return default


def _opt_float_range(v: Any, *, default: float) -> float:
    if v is None or v == "":
        return default
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, x))


def _opt_positive_float(v: Any, *, default: float) -> float:
    if v is None or v == "":
        return default
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return max(1.0, x)


def _opt_int_range(v: Any, *, default: int, minimum: int, maximum: int | None = None) -> int:
    if v is None or v == "":
        return default
    try:
        x = int(v)
    except (TypeError, ValueError):
        return default
    if maximum is not None:
        return max(minimum, min(maximum, x))
    return max(minimum, x)


def _opt_str(v: Any, *, default: str) -> str:
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip() or default
    return str(v)


def _read_settings_json() -> dict[str, Any]:
    path = settings_path()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def load_app_settings() -> AppSettings:
    return AppSettings.from_json_dict(_read_settings_json())


def save_app_settings(settings: AppSettings) -> Path:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    merged = _read_settings_json()
    merged.update(settings.to_json_dict())
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path
