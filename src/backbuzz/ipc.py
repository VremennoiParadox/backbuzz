"""Daemon <-> window messaging over a private Unix socket (newline JSON).

  request:  {"id": 1, "method": "Start", "params": {...}}
  response: {"id": 1, "result": ...}  or  {"id": 1, "error": "..."}
  push:     {"signal": "StatusChanged" | "Event", "data": {...}}

Both ends run on the GLib main loop (Gio sockets, async reads).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Callable

from gi.repository import Gio, GLib

from backbuzz import paths

log = logging.getLogger(__name__)


def socket_path() -> Path:
    return paths.real_runtime_dir() / "backbuzz-control.sock"


class _Conn:
    """One newline-JSON connection: async line reader + synchronous writer."""

    def __init__(self, conn: Gio.SocketConnection, on_message: Callable[["_Conn", dict], None],
                 on_close: Callable[["_Conn"], None]) -> None:
        self.conn = conn
        self.inp = Gio.DataInputStream.new(conn.get_input_stream())
        self.out = conn.get_output_stream()
        self.on_message = on_message
        self.on_close = on_close
        self.closed = False
        self._read()

    def _read(self) -> None:
        self.inp.read_line_async(GLib.PRIORITY_DEFAULT, None, self._on_line)

    def _on_line(self, stream, result) -> None:
        try:
            line, _ = stream.read_line_finish_utf8(result)
        except GLib.Error:
            line = None
        if line is None:
            self.close()
            return
        if line.strip():
            try:
                self.on_message(self, json.loads(line))
            except Exception:
                log.exception("bad message")
        if not self.closed:
            self._read()

    def send(self, msg: dict) -> None:
        if self.closed:
            return
        try:
            self.out.write_all((json.dumps(msg) + "\n").encode(), None)
        except GLib.Error:
            self.close()

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                self.conn.close(None)
            except GLib.Error:
                pass
            self.on_close(self)


class _Service(Gio.SocketService):
    # Overriding the vfunc avoids a signal connection; robust either way.
    def __init__(self, on_incoming: Callable[[Gio.SocketConnection], None]) -> None:
        super().__init__()
        self._on_incoming = on_incoming

    def do_incoming(self, connection, source_object) -> bool:
        self._on_incoming(connection)
        return False


class Server:
    def __init__(self, handler: Callable[[str, dict, Callable[[Any, str | None], None]], None]) -> None:
        """handler(method, params, reply) must call reply(result, error) once."""
        self.handler = handler
        self.clients: set[_Conn] = set()
        self.service = _Service(self._incoming)

    def listen(self) -> bool:
        """Bind the socket. Returns False if another daemon already serves it."""
        path = socket_path()
        if path.exists():
            probe = Gio.SocketClient.new()
            try:
                probe.connect(Gio.UnixSocketAddress.new(str(path)), None).close(None)
                return False  # a live daemon answered
            except GLib.Error:
                path.unlink()  # stale
        self.service.add_address(Gio.UnixSocketAddress.new(str(path)), Gio.SocketType.STREAM,
                                 Gio.SocketProtocol.DEFAULT, None)
        os.chmod(path, 0o600)
        self.service.start()
        return True

    def _incoming(self, connection: Gio.SocketConnection) -> None:
        self.clients.add(_Conn(connection, self._on_message, self.clients.discard))

    def _on_message(self, conn: _Conn, msg: dict) -> None:
        mid = msg.get("id")

        def reply(result: Any = None, error: str | None = None) -> None:
            conn.send({"id": mid, "error": error} if error else {"id": mid, "result": result})

        try:
            self.handler(str(msg.get("method")), msg.get("params") or {}, reply)
        except Exception as exc:
            log.exception("method %s failed", msg.get("method"))
            reply(None, str(exc))

    def push(self, signal: str, data: Any) -> None:
        for c in list(self.clients):
            c.send({"signal": signal, "data": data})

    def close(self) -> None:
        self.service.stop()
        try:
            socket_path().unlink()
        except FileNotFoundError:
            pass


class Client:
    """Window side. Reconnects on its own if the daemon restarts."""

    def __init__(self, on_signal: Callable[[str, Any], None], on_connected: Callable[[bool], None]) -> None:
        self.on_signal = on_signal
        self.on_connected = on_connected
        self._conn: _Conn | None = None
        self._next = 1
        self._pending: dict[int, Callable[[Any, str | None], None]] = {}
        self._retry = 0

    @property
    def connected(self) -> bool:
        return self._conn is not None and not self._conn.closed

    def connect(self) -> None:
        client = Gio.SocketClient.new()
        client.connect_async(Gio.UnixSocketAddress.new(str(socket_path())), None, self._on_connect)

    def _on_connect(self, client, result) -> None:
        try:
            conn = client.connect_finish(result)
        except GLib.Error:
            self.on_connected(False)
            self._schedule_retry()
            return
        self._conn = _Conn(conn, self._on_message, self._on_close)
        self.on_connected(True)

    def _schedule_retry(self) -> None:
        if not self._retry:
            def retry() -> bool:
                self._retry = 0
                self.connect()
                return False
            self._retry = GLib.timeout_add_seconds(2, retry)

    def _on_close(self, conn: _Conn) -> None:
        for cb in self._pending.values():
            cb(None, "BackBuzz's background service stopped")
        self._pending.clear()
        self.on_connected(False)
        self._schedule_retry()

    def _on_message(self, conn: _Conn, msg: dict) -> None:
        if "signal" in msg:
            self.on_signal(msg["signal"], msg.get("data"))
        elif msg.get("id") in self._pending:
            self._pending.pop(msg["id"])(msg.get("result"), msg.get("error"))

    def call(self, method: str, params: dict | None = None,
             done: Callable[[Any, str | None], None] | None = None) -> None:
        if not self.connected:
            if done:
                done(None, "BackBuzz's background service isn't running")
            return
        mid, self._next = self._next, self._next + 1
        if done:
            self._pending[mid] = done
        self._conn.send({"id": mid, "method": method, "params": params or {}})
