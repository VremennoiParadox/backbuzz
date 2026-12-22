"""Spike: when Revolution goes back to the hive (convert / respawn), capture
full-resolution frames of the hidden game so the hive can be inspected.
Usage: hive_watch.py LOG WAYLAND_DISPLAY OUTDIR [max_minutes]"""
import os
import subprocess
import sys
import time

log, wd, outdir = sys.argv[1], sys.argv[2], sys.argv[3]
deadline = time.monotonic() + 60 * float(sys.argv[4] if len(sys.argv) > 4 else 20)
os.makedirs(outdir, exist_ok=True)
env = {**os.environ, "WAYLAND_DISPLAY": wd}
f = open(log, errors="replace")
f.seek(0, 2)
bursts = 0
while time.monotonic() < deadline and bursts < 3:
    line = f.readline()
    if not line:
        time.sleep(0.5)
        continue
    if "Executing routine convert" in line or "Executing routine hive-respawn" in line:
        bursts += 1
        print("trigger:", line.strip()[:100], flush=True)
        for i in range(14):
            name = f"{outdir}/b{bursts}_{i:02d}_{time.strftime('%H%M%S')}.jpg"
            subprocess.run(["grim", "-o", "HEADLESS-1", "-t", "jpeg", "-q", "90", name], env=env)
            time.sleep(3)
print("done", bursts, flush=True)
