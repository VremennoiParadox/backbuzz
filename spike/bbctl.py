"""Spike helper: call the BackBuzz daemon. Usage: bbctl.py METHOD [json-params] [--short]"""
import json
import socket
import sys

sys.path.insert(0, "src")
from backbuzz import ipc  # noqa: E402

s = socket.socket(socket.AF_UNIX)
s.connect(str(ipc.socket_path()))
f = s.makefile("rwb")
params = json.loads(sys.argv[2]) if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else {}
f.write(json.dumps({"id": 1, "method": sys.argv[1], "params": params}).encode() + b"\n")
f.flush()
while True:
    msg = json.loads(f.readline())
    if msg.get("id") == 1:
        break
out = msg.get("error") or msg.get("result")
if isinstance(out, dict) and "--short" in sys.argv:
    out = {k: out.get(k) for k in ("state", "mode", "gpu", "game_running", "revolution_running",
                                   "revolution_installed", "error", "restarts_today")}
print(json.dumps(out, indent=1)[:3000] if out is not None else "ok")
