#!/usr/bin/env python3
# /// script
# requires-python = "==3.12.*"
# dependencies = ["supertonic==1.3.1"]
# ///
"""SpeakUp reader (Supertonic TTS). The speakup client starts it on demand with
`uv run --frozen --script`, which installs only the hash-locked set in
speakup.py.lock; it exits after IDLE_EXIT seconds with nothing to do.

Listens on $XDG_RUNTIME_DIR/speakup.sock for one-line JSON commands:
  {"cmd":"speak","text":"..."}  {"cmd":"toggle","text":"..."}
  {"cmd":"stop"} {"cmd":"pause"} {"cmd":"voice","value":"next"|"F1"}
  {"cmd":"speed","value":"+"|"-"|1.1} {"cmd":"state"}
Publishes its state to the overlay through $XDG_RUNTIME_DIR/speakup-state.json (mode 0600).
"""
import fcntl, json, os, re, signal, socket, subprocess, sys, tempfile, threading, time, tomllib, wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # run with -I: find our own module

import numpy as np

import private_run

RUN = private_run.runtime_dir()      # verified private; refuses to fall back to /tmp
SOCK = RUN / private_run.SOCK_NAME
STATE = RUN / private_run.STATE_NAME # read by the overlay; private to this user
MAX_CHARS = 50_000                    # longest text one request may carry
MAX_REQUEST = 256 * 1024              # bytes accepted on the socket per request
AHEAD = 3                             # chunks of audio prepared ahead of playback
CONF = Path.home() / ".config/speakup/config.toml"
IDLE_EXIT = 180            # seconds with nothing to do before the process quits
VOICES = [f"{g}{i}" for g in "FM" for i in range(1, 6)]
DEFAULTS = {"voice": "F1", "speed": 1.05, "steps": 8, "lang": "en", "glow": True}


REQUEST_DEADLINE = 5       # seconds a client gets to send one request


def write_state(state):
    private_run.write_state(STATE.parent, state)


def load_conf():
    c = dict(DEFAULTS)
    try:
        c.update(tomllib.loads(CONF.read_text()))
    except FileNotFoundError:
        pass
    except Exception as e:
        print("config error:", e, flush=True)
    return c


def save_conf(c):
    CONF.parent.mkdir(parents=True, exist_ok=True)
    CONF.write_text(
        f'# SpeakUp settings (also changed from the overlay)\n'
        f'voice = "{c["voice"]}"   # F1-F5, M1-M5\n'
        f'speed = {c["speed"]:.2f}   # 0.7 - 2.0\n'
        f'steps = {int(c["steps"])}      # quality 5 - 12\n'
        f'lang = "{c["lang"]}"\n'
        f'glow = {"true" if c.get("glow", True) else "false"}   # moving light around the reading bar\n'
        + (f'shortcut = {json.dumps(str(c["shortcut"]))}   # "" turns the key off\n' if "shortcut" in c else ""))


def sentences(text):
    text = re.sub(r"[ \t]*\n[ \t]*\n+", "\n\n", text.strip())
    text = re.sub(r"(?<!\n)\n(?!\n)", " ", text)          # unwrap hard-wrapped lines
    text = re.sub(r"[ \t]+", " ", text)
    parts = re.split(r"(?<=[.!?…])\s+|\n\n", text)
    out = []
    for p in parts:
        p = p.strip()
        while len(p) > 280:                                 # split very long runs at a comma/space
            cut = max(p.rfind(", ", 0, 280), p.rfind(" ", 0, 280))
            cut = cut if cut > 40 else 280
            out.append(p[:cut + 1].strip()); p = p[cut + 1:].strip()
        if re.search(r"\w", p):
            out.append(p)
    return out


def acquire_single_instance(run_dir):
    """Hold an exclusive lock so only one reader runs; None if another has it."""
    fd = os.open(Path(run_dir) / "speakup.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def listen_socket():
    """The socket systemd passed us (socket activation), or one we bind ourselves."""
    if os.environ.get("LISTEN_PID") == str(os.getpid()) and int(os.environ.get("LISTEN_FDS", "0")) >= 1:
        return socket.socket(fileno=3)
    if SOCK.exists():
        SOCK.unlink()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCK)); os.chmod(SOCK, 0o600); srv.listen(8)
    return srv


