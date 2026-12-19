#!/usr/bin/env python3
# /// script
# requires-python = "==3.12.*"
# dependencies = ["supertonic==1.3.1", "onnx==1.24.0"]
# ///
"""SpeakUp reader (Supertonic TTS). The speakup client starts it on demand with
`uv run --frozen --script`, which installs only the hash-locked set in
speakup.py.lock; it exits after IDLE_EXIT seconds with nothing to do.

Listens on $XDG_RUNTIME_DIR/speakup.sock for one-line JSON commands:
  {"cmd":"speak","text":"..."}  {"cmd":"toggle","text":"..."}
  {"cmd":"stop"} {"cmd":"pause"} {"cmd":"voice","value":"next"|"F1"}
  {"cmd":"speed","value":"+"|"-"|1.1} {"cmd":"view","value":"orb"|"bar"|"toggle"} {"cmd":"state"}
Publishes its state to the overlay through $XDG_RUNTIME_DIR/speakup-state.json (mode 0600).
"""
import ctypes, fcntl, gc, hashlib, json, os, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time, tomllib, wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))   # run with -I: find our own module

import numpy as np

import private_run
import quantize

RUN = private_run.runtime_dir()      # verified private; refuses to fall back to /tmp
SOCK = RUN / private_run.SOCK_NAME
STATE = RUN / private_run.STATE_NAME # read by the overlay; private to this user
MAX_CHARS = 50_000                    # longest text one request may carry
MAX_REQUEST = 256 * 1024              # bytes accepted on the socket per request
AHEAD = 3                             # chunks of audio prepared ahead of playback
CONF = Path.home() / ".config/speakup/config.toml"
IDLE_EXIT = 180            # seconds with nothing to do before the process quits
UNLOAD_AFTER = 60          # seconds idle before the voice model is released
UNLOAD_AFTER_LOW = 5       # the same while the system is short of memory
LOW_MEMORY = 0.20          # "short" means less than this share of RAM is available
TICK = 5                   # seconds between idle checks
VOICES = [f"{g}{i}" for g in "FM" for i in range(1, 6)]
DEFAULTS = {"voice": "F1", "speed": 1.05, "steps": 8, "lang": "en", "glow": True,
            "threads": 3, "view": "bar", "int8": True}
VIEWS = ("bar", "orb")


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
        f'view = "{c["view"] if c.get("view") in VIEWS else "bar"}"   # bar or orb: how the reader opens\n'
        f'threads = {threads(c)}    # CPU threads for the voice, 1 - 16\n'
        f'int8 = {"false" if c.get("int8", True) is False else "true"}   # lighter, faster voice; false uses full precision\n'
        + (f'shortcut = {json.dumps(str(c["shortcut"]))}   # "" turns the key off\n' if "shortcut" in c else ""))


def threads(c):
    try:
        return min(16, max(1, int(c.get("threads", DEFAULTS["threads"]))))
    except (TypeError, ValueError):
        return DEFAULTS["threads"]


MALLOC_ARENAS = 2          # glibc memory pools for the whole reader


def limit_malloc_arenas(n=MALLOC_ARENAS):
    """Keep glibc to a few memory pools. By default every thread that allocates may get
    its own pool; the model is reloaded and read on fresh threads, so each release and
    reload left 20-40 MB more behind (measured: idle 71 -> 108 MB, reading 498 -> 598 MB
    over four cycles). With two pools both stay flat. Call before any threads start."""
    try:
        return bool(ctypes.CDLL("libc.so.6").mallopt(-8, int(n)))     # -8 is M_ARENA_MAX
    except (OSError, AttributeError):
        return False


def release_memory():
    """Hand freed memory back to the system. Without this glibc keeps the model's
    ~400 MB of freed buffers in its own pools after the model is dropped."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def memory_is_low(meminfo="/proc/meminfo"):
    """True when less than LOW_MEMORY of the machine's RAM is available."""
    try:
        kb = {k: int(v.split()[0]) for k, v in
              (line.split(":", 1) for line in Path(meminfo).read_text().splitlines() if ":" in line)}
        return kb["MemAvailable"] < LOW_MEMORY * kb["MemTotal"]
    except (OSError, KeyError, ValueError, IndexError):
        return False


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


