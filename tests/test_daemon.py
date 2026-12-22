import time

import pytest

from backbuzz import daemon as daemon_mod
from backbuzz import paths
from backbuzz.config import Config

REV = "com.revolutionmacro.RevolutionMacro"


class FakeSession:
    def __init__(self, windows, apps):
        self._windows = windows
        self.apps = set(apps)
        self.calls = []
        self.running = True

    def windows(self):
        return [{"app_id": a} for a in self._windows]

    def running_apps(self):
        return set(self.apps)

    def kill_game(self):
        self.calls.append("kill_game")

    def stop_app(self, app_id, timeout=8.0):
        self.calls.append(("stop_app", app_id))
        self.apps.discard(app_id)

    def launch(self, argv, log, hear_audio=False):
        self.calls.append(("launch", argv[-1]))
        self.apps.add(argv[-1])


@pytest.fixture
def make_daemon(monkeypatch, tmp_path):
    monkeypatch.setattr(paths, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(paths, "events_file", lambda: tmp_path / "events.jsonl")
    monkeypatch.setattr(daemon_mod.revolution, "detect_app_id", lambda cfg: REV)
    monkeypatch.setattr(daemon_mod.revolution, "set_roblox_fps", lambda fps: False)
    monkeypatch.setattr(daemon_mod.revolution, "clear_gpu_crash_verdict", lambda app: False)
    monkeypatch.setattr(daemon_mod.GLib, "timeout_add_seconds", lambda *a: 1)

    def make(windows, apps):
        d = daemon_mod.Daemon.__new__(daemon_mod.Daemon)
        d.cfg = Config()
        d.session = FakeSession(windows, apps)
        d.state = daemon_mod.RUNNING
        d.since = time.time()
        d.error = ""
        d.backoff = daemon_mod.Backoff()
        d.events = []
        d.restarts_today = 0
        d._restarts_day = None
        d._server = None
        d._recover_timer = 0
        d._sober_missing_since = None
        d._mode = "revolution"
        d._revolution_id = REV
        d._press_start = True
        d._sober_seen = True
        d.event = lambda kind, text: d.events.append((kind, text))
        d.emit_status = lambda: None
        return d

    return make


def test_sober_error_dialog_is_left_to_revolution(make_daemon):
    """Roblox lost its connection and Sober shows "could not reach its
    servers". Revolution closes that dialog and retries itself; BackBuzz
    starting a second Revolution here made two macros fight over one game."""
    d = make_daemon(windows=["sober_services", "Revolution Macro"], apps=[REV])
    d._health()
    assert d.state == daemon_mod.RUNNING
    assert d.session.calls == []
    assert d._sober_missing_since is not None  # the grace timer is running


def test_launching_revolution_stops_one_already_running(make_daemon):
    d = make_daemon(windows=[], apps=[REV])
    d._launch_apps()
    assert d.session.calls[:2] == [("stop_app", REV), ("launch", REV)]


def test_game_only_mode_still_restarts_on_the_dialog(make_daemon):
    d = make_daemon(windows=["sober_services"], apps=[])
    d._mode = "game-only"
    d._health()
    assert "kill_game" in d.session.calls
    assert d.state == daemon_mod.RECOVERING
