"""Where BackBuzz keeps things."""

from __future__ import annotations

import os
from pathlib import Path

APP_ID = "dev.backbuzz.BackBuzz"

SOBER_ID = "org.vinegarhq.Sober"
GAME_OUTPUT = "HEADLESS-1"
MACRO_OUTPUT = "HEADLESS-2"
GAME_SIZE = (1920, 1080)
MACRO_SIZE = (1024, 640)  # Revolution's window is ~600×420; keep it legible in the live view


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    return Path(value) if value else Path.home() / fallback


def real_runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))


def hidden_runtime_dir() -> Path:
    """The hidden session's own XDG_RUNTIME_DIR. Separate on purpose: its own
    Wayland socket, its own Flatpak instance dir and document portal, and no
    PulseAudio socket, so the hidden game is silent unless audio is turned on."""
    return real_runtime_dir() / "backbuzz"


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "backbuzz"


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / "backbuzz"


def config_file() -> Path:
    return config_dir() / "config.toml"


def events_file() -> Path:
    return state_dir() / "events.jsonl"


def sober_config_file() -> Path:
    return Path.home() / ".var/app" / SOBER_ID / "config/sober/config.json"


GPU_VENDORS = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}


def render_nodes() -> list[tuple[str, str]]:
    """(/dev/dri/renderD*, vendor name) for each GPU."""
    nodes = []
    for node in sorted(Path("/sys/class/drm").glob("renderD*")):
        try:
            vendor = (node / "device/vendor").read_text().strip()
        except OSError:
            continue
        nodes.append((f"/dev/dri/{node.name}", GPU_VENDORS.get(vendor, vendor)))
    return nodes


def pick_render_node(prefer: str = "NVIDIA") -> tuple[str, str]:
    """The render node of the preferred vendor (render node numbers can change
    between boots, the vendor can't). Falls back to the first GPU."""
    nodes = render_nodes()
    for node, vendor in nodes:
        if vendor == prefer:
            return node, vendor
    return nodes[0] if nodes else ("/dev/dri/renderD128", "unknown")
