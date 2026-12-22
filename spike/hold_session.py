"""Spike: start the hidden session (+ Sober in BSS unless --no-sober) and keep it
up until SIGTERM, so it can be poked at with bbin.py / swaymsg / grim."""
import logging
import signal
import sys

from gi.repository import GLib

from backbuzz import sober
from backbuzz.session import HiddenSession

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
loop = GLib.MainLoop()
s = HiddenSession()


def started(err):
    if err:
        print("START FAILED:", err, flush=True)
        loop.quit()
        return
    print(f"READY WAYLAND_DISPLAY={s.wayland_display} SWAYSOCK={s.swaysock} INPUT={s.input_socket}", flush=True)
    if "--revolution" in sys.argv:
        sober.apply_hidden_profile()
        s.launch(["flatpak", "run", "--nodevice=all", "--device=dri", "--nofilesystem=xdg-run/hypr",
                  "com.revolutionmacro.RevolutionMacro"], "revolution.log")
    elif "--no-sober" not in sys.argv:
        sober.apply_hidden_profile()
        s.launch(sober.launch_argv("roblox://placeId=1537690962"), "sober.log")


def stop(*_):
    s.stop()
    sober.restore_profile()
    loop.quit()


GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, stop)
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, stop)
s.start(started)
loop.run()
