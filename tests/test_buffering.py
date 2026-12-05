import types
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
    d.conf = dict(speakup.DEFAULTS); d.lock = threading.Lock(); d.plock = threading.Lock(); d.gen = 0
    d.player = None; d.paused = False; d.state = {"status": "idle"}
    d.tts = types.SimpleNamespace(model=types.SimpleNamespace(
        text_processor=types.SimpleNamespace(validate_text=lambda t: (True, []))))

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
    monkeypatch.setattr(speakup, "STATE", tmp_path / speakup.private_run.STATE_NAME)
    speakup.write_state({"status": "speaking", "text": "secret"})
    assert speakup.STATE.stat().st_mode & 0o777 == 0o600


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


def test_stop_never_lets_a_cancelled_passage_start(tmp_path, monkeypatch):
    """Force Stop into the window between the job check and starting playback.
    Whatever the timing, a player that starts must be one Stop then terminates."""
    d = make_daemon(tmp_path, monkeypatch, [0])
    players = []

    class StopsWhileStarting(FakePlayer):
        def __init__(self, args):
            if not players:                          # first start: fire Stop right now
                t = threading.Thread(target=d.stop); t.start()
                t.join(0.3)                          # without the lock, Stop finishes first
            self.terminated = False
            super().__init__(args, secs=5)           # long enough that only Stop ends it
            players.append(self)
        def terminate(self):
            self.terminated = True
            super().terminate()

    monkeypatch.setattr(speakup.subprocess, "Popen", StopsWhileStarting)
    t = threading.Thread(target=d.run, args=("One. Two. Three.", d.gen)); t.start()
    t.join(3)
    assert not t.is_alive(), "a cancelled passage kept playing"
    assert all(p.terminated for p in players)


def test_stalled_client_does_not_delay_other_requests(tmp_path, monkeypatch):
    import socket as so
    sock_path = tmp_path / "s.sock"
    def listen():
        s = so.socket(so.AF_UNIX); s.bind(str(sock_path)); s.listen(8); return s
    monkeypatch.setattr(speakup, "listen_socket", listen)
    monkeypatch.setattr(speakup, "CONF", tmp_path / "config.toml")
    d = make_daemon(tmp_path, monkeypatch, [0])
    d.cmdlock = threading.Lock(); d.slots = threading.BoundedSemaphore(8)
    threading.Thread(target=d.serve, daemon=True).start()
    while not sock_path.exists():
        time.sleep(0.01)
    stalled = so.socket(so.AF_UNIX); stalled.connect(str(sock_path))   # sends nothing
    t = time.monotonic()
    c = so.socket(so.AF_UNIX); c.settimeout(2); c.connect(str(sock_path))
    c.sendall(b'{"cmd": "stop"}\n')
    assert c.makefile().readline().strip()
    assert time.monotonic() - t < 1.0
    stalled.close()


def test_synthesis_error_ends_the_read(tmp_path, monkeypatch):
    d = make_daemon(tmp_path, monkeypatch, [0])
    good, calls = d.synth, [0]
    def flaky(text, fast=False):
        calls[0] += 1
        if calls[0] == 3:
            raise OSError("disk full")
        return good(text, fast)
    d.synth = flaky
    notes = []
    monkeypatch.setattr(speakup.subprocess, "run", lambda args, **k: notes.append(args))
    t = threading.Thread(target=d.run, args=(TEXT, d.gen), daemon=True); t.start()
    t.join(5)
    assert notes and "disk full" in notes[0][-1]    # the user is told why it stopped
    assert not t.is_alive()                         # playback didn't wait forever
    assert d.state["status"] == "idle" and not d.busy()
    assert list(tmp_path.glob("speakup-*.wav")) == []


def test_synth_removes_its_file_when_writing_fails(tmp_path, monkeypatch):
    import numpy as np
    monkeypatch.setattr(speakup, "RUN", tmp_path)
    d = speakup.Daemon.__new__(speakup.Daemon)
    d.conf = dict(speakup.DEFAULTS); d.lock = threading.Lock(); d.styles = {"F1": None}
    class TTS:
        sample_rate = 44100
        def synthesize(self, *a, **k): return np.zeros(10, dtype=np.float32), 0.1
    d.tts = TTS()
    monkeypatch.setattr(speakup.wave, "open", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    import pytest
    with pytest.raises(OSError):
        d.synth("hi")
    assert list(tmp_path.glob("speakup-*.wav")) == []
