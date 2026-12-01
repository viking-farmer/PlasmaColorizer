"""Background workers for CPU-heavy image / palette tasks.

This module deliberately avoids ``dbus-python``: it does not behave well
when called from arbitrary Python threads (it can deadlock indefinitely on
the session bus). Wallpaper resolution stays on the main thread; the
post-apply refresh below only uses subprocesses (``plasma-apply-colorscheme``,
``gdbus``, ``systemctl``), which are thread-safe.

Only deterministic, thread-safe work runs here:

  1. quantize the wallpaper image into a seed color (materialyoucolor),
  2. apply the optional primary color bias,
  3. build a full Material You palette,
  4. optionally write the ``.colors`` file, ``kdeglobals``, and desktop theme
     (see ``plasma_scheme.apply_material_palette_to_disk``).
"""

from __future__ import annotations

import traceback
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from plasmacolorizer.core import kde_prefs
from plasmacolorizer.core import palette as pal
from plasmacolorizer.core import plasma_scheme
from plasmacolorizer.core.locks import apply_lock
from plasmacolorizer.core.logger import get_logger
from plasmacolorizer.core.app_settings import AppSettings
from plasmacolorizer.core.palette import MaterialPalette, merge_palette_color_overrides
from plasmacolorizer.core.plasma_scheme import SchemeApplyChoices


@dataclass
class WorkerResult:
    src: str
    palette: MaterialPalette
    scheme_path: Path
    kdeglobals_path: Path | None
    apply_ok: bool
    apply_error: str = ""
    choices: SchemeApplyChoices | None = None
    konsole_error: str = ""
    dolphin_error: str = ""
    dolphin_note: str = ""
    #: Generated palette before manual swatch pins (``palette`` = what was written).
    base_palette: MaterialPalette | None = None
    # Post-apply refresh (run on the worker thread so the window never freezes).
    notify_ok: bool = False
    notify_msg: str = ""
    restart_requested: bool = False
    restarted: bool = False
    restart_msg: str = ""
    conky_msgs: tuple[str, ...] = ()


@dataclass
class PostApplyOutcome:
    notify_ok: bool
    notify_msg: str
    restart_requested: bool
    restarted: bool
    restart_msg: str
    conky_msgs: tuple[str, ...]


def run_post_apply(
    palette: MaterialPalette,
    choices: SchemeApplyChoices | None,
    *,
    restart_plasma: bool,
    emit,
) -> PostApplyOutcome:
    """Refresh the live session after the scheme is on disk (thread-safe)."""
    emit("Refreshing KDE: plasma-apply-colorscheme + KWin…")
    notify_ok, notify_msg = plasma_scheme.notify_kde_palette_change(palette, choices=choices)
    emit(notify_msg)
    restarted = False
    restart_msg = ""
    if restart_plasma:
        emit("Restarting plasmashell (full panel / launcher reload)…")
        restarted, restart_msg = plasma_scheme.restart_plasmashell()
        emit(restart_msg)
    conky_msgs: list[str] = []
    try:
        from plasmacolorizer.conky.presets import refresh_running_presets

        conky_msgs = refresh_running_presets(palette)
        for msg in conky_msgs:
            emit(msg)
    except Exception as exc:  # noqa: BLE001 — Conky must never break an apply
        emit(f"Conky refresh failed: {exc}")
    return PostApplyOutcome(
        notify_ok=notify_ok,
        notify_msg=notify_msg,
        restart_requested=restart_plasma,
        restarted=restarted,
        restart_msg=restart_msg,
        conky_msgs=tuple(conky_msgs),
    )


def _post_fields(post: PostApplyOutcome) -> dict:
    return {
        "notify_ok": post.notify_ok,
        "notify_msg": post.notify_msg,
        "restart_requested": post.restart_requested,
        "restarted": post.restarted,
        "restart_msg": post.restart_msg,
        "conky_msgs": post.conky_msgs,
    }


def compute_material_palette_from_wallpaper(
    *,
    src_path: str,
    dark: bool | None,
    quality: int,
    style: str = pal.DEFAULT_PALETTE_STYLE,
    contrast: float = 0.0,
    log=None,
) -> MaterialPalette:
    """Quantize image and build a Material You palette (no disk writes)."""
    log = log or get_logger()
    src = src_path
    if not Path(src).is_file():
        raise FileNotFoundError(f"Wallpaper image not found: {src}")

    log.debug("quantize %s", src)
    seed_res = pal.seed_from_image(src, quality=quality)
    seed = seed_res.argb
    log.debug("seed argb = 0x%08x", seed)
    if seed_res.low_chroma:
        log.info(
            "Wallpaper has almost no colour; using its dominant tone 0x%08x as seed "
            "(Neutral or Monochrome styles may suit it best).",
            seed,
        )

    if dark is None:
        dark = kde_prefs.is_plasma_dark_scheme_preferred()
    else:
        dark = bool(dark)

    style = pal.normalize_palette_style(style)
    log.debug("palette style=%s contrast=%.2f dark=%s", style, contrast, dark)
    return pal.build_palette(seed, dark=dark, contrast=contrast, style=style)


