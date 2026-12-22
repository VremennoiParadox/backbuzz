"""Sober (Roblox on Linux) helpers: the temporary "hidden profile" settings and
launching Roblox on the user's real desktop for "Play myself".

The hidden profile only touches the keys it needs and remembers their previous
values, so restoring never clobbers settings the user changed meanwhile.

Note: Sober ignores DFIntTaskSchedulerTargetFps (tested 2026-12-18: still 240
FPS), so there is no FPS cap here. Roblox's own in-game frame-rate setting is
the way to cap it.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from backbuzz import paths

log = logging.getLogger(__name__)

_MISSING = "__backbuzz_missing__"


def _read(path: Path) -> tuple[str, dict]:
    text = path.read_text()
    brace = text.index("{")
    return text[:brace], json.loads(text[brace:])


def _write(path: Path, header: str, data: dict) -> None:
    tmp = path.with_suffix(".backbuzz.tmp")
    tmp.write_text(header + json.dumps(data, indent=4) + "\n")
    tmp.replace(path)


def _backup_file() -> Path:
    return paths.state_dir() / "sober-overrides.json"


def override_file() -> Path:
    import os
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    return Path(data) / "flatpak/overrides" / paths.SOBER_ID


GRAPHICS_MODES = ("performance", "balanced", "quality")


def apply_hidden_profile(path: Path | None = None, backup: Path | None = None, mute: bool = True,
                         override: Path | None = None, graphics: str | None = None) -> None:
    """For the hidden run: keep Sober open between games (so a server hop
    doesn't close Roblox under Revolution), use the chosen graphics preset,
    and, unless the user wants to hear it, take away its audio socket. The
    audio part is a Flatpak override because Revolution launches Roblox with
    the user's real runtime dir, where the sound server lives. Remembers what
    was there before, key by key."""
    path = path or paths.sober_config_file()
    backup = backup or _backup_file()
    override = override or override_file()
    wanted: dict = {"close_on_leave": False}
    if graphics in GRAPHICS_MODES:
        wanted["graphics_optimization_mode"] = graphics
    saved: dict = json.loads(backup.read_text()) if backup.exists() else {
        "override": override.read_text() if override.exists() else _MISSING, "keys": {}}
    saved.setdefault("keys", {})
    if path.exists():
        header, data = _read(path)
        for key, value in wanted.items():
            saved["keys"].setdefault(key, data.get(key, _MISSING))  # first value wins
            data[key] = value
        _write(path, header, data)
    backup.parent.mkdir(parents=True, exist_ok=True)
    backup.write_text(json.dumps(saved))
    if mute:
        _mute(override)


def _mute(override: Path) -> None:
    """Equivalent of `flatpak override --user --nosocket=pulseaudio`, merged into
    whatever override file the user already has."""
    import configparser

    cp = configparser.ConfigParser(delimiters=("=",), interpolation=None)
    cp.optionxform = str  # keep key case
    if override.exists():
        cp.read_string(override.read_text())
    if not cp.has_section("Context"):
        cp.add_section("Context")
    sockets = [x for x in cp.get("Context", "sockets", fallback="").split(";") if x and x != "pulseaudio"]
    if "!pulseaudio" not in sockets:
        sockets.append("!pulseaudio")
    cp.set("Context", "sockets", ";".join(sockets) + ";")
    override.parent.mkdir(parents=True, exist_ok=True)
    with override.open("w") as f:
        cp.write(f, space_around_delimiters=False)


def restore_profile(path: Path | None = None, backup: Path | None = None, override: Path | None = None) -> None:
    path = path or paths.sober_config_file()
    backup = backup or _backup_file()
    override = override or override_file()
    if not backup.exists():
        return
    saved = json.loads(backup.read_text())
    keys = dict(saved.get("keys", {}))
    if "close_on_leave" in saved:  # backups written by older BackBuzz versions
        keys.setdefault("close_on_leave", saved["close_on_leave"])
    if path.exists() and keys:
        header, data = _read(path)
        for key, value in keys.items():
            if value == _MISSING:
                data.pop(key, None)
            else:
                data[key] = value
        _write(path, header, data)
    if "override" in saved:
        if saved["override"] == _MISSING:
            override.unlink(missing_ok=True)
        else:
            override.write_text(saved["override"])
    backup.unlink()


def instances(runtime_dir: str) -> list[str]:
    """Flatpak instance ids of Sober tracked under one XDG_RUNTIME_DIR (the
    user's real one, or the hidden desktop's)."""
    import os
    import subprocess

    env = {"XDG_RUNTIME_DIR": runtime_dir, "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    try:
        out = subprocess.run(["flatpak", "ps", "--columns=instance,application"], env=env,
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [p[0] for p in (line.split() for line in out.splitlines()) if len(p) >= 2 and p[1] == paths.SOBER_ID]


def kill_instances(runtime_dir: str) -> None:
    """Close Sober instances tracked under one XDG_RUNTIME_DIR. `flatpak kill
    APP` doesn't always find them; killing by instance id does."""
    import os
    import subprocess

    env = {"XDG_RUNTIME_DIR": runtime_dir, "PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", "")}
    for inst in instances(runtime_dir):
        try:
            subprocess.run(["flatpak", "kill", inst], env=env, capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass


def launch_argv(url: str | None = None) -> list[str]:
    argv = ["flatpak", "run", paths.SOBER_ID]
    if url:
        argv += ["--", url]
    return argv
