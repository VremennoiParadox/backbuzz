"""Spike: drive HiddenSession end to end. Joins BSS hidden, checks the FPS cap,
screenshots, then stops everything and restores Sober's config."""
import json
import logging
import os
import socket
import subprocess
import sys

from gi.repository import GLib

from backbuzz import paths, sober
from backbuzz.session import HiddenSession

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
loop = GLib.MainLoop()
s = HiddenSession()
out = sys.argv[1]


def inp(*msgs):
    import time
    c = socket.socket(socket.AF_UNIX)
    c.connect(s.input_socket)
    f = c.makefile("rwb")
    for m in msgs:
        f.write(json.dumps(m).encode() + b"\n")
        f.flush()
        f.readline()
        time.sleep(0.05)
    c.close()


def started(err):
    if err:
        print("START FAILED:", err)
        loop.quit()
        return
    print("session up:", s.wayland_display)
    sober.apply_hidden_profile(60)
    s.launch(sober.launch_argv("roblox://placeId=1537690962"), "sober.log")
    GLib.timeout_add_seconds(50, in_game)


def in_game():
    print("hidden apps:", s.running_apps(), "windows:", [w["app_id"] for w in s.windows()])
    inp({"op": "key", "key": "Shift_L", "down": True}, {"op": "tap", "key": "F5"},
        {"op": "key", "key": "Shift_L", "down": False})
    GLib.timeout_add_seconds(4, shoot_a)
    return False


def shoot_a():
    subprocess.run(["grim", "-o", paths.GAME_OUTPUT, "-s", "0.5", out.replace(".png", "a.png")],
                   env={**os.environ, "WAYLAND_DISPLAY": s.wayland_display})
    inp({"op": "key", "key": "Shift_L", "down": True}, {"op": "tap", "key": "F5"},
        {"op": "key", "key": "Shift_L", "down": False})
    GLib.timeout_add_seconds(4, shoot)
    return False


def shoot():
    subprocess.run(["grim", "-o", paths.GAME_OUTPUT, "-s", "0.5", out],
                   env={**os.environ, "WAYLAND_DISPLAY": s.wayland_display})
    print("digest:", s.frame_digest())
    s.stop()
    sober.restore_profile()
    GLib.timeout_add_seconds(3, finish)
    return False


def finish():
    print("after stop, hidden apps:", s.running_apps())
    loop.quit()
    return False


s.start(started)
loop.run()