class PreviewPaletteWorker(QObject):
    """CPU-only path: wallpaper → MaterialPalette (no scheme files)."""

    finished = pyqtSignal(object)  # MaterialPalette
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(
        self,
        *,
        src_path: str,
        dark: bool | None,
        quality: int,
        style: str = pal.DEFAULT_PALETTE_STYLE,
        contrast: float = 0.0,
    ) -> None:
        super().__init__()
        self._src_path = src_path
        self._style = pal.normalize_palette_style(style)
        self._contrast = contrast
        self._dark = dark
        self._quality = quality
        self._log = get_logger()

    def _emit(self, msg: str) -> None:
        self.progress.emit(msg)

    def run(self) -> None:
        log = self._log
        log.info("PreviewPaletteWorker.run() started")
        try:
            self._emit(f"Source image: {self._src_path}")
            self._emit(f"Quantizing image (quality={self._quality})...")
            label = pal.PALETTE_STYLES[self._style][0]
            self._emit(f"Palette style: {label}, contrast {self._contrast * 100:.0f}%")
            if self._dark is None:
                self._emit("Resolving dark/light from KDE preferences…")
            else:
                self._emit(f"Dark mode (forced): {bool(self._dark)}")
            self._emit("Building Material You palette…")
            mpl = compute_material_palette_from_wallpaper(
                src_path=self._src_path,
                style=self._style,
                contrast=self._contrast,
                dark=self._dark,
                quality=self._quality,
                log=log,
            )
            self._emit("Preview palette ready (not yet written to disk).")
            self.finished.emit(mpl)
        except Exception as exc:  # noqa: BLE001
            log.exception("PreviewPaletteWorker raised")
            tb = traceback.format_exc(limit=4)
            self.failed.emit(f"{exc}\n\n{tb}")


class ApplyPaletteWorker(QObject):
    """Write an existing MaterialPalette to scheme files + kdeglobals + desktop theme."""

    finished = pyqtSignal(object)  # WorkerResult
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(
        self,
        *,
        src_path: str,
        palette: MaterialPalette,
        choices: SchemeApplyChoices | None,
        app_settings: AppSettings | None = None,
        base_palette: MaterialPalette | None = None,
        restart_plasma: bool = False,
    ) -> None:
        super().__init__()
        self._src = src_path
        self._palette = palette
        self._base_palette = base_palette
        self._restart_plasma = restart_plasma
        self._choices = choices
        self._app_settings = app_settings
        self._log = get_logger()

    def _emit(self, msg: str) -> None:
        self.progress.emit(msg)

    def run(self) -> None:
        log = self._log
        log.info("ApplyPaletteWorker.run() started")
        try:
            self._emit("Writing Plasma .colors file and kdeglobals…")
            with apply_lock():
                disk = plasma_scheme.apply_material_palette_to_disk(
                    self._palette, self._choices, app_settings=self._app_settings,
                )
            if not disk.apply_ok:
                self._emit(f"kdeglobals write failed: {disk.apply_error}")
                self.finished.emit(WorkerResult(
                    src=self._src,
                    palette=self._palette,
                    scheme_path=disk.scheme_path,
                    kdeglobals_path=None,
                    apply_ok=False,
                    apply_error=disk.apply_error,
                    choices=self._choices,
                    base_palette=self._base_palette,
                ))
                return
            self._emit(f"Scheme written: {disk.scheme_path}")
            self._emit(f"kdeglobals updated: {disk.kdeglobals_path}")
            if disk.desktop_theme_path:
                self._emit(f"Desktop theme: {disk.desktop_theme_path}")
            if disk.desktop_theme_error:
                self._emit(
                    f"Desktop theme / plasmarc step failed (Qt apps still updated): "
                    f"{disk.desktop_theme_error}"
                )
            if disk.konsole_error:
                self._emit(f"Konsole theming: {disk.konsole_error}")
            if disk.dolphin_error:
                self._emit(f"Dolphin theming: {disk.dolphin_error}")
            elif disk.dolphin_note:
                self._emit(f"Dolphin: {disk.dolphin_note}")
            post = run_post_apply(
                self._palette, self._choices,
                restart_plasma=self._restart_plasma, emit=self._emit,
            )
            self._emit("Apply finished.")
            self.finished.emit(WorkerResult(
                src=self._src,
                palette=self._palette,
                scheme_path=disk.scheme_path,
                kdeglobals_path=disk.kdeglobals_path,
                apply_ok=True,
                apply_error="",
                choices=self._choices,
                base_palette=self._base_palette,
                konsole_error=disk.konsole_error,
                dolphin_error=disk.dolphin_error,
                dolphin_note=disk.dolphin_note,
                **_post_fields(post),
            ))
        except Exception as exc:  # noqa: BLE001
            log.exception("ApplyPaletteWorker raised")
            tb = traceback.format_exc(limit=4)
            self.failed.emit(f"{exc}\n\n{tb}")


