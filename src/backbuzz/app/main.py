"""backbuzz: the window. The macro itself runs in backbuzz-daemon."""

from __future__ import annotations

import sys
from importlib import resources

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from backbuzz import paths  # noqa: E402


class App(Adw.Application):
    def __init__(self) -> None:
        super().__init__()
        self.set_application_id(paths.APP_ID)
        self.set_flags(Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_string(resources.files("backbuzz.app").joinpath("style.css").read_text())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: self.quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("win.preferences", ["<Control>comma"])

    def do_activate(self) -> None:
        from backbuzz.app.window import Window

        if self.window is None:
            self.window = Window(self)
        self.window.present()


def main() -> None:
    sys.exit(App().run(sys.argv))


if __name__ == "__main__":
    main()
