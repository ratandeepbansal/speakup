#!/usr/bin/env python3
"""SpeakUp reader daemon (Supertonic TTS), started on demand by systemd.

Listens on $XDG_RUNTIME_DIR/speakup.sock for one-line JSON commands:
  {"cmd":"speak","text":"..."}  {"cmd":"toggle","text":"..."}
  {"cmd":"stop"} {"cmd":"pause"} {"cmd":"voice","value":"next"|"F1"}
  {"cmd":"speed","value":"+"|"-"|1.1} {"cmd":"state"}
Pushes state to the Omarchy shell overlay with `omarchy-shell speakup update`.
"""
import json, os, re, signal, socket, subprocess, tempfile, threading, time, tomllib, wave
from pathlib import Path

import numpy as np

RUN = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
SOCK = RUN / "speakup.sock"
CONF = Path.home() / ".config/speakup/config.toml"
IDLE_EXIT = 180            # seconds with nothing to do before the process quits
VOICES = [f"{g}{i}" for g in "FM" for i in range(1, 6)]
DEFAULTS = {"voice": "F1", "speed": 1.05, "steps": 8, "lang": "en", "glow": True}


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
        f'glow = {"true" if c.get("glow", True) else "false"}   # moving light around the reading bar\n')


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
                      "glow": bool(self.conf.get("glow", True))}
        try:
            subprocess.Popen(["omarchy-shell", "speakup", "update", json.dumps(self.state)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            pass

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
                if gen != self.gen:
                    return
                r = self.synth(s, fast=(i == 0))
                with cv:
                    ready[i] = r; cv.notify_all()

        threading.Thread(target=producer, daemon=True).start()
        self.push(status="loading", text=parts[0], index=0, count=len(parts), duration=0, started=0)
        for i, s in enumerate(parts):
            with cv:
                while i not in ready and gen == self.gen:
                    cv.wait(0.1)
            if gen != self.gen:
                break
            path, secs = ready.pop(i)
            self.push(status="speaking", text=s, index=i, count=len(parts),
                      duration=secs, started=time.time() * 1000)
            self.player = subprocess.Popen(["pw-play", path])
            self.player.wait()
            os.unlink(path)
            if gen != self.gen:
                break
        for p, _ in ready.values():
            os.unlink(p)
        if gen == self.gen:
            self.player = None
            self.push(status="idle", text="")

    def stop(self):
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
            c.settimeout(None)
            with c:
                try:
                    data = b""
                    while not data.endswith(b"\n"):
                        chunk = c.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                    reply = self.handle(json.loads(data or b"{}"))
                    c.sendall(json.dumps(reply).encode() + b"\n")
                except Exception as e:
                    print("error:", e, flush=True)


if __name__ == "__main__":
    Daemon().serve()
