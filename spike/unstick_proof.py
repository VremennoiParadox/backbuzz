"""Spike: prove the "inventory never opens" cause on a live run.

Waits until Revolution's inventory click is visibly failing (3 tries in a
row), then sends left-button releases straight to inputd. With wlroots 0.20
each release lowers the hidden press counter; the one that reaches zero is
the release Roblox never got. If the next inventory click then works, the
stuck counter was the cause. Usage: unstick_proof.py LOG INPUT_SOCK"""
import json
import socket
import sys
import time

log, sock_path = sys.argv[1], sys.argv[2]
f = open(log, errors="replace")
f.seek(0, 2)
tries = 0
deadline = time.monotonic() + 30 * 60
while time.monotonic() < deadline:
    line = f.readline()
    if not line:
        time.sleep(0.3)
        continue
    if "Moving Mouse: 30, 140" in line:
        tries += 1
    elif "List top" in line or "Inventory top" in line or "Inventory did not open" in line:
        tries = 0
    if tries >= 3:
        break
else:
    print("no stuck inventory seen in 30 min", flush=True)
    sys.exit(0)

print(time.strftime("%T"), "inventory failing (3 tries); sending releases", flush=True)
s = socket.socket(socket.AF_UNIX)
s.connect(sock_path)
rf = s.makefile("rwb")
for _ in range(3000):
    rf.write(b'{"op":"button","button":"left","down":false}\n')
rf.flush()
for _ in range(3000):
    rf.readline()
s.close()
print(time.strftime("%T"), "sent 3000 releases", flush=True)

end = time.monotonic() + 40
while time.monotonic() < end:
    line = f.readline()
    if not line:
        time.sleep(0.3)
        continue
    if "List top" in line or "Inventory top" in line:
        print(time.strftime("%T"), "INVENTORY OPENED:", line.strip()[:120], flush=True)
        sys.exit(0)
    if "Inventory did not open" in line:
        print(time.strftime("%T"), "still failed:", line.strip()[:120], flush=True)
        sys.exit(0)
print("no verdict within 40 s", flush=True)
