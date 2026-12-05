import re, sys, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
import speakup as speakd

def words(t): return re.findall(r"\w+", t)

def test_sentences_split_on_end_punctuation():
    assert speakd.sentences("One here. Two there! Three?") == ["One here.", "Two there!", "Three?"]

def test_long_sentence_keeps_every_word():
    t = " ".join(f"word{i}," for i in range(120)) + " the very end."
    parts = speakd.sentences(t)
    assert len(parts) > 1 and all(len(p) <= 281 for p in parts)
    assert words(" ".join(parts)) == words(t)

def test_hard_wrapped_lines_are_joined():
    assert speakd.sentences("a line that\nwraps here.") == ["a line that wraps here."]

def test_busy_while_speaking_or_paused():
    d = speakd.Daemon.__new__(speakd.Daemon)
    d.paused, d.state = False, {"status": "idle"}
    assert not d.busy()
    d.state = {"status": "speaking"}; assert d.busy()
    d.state = {"status": "idle"}; d.paused = True; assert d.busy()


def test_second_instance_is_refused(tmp_path):
    import os
    first = speakd.acquire_single_instance(tmp_path)
    assert first is not None
    assert speakd.acquire_single_instance(tmp_path) is None      # another reader holds it
    assert (tmp_path / "speakup.lock").stat().st_mode & 0o777 == 0o600
    os.close(first)
    again = speakd.acquire_single_instance(tmp_path)
    assert again is not None
    os.close(again)


def test_save_conf_keeps_the_shortcut(tmp_path, monkeypatch):
    import tomllib
    monkeypatch.setattr(speakd, "CONF", tmp_path / "config.toml")
    c = dict(speakd.DEFAULTS, shortcut="SUPER + ALT + R")
    speakd.save_conf(c)
    assert tomllib.loads((tmp_path / "config.toml").read_text())["shortcut"] == "SUPER + ALT + R"
    speakd.save_conf(dict(speakd.DEFAULTS))            # never set: no line written
    assert "shortcut" not in tomllib.loads((tmp_path / "config.toml").read_text())


def _model(tmp, files):
    import hashlib
    for rel, data in files.items():
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True); (tmp / rel).write_bytes(data)
    return {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()}


def test_manifest_covers_every_loaded_file():
    m = speakd.load_manifest()
    assert {"onnx/vocoder.onnx", "onnx/text_encoder.onnx", "onnx/duration_predictor.onnx",
            "onnx/vector_estimator.onnx", "onnx/tts.json", "onnx/unicode_indexer.json",
            "voice_styles/M3.json"} <= set(m)
    assert all(len(h) == 64 for h in m.values())


def test_model_problems_finds_changed_and_missing_files(tmp_path):
    m = _model(tmp_path, {"onnx/a.onnx": b"good", "onnx/b.json": b"{}"})
    assert speakd.model_problems(tmp_path, m) == []
    (tmp_path / "onnx/a.onnx").write_bytes(b"swapped")
    (tmp_path / "onnx/b.json").unlink()
    assert sorted(speakd.model_problems(tmp_path, m)) == ["onnx/a.onnx", "onnx/b.json"]


def test_unverified_cache_is_never_loaded(tmp_path, monkeypatch):
    legacy, own = tmp_path / "supertonic3", tmp_path / "own"
    m = _model(legacy, {"onnx/a.onnx": b"good"})
    monkeypatch.setattr(speakd, "load_manifest", lambda: m)
    monkeypatch.setattr(speakd, "MODEL_DIRS", [legacy, own])
    assert speakd.verified_model_dir(download=lambda d: None) == legacy     # reused when it matches
    (legacy / "onnx/a.onnx").write_bytes(b"tampered")
    got = speakd.verified_model_dir(download=lambda d: _model(d, {"onnx/a.onnx": b"good"}))
    assert got == own                                                        # fresh pinned download
    import pytest
    (own / "onnx/a.onnx").write_bytes(b"tampered")
    with pytest.raises(RuntimeError):
        speakd.verified_model_dir(download=lambda d: _model(d, {"onnx/a.onnx": b"still bad"}))


def test_duration_margin_gives_the_last_word_room():
    import numpy as np
    class Real:
        def run(self, out, feeds): return [np.array([2.0], dtype=np.float32), "rest"]
    m = speakd.DurationMargin(Real())
    m.speed = 1.5
    dur, rest = m.run(None, {})
    # the model divides by speed afterwards, so the clip gains exactly END_MARGIN seconds
    assert abs(dur[0] / 1.5 - (2.0 / 1.5 + speakd.END_MARGIN)) < 1e-6 and rest == "rest"
    assert speakd.END_MARGIN == 0.5


def test_startup_watchdog_ends_a_stalled_reader():
    import threading, time
    exits = []
    ready = threading.Event()
    speakd.startup_watchdog(0.2, ready, exit=exits.append)
    time.sleep(0.4)
    assert exits == [1]                                     # never became ready: gone
    exits.clear(); ready2 = threading.Event()
    speakd.startup_watchdog(0.2, ready2, exit=exits.append)
    ready2.set(); time.sleep(0.4)
    assert exits == []
    assert speakd.STARTUP_LIMIT <= 900


def test_voice_envelope_tracks_loudness():
    import numpy as np
    sr = 1000
    quiet, loud = np.zeros(sr // 2, np.float32), 0.5 * np.ones(sr // 2, np.float32)
    env = speakd.envelope(np.concatenate([quiet, loud, quiet]), sr, fps=10)
    assert len(env) == 15 and set(env) <= set("0123456789")
    assert env[:5] == "00000" and env[5:10] == "99999" and env[10:] == "00000"
    assert speakd.envelope(np.zeros(sr, np.float32), sr, fps=10) == "0" * 10   # silence stays dark


def test_unsupported_characters_are_dropped_not_fatal():
    bad = {"", "", "￼", "│"}               # icon glyphs, object marker, box line
    def validate(t):
        u = sorted(set(t) & bad)
        return not u, u
    assert speakd.speakable("Open  the │ file￼ now.", validate) == "Open the file now."
    assert speakd.speakable("Plain text.", validate) == "Plain text."
    assert speakd.speakable(" │", validate) == ""
