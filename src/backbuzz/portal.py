"""backbuzz-portal: the hidden desktop's ScreenCast + RemoteDesktop portal.

Why: on sway, Revolution Macro sends keys either through /dev/uinput (which
would reach the user's real desktop, so BackBuzz blocks it) or through a
RemoteDesktop portal session that also shares the Roblox *window*. No packaged
portal does both on sway: xdg-desktop-portal-wlr shares windows but has no
input, luminous has input but shares only whole screens.

So this backend, running only on the hidden desktop's private bus:
  * ScreenCast: forwards source selection and Start to xdg-desktop-portal-wlr,
    whose chooser BackBuzz answers with the Roblox window, and hands back its
    PipeWire streams;
  * RemoteDesktop: turns Notify* calls into backbuzz-inputd requests, i.e. the
    Wayland virtual keyboard/pointer of the hidden compositor. It cannot reach
    any other desktop.
It deliberately offers RemoteDesktop version 1 (no ConnectToEIS).
"""

from __future__ import annotations

import itertools
import json
import logging
import os
import subprocess
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

from backbuzz.inputclient import InputClient  # noqa: E402

log = logging.getLogger("backbuzz-portal")

BUS_NAME = "org.freedesktop.impl.portal.desktop.backbuzz"
OBJ = "/org/freedesktop/portal/desktop"
WLR = "org.freedesktop.impl.portal.desktop.wlr"
GAME_OUTPUT = os.environ.get("BACKBUZZ_GAME_OUTPUT", "HEADLESS-1")
KEYBOARD, POINTER = 1, 2
MONITOR, WINDOW = 1, 2
BTN_NAMES = {272: "left", 273: "right", 274: "middle"}

XML = """
<node>
  <interface name="org.freedesktop.impl.portal.ScreenCast">
    <method name="CreateSession">
      <arg type="o" name="handle" direction="in"/><arg type="o" name="session_handle" direction="in"/>
      <arg type="s" name="app_id" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <method name="SelectSources">
      <arg type="o" name="handle" direction="in"/><arg type="o" name="session_handle" direction="in"/>
      <arg type="s" name="app_id" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <method name="Start">
      <arg type="o" name="handle" direction="in"/><arg type="o" name="session_handle" direction="in"/>
      <arg type="s" name="app_id" direction="in"/><arg type="s" name="parent_window" direction="in"/>
      <arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <property name="AvailableSourceTypes" type="u" access="read"/>
    <property name="AvailableCursorModes" type="u" access="read"/>
    <property name="version" type="u" access="read"/>
  </interface>
  <interface name="org.freedesktop.impl.portal.RemoteDesktop">
    <method name="CreateSession">
      <arg type="o" name="handle" direction="in"/><arg type="o" name="session_handle" direction="in"/>
      <arg type="s" name="app_id" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <method name="SelectDevices">
      <arg type="o" name="handle" direction="in"/><arg type="o" name="session_handle" direction="in"/>
      <arg type="s" name="app_id" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <method name="Start">
      <arg type="o" name="handle" direction="in"/><arg type="o" name="session_handle" direction="in"/>
      <arg type="s" name="app_id" direction="in"/><arg type="s" name="parent_window" direction="in"/>
      <arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <method name="NotifyPointerMotion">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="d" name="dx" direction="in"/><arg type="d" name="dy" direction="in"/>
    </method>
    <method name="NotifyPointerMotionAbsolute">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="stream" direction="in"/><arg type="d" name="x" direction="in"/><arg type="d" name="y" direction="in"/>
    </method>
    <method name="NotifyPointerButton">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="i" name="button" direction="in"/><arg type="u" name="state" direction="in"/>
    </method>
    <method name="NotifyPointerAxis">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="d" name="dx" direction="in"/><arg type="d" name="dy" direction="in"/>
    </method>
    <method name="NotifyPointerAxisDiscrete">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="axis" direction="in"/><arg type="i" name="steps" direction="in"/>
    </method>
    <method name="NotifyKeyboardKeycode">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="i" name="keycode" direction="in"/><arg type="u" name="state" direction="in"/>
    </method>
    <method name="NotifyKeyboardKeysym">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="i" name="keysym" direction="in"/><arg type="u" name="state" direction="in"/>
    </method>
    <method name="NotifyTouchDown">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="stream" direction="in"/><arg type="u" name="slot" direction="in"/>
      <arg type="d" name="x" direction="in"/><arg type="d" name="y" direction="in"/>
    </method>
    <method name="NotifyTouchMotion">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="stream" direction="in"/><arg type="u" name="slot" direction="in"/>
      <arg type="d" name="x" direction="in"/><arg type="d" name="y" direction="in"/>
    </method>
    <method name="NotifyTouchUp">
      <arg type="o" name="session_handle" direction="in"/><arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="slot" direction="in"/>
    </method>
    <property name="AvailableDeviceTypes" type="u" access="read"/>
    <property name="version" type="u" access="read"/>
  </interface>
</node>
"""

