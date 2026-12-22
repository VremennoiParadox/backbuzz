"""Preferences: behavior, schedule, Revolution build, hidden desktop info."""

from __future__ import annotations

from typing import Callable

from gi.repository import Adw, GLib, Gtk

from backbuzz import ipc, paths
from backbuzz.schedule import DAYS

DAY_LETTERS = ("M", "T", "W", "T", "F", "S", "S")
DAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class PreferencesDialog(Adw.PreferencesDialog):
    def __init__(self, client: ipc.Client, cfg: dict, status: dict,
                 on_saved: Callable[[dict], None], pick_build: Callable[[], None]) -> None:
        super().__init__(title="Preferences", search_enabled=False)
        self.client = client
        self.cfg = {**cfg, "schedule": dict(cfg.get("schedule") or {})}
        self.on_saved = on_saved
        self._save_timer = 0

        page = Adw.PreferencesPage()
        self.add(page)

        # -- behavior --------------------------------------------------
        general = Adw.PreferencesGroup()
        page.add(general)
        self._switch(general, "start_at_login", "Start at login",
                     "Begin macroing as soon as you log in")
        self._switch(general, "restart_on_crash", "Restart on crash",
                     "Relaunch Roblox or Revolution if they stop or freeze")
        self._switch(general, "hear_audio", "Hear the game",
                     "Play the hidden game's sound on your speakers. Applies next start.")

        # -- performance -----------------------------------------------
        perf = Adw.PreferencesGroup(
            title="Performance",
            description="The hidden game is yours to tune: higher settings use more of your graphics card.")
        page.add(perf)
        self._choice(perf, "game_fps", "Game frame rate",
                     "Sets Revolution's \u201cRoblox FPS\u201d, which caps Roblox and times the macro. "
                     "Applies next start.",
                     [(60, "60 FPS"), (90, "90 FPS"), (120, "120 FPS"), (144, "144 FPS"), (240, "240 FPS")])
        self._choice(perf, "graphics", "Graphics",
                     "Sober's graphics preset while the macro runs. Applies next start.",
                     [("performance", "Performance"), ("balanced", "Balanced"), ("quality", "Quality")])
        ai = status.get("ai") or {}
        if ai.get("backend") == "gpu":
            now = "Running on your graphics card now"
        elif ai.get("backend") == "cpu":
            now = "Running on the CPU now, which is much slower"
        else:
            now = "Starts with the macro"
        if ai.get("fps"):
            now += f", {ai['fps']:.0f} checks a second"
        self._switch(perf, "revolution_gpu", "Revolution's AI on the graphics card",
                     f"Much faster detection. Revolution leaves a marker after each GPU run "
                     f"that makes its next start fall back to the CPU; BackBuzz clears it. {now}.")
        self._choice(perf, "preview_fps", "Live view",
                     "How often BackBuzz's preview refreshes. Doesn't change the game or the macro.",
                     [(6, "6 FPS"), (15, "15 FPS"), (30, "30 FPS")])

        # -- schedule --------------------------------------------------
        sched_group = Adw.PreferencesGroup(title="Schedule",
                                           description="Outside these hours BackBuzz stays stopped unless you start it.")
        page.add(sched_group)
        sched = self.cfg["schedule"]
        expander = Adw.ExpanderRow(title="Run on a schedule", show_enable_switch=True,
                                   enable_expansion=bool(sched.get("enabled")), expanded=bool(sched.get("enabled")))
        expander.connect("notify::enable-expansion", lambda r, _p: self._set_sched("enabled", r.get_enable_expansion()))
        sched_group.add(expander)

        days_row = Adw.ActionRow(title="Days")
        days_box = Gtk.Box(valign=Gtk.Align.CENTER, spacing=4)
        days_box.add_css_class("days")
        active_days = set(sched.get("days") or DAYS)
        self._day_buttons = []
        for day, letter, name in zip(DAYS, DAY_LETTERS, DAY_NAMES):
            b = Gtk.ToggleButton(label=letter, active=day in active_days, tooltip_text=name)
            b.add_css_class("circular")
            b.connect("toggled", self._on_days)
            self._day_buttons.append((day, b))
            days_box.append(b)
        days_row.add_suffix(days_box)
        expander.add_row(days_row)
        expander.add_row(self._time_row("Starts at", "start", sched.get("start", "23:00")))
        expander.add_row(self._time_row("Stops at", "end", sched.get("end", "07:00")))

        # -- revolution ------------------------------------------------
        rev = Adw.PreferencesGroup(title="Revolution Macro")
        page.add(rev)
        build = Adw.ActionRow(title="Installed build",
                              subtitle=status.get("revolution_id") or "Not installed")
        btn = Gtk.Button(label="Install new build…", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda *_: (self.close(), pick_build()))
        build.add_suffix(btn)
        rev.add(build)
        rev.add(Adw.ActionRow(
            title="Safety", subtitle="Revolution runs without access to input devices, so it can only "
                                     "press keys inside the hidden desktop."))

        # -- hidden desktop --------------------------------------------
        hidden = Adw.PreferencesGroup(title="Hidden desktop")
        page.add(hidden)
        gpu = Adw.ActionRow(title="Graphics card", subtitle=status.get("gpu") or "—")
        hidden.add(gpu)
        w, h = paths.GAME_SIZE
        hidden.add(Adw.ActionRow(title="Game resolution", subtitle=f"{w} × {h} at 100% scale, as Revolution expects"))

    # -- rows ------------------------------------------------------------
    def _switch(self, group: Adw.PreferencesGroup, key: str, title: str, subtitle: str) -> None:
        row = Adw.SwitchRow(title=title, subtitle=subtitle, active=bool(self.cfg.get(key)))
        row.connect("notify::active", lambda r, _p: self._set(key, r.get_active()))
        group.add(row)

    def _choice(self, group: Adw.PreferencesGroup, key: str, title: str, subtitle: str,
                options: list[tuple]) -> None:
        values = [v for v, _ in options]
        current = self.cfg.get(key, values[0])
        row = Adw.ComboRow(title=title, subtitle=subtitle,
                           model=Gtk.StringList.new([label for _, label in options]),
                           selected=values.index(current) if current in values else 0)
        row.set_subtitle_lines(3)
        row.connect("notify::selected", lambda r, _p: self._set(key, values[r.get_selected()]))
        group.add(row)

    def _time_row(self, title: str, key: str, value: str) -> Adw.ActionRow:
        times = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 15, 30, 45)]
        if value not in times:
            times = sorted(times + [value])
        row = Adw.ActionRow(title=title)
        drop = Gtk.DropDown.new_from_strings(times)
        drop.set_valign(Gtk.Align.CENTER)
        drop.set_selected(times.index(value))
        drop.connect("notify::selected", lambda d, _p: self._set_sched(key, times[d.get_selected()]))
        row.add_suffix(drop)
        row.set_activatable_widget(drop)
        return row

    # -- saving ------------------------------------------------------------
    def _on_days(self, *_) -> None:
        self._set_sched("days", [d for d, b in self._day_buttons if b.get_active()])

    def _set(self, key: str, value) -> None:
        self.cfg[key] = value
        self._queue_save()

    def _set_sched(self, key: str, value) -> None:
        self.cfg["schedule"][key] = value
        self._queue_save()

    def _queue_save(self) -> None:
        if self._save_timer:
            GLib.source_remove(self._save_timer)
        self._save_timer = GLib.timeout_add(400, self._save)

    def _save(self) -> bool:
        self._save_timer = 0
        cfg = dict(self.cfg)

        def done(_res, err):
            if err:
                self.add_toast(Adw.Toast(title=err))
            else:
                self.on_saved(cfg)

        self.client.call("SetConfig", cfg, done=done)
        return False
