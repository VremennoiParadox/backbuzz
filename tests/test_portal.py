from gi.repository import GLib

from backbuzz.portal import Portal


def make_portal(rect):
    p = Portal.__new__(Portal)  # no D-Bus connection needed for these helpers
    p._game_rect = (*rect, float("inf"))  # cached forever: no swaymsg call
    return p


def test_window_stream_gets_size_and_keeps_other_props():
    p = make_portal((0, 0, 1920, 1080))
    streams = GLib.Variant("a(ua{sv})", [(124, {"source_type": GLib.Variant("u", 2)})])
    out = p._with_size(streams).unpack()
    assert out == [(124, {"source_type": 2, "size": (1920, 1080)})]


def test_existing_size_is_not_overwritten():
    p = make_portal((0, 0, 1920, 1080))
    streams = GLib.Variant("a(ua{sv})", [(7, {"size": GLib.Variant("(ii)", (800, 600))})])
    assert p._with_size(streams).unpack() == [(7, {"size": (800, 600)})]


def test_pointer_maps_through_window_origin():
    sent = []
    p = make_portal((10, 20, 1900, 1060))
    p._send = sent.append
    p._notify("NotifyPointerMotionAbsolute", ("/s", {}, 0, 100.0, 50.0))
    p._notify("NotifyPointerButton", ("/s", {}, 272, 1))
    p._notify("NotifyKeyboardKeycode", ("/s", {}, 17, 0))
    assert sent == [
        {"op": "move", "x": 110.0, "y": 70.0, "output": "HEADLESS-1"},
        {"op": "button", "button": "left", "down": True},
        {"op": "key", "key": 17, "down": False},
    ]