# The first chunk is all that stands between the key press and the first word, so a
# long opening sentence is cut at a comma or similar within its first words: a natural
# pause. It is never cut between words; that was tried and the join is audible.
FIRST_MIN, FIRST_MAX = 15, 60      # characters the first chunk may have when it is cut


def first_cut(parts):
    """`parts` with its first sentence cut at an early pause, if it is long and has one."""
    s = parts[0]
    m = re.search(r"[,;:]\s", s[FIRST_MIN:FIRST_MAX]) if len(s) > FIRST_MAX else None
    if not m:
        return parts
    k = FIRST_MIN + m.end()
    return [s[:k].strip(), s[k:].strip(), *parts[1:]]


def speakable(text, validate):
    """Drop the characters the voice model rejects (icon-font glyphs, the object
    marker U+FFFC, box-drawing lines...) so one stray symbol can't stop a whole read."""
    ok, bad = validate(text)
    if not ok:
        text = "".join(" " if ch in bad else ch for ch in text)
        text = re.sub(r"\s+([.,!?;:…])", r"\1", re.sub(r"\s+", " ", text)).strip()
    return text if re.search(r"\w", text) else ""


# The model is checked file by file against model.sha256 (pinned to one Hugging Face
# revision) before anything is loaded: an existing cache is reused only if it matches.
MODEL_MANIFEST = Path(__file__).resolve().with_name("model.sha256")
MODEL_DIRS = [Path.home() / ".cache" / "supertonic3",          # shared with other Supertonic users
              Path.home() / ".cache" / "speakup" / "model"]    # SpeakUp's own pinned download


# SpeakUp's own copy of the model with the weights in separate files, so they can be used
# straight from the disk cache instead of being copied into the reader's memory.
MAPPED_MANIFEST = Path(__file__).resolve().with_name("mapped.sha256")
MAPPED_DIR = Path.home() / ".cache" / "speakup" / "mapped"
MAPPED_ROOM = 1 << 30          # free disk space needed before making the ~400 MB copy


def load_manifest(path=MODEL_MANIFEST):
    out = {}
    for line in Path(path).read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            digest, rel = line.split(None, 1)
            out[rel.strip()] = digest
    return out


def file_identity(st):
    """What changes whenever a file's bytes can have changed. ctime is set by the kernel
    on every write or rename and, unlike mtime, can't be set back from userspace."""
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def model_problems(model_dir, manifest, ident=None):
    """Files that are missing or don't match their recorded SHA-256. If `ident` is a
    dict, it receives each good file's identity, taken from the same open file that was
    hashed, and a file that changed while it was being read counts as bad."""
    bad = []
    for rel, digest in manifest.items():
        h = hashlib.sha256()
        try:
            with open(Path(model_dir) / rel, "rb") as f:
                before = file_identity(os.fstat(f.fileno()))
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
                after = file_identity(os.fstat(f.fileno()))
        except OSError:
            bad.append(rel); continue
        if h.hexdigest() != digest or before != after:
            bad.append(rel)
        elif ident is not None:
            ident[rel] = after
    return bad


def _download(model_dir):
    for var in ("SUPERTONIC_MODEL_REPO", "SUPERTONIC_MODEL_REVISION", "SUPERTONIC_CACHE_DIR"):
        os.environ.pop(var, None)       # always the default repo at the pinned revision
    from supertonic.loader import download_model
    Path(model_dir).parent.mkdir(parents=True, exist_ok=True)
    download_model(model_dir)


def model_identity(model_dir, manifest):
    """Device, inode, size, mtime and ctime of every model file: if none of these
    changed since the files were hashed, the same bytes are still there to load again."""
    out = {}
    for rel in manifest:
        try:
            st = os.stat(Path(model_dir) / rel)
        except OSError:
            return None
        out[rel] = file_identity(st)
    return out


# Hashing the model takes over a second, a third of a cold start. Each folder that
# matched its pins is recorded here with the identity of every file, and a later start
# hashes again only if a pin or any file's device, inode, size, mtime or ctime differs.
# This is the check a reload already makes within one run, kept between runs. The record
# sits beside the model and is exactly as writable as the model and this code are.
VERIFIED = Path.home() / ".cache" / "speakup" / "verified.json"


