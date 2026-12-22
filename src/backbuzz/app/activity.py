"""Activity: what BackBuzz did and when, newest first."""

from __future__ import annotations

from gi.repository import Adw, Gtk

from backbuzz import ipc
from backbuzz.app import fmt

ICONS = {
    "start": "media-playback-start-symbolic",
    "stop": "media-playback-stop-symbolic",
    "pause": "input-gaming-symbolic",
    "crash": "view-refresh-symbolic",
    "error": "dialog-error-symbolic",
    "warn": "dialog-warning-symbolic",
    "info": "dialog-information-symbolic",
}


class ActivityDialog(Adw.Dialog):
    def __init__(self, client: ipc.Client) -> None:
        super().__init__(title="Activity", content_width=480, content_height=560)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.stack = Gtk.Stack()
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START,
                                margin_top=6, margin_bottom=18, margin_start=12, margin_end=12)
        self.list.add_css_class("boxed-list")
        self.stack.add_named(Gtk.ScrolledWindow(child=self.list, hscrollbar_policy=Gtk.PolicyType.NEVER), "list")
        self.stack.add_named(Adw.StatusPage(icon_name="document-open-recent-symbolic", title="Nothing yet",
                                            description="Starts, stops and restarts show up here."), "empty")
        view.set_content(self.stack)
        self.set_child(view)
        client.call("GetEvents", done=self._fill)

    def _fill(self, events, error) -> None:
        events = list(reversed(events or []))
        if not events:
            self.stack.set_visible_child_name("empty")
            return
        for ev in events:
            row = Adw.ActionRow(title=ev.get("text", ""), subtitle=fmt.when(ev.get("t", 0)),
                                title_lines=3, use_markup=False)
            icon = Gtk.Image(icon_name=ICONS.get(ev.get("kind"), "dialog-information-symbolic"))
            if ev.get("kind") in ("error", "crash", "warn"):
                icon.add_css_class("warning" if ev["kind"] != "error" else "error")
            row.add_prefix(icon)
            self.list.append(row)
        self.stack.set_visible_child_name("list")
