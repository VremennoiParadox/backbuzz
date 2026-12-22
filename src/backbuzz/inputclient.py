"""Client for backbuzz-inputd's control socket. One connection per client;
keys held through a connection are released when it closes."""

from __future__ import annotations

import json
import socket


class InputClient:
    def __init__(self, path: str, timeout: float = 3.0) -> None:
        self.path = path
        self.timeout = timeout
        self._sock: socket.socket | None = None
        self._file = None

    def _connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.path)
        self._sock, self._file = sock, sock.makefile("rwb")

    def send(self, msg: dict) -> dict:
        if self._sock is None:
            self._connect()
        try:
            self._file.write(json.dumps(msg).encode() + b"\n")
            self._file.flush()
            line = self._file.readline()
        except OSError:
            self.close()
            raise
        if not line:
            self.close()
            raise ConnectionError("input helper closed the connection")
        reply = json.loads(line)
        if not reply.get("ok"):
            raise RuntimeError(reply.get("error", "input helper error"))
        return reply

    def tap(self, key: str, hold_ms: int = 60) -> None:
        self.send({"op": "tap", "key": key, "hold_ms": hold_ms})

    def click(self, x: float, y: float, output: str | None = None) -> None:
        msg = {"op": "move", "x": x, "y": y}
        if output:
            msg["output"] = output
        self.send(msg)
        self.send({"op": "click"})

    def close(self) -> None:
        for obj in (self._file, self._sock):
            try:
                if obj is not None:
                    obj.close()
            except OSError:
                pass
        self._sock = self._file = None