class Daemon:
    def __init__(self):
        self.conf = load_conf()
        print("loading model…", flush=True)
        from supertonic import TTS
        self.tts = TTS(auto_download=True)
        self.styles = {}
        self.lock = threading.Lock()
        self.plock = threading.Lock()  # starting playback and stopping agree on the job
        self.cmdlock = threading.Lock()  # one command at a time
        self.slots = threading.BoundedSemaphore(8)  # requests being read at once
        self.gen = 0               # bumps on every new job / stop
        self.player = None
        self.paused = False
        self.state = {"status": "idle"}
        print("ready", flush=True)

    def style(self):
        v = self.conf["voice"] if self.conf["voice"] in VOICES else "F1"
        if v not in self.styles:
            self.styles[v] = self.tts.get_voice_style(voice_name=v)
        return self.styles[v]

    # ---------- overlay ----------
    def push(self, **kw):
        self.state = {**self.state, **kw, "voice": self.conf["voice"],
                      "speed": round(float(self.conf["speed"]), 2), "paused": self.paused,
                      "glow": bool(self.conf.get("glow", True)), "at": time.time()}
        try:
            write_state(self.state)
        except OSError as e:
            print("state write failed:", e, flush=True)

    # ---------- playback ----------
    def synth(self, text, fast=False):
        steps = min(5, int(self.conf["steps"])) if fast else int(self.conf["steps"])
        with self.lock:
            wav, dur = self.tts.synthesize(text, voice_style=self.style(), lang=self.conf["lang"],
                                           speed=float(self.conf["speed"]),
                                           total_steps=steps)
        pad = np.zeros(int(0.25 * self.tts.sample_rate), dtype=np.float32)  # pw-play can clip the last instant
        pcm = (np.clip(np.concatenate([wav.reshape(-1), pad]), -1, 1) * 32767).astype("<i2")
        f = tempfile.NamedTemporaryFile(prefix="speakup-", suffix=".wav", dir=RUN, delete=False)
        with wave.open(f, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(self.tts.sample_rate)
            w.writeframes(pcm.tobytes())
        return f.name, len(pcm) / self.tts.sample_rate

    def run(self, text, gen):
        parts = sentences(text)
        if not parts:
            return
        if len(parts[0]) > 90:
            m = re.search(r"[,;:]\s", parts[0][30:])
            if m:
                k = 30 + m.end()
                parts[0:1] = [parts[0][:k].strip(), parts[0][k:].strip()]
        ready = {}                 # index -> (path, seconds)
        cv = threading.Condition()

        def producer():
            for i, s in enumerate(parts):
                with cv:   # stay at most AHEAD chunks ahead, and idle while paused
                    while gen == self.gen and (len(ready) >= AHEAD or self.paused):
                        cv.wait(0.2)
                if gen != self.gen:
                    return
                r = self.synth(s, fast=(i == 0))
                with cv:
                    if gen != self.gen:      # cancelled while synthesizing: clean up our own file
                        os.unlink(r[0])
                        return
                    ready[i] = r; cv.notify_all()

        threading.Thread(target=producer, daemon=True).start()
        self.push(status="loading", text=parts[0], index=0, count=len(parts), duration=0, started=0)
        for i, s in enumerate(parts):
            with cv:
                while i not in ready and gen == self.gen:
                    cv.wait(0.1)
            if gen != self.gen:
                break
            with cv:
                path, secs = ready.pop(i)
                cv.notify_all()
            self.push(status="speaking", text=s, index=i, count=len(parts),
                      duration=secs, started=time.time() * 1000)
            with self.plock:           # Stop can't slip between this check and the start
                if gen != self.gen:
                    os.unlink(path)
                    break
                player = self.player = subprocess.Popen(["pw-play", path])
            player.wait()
            os.unlink(path)
            if gen != self.gen:
                break
        with cv:
            for p, _ in ready.values():
                os.unlink(p)
            ready.clear()
        if gen == self.gen:
            self.player = None
            self.push(status="idle", text="")

    def stop(self):
        with self.plock:
            self.gen += 1
            p, self.player = self.player, None
        if p and p.poll() is None:
            if self.paused:
                p.send_signal(signal.SIGCONT)
            p.terminate()
        self.paused = False
        self.push(status="idle", text="")

    def busy(self):
        return self.paused or self.state.get("status") in ("loading", "speaking")

    def speaking(self):
        return self.state.get("status") in ("loading", "speaking")

    def speak(self, text):
        text = text[:MAX_CHARS]
        self.stop()
        gen = self.gen
        threading.Thread(target=self.run, args=(text, gen), daemon=True).start()

    def pause(self):
        p = self.player
        if not p or p.poll() is not None:
            return
        self.paused = not self.paused
        p.send_signal(signal.SIGSTOP if self.paused else signal.SIGCONT)
        self.push(pausedAt=time.time() * 1000)

    # ---------- commands ----------
    def handle(self, m):
        cmd = m.get("cmd")
        if cmd == "toggle":
            if self.speaking():
                self.stop()
            elif m.get("text", "").strip():
                self.speak(m["text"])
            else:
                self.push(status="empty", text="")
        elif cmd == "speak":
            self.speak(m.get("text", ""))
        elif cmd == "stop":
            self.stop()
        elif cmd == "pause":
            self.pause()
        elif cmd == "voice":
            v = str(m.get("value", "next"))
            i = VOICES.index(self.conf["voice"]) if self.conf["voice"] in VOICES else 0
            if v in ("next", "prev"):
                v = VOICES[(i + (1 if v == "next" else -1)) % len(VOICES)]
            if v in VOICES:
                self.conf["voice"] = v; save_conf(self.conf); self.push()
        elif cmd == "speed":
            v = m.get("value", "+")
            s = float(self.conf["speed"])
            s = s + 0.1 if v == "+" else s - 0.1 if v == "-" else float(v)
            self.conf["speed"] = round(min(2.0, max(0.7, s)), 2); save_conf(self.conf); self.push()
        return self.state

    def serve(self):
        for stale in RUN.glob("speakup-*.wav"):   # left by a crash
            stale.unlink(missing_ok=True)
        srv = listen_socket()
        srv.settimeout(15)
        if not CONF.exists():
            save_conf(self.conf)
        last = time.time()
        while True:
            try:
                c, _ = srv.accept()
            except socket.timeout:
                if self.busy():
                    last = time.time()
                elif time.time() - last >= IDLE_EXIT:
                    print("idle, exiting", flush=True)
                    return
                continue
            last = time.time()
            if not self.slots.acquire(blocking=False):   # too many open requests
                c.close()
                continue
            threading.Thread(target=self.serve_one, args=(c,), daemon=True).start()

    def serve_one(self, c):
        """One request on its own thread, with a deadline, so a stalled client
        never holds up Stop or anyone else."""
        deadline = time.monotonic() + REQUEST_DEADLINE
        try:
            with c:
                data = b""
                while not data.endswith(b"\n") and len(data) <= MAX_REQUEST:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError("client too slow")
                    c.settimeout(left)
                    chunk = c.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                if len(data) > MAX_REQUEST:
                    c.sendall(b'{"error": "request too large"}\n')
                    return
                with self.cmdlock:                    # commands still run one at a time
                    reply = self.handle(json.loads(data or b"{}"))
                c.settimeout(max(0.1, deadline - time.monotonic()))
                c.sendall(json.dumps(reply).encode() + b"\n")
        except Exception as e:
            print("error:", e, flush=True)
        finally:
            self.slots.release()


if __name__ == "__main__":
    _lock = acquire_single_instance(RUN)
    if _lock is None:
        sys.exit(0)                     # a reader is already running
    Daemon().serve()
