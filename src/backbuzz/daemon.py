"""backbuzz-daemon: runs the hidden desktop, keeps the macro alive, follows the
schedule, and handles "Play myself". Runs as a systemd user service so closing
the window never stops the macro. Talks to the window over a private Unix
socket (see ipc.py).
"""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
from collections import deque
from datetime import datetime
from typing import Callable

import gi

gi.require_version("Gio", "2.0")
gi.require_version("GLibUnix", "2.0")
from gi.repository import Gio, GLib, GLibUnix  # noqa: E402

from backbuzz import config as config_mod  # noqa: E402
from backbuzz import ipc  # noqa: E402
from backbuzz import paths, revolution, sober  # noqa: E402
from backbuzz.backoff import Backoff  # noqa: E402
from backbuzz.inputclient import InputClient  # noqa: E402
from backbuzz.session import HiddenSession  # noqa: E402

log = logging.getLogger("backbuzz")

BSS_URL = "roblox://placeId=1537690962"  # Bee Swarm Simulator, used in game-only mode
HEALTH_EVERY_S = 5
FREEZE_SAMPLE_S = 30
FREEZE_AFTER_S = 180  # identical frames this long = frozen game
SOBER_MISSING_GRACE_S = 180  # Revolution rejoins on its own; only step in after this
REVOLUTION_BOOT_S = 8  # time for Revolution's window to appear before pressing Start
STABLE_RESET_S = 30 * 60


# States, as shown to the user
STOPPED, STARTING, RUNNING, PAUSED, RECOVERING, ERROR, STOPPING = (
    "stopped", "starting", "running", "paused", "recovering", "error", "stopping")


