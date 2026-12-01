"""Step 4: scheme colours must reach Plasma unchanged and the Style must follow them live."""

from __future__ import annotations

from pathlib import Path

import pytest

from plasmacolorizer.core import plasma_scheme as ps
from plasmacolorizer.core.palette import build_palette
from plasmacolorizer.core.plasma_scheme import SchemeApplyChoices

PAL = build_palette(0xFF5734EC, dark=True)


def test_kdeglobals_drops_accent_color(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    kdg = ps.kdeglobals_path()
    kdg.parent.mkdir(parents=True, exist_ok=True)
    kdg.write_text(
        "[General]\nAccentColor=200,193,237\nColorScheme=Old\nkeep=1\n\n[KDE]\nAccentColor=9,9,9\n",
        encoding="utf-8",
    )
    ps.apply_to_kdeglobals(PAL, SchemeApplyChoices())
    text = kdg.read_text(encoding="utf-8")
    general = text.split("[General]", 1)[1].split("\n[", 1)[0]
    assert "AccentColor=" not in general
    assert "accentColorFromWallpaper=false" in general
    assert "keep=1" in general
    assert "ColorScheme=PlasmaColorizer" in general
    assert "[KDE]\nAccentColor=9,9,9" in text  # other sections untouched


def test_links_choice_survives_into_kdeglobals(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    ps.apply_to_kdeglobals(PAL, SchemeApplyChoices(links="primaryFixed"))
    text = ps.kdeglobals_path().read_text(encoding="utf-8")
    view = text.split("[Colors:View]", 1)[1].split("\n[", 1)[0]
    r, g, b = PAL.colors["primaryFixed"]
    assert f"ForegroundLink={r},{g},{b}" in view


def test_desktop_theme_has_no_colors_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    root = ps.plasma_desktop_theme_dir()
    root.mkdir(parents=True, exist_ok=True)
    (root / "colors").write_text("[Colors:Window]\nBackgroundNormal=1,2,3\n", encoding="utf-8")
    ps.write_plasma_desktop_theme(PAL, fallback_theme_id="default")
    assert not (root / "colors").exists()  # stale file from older versions removed
    assert (root / "metadata.json").is_file()
    assert "FallbackTheme=default" in (root / "plasmarc").read_text(encoding="utf-8")


def test_notify_never_sets_plasma_accent(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(ps, "apply_plasma_colorscheme_live", lambda: (True, "cs ok"))
    monkeypatch.setattr(ps, "plasmashell_dbus_ready", lambda: True)
    monkeypatch.setattr(ps, "_gdbus_call", lambda *a, **_k: calls.append(a) or (True, "()"))
    ok, msg = ps.notify_kde_palette_change(PAL)
    assert ok
    dests = [c[0] for c in calls]
    assert dests == ["org.kde.KWin"]
    assert "accentColor" not in msg


def test_plasmashell_dbus_ready_parses_gdbus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ps, "_gdbus_call", lambda *a, **_k: (True, "(true,)"))
    assert ps.plasmashell_dbus_ready()
    monkeypatch.setattr(ps, "_gdbus_call", lambda *a, **_k: (True, "(false,)"))
    assert not ps.plasmashell_dbus_ready()
    monkeypatch.setattr(ps, "_gdbus_call", lambda *a, **_k: (False, "no bus"))
    assert not ps.plasmashell_dbus_ready()


def test_post_apply_runs_off_ui_and_respects_restart_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    from plasmacolorizer import workers

    restarts: list[int] = []
    monkeypatch.setattr(workers.plasma_scheme, "notify_kde_palette_change", lambda *a, **k: (True, "ok"))
    monkeypatch.setattr(
        workers.plasma_scheme, "restart_plasmashell", lambda **k: restarts.append(1) or (True, "re"),
    )
    monkeypatch.setattr(
        "plasmacolorizer.conky.presets.refresh_running_presets",
        lambda pal: (_ for _ in ()).throw(RuntimeError("conky boom")),
    )
    log: list[str] = []
    out = workers.run_post_apply(PAL, None, restart_plasma=False, emit=log.append)
    assert out.notify_ok and not out.restarted and restarts == []
    assert any("Conky refresh failed" in m for m in log)  # Conky errors never break apply
    out = workers.run_post_apply(PAL, None, restart_plasma=True, emit=log.append)
    assert out.restarted and restarts == [1]


def test_ui_finish_handler_does_no_blocking_refresh(
    qapp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,  # noqa: ANN001
) -> None:
    from unittest.mock import patch

    from plasmacolorizer.ui.main_window import MainWindow
    from plasmacolorizer.workers import WorkerResult

    monkeypatch.setenv("HOME", str(tmp_path))
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        win = MainWindow()
    try:
        result = WorkerResult(
            src=str(tmp_path / "w.png"), palette=PAL, scheme_path=tmp_path / "x",
            kdeglobals_path=tmp_path / "y", apply_ok=True, notify_ok=True,
        )
        win._suppress_apply_dialogs = True
        boom = AssertionError("blocking call on the UI thread")
        with patch.object(ps, "notify_kde_palette_change", side_effect=boom), \
             patch.object(ps, "restart_plasmashell", side_effect=boom), \
             patch("plasmacolorizer.ui.main_window.conky_presets.refresh_running_presets",
                   side_effect=boom), \
             patch.object(win, "_ensure_wallpaper_daemon_running"):
            win._on_worker_finished(result)
        assert win._last_palette == PAL
    finally:
        win.close()
