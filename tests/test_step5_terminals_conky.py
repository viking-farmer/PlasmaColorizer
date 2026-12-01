"""Step 5: Konsole reload / defaults / cursor, Alacritty import, Conky settings."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from plasmacolorizer.core import dbus_cli, konsole_scheme as ks
from plasmacolorizer.core import terminals
from plasmacolorizer.core.palette import build_palette

PAL = build_palette(0xFF5734EC, dark=True)


# --- dbus_cli ------------------------------------------------------------------


def test_gvariant_and_reply_parsing() -> None:
    assert dbus_cli.gvariant_str("Profile 1") == "'Profile 1'"
    assert dbus_cli.gvariant_str("it's") == "'it\\'s'"
    assert dbus_cli.parse_string("('Profile 1',)") == "Profile 1"
    assert dbus_cli.parse_string("()") is None


# --- Konsole live reload -----------------------------------------------------


class FakeKonsole:
    def __init__(self, sessions: dict[str, str]) -> None:
        self.sessions = dict(sessions)
        self.calls: list[tuple[str, str]] = []

    def gdbus_call(self, dest, path, method, *args, **_k):  # noqa: ANN001, ANN002, ANN003
        node = path.rsplit("/", 1)[-1]
        if method.endswith(".profile"):
            return True, f"('{self.sessions[node]}',)"
        if method.endswith(".setProfile"):
            name = dbus_cli.parse_string(args[0])
            self.calls.append((node, name))
            self.sessions[node] = name
            return True, "()"
        raise AssertionError(method)


def test_reload_toggles_only_themed_sessions(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeKonsole({"1": "Profile 1", "2": "Work", "3": ks.KONSOLE_SCHEME_ALT_ID})
    monkeypatch.setattr(dbus_cli, "list_names", lambda: ["org.kde.konsole-42", "org.kde.KWin"])
    monkeypatch.setattr(dbus_cli, "child_nodes", lambda dest, path: ["1", "2", "3"])
    monkeypatch.setattr(dbus_cli, "gdbus_call", fake.gdbus_call)

    ok, msg = ks.reload_open_konsole_sessions("Profile 1")

    assert ok
    assert fake.calls == [
        ("1", ks.KONSOLE_SCHEME_ALT_ID), ("1", "Profile 1"),  # toggled and back
        ("3", "Profile 1"),  # stuck on the mirror → restored
    ]
    assert fake.sessions["2"] == "Work"  # other profile untouched
    assert "reloaded 2" in msg and "1 on other profiles" in msg


def test_reload_reports_no_konsole_honestly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dbus_cli, "list_names", lambda: ["org.kde.KWin"])
    ok, msg = ks.reload_open_konsole_sessions("Profile 1")
    assert ok and msg == "no open Konsole windows"


# --- Konsole profile ---------------------------------------------------------


def test_default_profile_written_when_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    ks.patch_konsole_profile_color_scheme(cursor=(1, 2, 3))
    rc = ks.konsolerc_path().read_text(encoding="utf-8")
    assert "[Desktop Entry]\nDefaultProfile=Profile 1.profile" in rc
    prof = (ks.konsole_dir() / "Profile 1.profile").read_text(encoding="utf-8")
    assert "ColorScheme=PlasmaColorizer" in prof
    assert "[Cursor Options]" in prof and "CustomCursorColor=1,2,3" in prof
    assert "UseCustomCursorColor=true" in prof


def test_existing_default_profile_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    rc = ks.konsolerc_path()
    rc.parent.mkdir(parents=True, exist_ok=True)
    rc.write_text("[Desktop Entry]\nDefaultProfile=Mine.profile\n", encoding="utf-8")
    prof = ks.konsole_dir() / "Mine.profile"
    prof.parent.mkdir(parents=True, exist_ok=True)
    prof.write_text("[General]\nName=Mine\n\n[Appearance]\nColorScheme=Old\n", encoding="utf-8")

    ks.patch_konsole_profile_color_scheme(cursor=(9, 8, 7))

    assert "DefaultProfile=Mine.profile" in rc.read_text(encoding="utf-8")
    text = prof.read_text(encoding="utf-8")
    assert "ColorScheme=PlasmaColorizer" in text and "CustomCursorColor=9,8,7" in text


def test_konsole_backend_passes_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict = {}
    monkeypatch.setattr(ks, "apply_konsole_scheme", lambda pal, **kw: seen.update(kw) or (True, "ok"))
    from plasmacolorizer.core.terminal_settings import TerminalSettings

    terminals._apply_konsole(PAL, TerminalSettings(accent_override="#112233"))
    assert seen["cursor"] == (0x11, 0x22, 0x33)


# --- Alacritty import --------------------------------------------------------

THEME = Path("/home/u/.config/alacritty/plasmacolorizer.toml")


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, f'[general]\nimport = ["{THEME}"]\n'),
        (
            "[font]\nsize = 11\n",
            f'[general]\nimport = ["{THEME}"]\n\n[font]\nsize = 11\n',
        ),
        (
            "live_config_reload = true\n\n[font]\nsize = 11\n",
            f'live_config_reload = true\n\n[general]\nimport = ["{THEME}"]\n\n[font]\nsize = 11\n',
        ),
        (
            "[general]\nworking_directory = \"/tmp\"\n\n[font]\nsize = 11\n",
            f'[general]\nimport = ["{THEME}"]\nworking_directory = "/tmp"\n\n[font]\nsize = 11\n',
        ),
        (
            '[general]\nimport = ["/a.toml"]\n',
            f'[general]\nimport = ["{THEME}", "/a.toml"]\n',
        ),
        ("import = []\n[font]\n", f'import = ["{THEME}"]\n[font]\n'),
    ],
)
def test_alacritty_import_lands_in_general(tmp_path: Path, before: str | None, after: str) -> None:
    main = tmp_path / "alacritty.toml"
    if before is not None:
        main.write_text(before, encoding="utf-8")
    terminals._ensure_alacritty_import(main, THEME)
    assert main.read_text(encoding="utf-8") == after
    terminals._ensure_alacritty_import(main, THEME)  # idempotent
    assert main.read_text(encoding="utf-8") == after


def test_alacritty_result_is_valid_toml(tmp_path: Path) -> None:
    import tomllib

    main = tmp_path / "alacritty.toml"
    main.write_text("[window]\nopacity = 0.9\n\n[font]\nsize = 11\n", encoding="utf-8")
    terminals._ensure_alacritty_import(main, THEME)
    data = tomllib.loads(main.read_text(encoding="utf-8"))
    assert data["general"]["import"] == [str(THEME)]
    assert "import" not in data["font"]


# --- Dolphin / Conky settings -------------------------------------------------


def test_conky_save_keeps_app_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    from plasmacolorizer.conky.settings_store import load_conky_settings, save_conky_settings
    from plasmacolorizer.core.app_settings import AppSettings, load_app_settings, save_app_settings

    save_app_settings(AppSettings(palette_style="vibrant", last_applied_wallpaper_fingerprint="fp"))
    s = load_conky_settings()
    s.weather_city = "Oslo"
    save_conky_settings(s)
    app = load_app_settings()
    assert app.palette_style == "vibrant" and app.last_applied_wallpaper_fingerprint == "fp"
    assert load_conky_settings().weather_city == "Oslo"


# --- UI ----------------------------------------------------------------------


def _win(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN202
    from plasmacolorizer.ui.main_window import MainWindow

    monkeypatch.setenv("HOME", str(tmp_path))
    with patch.object(MainWindow, "_startup_autodetect_preview"):
        return MainWindow()


def test_conky_transparency_is_saved(qapp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:  # noqa: ANN001
    from plasmacolorizer.conky.settings_store import load_conky_settings

    win = _win(tmp_path, monkeypatch)
    try:
        with patch("plasmacolorizer.ui.main_window.conky_presets.apply_panel_opacity_to_running"):
            win._conky_panel_transparency.setValue(40)
        win._save_conky_panel_opacity()
        assert load_conky_settings().conky_panel_opacity == pytest.approx(0.6)
    finally:
        win.close()


def test_apply_uses_terminal_tab_values_and_label_follows(
    qapp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,  # noqa: ANN001
) -> None:
    from plasmacolorizer.core.terminal_settings import load_terminal_settings

    win = _win(tmp_path, monkeypatch)
    try:
        assert win._apply_konsole_scheme.text() == "Theme terminal on apply (Konsole)"
        idx = win._term_combo.findData("xterm")
        win._term_combo.setCurrentIndex(idx)
        assert "xterm" in win._apply_konsole_scheme.text().lower()
        win._term_opacity.setValue(70)
        win._save_terminal_settings_for_apply()  # called at the start of every apply
        saved = load_terminal_settings()
        assert saved.terminal_id == "xterm" and saved.opacity == pytest.approx(0.7)
    finally:
        win.close()


def test_reload_reports_konsole_dbus_security_block(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dbus_cli, "list_names", lambda: ["org.kde.konsole-42"])
    monkeypatch.setattr(dbus_cli, "child_nodes", lambda dest, path: ["1"])

    def call(dest, path, method, *args, **_k):  # noqa: ANN001, ANN002, ANN003
        if method.endswith(".profile"):
            return True, "('Profile 1',)"
        return False, (
            "GDBus.Error:org.freedesktop.DBus.Error.AccessDenied: "
            "Security sensitive DBus API is disabled in the settings."
        )

    monkeypatch.setattr(dbus_cli, "gdbus_call", call)
    ok, msg = ks.reload_open_konsole_sessions("Profile 1")
    assert ok  # the scheme was written; Konsole just declines live switching
    assert "reloaded 0" in msg and "1 session(s) refresh from the rewritten scheme file" in msg
    assert "failed" not in msg
