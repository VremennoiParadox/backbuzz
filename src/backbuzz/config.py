"""User settings, stored as a small TOML file in ~/.config/backbuzz/config.toml."""

from __future__ import annotations

import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from backbuzz import paths
from backbuzz.schedule import DAYS, Schedule, parse_hhmm


GAME_FPS_CHOICES = (60, 90, 120, 144, 240)
GRAPHICS_CHOICES = ("performance", "balanced", "quality")
PREVIEW_FPS_CHOICES = (6, 15, 30)


def _nearest(value: int, choices: tuple[int, ...]) -> int:
    return min(choices, key=lambda c: abs(c - value))


@dataclass
class Config:
    start_at_login: bool = False
    restart_on_crash: bool = True
    hear_audio: bool = False
    # Revolution: auto-detected from `flatpak list` when empty.
    revolution_app_id: str = ""
    # Performance
    game_fps: int = 60  # Revolution's "Roblox FPS" + the hidden screen's refresh rate
    graphics: str = "balanced"  # Sober preset while the macro runs
    revolution_gpu: bool = True  # clear Revolution's stale "GPU crashed" verdict at start
    preview_fps: int = 15  # how often the live view refreshes
    schedule: Schedule = field(default_factory=Schedule)

    # -- (de)serialization ---------------------------------------------
    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Config":
        cfg = cls()
        for key in ("start_at_login", "restart_on_crash", "hear_audio", "revolution_gpu"):
            if key in data:
                setattr(cfg, key, bool(data[key]))
        if "revolution_app_id" in data:
            cfg.revolution_app_id = str(data["revolution_app_id"]).strip()
        if "game_fps" in data:
            cfg.game_fps = _nearest(int(data["game_fps"]), GAME_FPS_CHOICES)
        if "graphics" in data and str(data["graphics"]) in GRAPHICS_CHOICES:
            cfg.graphics = str(data["graphics"])
        if "preview_fps" in data:
            cfg.preview_fps = _nearest(int(data["preview_fps"]), PREVIEW_FPS_CHOICES)
        sched = data.get("schedule") or {}
        s = Schedule()
        if "enabled" in sched:
            s.enabled = bool(sched["enabled"])
        if "days" in sched:
            s.days = [d for d in DAYS if d in {str(x).lower()[:3] for x in sched["days"]}]
        for key in ("start", "end"):
            if key in sched:
                parse_hhmm(str(sched[key]))  # validate
                setattr(s, key, str(sched[key]))
        cfg.schedule = s
        return cfg

    def to_toml(self) -> str:
        def q(v: str) -> str:
            return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'

        b = lambda v: "true" if v else "false"  # noqa: E731
        s = self.schedule
        return (
            "# BackBuzz settings. The app writes this file; editing by hand is fine.\n"
            f"start_at_login = {b(self.start_at_login)}\n"
            f"restart_on_crash = {b(self.restart_on_crash)}\n"
            f"hear_audio = {b(self.hear_audio)}\n"
            f"revolution_app_id = {q(self.revolution_app_id)}\n"
            f"game_fps = {int(self.game_fps)}\n"
            f"graphics = {q(self.graphics)}\n"
            f"revolution_gpu = {b(self.revolution_gpu)}\n"
            f"preview_fps = {int(self.preview_fps)}\n"
            "\n[schedule]\n"
            f"enabled = {b(s.enabled)}\n"
            f"days = [{', '.join(q(d) for d in s.days)}]\n"
            f"start = {q(s.start)}\n"
            f"end = {q(s.end)}\n"
        )


def load(path: Path | None = None) -> Config:
    path = path or paths.config_file()
    try:
        return Config.from_dict(tomllib.loads(path.read_text()))
    except FileNotFoundError:
        return Config()


def save(cfg: Config, path: Path | None = None) -> None:
    path = path or paths.config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(cfg.to_toml())
    tmp.replace(path)
