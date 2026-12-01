"""Session-bus calls through the ``gdbus`` CLI.

dbus-python's shared connection is not safe from worker threads (it can
deadlock), so code that runs after an apply — often on a worker thread or in
the daemon — talks to DBus through short ``gdbus`` subprocesses instead.
"""

from __future__ import annotations

import re
import shutil
import subprocess


def gvariant_str(value: str) -> str:
    """Quote ``value`` as a GVariant string literal for a ``gdbus call`` argument."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def gdbus_call(
    dest: str, path: str, method: str, *args: str, timeout_s: float = 5.0,
) -> tuple[bool, str]:
    """``gdbus call --session``; returns ``(ok, stdout-or-error)``."""
    exe = shutil.which("gdbus")
    if not exe:
        return False, "gdbus not found in PATH"
    cmd = [
        exe, "call", "--session", "--dest", dest, "--object-path", path,
        "--method", method, "--timeout", str(max(1, int(timeout_s))), *args,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s + 2)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode == 0:
        return True, proc.stdout.strip()
    return False, (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:200]


def parse_string(out: str) -> str | None:
    """First string in a gdbus reply such as ``('Profile 1',)``."""
    m = re.search(r"'((?:[^'\\]|\\.)*)'", out)
    return m.group(1).replace("\\'", "'").replace("\\\\", "\\") if m else None


def list_names() -> list[str]:
    ok, out = gdbus_call(
        "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames",
        timeout_s=3.0,
    )
    return re.findall(r"'([^']+)'", out) if ok else []


def child_nodes(dest: str, path: str) -> list[str]:
    """Names of the child objects under ``path`` (from Introspect XML)."""
    ok, out = gdbus_call(
        dest, path, "org.freedesktop.DBus.Introspectable.Introspect", timeout_s=3.0,
    )
    if not ok:
        return []
    return re.findall(r'<node name=\\?"([^"\\]+)\\?"', out)
