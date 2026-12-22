"""The BackBuzz window: live view, one main action, health, setup."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from gi.repository import Adw, Gio, GLib, Gtk

from backbuzz import ipc, paths
from backbuzz.app import fmt
from backbuzz.app.activity import ActivityDialog
from backbuzz.app.prefs import PreferencesDialog
from backbuzz.app.preview import LiveView

USER_ENV_KEYS = ("WAYLAND_DISPLAY", "DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
                 "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "HYPRLAND_INSTANCE_SIGNATURE", "PULSE_SERVER")


def _ui_state_file():
    return paths.config_dir() / "ui.json"


def load_ui_state() -> dict:
    try:
        return json.loads(_ui_state_file().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_ui_state(data: dict) -> None:
    _ui_state_file().parent.mkdir(parents=True, exist_ok=True)
    _ui_state_file().write_text(json.dumps(data))


def sober_installed() -> bool:
    try:
        return subprocess.run(["flatpak", "info", paths.SOBER_ID], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class Window(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="BackBuzz", default_width=900, default_height=720)
        self.set_size_request(560, 520)
        self.status: dict = {}
        self.cfg: dict = {}
        self.ui = load_ui_state()
        self._spawned_daemon = False
        self._sober_ok = sober_installed()

        self.toasts = Adw.ToastOverlay()
        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.title = Adw.WindowTitle(title="BackBuzz")
        header.set_title_widget(self.title)
        menu = Gio.Menu()
        menu.append("Preferences", "win.preferences")
        menu.append("Activity", "win.activity")
        menu.append("Set up again", "win.setup")
        menu.append("About BackBuzz", "win.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        toolbar.add_top_bar(header)

        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self._on_banner_button)
        toolbar.add_top_bar(self.banner)

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.pages.add_named(self._build_main(), "main")
        self.pages.add_named(self._build_setup(), "setup")
        toolbar.set_content(self.pages)
        self.toasts.set_child(toolbar)
        self.set_content(self.toasts)

        for name, cb in (("preferences", self._show_prefs), ("activity", self._show_activity),
                         ("setup", lambda *_: self._show_page("setup")), ("about", self._show_about)):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

        self.client = ipc.Client(self._on_signal, self._on_connected)
        self.client.connect()
        GLib.timeout_add_seconds(1, self._tick)
        self._show_page("main" if self.ui.get("setup_done") else "setup")
        self._render()

    # == layout ============================================================
    def _build_main(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14,
                      margin_top=6, margin_bottom=24, margin_start=18, margin_end=18)

        self.live = LiveView()
        self.live.connect("control-changed", self._on_control_changed)
        # overlays on the picture
        self.chip_dot = Gtk.Box(valign=Gtk.Align.CENTER)
        self.chip_dot.add_css_class("dot")
        self.chip_label = Gtk.Label(label="Stopped")
        chip = Gtk.Box(spacing=7, halign=Gtk.Align.START, valign=Gtk.Align.START, margin_top=12, margin_start=12)
        chip.add_css_class("chip")
        chip.append(self.chip_dot)
        chip.append(self.chip_label)
        self.live.add_overlay(chip)

        self.view_toggle = Adw.ToggleGroup(halign=Gtk.Align.END, valign=Gtk.Align.START,
                                           margin_top=10, margin_end=10)
        self.view_toggle.add_css_class("overlay-toggle")
        self.view_toggle.add(Adw.Toggle(label="Game", name="game", tooltip="Roblox"))
        self.view_toggle.add(Adw.Toggle(label="Revolution", name="macro", tooltip="Revolution Macro's window"))
        self.view_toggle.set_active_name("game")
        self.view_toggle.connect("notify::active-name", self._on_view_changed)
        self.live.add_overlay(self.view_toggle)

        self.control_button = Gtk.ToggleButton(halign=Gtk.Align.END, valign=Gtk.Align.END,
                                               margin_bottom=12, margin_end=12,
                                               tooltip_text="Use your mouse and keyboard inside the hidden desktop")
        self.control_button.set_child(Adw.ButtonContent(icon_name="input-mouse-symbolic", label="Take control"))
        self.control_button.add_css_class("overlay-button")
        self.control_button.connect("toggled", lambda b: self.live.set_controlling(b.get_active()))
        self.live.add_overlay(self.control_button)

        self.control_hint = Gtk.Label(label="Ctrl + Alt + Esc to release", halign=Gtk.Align.START,
                                      valign=Gtk.Align.END, margin_bottom=14, margin_start=12, visible=False)
        self.control_hint.add_css_class("chip")
        self.live.add_overlay(self.control_hint)
        box.append(self.live)

        # one line of actions
        row = Gtk.Box(spacing=8)
        self.status_label = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, wrap=False)
        self.status_label.add_css_class("dim-label")
        self.status_label.add_css_class("status-line")
        row.append(self.status_label)
        self.play_button = Gtk.Button(tooltip_text="Pause the macro and open Roblox on your screen")
        self.play_content = Adw.ButtonContent(icon_name="input-gaming-symbolic", label="Play myself")
        self.play_button.set_child(self.play_content)
        self.play_button.connect("clicked", self._on_play)
        row.append(self.play_button)
        self.main_button = Gtk.Button(label="Start")
        self.main_button.add_css_class("main-action")
        self.main_button.add_css_class("pill")
        self.main_button.connect("clicked", self._on_main)
        row.append(self.main_button)
        box.append(row)

        # health
        health = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        health.add_css_class("boxed-list")
        self.row_game = Adw.ActionRow(title="Roblox")
        self.row_game_state = Gtk.Label()
        self.row_game_state.add_css_class("dim-label")
        self.row_game.add_suffix(self.row_game_state)
        health.append(self.row_game)

        self.row_rev = Adw.ActionRow(title="Revolution Macro")
        self.press_start_button = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER,
                                             tooltip_text="Press Start in Revolution again")
        self.press_start_button.add_css_class("flat")
        self.press_start_button.connect("clicked", lambda *_: self.client.call("PressStart"))
        self.row_rev_state = Gtk.Label()
        self.row_rev_state.add_css_class("dim-label")
        self.row_rev.add_suffix(self.row_rev_state)
        self.row_rev.add_suffix(self.press_start_button)
        health.append(self.row_rev)

        self.row_restart = Adw.ActionRow(title="Restart on crash")
        self.row_restart_state = Gtk.Label()
        self.row_restart_state.add_css_class("dim-label")
        self.row_restart.add_suffix(self.row_restart_state)
        health.append(self.row_restart)
        box.append(health)

        clamp = Adw.Clamp(maximum_size=860, tightening_threshold=700, child=box)
        return Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER)

    def _build_setup(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18,
                      margin_top=24, margin_bottom=24, margin_start=18, margin_end=18)
        title = Gtk.Label(label="Set up BackBuzz", xalign=0)
        title.add_css_class("title-1")
        intro = Gtk.Label(xalign=0, wrap=True, label=(
            "BackBuzz runs Roblox and Revolution Macro on a hidden desktop of their own, "
            "so the macro never touches your mouse, keyboard or screen."))
        intro.add_css_class("dim-label")
        box.append(title)
        box.append(intro)

        steps = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        steps.add_css_class("boxed-list")
        self.step_sober = self._step_row(1, "Roblox (Sober)")
        self.step_rev = self._step_row(2, "Revolution Macro")
        self.add_build_button = Gtk.Button(label="Add build…", valign=Gtk.Align.CENTER)
        self.add_build_button.connect("clicked", self._pick_revolution_bundle)
        self.step_rev.add_suffix(self.add_build_button)
        self.step_signin = self._step_row(3, "Sign in to Revolution")
        self.step_signin.set_subtitle("Open Revolution in the hidden desktop, take control, and sign in. "
                                      "Your settings there are kept.")
        open_rev = Gtk.Button(label="Open Revolution", valign=Gtk.Align.CENTER)
        open_rev.connect("clicked", self._open_revolution_for_setup)
        self.step_signin.add_suffix(open_rev)
        for r in (self.step_sober, self.step_rev, self.step_signin):
            steps.append(r)
        box.append(steps)

        done = Gtk.Button(label="Done", halign=Gtk.Align.END)
        done.add_css_class("suggested-action")
        done.add_css_class("pill")
        done.connect("clicked", self._finish_setup)
        box.append(done)
        clamp = Adw.Clamp(maximum_size=640, child=box)
        return Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER)

    def _step_row(self, n: int, title: str) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title)
        num = Gtk.Label(label=str(n), valign=Gtk.Align.CENTER)
        num.add_css_class("step-number")
        row.add_prefix(num)
        row.number = num  # type: ignore[attr-defined]
        return row

    def _show_page(self, name: str) -> None:
        self.pages.set_visible_child_name(name)
        if hasattr(self, "client"):
            self._render()

    # == daemon connection ================================================
    def _on_connected(self, ok: bool) -> None:
        if ok:
            self.client.call("GetStatus", done=lambda r, e: r and self._update(r))
            self.client.call("GetConfig", done=lambda r, e: r and self._set_cfg(r))
        elif not self._spawned_daemon:
            self._spawned_daemon = True
            self._start_daemon()
        self._render()

    def _start_daemon(self) -> None:
        """Normally systemd runs the daemon; if not (first run, dev), start it."""
        try:
            if subprocess.run(["systemctl", "--user", "start", "backbuzz.service"],
                              capture_output=True, timeout=10).returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
        launcher.set_environ([f"{k}={v}" for k, v in env.items()])
        launcher.spawnv([sys.executable, "-m", "backbuzz.daemon"])

    def _on_signal(self, name: str, data) -> None:
        if name == "StatusChanged":
            self._update(data)
        elif name == "Event" and data.get("kind") in ("crash", "error"):
            self.toasts.add_toast(Adw.Toast(title=data["text"], timeout=6))

    def _set_cfg(self, cfg: dict) -> None:
        self.cfg = cfg
        self.live.view_fps = int(cfg.get("preview_fps", 15))
        self._render()

    def _update(self, status: dict) -> None:
        self.status = status
        self._render()

    # == rendering ========================================================
    def _tick(self) -> bool:
        if self.status.get("state") == "running":
            self._render_chip()
        return True

    def _render_chip(self) -> None:
        st = self.status
        state = st.get("state", "stopped")
        text = fmt.STATE_LABELS.get(state, state.title())
        if state == "running":
            text += " · " + fmt.duration(time.time() - st.get("since", time.time()))
        self.chip_label.set_label(text)
        for c in ("running", "busy", "error"):
            self.chip_dot.remove_css_class(c)
        cls = {"running": "running", "starting": "busy", "recovering": "busy", "stopping": "busy",
               "paused": "busy", "error": "error"}.get(state)
        if cls:
            self.chip_dot.add_css_class(cls)

    def _render(self) -> None:
        st = self.status
        connected = self.client.connected
        state = st.get("state", "stopped")
        running = state in ("starting", "running", "recovering")
        rev_installed = st.get("revolution_installed", False)

        # banner: one message at a time, most important first
        if not connected:
            self._banner("BackBuzz's background service isn't running", "Start it", "daemon")
        elif state == "error":
            self._banner(st.get("error") or "The macro stopped after an error", "Activity", "activity")
        elif not rev_installed and self.pages.get_visible_child_name() == "main":
            self._banner("Revolution Macro isn't installed yet. Only Roblox will run.", "Add build…", "add")
        else:
            self.banner.set_revealed(False)

        self._render_chip()

        # main action: exactly one accent button on screen
        playing = st.get("playing_myself", False)
        self.main_button.set_label("Stop" if running or state == "paused" else "Start")
        self.main_button.set_sensitive(connected and state != "stopping")
        self.main_button.remove_css_class("suggested-action")
        self.play_button.remove_css_class("suggested-action")
        if playing:
            self.play_button.add_css_class("suggested-action")  # "Give back"
        elif not (running or state == "paused"):
            self.main_button.add_css_class("suggested-action")  # "Start"
        self.play_content.set_label("Give back" if playing else "Play myself")
        self.play_content.set_icon_name("media-playlist-repeat-symbolic" if playing else "input-gaming-symbolic")
        self.play_button.set_tooltip_text("Close your Roblox and let the macro continue" if playing
                                          else "Pause the macro and open Roblox on your screen")
        self.play_button.set_sensitive(connected and self._sober_ok)
        self.status_label.set_label(fmt.status_line(st) if connected else "")

        # live view
        self.live.set_session(st.get("wayland_display", "") if running else "", st.get("input_socket", ""))
        if state == "paused" or playing:
            self.live.set_placeholder("You're playing", "The macro picks up again when you give Roblox back.")
        elif state == "starting":
            self.live.set_placeholder("Starting the hidden desktop…", "This takes a few seconds.")
        else:
            self.live.set_placeholder("The hidden desktop is off", "Start the macro to watch it here.")
        self.control_button.set_sensitive(running)
        if not running and self.control_button.get_active():
            self.control_button.set_active(False)

        # health
        gpu = st.get("gpu", "")
        where = f"Hidden desktop · {gpu} graphics" if gpu else "Hidden desktop"
        waiting = running and not st.get("game_running") and st.get("mode") == "revolution"
        if st.get("game_running") and st.get("game_fps"):
            where += f" · {st['game_fps']} FPS"
        self.row_game.set_subtitle("Revolution opens Roblox when you press its Start" if waiting else where)
        if st.get("game_running"):
            self.row_game_state.set_label("Running")
        elif waiting:
            self.row_game_state.set_label("Waiting for Revolution")
        else:
            self.row_game_state.set_label("Starting…" if running else "Not running")
        if rev_installed:
            ai = st.get("ai") or {}
            where = {"gpu": "AI on the graphics card", "cpu": "AI on the CPU (slow)"}.get(ai.get("backend"))
            if where and ai.get("fps"):
                where += f" · {ai['fps']:.0f} checks/s"
            self.row_rev.set_subtitle(where or st.get("revolution_id", ""))
            self.row_rev_state.set_label("Running" if st.get("revolution_running") else "Not running")
        else:
            self.row_rev.set_subtitle("Not installed")
            self.row_rev_state.set_label("")
        self.press_start_button.set_visible(bool(st.get("revolution_running")))
        on = self.cfg.get("restart_on_crash", True)
        n = st.get("restarts_today", 0)
        self.row_restart.set_subtitle("On" if on else "Off")
        self.row_restart_state.set_label(f"{n} today" if n else "")

        # setup page
        self._mark_step(self.step_sober, self._sober_ok,
                        "Found" if self._sober_ok else "Install Sober from Flathub first")
        self._mark_step(self.step_rev, rev_installed,
                        st.get("revolution_id", "") if rev_installed else "Add the Linux .flatpak from Revolution's Discord")
        self.add_build_button.set_label("Replace build…" if rev_installed else "Add build…")
        self.add_build_button.set_sensitive(connected)

    def _mark_step(self, row: Adw.ActionRow, done: bool, subtitle: str) -> None:
        row.set_subtitle(subtitle)
        if done:
            row.number.add_css_class("done")
            row.number.set_label("✓")
        else:
            row.number.remove_css_class("done")

    def _banner(self, title: str, button: str, action: str) -> None:
        self.banner.set_title(title)
        self.banner.set_button_label(button)
        self.banner.action = action  # type: ignore[attr-defined]
        self.banner.set_revealed(True)

    # == handlers =========================================================
    def _on_banner_button(self, banner) -> None:
        action = getattr(banner, "action", "")
        if action == "daemon":
            self._start_daemon()
        elif action == "activity":
            self._show_activity()
        elif action == "add":
            self._pick_revolution_bundle()

    def _on_main(self, *_) -> None:
        state = self.status.get("state", "stopped")
        if state in ("starting", "running", "recovering", "paused"):
            self.client.call("Stop")
        else:
            self.client.call("Start", done=self._report)

    def _on_play(self, *_) -> None:
        if self.status.get("playing_myself"):
            self.client.call("GiveBack", done=self._report)
        else:
            env = {k: os.environ[k] for k in USER_ENV_KEYS if k in os.environ}
            self.client.call("PlayMyself", {"env": env}, done=self._report)

    def _report(self, result, error) -> None:
        if error:
            self.toasts.add_toast(Adw.Toast(title=error, timeout=6))

    def _on_view_changed(self, group, _pspec) -> None:
        if group.get_active_name() == "macro":
            self.live.set_output(self.status.get("macro_output", paths.MACRO_OUTPUT),
                                 self.status.get("macro_size", paths.MACRO_SIZE))
        else:
            self.live.set_output(self.status.get("game_output", paths.GAME_OUTPUT),
                                 self.status.get("game_size", paths.GAME_SIZE))

    def _on_control_changed(self, live, on: bool) -> None:
        self.control_hint.set_visible(on)
        if self.control_button.get_active() != on:
            self.control_button.set_active(on)
        self.control_button.get_child().set_label("Release" if on else "Take control")

    def _pick_revolution_bundle(self, *_) -> None:
        dialog = Gtk.FileDialog(title="Choose Revolution's Linux build")
        filt = Gtk.FileFilter(name="Flatpak bundles")
        filt.add_pattern("*.flatpak")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog.set_filters(filters)
        downloads = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
        if downloads:
            dialog.set_initial_folder(Gio.File.new_for_path(downloads))

        def chosen(d, result):
            try:
                f = d.open_finish(result)
            except GLib.Error:
                return
            toast = Adw.Toast(title="Installing Revolution…", timeout=0)
            self.toasts.add_toast(toast)

            def done(res, err):
                toast.dismiss()
                self.toasts.add_toast(Adw.Toast(title=err or "Revolution installed", timeout=5))
                self.client.call("GetStatus", done=lambda r, e: r and self._update(r))

            self.client.call("InstallRevolution", {"path": f.get_path()}, done=done)

        dialog.open(self, None, chosen)

    def _open_revolution_for_setup(self, *_) -> None:
        self.client.call("Start", {"press_start": False}, done=self._report)
        self._show_page("main")
        self.view_toggle.set_active_name("macro")
        self.toasts.add_toast(Adw.Toast(
            title="Revolution opens in a few seconds. Use Take control to sign in.", timeout=8))

    def _finish_setup(self, *_) -> None:
        self.ui["setup_done"] = True
        save_ui_state(self.ui)
        self._show_page("main")

    def _show_prefs(self, *_) -> None:
        PreferencesDialog(self.client, self.cfg, self.status, self._set_cfg, self._pick_revolution_bundle).present(self)

    def _show_activity(self, *_) -> None:
        ActivityDialog(self.client).present(self)

    def _show_about(self, *_) -> None:
        Adw.AboutDialog(application_name="BackBuzz", application_icon=paths.APP_ID, version="0.1.0",
                        comments="Runs Revolution Macro and Roblox on a hidden desktop so you can keep using your PC.",
                        license_type=Gtk.License.MIT_X11).present(self)
