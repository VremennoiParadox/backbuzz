"""Spike: estimate how many distinct frames per second the hidden game shows,
without touching it: capture tiny screenshots back to back and count changes.
Usage: fps.py WAYLAND_DISPLAY [seconds] [output]"""
import hashlib
import subprocess
import sys
import time

wd = sys.argv[1]
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 10
out = sys.argv[3] if len(sys.argv) > 3 else "HEADLESS-1"
env = {"WAYLAND_DISPLAY": wd, "PATH": "/run/current-system/sw/bin:" + __import__("os").environ["PATH"]}
caps = changes = 0
last = None
gaps = []
t_last_change = None
t0 = time.monotonic()
while time.monotonic() - t0 < secs:
    data = subprocess.run(["grim", "-o", out, "-s", "0.08", "-t", "ppm", "-"], env=env,
                          capture_output=True).stdout
    h = hashlib.blake2b(data, digest_size=8).digest()
    now = time.monotonic()
    caps += 1
    if h != last:
        changes += 1
        if t_last_change is not None:
            gaps.append(now - t_last_change)
        t_last_change = now
        last = h
dur = time.monotonic() - t0
gaps.sort()
print(f"captures/s {caps / dur:.1f}  distinct frames/s {changes / dur:.1f}  "
      f"(capture rate caps the measurement)  median gap {gaps[len(gaps)//2]*1000:.0f} ms  "
      f"worst gap {gaps[-1]*1000:.0f} ms" if gaps else "no changes seen")
