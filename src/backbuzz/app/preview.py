"""Live view of the hidden desktop, with optional "Take control".

Frames: `grim` captures one output of the hidden compositor (scaled down, raw
PPM), shown as a GdkMemoryTexture. A new capture starts only when the previous
one finished, so a slow GPU never piles up work.

Control: while active, pointer and keys on the picture are forwarded to the
hidden desktop through backbuzz-inputd. Ctrl+Alt+Esc hands control back.
"""

from __future__ import annotations

import time

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from backbuzz.inputclient import InputClient

VIEW_FPS = 15  # default; Preferences > Live view
CONTROL_FPS = 15
MOTION_EVERY_S = 1 / 60
GDK_BUTTONS = {1: "left", 2: "middle", 3: "right"}


def parse_ppm(data: bytes) -> tuple[int, int, bytes] | None:
    """Minimal binary PPM (P6, maxval 255) parser for grim's output."""
    if not data.startswith(b"P6"):
        return None
    fields: list[bytes] = []
    pos = 2
    while len(fields) < 3:
        while data[pos:pos + 1].isspace():
            pos += 1
        if data[pos:pos + 1] == b"#":
            pos = data.index(b"\n", pos) + 1
            continue
        end = pos
        while not data[end:end + 1].isspace():
            end += 1
        fields.append(data[pos:end])
        pos = end
    w, h = int(fields[0]), int(fields[1])
    return w, h, data[pos + 1:pos + 1 + w * h * 3]


