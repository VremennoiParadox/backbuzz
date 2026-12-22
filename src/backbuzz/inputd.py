"""backbuzz-inputd: a persistent virtual keyboard and mouse for the hidden session.

Why this exists: the hidden sway session has no real input devices
(WLR_LIBINPUT_NO_DEVICES=1), so its seat advertises no keyboard/pointer and
SDL apps such as Sober never subscribe to input. Short-lived tools like wtype
only plug a keyboard in for a moment. This process plugs one keyboard and one
pointer in for the whole session, and is also the one channel BackBuzz uses to
send input there (hotkeys from the daemon, "Take control" from the window).

All input goes through Wayland virtual-keyboard / wlr-virtual-pointer on the
hidden compositor's socket, so it can never reach the user's real desktop.

Control protocol: newline-delimited JSON on a Unix socket, one object per line.
  {"op": "key", "key": "F1" | "w" | 30, "down": true}
  {"op": "tap", "key": "Return"}
  {"op": "type", "text": "hello"}
  {"op": "move", "x": 960, "y": 540, "output": "HEADLESS-1"}  # absolute, output pixels
  {"op": "rel", "dx": 10, "dy": 0}
  {"op": "button", "button": "left", "down": true}
  {"op": "click", "button": "left"}
  {"op": "scroll", "dy": 1}                      # wheel notches, + = down
  {"op": "release_all"}
  {"op": "ping"}
Every request gets one reply line: {"ok": true} or {"ok": false, "error": "..."}.
"""

from __future__ import annotations

import argparse
import json
import os
import selectors
import signal
import socket
import sys
import time

from pywayland.client import Display
from pywayland.protocol.wayland import WlOutput, WlSeat
from xkbcommon import xkb

from backbuzz.protocols.virtual_keyboard_unstable_v1 import ZwpVirtualKeyboardManagerV1
from backbuzz.protocols.wlr_virtual_pointer_unstable_v1 import ZwlrVirtualPointerManagerV1

KEYMAP_FORMAT_XKB_V1 = 1
EVDEV_OFFSET = 8  # xkb keycode = evdev code + 8
BUTTONS = {"left": 0x110, "right": 0x111, "middle": 0x112}
AXIS_VERTICAL = 0
AXIS_SOURCE_WHEEL = 0
WHEEL_STEP = 15.0  # wl_pointer axis units per notch, matches libinput
TAP_HOLD_MS = 40  # > 2 frames at 60 fps
TYPE_HOLD_MS = 20


def _now_ms() -> int:
    return int(time.monotonic() * 1000) & 0xFFFFFFFF


class Keymap:
    """US keymap plus lookups from key names / characters to evdev codes."""

    def __init__(self) -> None:
        ctx = xkb.Context()
        self.km = ctx.keymap_new_from_names(layout="us")
        self.blob = self.km.get_as_bytes() + b"\0"
        self.shift_mask = 1 << self.km.mod_get_index("Shift")
        # evdev code of each modifier key -> its xkb modifier mask. The virtual
        # keyboard protocol does not derive modifier state from key events; the
        # client must announce it, or apps see "Shift pressed" without Shift held.
        mask = lambda name: 1 << self.km.mod_get_index(name)  # noqa: E731
        self.modifier_keys = {
            42: mask("Shift"), 54: mask("Shift"),
            29: mask("Control"), 97: mask("Control"),
            56: mask("Mod1"), 100: mask("Mod1"),
            125: mask("Mod4"), 126: mask("Mod4"),
        }
        # keysym -> (evdev code, needs_shift); first match wins (lowest level)
        self._by_sym: dict[int, tuple[int, bool]] = {}
        for kc in range(self.km.min_keycode(), self.km.max_keycode() + 1):
            for level in (0, 1):
                try:
                    syms = self.km.key_get_syms_by_level(kc, 0, level)
                except xkb.XKBError:
                    continue
                for sym in syms:
                    self._by_sym.setdefault(sym, (kc - EVDEV_OFFSET, level == 1))

    def lookup_keysym(self, sym: int) -> tuple[int, bool]:
        if sym not in self._by_sym:
            raise ValueError(f"no key produces keysym {sym:#x}")
        return self._by_sym[sym]

    def lookup(self, key: str | int) -> tuple[int, bool]:
        """Return (evdev code, needs_shift) for a keysym name, a single
        character, or a raw evdev code."""
        if isinstance(key, int):
            return key, False
        if len(key) == 1:
            # Latin-1 keysyms equal their code point; others use the 0x01000000 range.
            cp = ord(key)
            sym = cp if (0x20 <= cp <= 0x7E or 0xA0 <= cp <= 0xFF) else 0x01000000 + cp
        else:
            sym = xkb.keysym_from_name(key, case_insensitive=True)
        if not sym or sym not in self._by_sym:
            raise ValueError(f"unknown key {key!r}")
        return self._by_sym[sym]