class GenerateSchemeWorker(QObject):
    """One-shot: build palette from wallpaper and apply to disk (same as Preview + Apply)."""

    finished = pyqtSignal(object)  # WorkerResult
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)

    def __init__(
        self,
        *,
        src_path: str,
        dark: bool | None,
        quality: int,
        style: str = pal.DEFAULT_PALETTE_STYLE,
        contrast: float = 0.0,
        choices: SchemeApplyChoices | None = None,
        swatch_overrides: dict[str, tuple[int, int, int]] | None = None,
        app_settings: AppSettings | None = None,
        restart_plasma: bool = False,
    ) -> None:
        super().__init__()
        self._src_path = src_path
        self._style = pal.normalize_palette_style(style)
        self._contrast = contrast
        self._dark = dark
        self._quality = quality
        self._choices = choices
        self._swatch_overrides = dict(swatch_overrides) if swatch_overrides else {}
        self._restart_plasma = restart_plasma
        self._app_settings = app_settings
        self._log = get_logger()

    def _emit(self, msg: str) -> None:
        self.progress.emit(msg)

    def run(self) -> None:
        log = self._log
        log.info("GenerateSchemeWorker.run() started")
        try:
            self._emit(f"Source image: {self._src_path}")
            self._emit(f"Quantizing image (quality={self._quality})...")
            label = pal.PALETTE_STYLES[self._style][0]
            self._emit(f"Palette style: {label}, contrast {self._contrast * 100:.0f}%")
            if self._dark is None:
                dark = kde_prefs.is_plasma_dark_scheme_preferred()
                self._emit(f"Dark mode (follow KDE): {dark}")
            else:
                dark = bool(self._dark)
                self._emit(f"Dark mode (forced): {dark}")

            self._emit("Building Material You palette...")
            mpl = compute_material_palette_from_wallpaper(
                src_path=self._src_path,
                style=self._style,
                contrast=self._contrast,
                dark=self._dark,
                quality=self._quality,
                log=log,
            )
            base = mpl
            if self._swatch_overrides:
                mpl = merge_palette_color_overrides(mpl, self._swatch_overrides)
                self._emit("Applied manual swatch overrides before writing scheme.")

            self._emit("Writing Plasma .colors file and kdeglobals…")
            with apply_lock():
                disk = plasma_scheme.apply_material_palette_to_disk(
                    mpl, self._choices, app_settings=self._app_settings,
                )
            if not disk.apply_ok:
                self._emit(disk.apply_error)
                self.finished.emit(WorkerResult(
                    src=self._src_path,
                    palette=mpl,
                    scheme_path=disk.scheme_path,
                    kdeglobals_path=None,
                    apply_ok=False,
                    apply_error=disk.apply_error,
                    choices=self._choices,
                    base_palette=base,
                ))
                return

            self._emit(f"Scheme written: {disk.scheme_path}")
            self._emit(f"kdeglobals updated: {disk.kdeglobals_path}")
            if disk.desktop_theme_path:
                self._emit(f"Desktop theme: {disk.desktop_theme_path}")
            if disk.desktop_theme_error:
                self._emit(
                    f"Desktop theme / plasmarc step failed (Qt apps still updated): "
                    f"{disk.desktop_theme_error}"
                )
            if disk.konsole_error:
                self._emit(f"Konsole theming: {disk.konsole_error}")
            if disk.dolphin_error:
                self._emit(f"Dolphin theming: {disk.dolphin_error}")
            elif disk.dolphin_note:
                self._emit(f"Dolphin: {disk.dolphin_note}")
            post = run_post_apply(
                mpl, self._choices,
                restart_plasma=self._restart_plasma, emit=self._emit,
            )
            self._emit("Worker finished")
            self.finished.emit(WorkerResult(
                src=self._src_path,
                palette=mpl,
                scheme_path=disk.scheme_path,
                kdeglobals_path=disk.kdeglobals_path,
                apply_ok=True,
                apply_error="",
                choices=self._choices,
                base_palette=base,
                konsole_error=disk.konsole_error,
                dolphin_error=disk.dolphin_error,
                dolphin_note=disk.dolphin_note,
                **_post_fields(post),
            ))

        except Exception as exc:  # noqa: BLE001
            log.exception("GenerateSchemeWorker raised")
            tb = traceback.format_exc(limit=4)
            self.failed.emit(f"{exc}\n\n{tb}")


class GeocodeSearchWorker(QObject):
    """Run Open-Meteo geocoding off the UI thread (stdlib urllib in ``fetch``)."""

    finished = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, query: str) -> None:
        super().__init__()
        self._query = query

    def run(self) -> None:
        try:
            from plasmacolorizer.conky.fetch import geocode_search

            hits = geocode_search(self._query)
            self.finished.emit(hits)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