class Daemon:
    def __init__(self) -> None:
        self.cfg = config_mod.load()
        node, vendor = paths.pick_render_node("NVIDIA")
        self.gpu = vendor
        self.session = HiddenSession(render_node=node)
        self.session.on_exit = self._on_session_part_exit
        self.state = STOPPED
        self.since = time.time()
        self.error = ""
        self.backoff = Backoff()
        self.events: deque[dict] = deque(maxlen=300)
        self.restarts_today = 0
        self._restarts_day = datetime.now().date()
        self._server: ipc.Server | None = None
        self._timers: list[int] = []
        self._recover_timer = 0
        self._sober_missing_since: float | None = None
        self._last_digest: str | None = None
        self._digest_since = time.time()
        self._user_game: Gio.Subprocess | None = None
        self._resume_after_play = False
        self._mode = ""  # "revolution" | "game-only"
        self._revolution_id: str | None = None
        self._press_start = True
        self._sober_seen = False
        self._sched_active = self.cfg.schedule.is_active(datetime.now())
        self._load_events()

    # == events & status ===================================================
    def _load_events(self) -> None:
        try:
            lines = paths.events_file().read_text().splitlines()[-300:]
            for line in lines:
                self.events.append(json.loads(line))
        except (FileNotFoundError, json.JSONDecodeError):
            pass

    def event(self, kind: str, text: str) -> None:
        ev = {"t": time.time(), "kind": kind, "text": text}
        log.info("[%s] %s", kind, text)
        self.events.append(ev)
        try:
            paths.state_dir().mkdir(parents=True, exist_ok=True)
            with paths.events_file().open("a") as f:
                f.write(json.dumps(ev) + "\n")
        except OSError:
            pass
        self._emit("Event", ev)

    def set_state(self, state: str, error: str = "") -> None:
        if state != self.state or error != self.error:
            self.state, self.error = state, error
            self.since = time.time()
            self.emit_status()

    def status(self) -> dict:
        now = datetime.now().astimezone()
        nxt = self.cfg.schedule.next_change(now)
        apps = self.session.running_apps() if self.session.running else set()
        game = self.session.running and self.session.game_running()
        rev_id = self._revolution_id or revolution.detect_app_id(self.cfg)
        return {
            "state": self.state,
            "since": self.since,
            "error": self.error,
            "mode": self._mode,
            "gpu": self.gpu,
            "game_running": game,
            "game_fps": self.cfg.game_fps,
            "ai": (revolution.ai_status(paths.state_dir() / "logs/revolution.log")
                   if self._mode == "revolution" and self.state == RUNNING else {}),
            "revolution_running": bool(rev_id and rev_id in apps),
            "revolution_installed": bool(rev_id),
            "revolution_id": rev_id or "",
            "restarts_today": self.restarts_today,
            "next_change": {"kind": nxt[0], "at": nxt[1].timestamp()} if nxt else None,
            "playing_myself": self._user_game is not None,
            "wayland_display": self.session.wayland_display,
            "input_socket": self.session.input_socket if self.session.running else "",
            "game_output": paths.GAME_OUTPUT,
            "macro_output": paths.MACRO_OUTPUT,
            "game_size": paths.GAME_SIZE,
            "macro_size": paths.MACRO_SIZE,
        }

    def emit_status(self) -> None:
        self._emit("StatusChanged", self.status())

    def _emit(self, signal_name: str, payload) -> None:
        if self._server is not None:
            self._server.push(signal_name, payload)

    def notify(self, title: str, body: str) -> None:
        try:
            subprocess.Popen(["notify-send", "--app-name=BackBuzz", "--icon=" + paths.APP_ID, title, body],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    # == start / stop ======================================================
    def start(self, reason: str = "You started the macro", press_start: bool = True) -> None:
        self._press_start = press_start
        if self.state in (STARTING, RUNNING, RECOVERING):
            return
        if self._user_game is not None:
            self._resume_after_play = True
            self.event("info", "You're playing; the macro will start when you give it back")
            return
        # Revolution attaches to any running Sober, including one on your own
        # screen, so the hidden desktop must start without one.
        if not self.session.running and self._roblox_on_screen():
            msg = "Roblox is open on your screen. Close it, then start the macro."
            self.event("warn", msg)
            self.set_state(ERROR, msg)
            return
        self.event("start", reason)
        self.set_state(STARTING)
        sober.apply_hidden_profile(mute=not self.cfg.hear_audio, graphics=self.cfg.graphics)
        self.session.fps = self.cfg.game_fps
        self.session.start(self._on_session_ready)

    def _roblox_on_screen(self) -> bool:
        """A Sober running under the real runtime dir, given up to 5 s to finish
        closing (one we just stopped can linger for a moment)."""
        for _ in range(10):
            if not sober.instances(str(paths.real_runtime_dir())):
                return False
            time.sleep(0.5)
        return True

    def _on_session_ready(self, err: Exception | None) -> None:
        if err:
            self._fail(str(err))
            return
        self._launch_apps()
        self.set_state(RUNNING)
        self._digest_since = time.time()
        self._last_digest = None
        self._sober_missing_since = None

    def _launch_apps(self) -> None:
        self._sober_seen = False
        self._revolution_id = revolution.detect_app_id(self.cfg)
        if self._revolution_id:
            self._mode = "revolution"
            if revolution.set_roblox_fps(self.cfg.game_fps):
                self.event("info", f"Set Revolution's Roblox FPS to {self.cfg.game_fps}")
            # Never two at once: both would drive the same Roblox, and the old
            # one keeps closing Sober to rejoin.
            if self._revolution_id in self.session.running_apps():
                self.session.stop_app(self._revolution_id)
            if self.cfg.revolution_gpu and revolution.clear_gpu_crash_verdict(self._revolution_id):
                self.event("info", "Let Revolution's AI use the graphics card again "
                                   "(Revolution had marked the GPU as crashed)")
            self.session.launch(revolution.launch_argv(self._revolution_id), "revolution.log",
                                hear_audio=self.cfg.hear_audio)
            if self._press_start:
                GLib.timeout_add_seconds(REVOLUTION_BOOT_S, self._press_start_when_ready, 0)
            else:
                self.event("info", "Opened Revolution without pressing Start, for setup")
                self._press_start = True  # recoveries later should press it
        else:
            if self._mode != "game-only":
                self.event("info", "Revolution isn't installed, so only Roblox is running")
            self._mode = "game-only"
            self._launch_game()

    def _launch_game(self) -> None:
        self.session.launch(sober.launch_argv(BSS_URL), "sober.log", hear_audio=self.cfg.hear_audio)
        # Roblox ignores the keyboard until its window gets a click.
        GLib.timeout_add_seconds(30, self._focus_click)

    def _focus_click(self) -> bool:
        if self.state == RUNNING and self.session.has_window(paths.SOBER_ID):
            try:
                c = InputClient(self.session.input_socket)
                c.click(paths.GAME_SIZE[0] // 2, paths.GAME_SIZE[1] * 2 // 3, paths.GAME_OUTPUT)
                c.close()
            except Exception as exc:
                log.warning("focus click failed: %s", exc)
        return False

    def _press_start_when_ready(self, attempt: int) -> bool:
        """Focus Revolution's window and press its Start key (F1), once
        Revolution says it has finished loading. A press during loading is
        silently lost (seen when its pattern download took 30 s), so wait for
        "preload sequence complete", then check a routine really began and
        press again if not. Without global hotkeys it only listens while focused."""
        if self.state != RUNNING or self._mode != "revolution":
            return False
        log_path = paths.state_dir() / "logs/revolution.log"
        ready = self.session.has_window(revolution.WINDOW_APP_ID) and revolution.is_ready(log_path)
        if not ready:
            if attempt < 100:  # 5 minutes: slow connections make Revolution's startup slow
                GLib.timeout_add_seconds(3, self._press_start_when_ready, attempt + 1)
            else:
                self.event("warn", "Revolution didn't finish loading, so Start wasn't pressed")
            return False
        self.press_start()
        GLib.timeout_add_seconds(20, self._check_started, 1)
        return False

    def _check_started(self, presses: int) -> bool:
        if self.state != RUNNING or self._mode != "revolution":
            return False
        if revolution.macro_started(paths.state_dir() / "logs/revolution.log"):
            return False
        if presses < 3:
            self.event("info", "Revolution didn't react to Start, pressing it again")
            self.press_start()
            GLib.timeout_add_seconds(20, self._check_started, presses + 1)
        else:
            self.event("warn", "Revolution didn't start macroing after 3 presses of Start")
        return False

    def press_start(self) -> None:
        if not self.session.running:
            return
        try:
            self.session.swaymsg(f'[app_id="^{revolution.WINDOW_APP_ID}$"] focus')
            c = InputClient(self.session.input_socket)
            c.tap(revolution.START_KEY)
            c.close()
            self.event("info", "Pressed Start in Revolution")
        except Exception as exc:
            self.event("warn", f"Couldn't press Start in Revolution: {exc}")

    def stop(self, reason: str = "You stopped the macro", keep_state: bool = False) -> None:
        if self._recover_timer:
            GLib.source_remove(self._recover_timer)
            self._recover_timer = 0
        if self.session.running:
            self.event("stop", reason)
            self.set_state(STOPPING)
            self.session.stop()
        sober.restore_profile()
        self._mode = ""
        if not keep_state:
            self.set_state(STOPPED)

    def _fail(self, message: str) -> None:
        self.stop(reason="Stopped after an error", keep_state=True)
        self.set_state(ERROR, message)
        self.event("error", message)
        self.notify("BackBuzz stopped", message)

    # == crash handling ====================================================
    def _on_session_part_exit(self, which: str) -> None:
        if self.state in (RUNNING, STARTING):
            self._crashed("The hidden desktop" if which == "sway" else "The input helper", restart_session=True)

    def _crashed(self, what: str, restart_session: bool = False) -> None:
        if not self.cfg.restart_on_crash:
            self._fail(f"{what} stopped, and restart on crash is off")
            return
        delay = self.backoff.record_failure(time.time())
        if delay is None:
            self._fail(f"{what} keeps crashing, so BackBuzz stopped trying. Check the activity log.")
            return
        self._count_restart()
        self.event("crash", f"{what} stopped. Restarting in {int(delay)} s")
        self.set_state(RECOVERING)
        if restart_session:
            self.session.stop()

        def recover() -> bool:
            self._recover_timer = 0
            if self.state != RECOVERING:
                return False
            if not self.session.running:
                self.set_state(STARTING)
                self.session.start(self._on_session_ready)
            else:
                self._launch_apps()
                self.set_state(RUNNING)
                self._digest_since = time.time()
                self._sober_missing_since = None
            return False

        self._recover_timer = GLib.timeout_add_seconds(int(delay), recover)

    def _count_restart(self) -> None:
        today = datetime.now().date()
        if today != self._restarts_day:
            self._restarts_day, self.restarts_today = today, 0
        self.restarts_today += 1

    def _health(self) -> bool:
        if self.state != RUNNING:
            return True
        now = time.time()
        if now - self.since > STABLE_RESET_S:
            self.backoff.reset()
        apps = self.session.running_apps()
        windows = {w["app_id"] for w in self.session.windows()}
        game_up = paths.SOBER_ID in windows

        # Sober's error dialog ("could not reach its servers", a crash). In
        # game-only mode BackBuzz restarts Roblox; Revolution reads that dialog,
        # closes Sober and retries on its own, so there the grace timer below
        # decides whether to step in.
        if "sober_services" in windows and self._mode != "revolution":
            self.session.kill_game()
            self._crashed("Roblox")
            return True

        if self._mode == "revolution":
            if self._revolution_id not in apps:
                self.session.kill_game()
                self._crashed("Revolution")
                return True
            # Revolution relaunches Roblox itself; step in only if it stays gone.
            # Before Roblox has run at all (Revolution not started yet, or you're
            # still signing in) there's nothing to restart.
            if game_up:
                self._sober_seen = True
                self._sober_missing_since = None
            elif not self._sober_seen:
                pass
            elif self._sober_missing_since is None:
                self._sober_missing_since = now
            elif now - self._sober_missing_since > SOBER_MISSING_GRACE_S:
                self.session.stop_app(self._revolution_id)
                self.session.kill_game()  # and a Sober error dialog left behind
                self._crashed("Roblox didn't come back, so Revolution")
                return True
        elif not game_up:
            self._crashed("Roblox")
        self.emit_status()
        return True

    def _freeze_check(self) -> bool:
        if self.state != RUNNING or not self.session.game_running():
            self._last_digest, self._digest_since = None, time.time()
            return True
        digest = self.session.frame_digest()
        if digest is None or digest != self._last_digest:
            self._last_digest, self._digest_since = digest, time.time()
        elif time.time() - self._digest_since > FREEZE_AFTER_S:
            self.event("crash", "Roblox looks frozen (same picture for 3 minutes)")
            self.session.kill_game()
            self._last_digest, self._digest_since = None, time.time()
            if self._mode == "game-only":
                self._crashed("Roblox")
        return True

    # == play myself =======================================================
    def play_myself(self, user_env: dict[str, str]) -> None:
        if self._user_game is not None:
            return
        self._resume_after_play = self.state in (RUNNING, STARTING, RECOVERING)
        if self.session.running:
            self.stop(reason="Paused so you can play", keep_state=True)
        self.set_state(PAUSED if self._resume_after_play else STOPPED)
        env = {k: v for k, v in os.environ.items()}
        env.update({k: v for k, v in user_env.items() if k in (
            "WAYLAND_DISPLAY", "DISPLAY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
            "XDG_CURRENT_DESKTOP", "XDG_SESSION_TYPE", "HYPRLAND_INSTANCE_SIGNATURE", "PULSE_SERVER")})
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)
        launcher.set_environ([f"{k}={v}" for k, v in env.items()])
        self._user_game = launcher.spawnv(sober.launch_argv())
        self._user_game.wait_async(None, self._on_user_game_exit)
        self.event("pause", "Opened Roblox on your screen")
        self.emit_status()

    def _on_user_game_exit(self, proc, result) -> None:
        try:
            proc.wait_finish(result)
        except GLib.Error:
            pass
        if proc is not self._user_game:
            return
        self._user_game = None
        self.event("info", "You closed Roblox")
        self.give_back()

    def give_back(self) -> None:
        if self._user_game is not None:
            proc, self._user_game = self._user_game, None
            proc.send_signal(signal.SIGTERM)
            # the Flatpak instance outlives `flatpak run`'s SIGTERM; close it for real
            sober.kill_instances(str(paths.real_runtime_dir()))
        resume = self._resume_after_play
        self._resume_after_play = False
        if resume:
            self.set_state(STOPPED)
            # give Sober's single-instance lock a moment to clear
            GLib.timeout_add_seconds(3, lambda: (self.start("Back to the macro"), False)[1])
        else:
            self.set_state(STOPPED)
        self.emit_status()

    # == schedule ==========================================================
    def _schedule_tick(self) -> bool:
        active = self.cfg.schedule.is_active(datetime.now().astimezone())
        if active != self._sched_active:
            self._sched_active = active
            if active:
                self.start("Your schedule started the macro")
            elif self.state in (RUNNING, STARTING, RECOVERING):
                self.stop("Your schedule ended")
            elif self._user_game is not None:
                self._resume_after_play = False
        return True

    # == settings ==========================================================
    def set_config(self, data: dict) -> None:
        new = config_mod.Config.from_dict({**self.cfg.to_dict(), **data})
        config_mod.save(new)
        sched_changed = new.schedule != self.cfg.schedule
        fps_changed = new.game_fps != self.cfg.game_fps
        self.cfg = new
        if fps_changed and self.session.running:
            self.event("info", f"Game frame rate {new.game_fps} FPS takes effect when you next start the macro")
        if sched_changed:
            self._sched_active = new.schedule.is_active(datetime.now().astimezone())
        self.emit_status()

    def install_revolution(self, path: str, done: Callable[[str | None], None]) -> None:
        self.event("info", f"Installing Revolution from {os.path.basename(path)}")
        proc = Gio.Subprocess.new(revolution.install_bundle_argv(path),
                                  Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE)

        def finished(p, res):
            ok, out, _ = p.communicate_utf8_finish(res)
            if p.get_successful():
                self.event("info", "Revolution installed")
                done(None)
            else:
                msg = (out or "").strip().splitlines()[-1:] or ["flatpak install failed"]
                self.event("error", f"Couldn't install Revolution: {msg[0]}")
                done(msg[0])
            self.emit_status()

        proc.communicate_utf8_async(None, None, finished)

    # == window API ========================================================
    def _on_request(self, method: str, params: dict, reply) -> None:
        if method == "Start":
            self.start(press_start=bool(params.get("press_start", True)))
        elif method == "Stop":
            self._resume_after_play = False
            self.stop()
        elif method == "PlayMyself":
            self.play_myself(dict(params.get("env") or {}))
        elif method == "GiveBack":
            self.give_back()
        elif method == "PressStart":
            self.press_start()
        elif method == "GetStatus":
            return reply(self.status())
        elif method == "GetConfig":
            return reply(self.cfg.to_dict())
        elif method == "SetConfig":
            self.set_config(dict(params))
        elif method == "GetEvents":
            return reply(list(self.events)[-150:])
        elif method == "InstallRevolution":
            return self.install_revolution(str(params["path"]), lambda err: reply(None, err))
        else:
            return reply(None, f"unknown method {method}")
        reply(None)

    def run(self) -> int:
        loop = GLib.MainLoop()
        self._server = ipc.Server(self._on_request)
        if not self._server.listen():
            log.error("another BackBuzz daemon is already running")
            return 1
        log.info("BackBuzz daemon ready (GPU: %s)", self.gpu)
        sober.restore_profile()  # left over if a previous run crashed
        self.session.sweep()  # ... and so might hidden-desktop processes
        if self.cfg.start_at_login and (not self.cfg.schedule.enabled or self._sched_active):
            GLib.idle_add(lambda: (self.start("Started at login"), False)[1])

        self._timers += [
            GLib.timeout_add_seconds(HEALTH_EVERY_S, self._health),
            GLib.timeout_add_seconds(FREEZE_SAMPLE_S, self._freeze_check),
            GLib.timeout_add_seconds(20, self._schedule_tick),
        ]

        def shutdown() -> bool:
            log.info("shutting down")
            self.stop(reason="BackBuzz shut down")
            if self._user_game is not None:
                self._user_game = None  # leave the user's own Roblox alone
            self._server.close()
            loop.quit()
            return False

        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, shutdown)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, shutdown)
        loop.run()
        return 0


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    sys.exit(Daemon().run())


if __name__ == "__main__":
    main()
