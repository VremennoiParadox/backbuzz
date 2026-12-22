"""Spike helper: send JSON commands to backbuzz-inputd over ONE connection
(inputd releases held keys when a client disconnects).
Usage: bbin.py SOCK '{"op":...}' [sleep:0.5] '{"op":...}' ..."""
import json
import socket
import sys
import time

s = socket.socket(socket.AF_UNIX)
s.connect(sys.argv[1])
f = s.makefile("rwb")
for arg in sys.argv[2:]:
    if arg.startswith("sleep:"):
        time.sleep(float(arg[6:]))
        continue
    f.write(arg.encode() + b"\n")
    f.flush()
    print(json.loads(f.readline()))