class VirtualInput:
    """Owns the Wayland connection and the two virtual devices."""

    def __init__(self, wayland_display: str, output_name: str,
                 layout: dict[str, tuple[int, int, int, int]] | None = None) -> None:
        self.display = Display(wayland_display)
        self.display.connect()
        self._seat = None
        self._kb_mgr = None
        self._ptr_mgr = None
        self._ptr_mgr_version = 1
        # per-output layout geometry, keyed by proxy until the name arrives
        self._geom: dict[int, dict] = {}
        self._names: dict[str, int] = {}
        self.default_output = output_name

        registry = self.display.get_registry()
        registry.dispatcher["global"] = self._on_global
        self.display.roundtrip()
        self.display.roundtrip()  # wl_output name/mode events

        if not (self._seat and self._kb_mgr and self._ptr_mgr):
            raise RuntimeError("compositor lacks seat / virtual-keyboard / virtual-pointer")

        # wlroots reports every wl_output at position 0,0 (the field is
        # deprecated), so a multi-output layout must come from whoever
        # configured the compositor. Without it, a click aimed at the second
        # screen lands on the first.
        if layout:
            self._geom = {i: {"x": x, "y": y, "w": w, "h": h}
                          for i, (x, y, w, h) in enumerate(layout.values())}
            self._names = {name: i for i, name in enumerate(layout)}

        self.keymap = Keymap()
        self.kb = self._kb_mgr.create_virtual_keyboard(self._seat)
        fd = os.memfd_create("backbuzz-keymap", os.MFD_CLOEXEC)
        os.write(fd, self.keymap.blob)
        self.kb.keymap(KEYMAP_FORMAT_XKB_V1, fd, len(self.keymap.blob))
        os.close(fd)

        # Not bound to one output: absolute moves address the whole layout, so the
        # same pointer can reach the game screen and Revolution's screen.
        self.ptr = self._ptr_mgr.create_virtual_pointer(self._seat)

        self._down_keys: set[int] = set()
        self._down_buttons: set[int] = set()
        # what each client is holding, so a client that leaves (or asks to
        # release) lets go of its own keys and buttons, not everyone's
        self._held_by: dict[object, set[tuple[str, int]]] = {}
        self._mods = 0
        self.display.roundtrip()

    # -- registry -------------------------------------------------------
    def _on_global(self, registry, name, interface, version):
        if interface == "wl_seat" and self._seat is None:
            self._seat = registry.bind(name, WlSeat, min(version, 7))
        elif interface == "zwp_virtual_keyboard_manager_v1":
            self._kb_mgr = registry.bind(name, ZwpVirtualKeyboardManagerV1, 1)
        elif interface == "zwlr_virtual_pointer_manager_v1":
            self._ptr_mgr_version = min(version, 2)
            self._ptr_mgr = registry.bind(name, ZwlrVirtualPointerManagerV1, self._ptr_mgr_version)
        elif interface == "wl_output" and version >= 4:
            out = registry.bind(name, WlOutput, 4)
            geom = self._geom.setdefault(name, {"x": 0, "y": 0, "w": 0, "h": 0})

            def on_geometry(_out, x, y, *_rest, geom=geom):
                geom["x"], geom["y"] = x, y

            def on_mode(_out, flags, width, height, refresh, geom=geom):
                if flags & 1:  # current mode
                    geom["w"], geom["h"] = width, height

            def on_name(_out, out_name, gid=name):
                self._names[out_name] = gid

            out.dispatcher["geometry"] = on_geometry
            out.dispatcher["mode"] = on_mode
            out.dispatcher["name"] = on_name

    def output_geometry(self, output: str | None) -> dict:
        gid = self._names.get(output or self.default_output)
        if gid is None:
            raise ValueError(f"no output named {output or self.default_output!r}")
        return self._geom[gid]

    def _layout_box(self) -> tuple[int, int, int, int]:
        gs = [g for g in self._geom.values() if g["w"] and g["h"]]
        x0 = min(g["x"] for g in gs)
        y0 = min(g["y"] for g in gs)
        x1 = max(g["x"] + g["w"] for g in gs)
        y1 = max(g["y"] + g["h"] for g in gs)
        return x0, y0, x1 - x0, y1 - y0

    # -- keyboard -------------------------------------------------------
    def _set_mods(self, mods: int) -> None:
        if mods != self._mods:
            self._mods = mods
            self.kb.modifiers(mods, 0, 0, 0)

    def _held_mods(self) -> int:
        mods = 0
        for code in self._down_keys:
            mods |= self.keymap.modifier_keys.get(code, 0)
        return mods

    def _track(self, owner: object, kind: str, code: int, down: bool) -> None:
        if down:
            if owner is not None:
                self._held_by.setdefault(owner, set()).add((kind, code))
        else:  # released for everyone, whoever pressed it
            for held in self._held_by.values():
                held.discard((kind, code))

    def key(self, key: str | int, down: bool, owner: object = None) -> None:
        code, shift = self.keymap.lookup(key)
        if down and shift:  # e.g. "A" or "!" typed without an explicit Shift
            self._set_mods(self._held_mods() | self.keymap.shift_mask)
        self.kb.key(_now_ms(), code, 1 if down else 0)
        if down:
            self._down_keys.add(code)
        else:
            self._down_keys.discard(code)
        self._track(owner, "key", code, down)
        if code in self.keymap.modifier_keys or (shift and not down):
            self._set_mods(self._held_mods())

    def tap(self, key: str | int, hold_ms: int = TAP_HOLD_MS) -> None:
        # Games sample input once per frame; a press shorter than a frame is lost.
        self.key(key, True)
        self.display.flush()
        time.sleep(hold_ms / 1000)
        self.key(key, False)
        self.display.flush()

    def type_text(self, text: str) -> None:
        for ch in text:
            self.tap("Return" if ch == "\n" else ch, hold_ms=TYPE_HOLD_MS)
            time.sleep(TYPE_HOLD_MS / 1000)

    # -- pointer --------------------------------------------------------
    def move(self, x: float, y: float, output: str | None = None) -> None:
        """Absolute move in pixel coordinates of one output (default: the game)."""
        g = self.output_geometry(output)
        x = max(0, min(int(x), g["w"] - 1))
        y = max(0, min(int(y), g["h"] - 1))
        bx, by, bw, bh = self._layout_box()
        self.ptr.motion_absolute(_now_ms(), g["x"] + x - bx, g["y"] + y - by, bw, bh)
        self.ptr.frame()

    def rel(self, dx: float, dy: float) -> None:
        self.ptr.motion(_now_ms(), float(dx), float(dy))
        self.ptr.frame()

    def button(self, name: str, down: bool, owner: object = None) -> None:
        code = BUTTONS[name]
        self._track(owner, "button", code, down)
        # A real mouse button can't be pressed twice. wlroots (0.20) counts a
        # second press of a held button, doesn't pass it on, and then swallows
        # releases until the count is back to zero. Revolution re-presses the
        # held left button every second while gathering, so without this the
        # game never saw a release again and every later click was ignored.
        if down == (code in self._down_buttons):
            return
        self.ptr.button(_now_ms(), code, 1 if down else 0)
        self.ptr.frame()
        (self._down_buttons.add if down else self._down_buttons.discard)(code)

    def scroll(self, notches: float) -> None:
        self.ptr.axis_source(AXIS_SOURCE_WHEEL)
        self.ptr.axis(_now_ms(), AXIS_VERTICAL, notches * WHEEL_STEP)
        self.ptr.frame()

    def release_all(self) -> None:
        for code in list(self._down_keys):
            self.kb.key(_now_ms(), code, 0)
        self._down_keys.clear()
        self._set_mods(0)
        for code in list(self._down_buttons):
            self.ptr.button(_now_ms(), code, 0)
        if self._down_buttons:
            self.ptr.frame()
        self._down_buttons.clear()
        self._held_by.clear()

    def release_owned(self, owner: object) -> None:
        """Let go of what one client is holding. Another client's keys stay
        down: closing the live view must not stop Revolution mid-walk."""
        held = self._held_by.pop(owner, set())
        for kind, code in sorted(held):
            if kind == "key" and code in self._down_keys:
                self.key(code, False)
            elif kind == "button":
                name = next(n for n, c in BUTTONS.items() if c == code)
                self.button(name, False)

    # -- dispatch -------------------------------------------------------
    def handle(self, msg: dict, owner: object = None) -> None:
        op = msg.get("op")
        if op == "key":
            self.key(msg["key"], bool(msg.get("down", True)), owner)
        elif op == "keysym":
            code, _shift = self.keymap.lookup_keysym(int(msg["keysym"]))
            self.key(code, bool(msg.get("down", True)), owner)
        elif op == "tap":
            self.tap(msg["key"], int(msg.get("hold_ms", TAP_HOLD_MS)))
        elif op == "type":
            self.type_text(str(msg["text"]))
        elif op == "move":
            self.move(msg["x"], msg["y"], msg.get("output"))
        elif op == "rel":
            self.rel(msg.get("dx", 0), msg.get("dy", 0))
        elif op == "button":
            self.button(msg.get("button", "left"), bool(msg.get("down", True)), owner)
        elif op == "click":
            self.button(msg.get("button", "left"), True)
            self.button(msg.get("button", "left"), False)
        elif op == "scroll":
            self.scroll(float(msg.get("dy", 1)))
        elif op == "release_all":  # this client's keys and buttons
            if owner is None:
                self.release_all()
            else:
                self.release_owned(owner)
        elif op == "ping":
            pass
        else:
            raise ValueError(f"unknown op {op!r}")
        self.display.flush()