def pins_digest(manifest):
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def remembered(folder, manifest):
    """The file identities recorded when `folder` last matched `manifest`, if every file
    still has exactly that identity; otherwise None, and the files are hashed."""
    try:
        rec = json.loads(VERIFIED.read_text())[str(folder)]
        if rec["pins"] != pins_digest(manifest):
            return None
        ident = {rel: tuple(v) for rel, v in rec["ident"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return ident if ident == model_identity(folder, manifest) else None


def remember(folder, manifest, ident):
    """Record that `folder` matched `manifest` with these file identities. Best effort:
    without the record the next start just hashes again."""
    try:
        try:
            records = json.loads(VERIFIED.read_text())
            if not isinstance(records, dict):
                records = {}
        except (OSError, ValueError):
            records = {}
        records[str(folder)] = {"pins": pins_digest(manifest), "ident": ident}
        VERIFIED.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".verified.", dir=VERIFIED.parent)   # 0600
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(records, f)
            os.replace(tmp, VERIFIED)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    except (OSError, TypeError, ValueError) as e:
        print("couldn't record the verified model:", e, flush=True)


def matches(folder, manifest, ident):
    """True if every file in `folder` matches `manifest`: by its recorded identity if
    nothing changed since it was last hashed, by hashing otherwise. `ident` (a dict)
    receives each file's identity."""
    got = remembered(folder, manifest)
    if got is None:
        got = {}
        if model_problems(folder, manifest, got):
            return False
        remember(folder, manifest, got)
    ident.clear(); ident.update(got)
    return True


def verified_model_dir(download=_download, ident=None):
    """The first model folder whose files all match model.sha256 (downloading the pinned
    revision if none does). `ident`, if a dict, receives the identity of each file."""
    manifest = load_manifest()
    for d in MODEL_DIRS:
        got = {}
        if matches(d, manifest, got):
            if ident is not None:
                ident.clear(); ident.update(got)
            return d
    own = MODEL_DIRS[-1]
    print("model cache doesn't match model.sha256; downloading the pinned revision", flush=True)
    download(own)
    got = {}
    bad = model_problems(own, manifest, got)
    if ident is not None:
        ident.clear(); ident.update(got)
    if bad:
        raise RuntimeError(f"downloaded model doesn't match model.sha256: {', '.join(bad)}")
    remember(own, manifest, got)
    return own


def convert_model(src, dst):
    """Rewrite each ONNX file with its weights in a .data file beside it. Nothing is
    optimised here, so the result is the same bytes on every machine (see mapped.sha256)."""
    import onnxruntime as ort
    for f in sorted((Path(src) / "onnx").glob("*.onnx")):
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        opts.optimized_model_filepath = str(Path(dst) / "onnx" / f.name)
        opts.add_session_config_entry("session.optimized_model_external_initializers_file_name", f.name + ".data")
        opts.add_session_config_entry("session.optimized_model_external_initializers_min_size_in_bytes", "1024")
        ort.InferenceSession(str(f), sess_options=opts, providers=["CPUExecutionProvider"])


def voice_model(ident, convert=convert_model):
    """(folder, manifest, mapped) of a verified model to load: the memory-mapped copy,
    made on first use, or the original files if the copy can't be made or doesn't come
    out exactly as pinned. `ident` receives the identity of each file hashed."""
    original = load_manifest()
    manifest = {rel: h for rel, h in original.items() if not rel.endswith(".onnx")}
    manifest.update(load_manifest(MAPPED_MANIFEST))

    if MAPPED_DIR.is_dir() and matches(MAPPED_DIR, manifest, ident):
        return MAPPED_DIR, manifest, True
    src = verified_model_dir(ident=ident)
    # A machine whose conversion came out different once isn't asked again for these hashes.
    refused = MAPPED_DIR.with_name("mapped.refused")
    pins = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    partial = MAPPED_DIR.with_name("mapped.partial")
    try:
        if refused.exists() and refused.read_text() == pins:
            return src, original, False
        MAPPED_DIR.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(partial, ignore_errors=True)          # left by a crash
        if shutil.disk_usage(MAPPED_DIR.parent).free < MAPPED_ROOM:
            print("not enough disk space for the memory-mapped voice", flush=True)
            return src, original, False
        print("preparing the memory-mapped voice…", flush=True)
        (partial / "onnx").mkdir(parents=True)
        for rel in original:
            if not rel.endswith(".onnx"):
                (partial / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(Path(src) / rel, partial / rel)
        convert(Path(src), partial)
        release_memory()                # the conversion read every weight into memory
        got = {}
        if bad := model_problems(partial, manifest, got):
            print("converted voice doesn't match mapped.sha256; using the original:", *bad, flush=True)
            refused.write_text(pins)
            return src, original, False
        shutil.rmtree(MAPPED_DIR, ignore_errors=True)
        partial.rename(MAPPED_DIR)
        ident.clear(); ident.update(got)                    # same files, so same identity
        remember(MAPPED_DIR, manifest, got)
        return MAPPED_DIR, manifest, True
    except Exception as e:                                  # the original always works
        print("couldn't prepare the memory-mapped voice:", e, flush=True)
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    return verified_model_dir(ident=ident), original, False


# The vector estimator runs `steps` times per sentence and holds most of the weights. Its
# int8 copy, made here from the verified original, is about a quarter of the size and
# faster, with no audible change. (The vocoder is never converted: in int8 it only hisses.)
INT8_MANIFEST = Path(__file__).resolve().with_name("int8.sha256")
INT8_DIR = Path.home() / ".cache" / "speakup" / "int8"
INT8_ROOM = 256 << 20          # free disk space needed before making the ~65 MB copy
QUANTIZE_LIMIT = 600           # seconds the conversion may take


def build_int8(src, dst):
    """Convert the verified model's vector estimator into `dst`, in a child process so
    the conversion's memory goes back to the system when it ends."""
    subprocess.run([sys.executable, "-I", str(Path(__file__).resolve().with_name("quantize.py")),
                    str(Path(src) / "onnx" / quantize.NAME), str(dst)],
                   stdin=subprocess.DEVNULL, capture_output=True, timeout=QUANTIZE_LIMIT, check=True)


def int8_estimator(ident, source, build=None):
    """(path, manifest) of the int8 vector estimator, checked against int8.sha256 and
    made on first use from `source()`, the verified original model folder. None if it
    can't be made or doesn't come out exactly as pinned; full precision is used then.
    `ident` receives the identity of each file hashed."""
    build = build or build_int8
    manifest = load_manifest(INT8_MANIFEST)
    path = INT8_DIR / "onnx" / quantize.NAME
    if INT8_DIR.is_dir() and matches(INT8_DIR, manifest, ident):
        return path, manifest
    # A machine whose conversion came out different once isn't asked again for these hashes.
    refused = INT8_DIR.with_name("int8.refused")
    pins = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    partial = INT8_DIR.with_name("int8.partial")
    try:
        if refused.exists() and refused.read_text() == pins:
            return None
        INT8_DIR.parent.mkdir(parents=True, exist_ok=True)
        shutil.rmtree(partial, ignore_errors=True)          # left by a crash
        if shutil.disk_usage(INT8_DIR.parent).free < INT8_ROOM:
            print("not enough disk space for the int8 voice", flush=True)
            return None
        print("preparing the int8 voice…", flush=True)
        partial.mkdir()
        build(source(), partial)
        got = {}
        if bad := model_problems(partial, manifest, got):
            print("int8 voice doesn't match int8.sha256; using full precision:", *bad, flush=True)
            refused.write_text(pins)
            return None
        shutil.rmtree(INT8_DIR, ignore_errors=True)
        partial.rename(INT8_DIR)
        ident.clear(); ident.update(got)                    # same files, so same identity
        remember(INT8_DIR, manifest, got)
        return path, manifest
    except Exception as e:                                  # full precision always works
        print("couldn't prepare the int8 voice:", e, flush=True)
        return None
    finally:
        shutil.rmtree(partial, ignore_errors=True)


def session_options(ort, n, mapped):
    """ONNX Runtime settings that leave the rest of the machine room to work."""
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.intra_op_num_threads = n
    # Waiting threads sleep instead of spinning: about half the CPU time per sentence.
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    opts.enable_cpu_mem_arena = False           # give buffers back after each sentence
    if mapped:                                  # repacking would copy the weights into memory
        opts.add_session_config_entry("session.disable_prepacking", "1")
    return opts


def load_voice(model_dir, n, mapped, vector_estimator=None):
    """Supertonic's TTS, with its ONNX sessions opened using our session_options().
    `vector_estimator`, if given, is the (memory-mapped) int8 file to use for it."""
    import onnxruntime as ort
    from supertonic import TTS, loader

    def open_one(folder, name):
        if name == "vector_estimator" and vector_estimator:
            path, from_disk = vector_estimator, True        # the int8 copy is memory-mapped too
        else:
            path, from_disk = Path(folder) / "onnx" / f"{name}.onnx", mapped
        return ort.InferenceSession(str(path), sess_options=session_options(ort, n, from_disk),
                                    providers=["CPUExecutionProvider"])

    def open_sessions(folder, *_):
        return tuple(open_one(folder, name)
                     for name in ("duration_predictor", "text_encoder", "vector_estimator", "vocoder"))

    loader.load_onnx_modules = open_sessions    # supertonic is pinned, so this stays put
    return TTS(model_dir=str(model_dir), auto_download=False)


ENV_FPS = 30                       # loudness steps per second sent to the overlay's glow


def envelope(wav, sample_rate, fps=ENV_FPS):
    """The voice's loudness as one digit (0-9) per 1/fps second, for the glow to follow.
    Square-root scaled so soft syllables still register; silence stays 0."""
    step = max(1, int(sample_rate / fps))
    n = len(wav) // step
    if n == 0:
        return ""
    rms = np.sqrt(np.mean(np.square(wav[:n * step].reshape(n, step)), axis=1))
    peak = float(rms.max())
    if peak < 1e-4:
        return "0" * n
    levels = np.rint(np.sqrt(rms / peak) * 9).astype(int)
    return "".join(map(str, levels))


# Above this speed the voice starts to swallow words: measured on plain prose with
# Whisper, 4-5% of words differ at 1.0-1.4x (mostly spelling) but far more at 1.8x.
# Faster settings are voiced at this speed and the audio is then sped up without
# changing pitch (ffmpeg's atempo), so every word is still spoken.
MODEL_SPEED_MAX = 1.4


def split_speed(speed, stretch_ok=True):
    """(speed asked of the model, tempo applied to its audio afterwards)."""
    speed = float(speed)
    if not stretch_ok or speed <= MODEL_SPEED_MAX:
        return speed, 1.0
    return MODEL_SPEED_MAX, speed / MODEL_SPEED_MAX


def stretch(wav, sample_rate, tempo, ffmpeg=None):
    """The same audio played `tempo` times faster at the same pitch, or None if ffmpeg
    isn't available or fails (the caller then voices at full speed instead)."""
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        out = subprocess.run(
            [ffmpeg, "-nostdin", "-loglevel", "error", "-f", "f32le", "-ar", str(sample_rate),
             "-ac", "1", "-i", "pipe:0", "-filter:a", f"atempo={tempo:.4f}", "-f", "f32le", "pipe:1"],
            input=np.ascontiguousarray(wav, dtype="<f4").tobytes(), capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 or not out.stdout:
        return None
    return np.frombuffer(out.stdout, dtype="<f4").copy()


# At higher speeds Supertonic's predicted length is too short for the sentence and the
# last word gets clipped. Giving every clip this much extra time keeps it whole.
END_MARGIN = 0.5


class DurationMargin:
    """Wraps the duration predictor: adds END_MARGIN seconds after the model divides by speed."""
    def __init__(self, real):
        self.real, self.speed = real, 1.0

    def run(self, out, feeds):
        dur, *rest = self.real.run(out, feeds)
        return [dur + END_MARGIN * self.speed, *rest]


# A reader that can't verify, download or load the model in this time gives up, so it
# never holds the single-instance lock without serving. Matches the client's BUILD_LIMIT.
STARTUP_LIMIT = 900


def startup_watchdog(limit, ready, exit=os._exit):
    """Exit the process unless `ready` is set within `limit` seconds."""
    def watch():
        if not ready.wait(limit):
            print(f"not ready after {limit} s; exiting", flush=True)
            exit(1)
    threading.Thread(target=watch, daemon=True).start()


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
        self.tts = self.margin = None
        self.styles = {}
        self.model_dir = self.model_id = None   # what was last hashed, and its file identity
        self.manifest, self.mapped = None, False
        self.int8 = None           # (path, manifest, identity) of the int8 vector estimator in use
        self.lock = threading.Lock()
        self.plock = threading.Lock()  # starting playback and stopping agree on the job
        self.cmdlock = threading.Lock()  # one command at a time
        self.slots = threading.BoundedSemaphore(8)  # requests being read at once
        self.gen = 0               # bumps on every new job / stop
        self.player = None
        self.paused = False
        self.state = {"status": "idle"}
        with self.lock:
            self._ensure_model()
        # The view may have been switched (written to config.toml by the client) while
        # the model was loading; take it, so the reader doesn't undo it.
        view = load_conf().get("view")
        if view in VIEWS:
            self.conf["view"] = view
        print("ready", flush=True)

    # ---------- model ----------
    def _ensure_model(self):
        """Load the voice model if it was released. Call with self.lock held. The files
        are fully hashed on first load; a reload trusts them only while every file's
        device, inode, size and mtime are unchanged, and hashes again otherwise."""
        if self.tts is not None:
            return
        if (self.model_dir is None or model_identity(self.model_dir, self.manifest) != self.model_id
                or not self._int8_unchanged()):
            ident = {}
            self.model_dir, self.manifest, self.mapped = voice_model(ident)
            self.model_id = ident
            self.int8 = None
            if self.conf.get("int8", True) is not False:
                i8 = {}
                got = int8_estimator(i8, lambda: verified_model_dir(ident={}))
                self.int8 = (*got, i8) if got else None
        print("loading model…", flush=True)
        n = threads(self.conf)
        try:
            self.tts = load_voice(self.model_dir, n, self.mapped, self.int8[0] if self.int8 else None)
        except Exception as e:
            if not self.int8:
                raise
            print("the int8 voice didn't load; using full precision:", e, flush=True)
            self.int8 = None
            self.tts = load_voice(self.model_dir, n, self.mapped)
        self.margin = self.tts.model.dp_ort = DurationMargin(self.tts.model.dp_ort)

    def _int8_unchanged(self):
        """False if the int8 files in use were changed or removed since they were hashed."""
        if not self.int8:
            return True
        _, manifest, ident = self.int8
        return model_identity(INT8_DIR, manifest) == ident

    def ensure_model(self):
        with self.lock:
            self._ensure_model()

    def unload(self):
        """Release the voice model while idle; the next read loads it again (~1 s)."""
        with self.lock:
            if self.tts is None or self.busy():
                return False
            self.tts = self.margin = None
            self.styles = {}
            release_memory()
        print("model released", flush=True)
        return True

    def style(self):
        v = self.conf["voice"] if self.conf["voice"] in VOICES else "F1"
        if v not in self.styles:
            self.styles[v] = self.tts.get_voice_style(voice_name=v)
        return self.styles[v]

    # ---------- overlay ----------
    def push(self, **kw):
        self.state = {**self.state, **kw, "voice": self.conf["voice"],
                      "speed": round(float(self.conf["speed"]), 2), "paused": self.paused,
                      "glow": bool(self.conf.get("glow", True)),
                      "view": self.conf.get("view") if self.conf.get("view") in VIEWS else "bar",
                      "at": time.time()}
        try:
            write_state(self.state)
        except OSError as e:
            print("state write failed:", e, flush=True)

    # ---------- playback ----------
    def synth(self, text, fast=False):
        steps = min(5, int(self.conf["steps"])) if fast else int(self.conf["steps"])
        speed = float(self.conf["speed"])
        model_speed, tempo = split_speed(speed, stretch_ok=getattr(self, "stretch_ok", True))

        def voice(at):
            with self.lock:
                self._ensure_model()
                if getattr(self, "margin", None):
                    self.margin.speed = at
                wav, _ = self.tts.synthesize(text, voice_style=self.style(), lang=self.conf["lang"],
                                             speed=at, total_steps=steps)
                return wav.reshape(-1).astype(np.float32), self.tts.sample_rate

        wav, sr = voice(model_speed)
        if tempo > 1.0:
            fast_wav = stretch(wav, sr, tempo)
            if fast_wav is None:                 # voice this one at full speed, as before
                if not shutil.which("ffmpeg"):
                    print("ffmpeg not found; voicing at full speed", flush=True)
                    self.stretch_ok = False      # don't look for it on every sentence
                else:
                    print("ffmpeg failed; voicing this sentence at full speed", flush=True)
                wav, sr = voice(speed)
            else:
                wav = fast_wav
        pad = np.zeros(int(0.25 * sr), dtype=np.float32)  # pw-play can clip the last instant
        voiced = np.concatenate([wav, pad])
        env = envelope(voiced, sr)
        pcm = (np.clip(voiced, -1, 1) * 32767).astype("<i2")
        f = tempfile.NamedTemporaryFile(prefix="speakup-", suffix=".wav", dir=RUN, delete=False)
        try:
            with wave.open(f, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
                w.writeframes(pcm.tobytes())
        except BaseException:
            f.close()
            os.unlink(f.name)               # never leave a half-written file behind
            raise
        return f.name, len(pcm) / sr, env

    def notify(self, title, body):
        try:
            subprocess.run(["notify-send", "-a", "SpeakUp", title, body], check=False, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass

    def run(self, text, gen):
        if self.tts is None:          # released while idle: show the bar while it loads
            first = sentences(text)[:1]
            self.push(status="loading", text=first[0] if first else "", index=0, count=0,
                      duration=0, env="", started=0)
        try:
            with self.lock:           # never between an unload and its reload
                self._ensure_model()
                validate = self.tts.model.text_processor.validate_text
        except Exception as e:
            print("model load failed:", e, flush=True)
            if gen == self.gen:
                self.push(status="idle", text="")
                self.notify("SpeakUp couldn't load its voice", str(e))
            return
        if gen != self.gen:
            return
        parts = [s for s in (speakable(p, validate) for p in sentences(text)) if s]
        if not parts:
            if gen == self.gen and self.state.get("status") == "loading":
                self.push(status="idle", text="")   # nothing speakable: don't stay on loading
            return
        parts = first_cut(parts)
        ready = {}                 # index -> (path, seconds)
        cv = threading.Condition()
        failed = []                # set by the producer if synthesis or writing fails

        def producer():
            try:
                produce()
            except Exception as e:  # tell playback instead of leaving it waiting
                print("synthesis failed:", e, flush=True)
                with cv:
                    failed.append(e); cv.notify_all()

        def produce():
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
        self.push(status="loading", text=parts[0], index=0, count=len(parts), duration=0, env="", started=0)
        for i, s in enumerate(parts):
            with cv:
                while i not in ready and gen == self.gen and not failed:
                    cv.wait(0.1)
                stalled = i not in ready
            if gen != self.gen or stalled:
                break
            with cv:
                path, secs, *more = ready.pop(i)
                cv.notify_all()
            self.push(status="speaking", text=s, index=i, count=len(parts),
                      duration=secs, env=more[0] if more else "", started=time.time() * 1000)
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
            for p, *_ in ready.values():
                os.unlink(p)
            ready.clear()
        if gen == self.gen:
            self.player = None
            self.push(status="idle", text="")
            if failed:
                self.notify("SpeakUp stopped reading", f"Couldn't render speech: {failed[0]}")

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
        elif cmd == "view":
            v = str(m.get("value", "toggle"))
            if v == "toggle":
                v = "bar" if self.conf.get("view") == "orb" else "orb"
            if v in VIEWS:
                self.conf["view"] = v; save_conf(self.conf); self.push()
        return self.state

    def rest(self, idle):
        """Called while nothing is being read, `idle` seconds after the last use. Releases
        the model when it's time, sooner if memory is short; True when the reader should quit."""
        if idle >= IDLE_EXIT:
            return True
        if idle >= UNLOAD_AFTER or (idle >= UNLOAD_AFTER_LOW and self.tts is not None and memory_is_low()):
            self.unload()
        return False

    def serve(self):
        for stale in RUN.glob("speakup-*.wav"):   # left by a crash
            stale.unlink(missing_ok=True)
        srv = listen_socket()
        srv.settimeout(TICK)
        if not CONF.exists():
            save_conf(self.conf)
        last = time.time()
        while True:
            try:
                c, _ = srv.accept()
            except socket.timeout:
                if self.busy():
                    last = time.time()
                elif self.rest(time.time() - last):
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
    limit_malloc_arenas()
    _lock = acquire_single_instance(RUN)
    if _lock is None:
        sys.exit(0)                     # a reader is already running
    _ready = threading.Event()
    startup_watchdog(STARTUP_LIMIT, _ready)
    _daemon = Daemon()
    _ready.set()
    _daemon.serve()
