"""Spike: after the button fix, check that inventory opens still work after
gathers (which used to leave Roblox thinking the left button was held).
Follows Revolution's log; prints each gather (how long the button was held)
and each inventory attempt (opened / did not open). Stops after N attempts
that came after a gather of 30 s or more, or after max_minutes.
Usage: verify_inventory.py LOG [N] [max_minutes]"""
import re
import sys
import time

log = sys.argv[1]
want = int(sys.argv[2]) if len(sys.argv) > 2 else 3
deadline = time.monotonic() + 60 * float(sys.argv[3] if len(sys.argv) > 3 else 40)
f = open(log, errors="replace")
held_since = None
longest_hold = 0.0
pending = False  # an inventory attempt is in progress
checked = 0
ts = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]")


def secs(line):
    m = ts.match(line)
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


while time.monotonic() < deadline and checked < want:
    line = f.readline()
    if not line:
        time.sleep(0.3)
        continue
    t = secs(line)
    if "Mouse down: true" in line and held_since is None:
        held_since = t
    elif "Mouse down: false" in line and held_since is not None:
        dur = t - held_since
        longest_hold = max(longest_hold, dur)
        print(f"{line[1:9]} gather: left button held {dur} s", flush=True)
        held_since = None
    elif "Changing inventory opened to true" in line and not pending:
        pending = True
    elif pending and ("List top" in line or "Inventory top" in line):
        pending = False
        after = "after a 30 s+ gather" if longest_hold >= 30 else "no long gather yet"
        print(f"{line[1:9]} inventory OPENED ({after})", flush=True)
        if longest_hold >= 30:
            checked += 1
    elif pending and "Changing inventory opened to false" in line:
        pending = False  # closed again without reading the list: no verdict
    elif pending and "Inventory did not open" in line:
        pending = False
        print(f"{line[1:9]} inventory DID NOT OPEN (longest hold so far {longest_hold} s)", flush=True)
        if longest_hold >= 30:
            checked += 1
print(f"done: {checked} inventory attempts after long gathers", flush=True)
