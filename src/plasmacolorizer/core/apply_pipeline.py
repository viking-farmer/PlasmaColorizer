"""Headless generate+apply pipeline shared by the UI worker and wallpaper daemon."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from plasmacolorizer.core import wallpaper as wp
from plasmacolorizer.core.app_settings import (
    AppSettings,
    load_app_settings,
    swatch_overrides_to_tuples,
)
from plasmacolorizer.core.last_apply import write_last_apply
from plasmacolorizer.core.locks import apply_lock, apply_lock_path
from plasmacolorizer.core.logger import get_logger
from plasmacolorizer.core.palette import MaterialPalette, merge_palette_color_overrides
from plasmacolorizer.core import plasma_scheme
from plasmacolorizer.core.plasma_scheme import DiskApplyResult, SchemeApplyChoices
from plasmacolorizer.core.wallpaper_watch import record_applied_wallpaper_fingerprint
from plasmacolorizer.workers import compute_material_palette_from_wallpaper


# Kept for backwards compatibility; the lock now lives in core.locks.
APPLY_LOCK_PATH = apply_lock_path()


@dataclass
class PipelineResult:
    src: str
    palette: MaterialPalette
    disk: DiskApplyResult
    notify_ok: bool
    notify_msg: str
    restarted_plasma: bool = False
    restart_msg: str = ""
    #: Palette before manual swatch pins (``palette`` is what was written).
    base_palette: MaterialPalette | None = None
    conky_msgs: tuple[str, ...] = ()


def scheme_choices_from_settings(app: AppSettings) -> SchemeApplyChoices:
    links = app.scheme_links.strip() if app.scheme_links else None
    if links == "":
        links = None
    return SchemeApplyChoices(
        accent=app.scheme_accent or "primary",
        emphasis=app.scheme_emphasis or "secondary",
        links=links,
        strong_panel_tint=app.plasma_strong_panel_tint,
    )


def dark_mode_from_settings(app: AppSettings) -> bool | None:
    mode = (app.dark_mode or "follow").strip().lower()
    if mode == "dark":
        return True
    if mode == "light":
        return False
    return None


def resolve_wallpaper_for_apply(
    app: AppSettings,
    *,
    src_path: str | None = None,
) -> str:
    src_path = src_path or app.wallpaper_override_path or None
    if src_path:
        path = Path(src_path)
        if not path.is_file():
            raise FileNotFoundError(f"Wallpaper image not found: {src_path}")
        return str(path)
    return wp.current_wallpaper_image_path(app.wallpaper_monitor)


def generate_and_apply_from_wallpaper(
    *,
    src_path: str | None = None,
    app_settings: AppSettings | None = None,
    log_prefix: str = "",
    allow_plasmashell_restart: bool = True,
    refresh_conky: bool = True,
) -> PipelineResult:
    """Quantize wallpaper, write scheme files, and refresh the live KDE session.

    ``allow_plasmashell_restart`` must be False for the wallpaper daemon: quitting
    plasmashell from a background process (``kquitapp`` / unit restart) has left
    the desktop dead when the shell did not come back under systemd.
    """
    log = get_logger()
    app = app_settings or load_app_settings()
    prefix = f"{log_prefix} " if log_prefix else ""
    src = resolve_wallpaper_for_apply(app, src_path=src_path)
    choices = scheme_choices_from_settings(app)
    dark = dark_mode_from_settings(app)

    with apply_lock():
        log.info("%sgenerate+apply from %s", prefix, src)
        base = compute_material_palette_from_wallpaper(
            src_path=src,
            style=app.palette_style,
            contrast=app.palette_contrast,
            dark=dark,
            quality=app.quantizer_quality,
            log=log,
        )
        pins = swatch_overrides_to_tuples(app.palette_swatch_overrides)
        palette = merge_palette_color_overrides(base, pins)
        if pins:
            log.info("%sapplying %d pinned swatch colour(s)", prefix, len(pins))
        disk = plasma_scheme.apply_material_palette_to_disk(
            palette, choices, app_settings=app,
        )
        if not disk.apply_ok:
            return PipelineResult(
                src=src,
                palette=palette,
                disk=disk,
                notify_ok=False,
                notify_msg=disk.apply_error,
                base_palette=base,
            )

        notify_ok, notify_msg = plasma_scheme.notify_kde_palette_change(
            palette,
            choices=choices,
        )
        restarted = False
        restart_msg = ""
        # Soft DBus / plasma-apply-* refresh is enough for wallpaper auto-apply.
        # A full plasmashell restart is UI-opt-in only (and never from the daemon).
        if allow_plasmashell_restart and app.restart_plasma_after_apply:
            restarted, restart_msg = plasma_scheme.restart_plasmashell()
        elif not allow_plasmashell_restart and app.restart_plasma_after_apply:
            restart_msg = "plasmashell restart skipped (daemon soft-apply only)"

        record_applied_wallpaper_fingerprint(src)
        try:
            write_last_apply(src, base)
        except OSError as exc:
            log.warning("%scould not write last_apply.json: %s", prefix, exc)

    conky_msgs: list[str] = []
    if refresh_conky:
        try:
            from plasmacolorizer.conky.presets import refresh_running_presets

            conky_msgs = refresh_running_presets(palette)
            for msg in conky_msgs:
                log.info("%s%s", prefix, msg)
        except Exception as exc:  # noqa: BLE001 — Conky must never break an apply
            log.warning("%sConky refresh failed: %s", prefix, exc)

    return PipelineResult(
        src=src,
        palette=palette,
        disk=disk,
        notify_ok=notify_ok,
        notify_msg=notify_msg,
        restarted_plasma=restarted,
        restart_msg=restart_msg,
        base_palette=base,
        conky_msgs=tuple(conky_msgs),
    )
