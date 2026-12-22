import tomllib

import pytest

from backbuzz import config
from backbuzz.backoff import MAX_FAILURES, WINDOW, Backoff
from backbuzz.config import Config


def test_config_roundtrip(tmp_path):
    cfg = Config(start_at_login=True, revolution_app_id='com.example."x"')
    cfg.schedule.enabled = True
    cfg.schedule.days = ["mon", "fri"]
    cfg.schedule.start = "22:15"
    path = tmp_path / "config.toml"
    config.save(cfg, path)
    assert config.load(path) == cfg
    tomllib.loads(path.read_text())  # valid TOML


def test_missing_file_gives_defaults(tmp_path):
    assert config.load(tmp_path / "nope.toml") == Config()


def test_performance_settings_roundtrip_and_clamp(tmp_path):
    cfg = Config(game_fps=144, graphics="performance", revolution_gpu=False, preview_fps=30)
    path = tmp_path / "c.toml"
    config.save(cfg, path)
    assert config.load(path) == cfg
    odd = Config.from_dict({"game_fps": 110, "graphics": "ultra", "preview_fps": 1})
    assert (odd.game_fps, odd.graphics, odd.preview_fps) == (120, "balanced", 6)


def test_from_dict_validates():
    cfg = Config.from_dict({"schedule": {"days": ["Monday", "SUN", "xyz"]}})
    assert cfg.schedule.days == ["mon", "sun"]
    with pytest.raises(ValueError):
        Config.from_dict({"schedule": {"start": "25"}})


def test_backoff_grows_then_gives_up():
    b = Backoff()
    delays = [b.record_failure(t) for t in range(MAX_FAILURES)]
    assert delays == sorted(delays) and delays[0] == 10
    assert b.record_failure(MAX_FAILURES) is None


def test_backoff_forgets_old_failures():
    b = Backoff()
    for t in range(MAX_FAILURES):
        b.record_failure(t)
    assert b.record_failure(WINDOW + 100) == 10


def test_revolution_ai_status_and_verdict(tmp_path, monkeypatch):
    import json as _json
    from backbuzz import revolution
    log = tmp_path / "rev.log"
    log.write_text("[1] INFO: [Model] Starting inference thread for model bss_ocr (backend: ort-cpu)\n"
                   "[2] INFO: AI Timing [42 frames, 8.4 FPS]: Infer: 120ms\n"
                   "[3] INFO: [Model] Starting inference thread for model bss_ocr (backend: ort-cuda)\n"
                   "[4] INFO: AI Timing [100 frames, 9.9 FPS]: Infer: 6ms\n")
    assert revolution.ai_status(log) == {"backend": "gpu", "fps": 9.9}
    assert revolution.ai_status(tmp_path / "missing") == {}
    cpu_log = tmp_path / "cpu.log"
    cpu_log.write_text("[1] INFO: [Model] Starting inference thread for model gather (backend: ort-cpu)\n")
    assert revolution.ai_status(cpu_log) == {"backend": "cpu"}

    monkeypatch.setattr(revolution, "_state_dir", lambda app: tmp_path / "state")
    v = tmp_path / "state/gpu/probe-verdict.json"
    v.parent.mkdir(parents=True)
    v.write_text(_json.dumps({"ok": False, "crashed": True}))
    assert revolution.clear_gpu_crash_verdict("x") is True and not v.exists()
    v.write_text(_json.dumps({"ok": True, "crashed": False}))
    marker = v.parent / "ep-inflight.json"
    marker.write_text(_json.dumps({"pid": 26, "backend": "ort-cuda", "model": "bss_ocr"}))
    assert revolution.clear_gpu_crash_verdict("x") is False and v.exists()
    assert not marker.exists()  # the leftover that makes Revolution mark the GPU as crashed


def test_set_roblox_fps_edits_only_that_line(tmp_path):
    from backbuzz import revolution
    f = tmp_path / "settings.yaml"
    original = "gather:\n    ai:\n        maxFPS: 30\ngraphics:\n    robloxFPS: 60\n    other: 1\n"
    f.write_text(original)
    f.chmod(0o600)
    assert revolution.set_roblox_fps(144, f) is True
    assert f.read_text() == original.replace("robloxFPS: 60", "robloxFPS: 144")
    assert oct(f.stat().st_mode & 0o777) == "0o600"
    assert revolution.set_roblox_fps(144, f) is False  # already set
    assert revolution.set_roblox_fps(60, tmp_path / "missing.yaml") is False


def test_revolution_ready_and_started(tmp_path):
    from backbuzz import revolution
    log = tmp_path / "rev.log"
    log.write_text("[12:55:30] loading\n")
    assert not revolution.is_ready(log) and not revolution.macro_started(log)
    log.write_text("[preload] go: state.ready=true sent; preload sequence complete\n"
                   "[13:02:04] DEBUG: Executing routine open-roblox with stack [open-roblox Main]\n")
    assert revolution.is_ready(log) and revolution.macro_started(log)
    assert not revolution.is_ready(tmp_path / "missing.log")
