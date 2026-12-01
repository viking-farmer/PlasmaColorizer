"""Read lightweight KDE preferences (dark scheme hint)."""

from __future__ import annotations

import os
import re

# Colour-scheme names PlasmaColorizer writes itself. Their names say nothing about
# dark vs light, so they must never be used as the "follow KDE" signal — otherwise
# the first apply locks "follow" into whatever the default guess was.
_OWN_SCHEME_NAMES = frozenset({"plasmacolorizer", "plasmacolorizerreload"})


def kdeglobals_path() -> str:
    return os.path.expanduser("~/.config/kdeglobals")


def _read_general_keys(text: str) -> dict[str, str]:
    """Return ``[General]`` and ``[KDE]`` keys (later sections win on clashes)."""
    out: dict[str, str] = {}
    section = ""
    for line in text.splitlines():
        line_s = line.strip()
        if line_s.startswith("[") and line_s.endswith("]"):
            section = line_s.lower()
            continue
        if section not in ("[general]", "[kde]"):
            continue
        m = re.match(r"^([^=]+?)\s*=\s*(.*?)\s*$", line_s)
        if m:
            out[m.group(1).strip()] = m.group(2).strip()
    return out


def _name_hint(name: str) -> bool | None:
    lowered = name.lower()
    if "dark" in lowered or "night" in lowered:
        return True
    if "light" in lowered:
        return False
    return None


def is_plasma_dark_scheme_preferred() -> bool:
    """Heuristic: infer whether the user wants a dark UI.

    Order:
      1. ``[General] ColorScheme`` when it is a third-party scheme whose name says
         dark / light (e.g. ``BreezeDark``, ``BreezeLight``).
      2. ``[KDE] LookAndFeelPackage`` (Global Theme): ``*dark*`` → dark, anything
         else (e.g. ``org.kde.breeze.desktop``) → light.
      3. Default to dark.
    """
    try:
        with open(kdeglobals_path(), encoding="utf-8", errors="replace") as fh:
            keys = _read_general_keys(fh.read())
    except OSError:
        return True

    scheme = keys.get("ColorScheme", "")
    if scheme and scheme.lower() not in _OWN_SCHEME_NAMES:
        hint = _name_hint(scheme)
        if hint is not None:
            return hint

    lnf = keys.get("LookAndFeelPackage", "")
    if lnf:
        hint = _name_hint(lnf)
        return hint if hint is not None else False

    return True
