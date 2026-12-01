"""Dolphin color-scheme pinning (dolphinrc)."""

from __future__ import annotations

from pathlib import Path

import pytest

from plasmacolorizer.core.dolphin_prefs import (
    dolphin_cohesion_warnings,
    patch_dolphin_follow_system_colorscheme,
    read_dolphin_pinned_scheme,
)


def test_patch_dolphin_follow_system_colorscheme(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = tmp_path / ".config"
    cfg.mkdir(parents=True)
    (cfg / "dolphinrc").write_text(
        "[UiSettings]\nColorScheme=MaterialYouDark\n",
        encoding="utf-8",
    )
    ok, msg = patch_dolphin_follow_system_colorscheme()
    assert ok
    assert "MaterialYouDark" in msg
    assert read_dolphin_pinned_scheme() is None  # key removed = follow system


def test_patch_dolphin_replaces_legacy_star_and_keeps_other_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = tmp_path / ".config"
    cfg.mkdir(parents=True)
    rc = cfg / "dolphinrc"
    rc.write_text(
        "[General]\nColorScheme=keepme\n\n[UiSettings]\nColorScheme=*\nOther=1\n",
        encoding="utf-8",
    )
    ok, _msg = patch_dolphin_follow_system_colorscheme()
    assert ok
    text = rc.read_text(encoding="utf-8")
    assert "[UiSettings]\nOther=1" in text
    assert "ColorScheme=keepme" in text  # other sections untouched
    assert read_dolphin_pinned_scheme() is None
    ok, msg = patch_dolphin_follow_system_colorscheme()
    assert ok and "already" in msg


def test_dolphin_cohesion_warnings_stale_pin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = tmp_path / ".config"
    cfg.mkdir(parents=True)
    (cfg / "dolphinrc").write_text(
        "[UiSettings]\nColorScheme=MaterialYouDark\n",
        encoding="utf-8",
    )
    warnings = dolphin_cohesion_warnings()
    assert len(warnings) == 1
    assert "MaterialYouDark" in warnings[0]


def test_dolphin_cohesion_warnings_clear_after_patch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = tmp_path / ".config"
    cfg.mkdir(parents=True)
    (cfg / "dolphinrc").write_text(
        "[UiSettings]\nColorScheme=MaterialYouDark\n",
        encoding="utf-8",
    )
    patch_dolphin_follow_system_colorscheme()
    assert dolphin_cohesion_warnings() == []