def serve(vin: VirtualInput, sock_path: str) -> int:
    try:
        os.unlink(sock_path)
    except FileNotFoundError:
        pass
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(sock_path)
    os.chmod(sock_path, 0o600)
    server.listen(4)
    server.setblocking(False)

    sel = selectors.DefaultSelector()
    sel.register(server, selectors.EVENT_READ, "accept")
    sel.register(vin.display.get_fd(), selectors.EVENT_READ, "wayland")
    buffers: dict[socket.socket, bytes] = {}

    stop = False

    def on_signal(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    print(f"backbuzz-inputd: ready on {sock_path}", flush=True)
    compositor_alive = True
    try:
        while not stop:
            for key, _ in sel.select(timeout=1.0):
                if key.data == "accept":
                    conn, _ = server.accept()
                    conn.setblocking(False)
                    buffers[conn] = b""
                    sel.register(conn, selectors.EVENT_READ, "client")
                elif key.data == "wayland":
                    try:
                        ok = vin.display.dispatch(block=True) != -1
                    except Exception:
                        ok = False
                    if not ok:
                        compositor_alive = False
                        print("backbuzz-inputd: compositor went away", file=sys.stderr)
                        return 1
                else:
                    conn = key.fileobj
                    try:
                        chunk = conn.recv(65536)
                    except ConnectionError:
                        chunk = b""
                    if not chunk:
                        sel.unregister(conn)
                        buffers.pop(conn, None)
                        conn.close()
                        # a viewer that disconnects mid-drag must not leave keys held
                        vin.release_owned(conn)
                        vin.display.flush()
                        continue
                    buffers[conn] += chunk
                    while b"\n" in buffers[conn]:
                        line, buffers[conn] = buffers[conn].split(b"\n", 1)
                        if not line.strip():
                            continue
                        try:
                            vin.handle(json.loads(line), owner=conn)
                            reply = {"ok": True}
                        except Exception as exc:  # report, keep serving
                            reply = {"ok": False, "error": str(exc)}
                        try:
                            conn.sendall(json.dumps(reply).encode() + b"\n")
                        except OSError:
                            pass
            vin.display.flush()
    finally:
        if compositor_alive:
            vin.release_all()
            vin.display.flush()
        server.close()
        try:
            os.unlink(sock_path)
        except FileNotFoundError:
            pass
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--wayland-display", required=True, help="hidden compositor socket (name or absolute path)")
    p.add_argument("--socket", required=True, help="control socket path")
    p.add_argument("--output", default="HEADLESS-1", help="output that absolute moves map to")
    p.add_argument("--layout", action="append", default=[], metavar="NAME=X,Y,W,H",
                   help="output position and size in the layout (repeat per output)")
    args = p.parse_args(argv)
    layout = {}
    for item in args.layout:
        name, _, geom = item.partition("=")
        layout[name] = tuple(int(v) for v in geom.split(","))
    vin = VirtualInput(args.wayland_display, args.output, layout or None)
    code = serve(vin, args.socket)
    sys.stdout.flush()
    sys.stderr.flush()
    # Skip interpreter teardown: pywayland finalizers on a dead connection segfault.
    os._exit(code)


if __name__ == "__main__":
    main()
