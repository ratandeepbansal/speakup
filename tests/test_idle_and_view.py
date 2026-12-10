"""Releasing the voice model while idle, the thread cap, and the remembered view."""
import importlib.machinery, importlib.util, sys, threading, tomllib, types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
import speakup as speakd

loader = importlib.machinery.SourceFileLoader("speakup_cli_view", str(ROOT / "bin" / "speakup"))
spec = importlib.util.spec_from_loader("speakup_cli_view", loader)
cli = importlib.util.module_from_spec(spec); loader.exec_module(cli)


def bare_daemon(tmp_path, monkeypatch):
    monkeypatch.setattr(speakd, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(speakd, "CONF", tmp_path / "config.toml")
    monkeypatch.setattr(speakd, "write_state", lambda s: None)
    d = speakd.Daemon.__new__(speakd.Daemon)
    d.conf = dict(speakd.DEFAULTS); d.lock = threading.Lock(); d.paused = False
    d.state = {"status": "idle"}; d.styles = {}
    d.tts = d.margin = d.model_dir = d.model_id = None
    return d


def fake_load(d, loads):
    """Stands in for the real model load: counts loads instead of reading 400 MB."""
    def ensure():
        if d.tts is None:
            loads.append(1)
            d.tts = object(); d.margin = object()
    d._ensure_model = ensure


def test_model_is_released_only_when_idle(tmp_path, monkeypatch):
    d = bare_daemon(tmp_path, monkeypatch)
    trims = []
    monkeypatch.setattr(speakd, "release_memory", lambda: trims.append(1))
    d.tts, d.margin, d.styles = object(), object(), {"F1": object()}
    d.state = {"status": "speaking"}
    assert not d.unload() and d.tts is not None          # never while reading
    d.state = {"status": "idle"}; d.paused = True
    assert not d.unload() and d.tts is not None          # nor while paused
    d.paused = False
    assert d.unload()
    assert d.tts is None and d.margin is None and d.styles == {} and trims == [1]
    assert not d.unload()                                 # already released: nothing to do


def test_released_model_loads_again_on_demand(tmp_path, monkeypatch):
    d = bare_daemon(tmp_path, monkeypatch)
    loads = []
    fake_load(d, loads)
    d.ensure_model(); d.ensure_model()
    assert loads == [1]                                   # loaded once, then reused
    monkeypatch.setattr(speakd, "release_memory", lambda: None)
    d.unload(); d.ensure_model()
    assert loads == [1, 1]


def test_reload_rehashes_only_when_a_file_changed(tmp_path, monkeypatch):
    import hashlib, os
    model = tmp_path / "model"
    (model / "onnx").mkdir(parents=True)
    (model / "onnx/a.onnx").write_bytes(b"good")
    manifest = {"onnx/a.onnx": hashlib.sha256(b"good").hexdigest()}
    monkeypatch.setattr(speakd, "load_manifest", lambda: manifest)
    first = speakd.model_identity(model, manifest)
    assert first == speakd.model_identity(model, manifest)   # nothing changed: same identity
    (model / "onnx/a.onnx").write_bytes(b"swapped!")
    os.utime(model / "onnx/a.onnx", ns=(1, 1))
    assert speakd.model_identity(model, manifest) != first    # size and mtime moved
    (model / "onnx/a.onnx").unlink()
    assert speakd.model_identity(model, manifest) is None     # missing: hash again


def test_thread_count_is_bounded():
    assert speakd.threads({}) == 4
    assert speakd.threads({"threads": 64}) == 16
    assert speakd.threads({"threads": 0}) == 1
    assert speakd.threads({"threads": "many"}) == 4
    assert speakd.UNLOAD_AFTER == 60 < speakd.IDLE_EXIT


def test_view_command_is_saved_and_published(tmp_path, monkeypatch):
    d = bare_daemon(tmp_path, monkeypatch)
    published = []
    monkeypatch.setattr(speakd, "write_state", published.append)
    d.handle({"cmd": "view", "value": "orb"})
    assert published[-1]["view"] == "orb"
    assert tomllib.loads((tmp_path / "config.toml").read_text())["view"] == "orb"
    d.handle({"cmd": "view", "value": "toggle"})
    assert d.conf["view"] == "bar"
    d.handle({"cmd": "view", "value": "sideways"})        # unknown: ignored
    assert d.conf["view"] == "bar"
    d.handle({"cmd": "voice", "value": "M2"})             # other settings keep the view
    assert tomllib.loads((tmp_path / "config.toml").read_text())["view"] == "bar"


def test_save_conf_writes_view_and_threads(tmp_path, monkeypatch):
    monkeypatch.setattr(speakd, "CONF", tmp_path / "config.toml")
    speakd.save_conf(dict(speakd.DEFAULTS, view="orb", threads=6))
    c = tomllib.loads((tmp_path / "config.toml").read_text())
    assert c["view"] == "orb" and c["threads"] == 6
    speakd.save_conf(dict(speakd.DEFAULTS, view="nonsense"))
    assert tomllib.loads((tmp_path / "config.toml").read_text())["view"] == "bar"


def test_view_changes_without_a_running_reader(tmp_path):
    conf = tmp_path / "speakup" / "config.toml"
    assert cli.set_view_offline("toggle", conf=str(conf)) == "orb"      # no file yet
    conf.write_text('voice = "M3"\nview = "orb"   # old comment\nspeed = 1.80\n')
    assert cli.set_view_offline("toggle", conf=str(conf)) == "bar"
    text = conf.read_text()
    assert tomllib.loads(text) == {"voice": "M3", "view": "bar", "speed": 1.8}   # others kept
    conf.write_text('voice = "M3"')                       # no trailing newline, no view line
    cli.set_view_offline("orb", conf=str(conf))
    assert tomllib.loads(conf.read_text()) == {"voice": "M3", "view": "orb"}
    import pytest
    with pytest.raises(ValueError):
        cli.set_view_offline("sideways", conf=str(conf))


def test_saved_view_reaches_the_overlay_before_the_reader_starts(tmp_path, monkeypatch):
    conf = tmp_path / "config.toml"
    conf.write_text('view = "orb"\nvoice = "F2"\n')
    monkeypatch.setattr(cli, "CONF", str(conf))
    assert cli.saved_settings()["view"] == "orb"


def test_reader_limits_malloc_pools_before_anything_starts():
    src = (ROOT / "daemon" / "speakup.py").read_text()
    main = src[src.index('if __name__ == "__main__":'):]
    assert main.index("limit_malloc_arenas()") < main.index("acquire_single_instance")
    assert speakd.MALLOC_ARENAS == 2


def test_fast_speeds_are_voiced_slower_then_sped_up():
    assert speakd.split_speed(1.05) == (1.05, 1.0)
    assert speakd.split_speed(speakd.MODEL_SPEED_MAX) == (speakd.MODEL_SPEED_MAX, 1.0)
    model, tempo = speakd.split_speed(1.8)
    assert model == speakd.MODEL_SPEED_MAX and abs(model * tempo - 1.8) < 1e-9
    assert speakd.split_speed(1.8, stretch_ok=False) == (1.8, 1.0)   # no ffmpeg: as before


def test_stretch_keeps_pitch_and_shortens_audio():
    import shutil, numpy as np, pytest
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    sr = 44100
    t = np.arange(sr * 2) / sr
    tone = (0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    out = speakd.stretch(tone, sr, 1.5)
    assert abs(len(out) / len(tone) - 1 / 1.5) < 0.02                   # two thirds as long
    spec = np.abs(np.fft.rfft(out[sr // 4: sr // 4 + sr // 2]))
    peak = np.argmax(spec) * sr / (sr // 2)
    assert abs(peak - 220) < 6                                          # same pitch
    assert speakd.stretch(tone, sr, 1.5, ffmpeg="/nonexistent/ffmpeg") is None


def _synth_daemon(tmp_path, monkeypatch, asked):
    import numpy as np
    monkeypatch.setattr(speakd, "RUN", tmp_path)
    d = speakd.Daemon.__new__(speakd.Daemon)
    d.conf = dict(speakd.DEFAULTS, speed=1.8); d.lock = threading.Lock(); d.styles = {}
    d.margin = None; d.model_dir = None
    def synthesize(text, voice_style, lang, speed, total_steps):
        asked.append(speed); return np.zeros(4410, np.float32), None
    d.tts = types.SimpleNamespace(synthesize=synthesize, sample_rate=44100,
                                  get_voice_style=lambda voice_name: object())
    d._ensure_model = lambda: None
    return d


def test_synth_falls_back_to_full_speed_without_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setattr(speakd, "stretch", lambda *a, **k: None)
    monkeypatch.setattr(speakd.shutil, "which", lambda name: None)       # not installed
    asked = []
    d = _synth_daemon(tmp_path, monkeypatch, asked)
    d.synth("Hello there.")
    assert asked == [speakd.MODEL_SPEED_MAX, 1.8] and not d.stretch_ok
    d.synth("Again.")
    assert asked[-1] == 1.8                                             # doesn't look again


def test_one_failed_stretch_only_affects_that_sentence(tmp_path, monkeypatch):
    import numpy as np
    results = [None, np.zeros(100, np.float32)]                         # fails once, then works
    monkeypatch.setattr(speakd, "stretch", lambda *a, **k: results.pop(0))
    monkeypatch.setattr(speakd.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    asked = []
    d = _synth_daemon(tmp_path, monkeypatch, asked)
    d.synth("First.")
    assert asked == [speakd.MODEL_SPEED_MAX, 1.8] and getattr(d, "stretch_ok", True)
    d.synth("Second.")
    assert asked[-1] == speakd.MODEL_SPEED_MAX                          # still stretching


def _run_daemon(tmp_path, monkeypatch, ensure):
    d = bare_daemon(tmp_path, monkeypatch)
    pushed = []
    d.push = lambda **kw: (pushed.append(kw.get("status")), d.state.update(kw))
    d.gen = 0
    d._ensure_model = ensure
    d.notify = lambda *a: pushed.append("notified")
    return d, pushed


def test_unspeakable_text_after_release_does_not_stick_on_loading(tmp_path, monkeypatch):
    def ensure():
        d.tts = types.SimpleNamespace(model=types.SimpleNamespace(
            text_processor=types.SimpleNamespace(validate_text=lambda t: (False, list(set(t))))))
    d, pushed = _run_daemon(tmp_path, monkeypatch, lambda: ensure())
    d.run("││ ￼", 0)                                    # nothing the voice can say
    assert pushed == ["loading", "idle"] and not d.busy()


def test_failed_reload_reports_and_goes_idle(tmp_path, monkeypatch):
    def ensure():
        raise RuntimeError("downloaded model doesn't match model.sha256")
    d, pushed = _run_daemon(tmp_path, monkeypatch, ensure)
    d.run("Read this.", 0)
    assert pushed == ["loading", "idle", "notified"] and not d.busy()


def test_identity_is_taken_from_the_hashed_file_and_includes_ctime(tmp_path):
    import hashlib, os, time
    (tmp_path / "onnx").mkdir()
    f = tmp_path / "onnx/a.onnx"; f.write_bytes(b"good")
    manifest = {"onnx/a.onnx": hashlib.sha256(b"good").hexdigest()}
    ident = {}
    assert speakd.model_problems(tmp_path, manifest, ident) == []
    assert ident == speakd.model_identity(tmp_path, manifest)
    st = f.stat()
    time.sleep(0.01)
    f.write_bytes(b"evil")                                              # same size and inode
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))                   # mtime set back
    assert speakd.model_identity(tmp_path, manifest) != ident           # ctime still moved