class LiveView(Gtk.AspectFrame):
    __gsignals__ = {
        "control-changed": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
    }

    def __init__(self) -> None:
        # The aspect frame sizes the picture; overlays sit on the picture
        # itself, not on letterbox bars around it.
        super().__init__(ratio=16 / 9, obey_child=False, hexpand=True, vexpand=True)
        self.wayland_display = ""
        self.input_socket = ""
        self.output = "HEADLESS-1"
        self.output_size = (1920, 1080)
        self.live = False
        self.view_fps = VIEW_FPS
        self._capturing = False
        self._timer = 0
        self._input: InputClient | None = None
        self._controlling = False
        self._last_motion = 0.0

        self.overlay = Gtk.Overlay()
        self.overlay.add_css_class("live-frame")
        self.overlay.set_overflow(Gtk.Overflow.HIDDEN)
        self.frame = self.overlay  # styled element ("controlling" outline)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.FILL, can_shrink=True, focusable=True)
        self.placeholder = self._make_placeholder()
        self.stack.add_named(self.placeholder, "off")
        self.stack.add_named(self.picture, "live")
        self.overlay.set_child(self.stack)
        self.set_child(self.overlay)

        # pointer + key forwarding
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        self.picture.add_controller(motion)
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._on_button, True)
        click.connect("released", self._on_button, False)
        self.picture.add_controller(click)
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._on_scroll)
        self.picture.add_controller(scroll)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key, True)
        keys.connect("key-released", self._on_key, False)
        self.picture.add_controller(keys)

        self.connect("map", lambda *_: self._schedule(0))
        self.connect("unmap", lambda *_: self._cancel())

    def _make_placeholder(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER,
                      halign=Gtk.Align.CENTER)
        box.add_css_class("live-placeholder")
        icon = Gtk.Image(icon_name="video-display-symbolic", pixel_size=40, margin_bottom=6)
        self.placeholder_title = Gtk.Label(label="The hidden desktop is off")
        self.placeholder_title.add_css_class("title-3")
        self.placeholder_body = Gtk.Label(label="Start the macro to watch it here.", wrap=True,
                                          justify=Gtk.Justification.CENTER)
        for w in (icon, self.placeholder_title, self.placeholder_body):
            box.append(w)
        return box

    def add_overlay(self, widget: Gtk.Widget) -> None:
        self.overlay.add_overlay(widget)

    # -- configuration ---------------------------------------------------
    def set_session(self, wayland_display: str, input_socket: str) -> None:
        changed = wayland_display != self.wayland_display
        self.wayland_display, self.input_socket = wayland_display, input_socket
        self.live = bool(wayland_display)
        if not self.live:
            self.set_controlling(False)
            self.stack.set_visible_child_name("off")
        if changed and self.live:
            self._schedule(0)

    def set_output(self, name: str, size: tuple[int, int]) -> None:
        self.output, self.output_size = name, tuple(size)
        self.set_ratio(size[0] / size[1])
        self._schedule(0)

    def set_placeholder(self, title: str, body: str) -> None:
        self.placeholder_title.set_label(title)
        self.placeholder_body.set_label(body)

    # -- frame loop ------------------------------------------------------
    def _cancel(self) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _schedule(self, delay_ms: int | None = None) -> None:
        self._cancel()
        if not self.live or not self.get_mapped():
            return
        if delay_ms is None:
            delay_ms = int(1000 / max(CONTROL_FPS if self._controlling else 1, self.view_fps))
        self._timer = GLib.timeout_add(delay_ms, self._capture)

    def _capture(self) -> bool:
        self._timer = 0
        if self._capturing or not self.live:
            return False
        width = max(self.picture.get_width(), 320) * self.get_scale_factor()
        scale = min(1.0, max(0.2, width / self.output_size[0]))
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
        launcher.setenv("WAYLAND_DISPLAY", self.wayland_display, True)
        try:
            proc = launcher.spawnv(["grim", "-o", self.output, "-s", f"{scale:.3f}", "-t", "ppm", "-"])
        except GLib.Error:
            self._schedule(1000)
            return False
        self._capturing = True
        proc.communicate_async(None, None, self._on_frame)
        return False

    def _on_frame(self, proc: Gio.Subprocess, result) -> None:
        self._capturing = False
        try:
            ok, stdout, _ = proc.communicate_finish(result)
        except GLib.Error:
            ok, stdout = False, None
        parsed = parse_ppm(stdout.get_data()) if ok and stdout and proc.get_successful() else None
        if parsed:
            w, h, pixels = parsed
            texture = Gdk.MemoryTexture.new(w, h, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(pixels), w * 3)
            self.picture.set_paintable(texture)
            self.stack.set_visible_child_name("live")
            self._schedule()
        else:
            self._schedule(1000)

    # -- take control ----------------------------------------------------
    @property
    def controlling(self) -> bool:
        return self._controlling

    def set_controlling(self, on: bool) -> None:
        on = bool(on and self.live and self.input_socket)
        if on == self._controlling:
            return
        self._controlling = on
        if on:
            self._input = InputClient(self.input_socket)
            self.frame.add_css_class("controlling")
            self.picture.grab_focus()
        else:
            if self._input is not None:
                try:
                    self._input.send({"op": "release_all"})
                except Exception:
                    pass
                self._input.close()
                self._input = None
            self.frame.remove_css_class("controlling")
        # Keep the real cursor visible: the hidden desktop doesn't draw one in
        # its frames, and the live view maps 1:1, so this shows where you point.
        self.emit("control-changed", on)
        self._schedule(0)

    def _send(self, msg: dict) -> None:
        if not self._controlling or self._input is None:
            return
        try:
            self._input.send(msg)
        except Exception:
            # helper restarted or session ended: drop control rather than guess
            self.set_controlling(False)

    def _to_output(self, x: float, y: float) -> tuple[float, float]:
        pw, ph = self.picture.get_width(), self.picture.get_height()
        ow, oh = self.output_size
        # the aspect frame keeps the picture at the output's ratio
        return x / max(pw, 1) * ow, y / max(ph, 1) * oh

    def _on_motion(self, ctrl, x, y) -> None:
        now = time.monotonic()
        if not self._controlling or now - self._last_motion < MOTION_EVERY_S:
            return
        self._last_motion = now
        ox, oy = self._to_output(x, y)
        self._send({"op": "move", "x": ox, "y": oy, "output": self.output})

    def _on_button(self, gesture, n_press, x, y, pressed: bool) -> None:
        if not self._controlling:
            return
        self.picture.grab_focus()
        button = GDK_BUTTONS.get(gesture.get_current_button())
        if button:
            ox, oy = self._to_output(x, y)
            self._send({"op": "move", "x": ox, "y": oy, "output": self.output})
            self._send({"op": "button", "button": button, "down": pressed})

    def _on_scroll(self, ctrl, dx, dy) -> bool:
        if not self._controlling:
            return False
        self._send({"op": "scroll", "dy": dy})
        return True

    def _on_key(self, ctrl, keyval, keycode, state, pressed: bool) -> bool:
        if not self._controlling:
            return False
        mods = state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK)
        if pressed and keyval == Gdk.KEY_Escape and mods == (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            self.set_controlling(False)
            return True
        # hardware keycode = evdev code + 8 on Linux; layout-independent
        self._send({"op": "key", "key": int(keycode) - 8, "down": pressed})
        return True
