"""Revolution Macro (Linux Flatpak beta) adapter.

Revolution's Linux build is a Flatpak handed out on its Discord. Its app ID
isn't published, so it's detected from the installed apps unless set in the
config. How it sends input and finds Roblox is checked before first use (see
README "Revolution check").
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from backbuzz.config import Config

_NAME = re.compile(r"revolution", re.I)


def installed_apps() -> list[str]:
    try:
        out = subprocess.run(["flatpak", "list", "--app", "--columns=application"],
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return out.stdout.split()


def detect_app_id(cfg: Config) -> str | None:
    apps = installed_apps()
    if cfg.revolution_app_id:
        return cfg.revolution_app_id if cfg.revolution_app_id in apps else None
    matches = [a for a in apps if _NAME.search(a)]
    return matches[0] if matches else None


def version(app_id: str) -> str:
    try:
        out = subprocess.run(["flatpak", "info", app_id], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    for line in out.stdout.splitlines():
        key, _, value = line.strip().partition(":")
        if key.strip().lower() == "version":
            return value.strip()
    return ""


def install_bundle_argv(path: str) -> list[str]:
    """Install (or update) a single-file .flatpak bundle for this user only."""
    return ["flatpak", "install", "--user", "--noninteractive", "--assumeyes", "--bundle", path]


def launch_argv(app_id: str) -> list[str]:
    """Run Revolution with its device access taken away.

    Revolution's Flatpak asks for devices=all so it can write to /dev/uinput,
    a kernel-level fake keyboard that would type into the user's real desktop.
    Without devices it can't; on sway it then uses the Wayland virtual
    keyboard/pointer, which only reach the hidden desktop (verified
    2026-12-18: no input devices created, compositor detected as sway).
    --device=dri keeps the GPU (incl. /dev/nvidia*) for its AI models.
    Hyprland's IPC sockets are hidden too, so it can't move real windows.
    """
    return ["flatpak", "run", "--nodevice=all", "--device=dri",
            "--nofilesystem=xdg-run/hypr", app_id]


START_KEY = "F1"  # Revolution's Start hotkey (only while its window has focus)
STOP_KEY = "F3"
WINDOW_APP_ID = "Revolution Macro"  # its Wayland app_id


def _state_dir(app_id: str) -> Path:
    return Path.home() / ".var/app" / app_id / ".local/state/RevolutionMacro"


def clear_gpu_crash_verdict(app_id: str) -> bool:
    """Make Revolution use the GPU again. Call only while Revolution isn't running.

    Revolution writes gpu/ep-inflight.json when it opens its first CUDA session
    and never removes it, even after a good run. On its next start it reads
    that leftover as "the app died while creating a CUDA session", writes a
    crashed gpu/probe-verdict.json and runs its AI on the CPU (about 8 frames/s
    instead of ~19). Seen 2026-12-19: every start after a GPU run fell back.
    So before each start BackBuzz removes the stale marker, and any crashed
    verdict already written. Returns True if a crashed verdict was cleared."""
    gpu = _state_dir(app_id) / "gpu"
    (gpu / "ep-inflight.json").unlink(missing_ok=True)
    verdict = gpu / "probe-verdict.json"
    try:
        data = json.loads(verdict.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    if not data.get("crashed"):
        return False
    verdict.unlink(missing_ok=True)
    return True


# "[Model] Starting inference thread for model bss_ocr (backend: ort-cuda)"
_THREAD = re.compile(r"inference thread for model (\S+) \(backend: (ort-[a-z]+)\)")
_GPU_BACKENDS = ("ort-cuda", "ort-rocm", "ort-migraphx")
_AI_FPS = re.compile(r"AI Timing \[\d+ frames, ([\d.]+) FPS\]")


def ai_status(log_path: Path) -> dict:
    """Which processor Revolution's AI runs on and how many frames it checks
    per second, from the tail of its log. Empty dict when unknown."""
    try:
        with log_path.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200_000))
            tail = f.read().decode(errors="replace")
    except OSError:
        return {}
    out: dict = {}
    models: dict[str, str] = {}
    for model, backend in _THREAD.findall(tail):
        models[model] = backend  # the last thread started for each model wins
    if models:
        out["backend"] = "gpu" if any(b in _GPU_BACKENDS for b in models.values()) else "cpu"
    fps = _AI_FPS.findall(tail)
    if fps:
        out["fps"] = float(fps[-1])
    return out


def settings_file() -> Path:
    import os
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "RevolutionMacro/settings.yaml"


_ROBLOX_FPS = re.compile(r"^(\s*robloxFPS:\s*)(\d+)[ \t]*$", re.M)


def set_roblox_fps(fps: int, path: Path | None = None) -> bool:
    """Set Revolution's "Roblox FPS" (robloxFPS in its settings.yaml). Revolution
    writes it into Roblox's FramerateCap and times its movements by it, so it
    is the game's real frame rate. Only call while Revolution isn't running:
    it keeps its settings in memory. Returns True if the file changed."""
    path = path or settings_file()
    try:
        text = path.read_text()
    except FileNotFoundError:
        return False
    m = _ROBLOX_FPS.search(text)
    if not m or int(m.group(2)) == int(fps):
        return False
    tmp = path.with_name(path.name + ".backbuzz.tmp")
    tmp.write_text(text[:m.start(2)] + str(int(fps)) + text[m.end(2):])
    tmp.chmod(path.stat().st_mode & 0o777)
    tmp.replace(path)
    return True


def _log_contains(log_path: Path, needle: str) -> bool:
    try:
        return needle in log_path.read_text(errors="replace")
    except OSError:
        return False


def is_ready(log_path: Path) -> bool:
    """Revolution finished loading (its UI accepts Start from here on)."""
    return _log_contains(log_path, "preload sequence complete")


def macro_started(log_path: Path) -> bool:
    """A macro run began (Start took effect)."""
    return _log_contains(log_path, "Executing routine")
