import sys, threading, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "daemon"))
import speakup


class FakePlayer:
    """Stands in for pw-play: 'plays' for a fixed time, can be terminated."""
    def __init__(self, args, secs=0.15):
        self.done = threading.Event()
        threading.Timer(secs, self.done.set).start()
    def wait(self): self.done.wait()
    def poll(self): return 0 if self.done.is_set() else None
    def terminate(self): self.done.set()
    def send_signal(self, sig): pass


def make_daemon(tmp_path, monkeypatch, peak):
    monkeypatch.setattr(speakup, "RUN", tmp_path)
    monkeypatch.setattr(speakup, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(speakup.subprocess, "Popen", FakePlayer)
    d = speakup.Daemon.__new__(speakup.Daemon)
    d.conf = dict(speakup.DEFAULTS); d.lock = threading.Lock(); d.gen = 0
    d.player = None; d.paused = False; d.state = {"status": "idle"}

    def synth(text, fast=False):
        time.sleep(0.01)
        f = tmp_path / f"speakup-{time.monotonic_ns()}.wav"
        f.write_bytes(b"x")
        peak[0] = max(peak[0], len(list(tmp_path.glob("speakup-*.wav"))))
        return str(f), 0.1
    d.synth = synth
    return d


TEXT = " ".join(f"Sentence number {i}." for i in range(20))


def test_never_more_than_ahead_chunks_buffered(tmp_path, monkeypatch):
    peak = [0]
    d = make_daemon(tmp_path, monkeypatch, peak)
    d.run(TEXT, d.gen)
    # AHEAD waiting + the one playing + one being written at the moment of counting
    assert peak[0] <= speakup.AHEAD + 2
    assert list(tmp_path.glob("speakup-*.wav")) == []


def test_stop_mid_read_leaves_no_files(tmp_path, monkeypatch):
    d = make_daemon(tmp_path, monkeypatch, [0])
    t = threading.Thread(target=d.run, args=(TEXT, d.gen)); t.start()
    time.sleep(0.3)
    d.stop()
    t.join(2)
    time.sleep(0.3)                     # let a producer mid-synthesis finish and clean up
    assert list(tmp_path.glob("speakup-*.wav")) == []


def test_request_text_is_capped():
    assert speakup.MAX_CHARS == 50_000


def test_state_file_is_private(tmp_path, monkeypatch):
    monkeypatch.setattr(speakup, "STATE", tmp_path / "state.json")
    speakup.write_state({"status": "speaking", "text": "secret"})
    assert (tmp_path / "state.json").stat().st_mode & 0o777 == 0o600


def test_no_synthesis_while_paused(tmp_path, monkeypatch):
    d = make_daemon(tmp_path, monkeypatch, [0])
    calls = [0]
    inner = d.synth
    def counting(text, fast=False):
        calls[0] += 1
        return inner(text, fast)
    d.synth = counting
    t = threading.Thread(target=d.run, args=(TEXT, d.gen)); t.start()
    time.sleep(0.2)
    d.paused = True
    time.sleep(0.1)                      # let any synthesis already under way finish
    before = calls[0]
    time.sleep(0.6)
    assert calls[0] == before            # nothing new while paused
    d.paused = False
    d.stop(); t.join(2)