SESSION_XML = """
<node>
  <interface name="org.freedesktop.impl.portal.Session">
    <method name="Close"/>
    <signal name="Closed"/>
    <property name="version" type="u" access="read"/>
  </interface>
</node>
"""

REQUEST_XML = """
<node>
  <interface name="org.freedesktop.impl.portal.Request">
    <method name="Close"/>
  </interface>
</node>
"""


def _unpack(v):
    return v.unpack() if isinstance(v, GLib.Variant) else v


class Session:
    def __init__(self, path: str, app_id: str) -> None:
        self.path = path
        self.app_id = app_id
        self.devices = 0
        self.source_options: dict | None = None  # set by SelectSources
        self.wlr_session: str | None = None
        self.streams: list = []
        self.reg_id = 0


class Portal:
    def __init__(self, conn: Gio.DBusConnection) -> None:
        self.conn = conn
        self.sessions: dict[str, Session] = {}
        self._ids = itertools.count(1)
        self._input: InputClient | None = None
        self._input_path = os.environ.get("BACKBUZZ_INPUT_SOCKET",
                                          os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "input.sock"))
        self._game_rect: tuple[float, float, float] | None = None
        self._session_info = Gio.DBusNodeInfo.new_for_xml(SESSION_XML).interfaces[0]
        self._request_info = Gio.DBusNodeInfo.new_for_xml(REQUEST_XML).interfaces[0]
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        for iface in node.interfaces:
            conn.register_object(OBJ, iface, self._on_call, self._on_get_property, None)

    # -- properties ------------------------------------------------------
    def _on_get_property(self, conn, sender, path, iface, name):
        if iface.endswith("ScreenCast"):
            return GLib.Variant("u", {"AvailableSourceTypes": MONITOR | WINDOW,
                                      "AvailableCursorModes": 1 | 2, "version": 5}[name])
        return GLib.Variant("u", {"AvailableDeviceTypes": KEYBOARD | POINTER, "version": 1}[name])

    # -- dispatch --------------------------------------------------------
    def _on_call(self, conn, sender, path, iface, method, params, inv) -> None:
        args = params.unpack()
        try:
            kind = "sc" if iface.endswith("ScreenCast") else "rd"
            if method == "CreateSession":
                handle, spath, app_id, _opts = args
                s = Session(spath, app_id)
                s.reg_id = conn.register_object(spath, self._session_info, self._on_session_call,
                                                lambda *a: GLib.Variant("u", 1), None)
                self.sessions[spath] = s
                log.info("%s session %s for %s", kind, spath, app_id)
                inv.return_value(GLib.Variant("(ua{sv})", (0, {"session_id": GLib.Variant("s", spath)})))
            elif method == "SelectSources":
                handle, spath, app_id, opts = args
                self.sessions[spath].source_options = dict(opts)
                log.info("sources requested: %s", {k: v for k, v in opts.items() if k != "restore_data"})
                inv.return_value(GLib.Variant("(ua{sv})", (0, {})))
            elif method == "SelectDevices":
                handle, spath, app_id, opts = args
                self.sessions[spath].devices = int(opts.get("types", KEYBOARD | POINTER)) & (KEYBOARD | POINTER)
                inv.return_value(GLib.Variant("(ua{sv})", (0, {})))
            elif method == "Start":
                handle, spath, app_id, parent, _opts = args
                self._start(self.sessions[spath], parent, kind, inv)
            elif method.startswith("Notify"):
                self._notify(method, args)
                inv.return_value(None)
            else:
                inv.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)
        except KeyError:
            inv.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "unknown session")
        except Exception as exc:
            log.exception("%s failed", method)
            inv.return_dbus_error("org.freedesktop.DBus.Error.Failed", str(exc))

    def _on_session_call(self, conn, sender, path, iface, method, params, inv) -> None:
        self._close(path)
        inv.return_value(None)

    def _close(self, spath: str) -> None:
        s = self.sessions.pop(spath, None)
        if s is None:
            return
        if s.reg_id:
            self.conn.unregister_object(s.reg_id)
        if s.wlr_session:
            self.conn.call(WLR, s.wlr_session, "org.freedesktop.impl.portal.Session", "Close",
                           None, None, Gio.DBusCallFlags.NONE, 2000, None, None)
        log.info("session %s closed", spath)

    # -- start: delegate the stream to xdg-desktop-portal-wlr ----------------
    def _start(self, s: Session, parent: str, kind: str, inv) -> None:
        results: dict = {}
        if kind == "rd":
            results["devices"] = GLib.Variant("u", s.devices or (KEYBOARD | POINTER))
            results["clipboard_enabled"] = GLib.Variant("b", False)
        if s.source_options is None:  # input only
            inv.return_value(GLib.Variant("(ua{sv})", (0, results)))
            return
        n = next(self._ids)
        wsess = f"/org/freedesktop/portal/desktop/session/backbuzz/s{n}"
        req = lambda step: f"/org/freedesktop/portal/desktop/request/backbuzz/r{n}_{step}"  # noqa: E731
        opts = s.source_options
        sel = {"types": GLib.Variant("u", int(opts.get("types", WINDOW)) or WINDOW),
               "multiple": GLib.Variant("b", False),
               "cursor_mode": GLib.Variant("u", int(opts.get("cursor_mode", 1)) or 1)}

        def fail(msg: str) -> None:
            log.error("stream setup failed: %s", msg)
            inv.return_value(GLib.Variant("(ua{sv})", (2, {})))

        def call(method: str, sig: str, values: tuple, then) -> None:
            def done(conn, res):
                try:
                    reply = conn.call_finish(res)
                except GLib.Error as e:
                    return fail(f"{method}: {e.message}")
                response = reply.get_child_value(0).get_uint32()
                if response != 0:
                    return fail(f"{method} answered {response}")
                then(reply.get_child_value(1))  # a{sv}, kept as GVariant
            self.conn.call(WLR, "/org/freedesktop/portal/desktop", "org.freedesktop.impl.portal.ScreenCast",
                           method, GLib.Variant(sig, values), GLib.VariantType("(ua{sv})"),
                           Gio.DBusCallFlags.NONE, 60000, None, done)

        def started(out: GLib.Variant) -> None:
            streams = out.lookup_value("streams", GLib.VariantType("a(ua{sv})"))
            if streams is None:
                return fail("no streams")
            s.streams = streams.unpack()
            s.wlr_session = wsess
            log.info("streams from wlr: %s", s.streams)
            results["streams"] = self._with_size(streams)
            self._game_rect = None
            inv.return_value(GLib.Variant("(ua{sv})", (0, results)))

        call("CreateSession", "(oosa{sv})", (req("c"), wsess, s.app_id, {}),
             lambda _o: call("SelectSources", "(oosa{sv})", (req("s"), wsess, s.app_id, sel),
                             lambda _o2: call("Start", "(oossa{sv})", (req("t"), wsess, s.app_id, parent, {}),
                                              started)))

    def _with_size(self, streams: GLib.Variant) -> GLib.Variant:
        """xdg-desktop-portal checks absolute pointer positions against each
        stream's "size"; wlr omits it for window streams, which makes every
        NotifyPointerMotionAbsolute "Invalid position". Fill it in from the
        Roblox window's size, keeping everything else as wlr sent it."""
        _x, _y, w, h = self._game_rect_now()
        out = []
        for i in range(streams.n_children()):
            entry = streams.get_child_value(i)
            node = entry.get_child_value(0).get_uint32()
            props_v = entry.get_child_value(1)
            props = {props_v.get_child_value(j).get_child_value(0).get_string():
                     props_v.get_child_value(j).get_child_value(1).get_variant()
                     for j in range(props_v.n_children())}
            props.setdefault("size", GLib.Variant("(ii)", (int(w), int(h))))
            out.append((node, props))
        return GLib.Variant("a(ua{sv})", out)

    # -- input -----------------------------------------------------------
    def _send(self, msg: dict) -> None:
        for _ in range(2):
            try:
                if self._input is None:
                    self._input = InputClient(self._input_path)
                self._input.send(msg)
                return
            except Exception as exc:
                log.warning("input helper: %s", exc)
                if self._input is not None:
                    self._input.close()
                self._input = None

    def _game_rect_now(self) -> tuple[float, float, float, float]:
        """The Roblox window's rect on the game output (normally fullscreen:
        0,0,1920,1080). Window-stream coordinates are relative to it."""
        now = time.monotonic()
        if self._game_rect is None or now - self._game_rect[4] > 2:
            rect = (0.0, 0.0, 1920.0, 1080.0)
            try:
                out = subprocess.run(["swaymsg", "-t", "get_tree"], capture_output=True, text=True, timeout=2)
                stack = [json.loads(out.stdout)]
                while stack:
                    n = stack.pop()
                    if n.get("app_id") == "org.vinegarhq.Sober":
                        r = n["rect"]
                        rect = (r["x"], r["y"], r["width"], r["height"])
                        break
                    stack += n.get("nodes", []) + n.get("floating_nodes", [])
            except Exception:
                pass
            self._game_rect = (*rect, now)
        return self._game_rect[:4]

    def _game_origin(self) -> tuple[float, float]:
        x, y, _w, _h = self._game_rect_now()
        return x, y

    def _notify(self, method: str, args: tuple) -> None:
        if method == "NotifyKeyboardKeycode":
            _s, _o, code, state = args
            self._send({"op": "key", "key": int(code), "down": bool(state)})
        elif method == "NotifyKeyboardKeysym":
            _s, _o, sym, state = args
            self._send({"op": "keysym", "keysym": int(sym), "down": bool(state)})
        elif method == "NotifyPointerMotionAbsolute":
            _s, _o, _stream, x, y = args
            ox, oy = self._game_origin()
            self._send({"op": "move", "x": ox + x, "y": oy + y, "output": GAME_OUTPUT})
        elif method == "NotifyPointerMotion":
            _s, _o, dx, dy = args
            self._send({"op": "rel", "dx": dx, "dy": dy})
        elif method == "NotifyPointerButton":
            _s, _o, button, state = args
            name = BTN_NAMES.get(int(button))
            if name:
                self._send({"op": "button", "button": name, "down": bool(state)})
        elif method == "NotifyPointerAxis":
            _s, opts, dx, dy = args
            if dy:
                self._send({"op": "scroll", "dy": dy / 15.0})
        elif method == "NotifyPointerAxisDiscrete":
            _s, _o, axis, steps = args
            if axis == 0:
                self._send({"op": "scroll", "dy": steps})
        # touch: not used by Revolution on desktop; accepted and ignored


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="backbuzz-portal: %(message)s", stream=sys.stderr)
    conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    Portal(conn)
    reply = conn.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                           "RequestName", GLib.Variant("(su)", (BUS_NAME, 4)), GLib.VariantType("(u)"),
                           Gio.DBusCallFlags.NONE, -1, None)
    if reply.unpack()[0] != 1:
        log.error("%s is already taken", BUS_NAME)
        sys.exit(1)
    log.info("ready")
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
