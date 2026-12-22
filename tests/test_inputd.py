from backbuzz.inputd import BUTTONS, Keymap, VirtualInput

LEFT = BUTTONS["left"]


class WlrootsSeat:
    """What the game sees through wlroots 0.20 (types/seat/wlr_seat_pointer.c):
    a press of a held button only bumps a counter, and releases are swallowed
    until that counter is back to zero."""

    def __init__(self):
        self.n_pressed = {}
        self.client = []  # (button, state) events the game receives

    def button(self, _time, code, state):
        if state:
            if self.n_pressed.get(code):
                self.n_pressed[code] += 1
                return
            self.n_pressed[code] = 1
        else:
            if code not in self.n_pressed:
                return
            self.n_pressed[code] -= 1
            if self.n_pressed[code] > 0:
                return
            del self.n_pressed[code]
        self.client.append((code, state))

    def frame(self):
        pass


class FakeKeyboard:
    def __init__(self):
        self.events = []

    def key(self, _time, code, state):
        self.events.append((code, state))

    def modifiers(self, *_):
        pass


class FakeDisplay:
    def flush(self):
        pass


def make_input():
    vin = VirtualInput.__new__(VirtualInput)  # no compositor needed
    vin.display = FakeDisplay()
    vin.ptr = WlrootsSeat()
    vin.kb = FakeKeyboard()
    vin.keymap = Keymap()
    vin._down_keys = set()
    vin._down_buttons = set()
    vin._held_by = {}
    vin._mods = 0
    return vin


def test_revolution_hold_refresh_leaves_the_button_released():
    """While gathering, Revolution re-presses the held left button every
    second (press, release, press). The game must still get the final
    release, or it ignores every later click (the inventory never opens)."""
    vin = make_input()
    portal = object()
    vin.handle({"op": "button", "button": "left", "down": True}, portal)
    for _ in range(30):
        for down in (True, False, True):
            vin.handle({"op": "button", "button": "left", "down": down}, portal)
    vin.handle({"op": "button", "button": "left", "down": False}, portal)
    assert vin.ptr.n_pressed == {}
    assert vin.ptr.client[-1] == (LEFT, 0)
    # and a later click reaches the game
    vin.handle({"op": "button", "button": "left", "down": True}, portal)
    vin.handle({"op": "button", "button": "left", "down": False}, portal)
    assert vin.ptr.client[-2:] == [(LEFT, 1), (LEFT, 0)]


def test_hold_refresh_still_reaches_the_game_as_release_and_press():
    vin = make_input()
    for down in (True, True, False, True):
        vin.handle({"op": "button", "button": "left", "down": down})
    assert vin.ptr.client == [(LEFT, 1), (LEFT, 0), (LEFT, 1)]


def test_a_leaving_viewer_releases_only_its_own_keys():
    vin = make_input()
    portal, viewer = object(), object()
    vin.handle({"op": "key", "key": 17, "down": True}, portal)  # Revolution walks (W)
    vin.handle({"op": "key", "key": 30, "down": True}, viewer)  # viewer holds A
    vin.handle({"op": "button", "button": "right", "down": True}, viewer)
    vin.release_owned(viewer)
    assert vin._down_keys == {17}
    assert (30, 0) in vin.kb.events and (17, 0) not in vin.kb.events
    assert vin._down_buttons == set()


def test_release_all_op_is_per_client():
    vin = make_input()
    portal, viewer = object(), object()
    vin.handle({"op": "key", "key": 17, "down": True}, portal)
    vin.handle({"op": "release_all"}, viewer)
    assert vin._down_keys == {17}
    vin.handle({"op": "release_all"}, portal)
    assert vin._down_keys == set()


def test_key_released_by_another_client_is_not_released_twice():
    vin = make_input()
    a, b = object(), object()
    vin.handle({"op": "key", "key": 17, "down": True}, a)
    vin.handle({"op": "key", "key": 17, "down": False}, b)
    vin.release_owned(a)
    assert vin.kb.events == [(17, 1), (17, 0)]
