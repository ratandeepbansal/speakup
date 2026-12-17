"""Staying light while the machine is busy: the reader's own scope, the memory-mapped
voice model, and letting go of it sooner when memory is short."""
import hashlib, importlib.machinery, importlib.util, sys, threading, types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
import speakup as speakd

loader = importlib.machinery.SourceFileLoader("speakup_cli_load", str(ROOT / "bin" / "speakup"))
spec = importlib.util.spec_from_loader("speakup_cli_load", loader)
cli = importlib.util.module_from_spec(spec); loader.exec_module(cli)


# ---------- the reader runs as an app, not inside the compositor's cgroup ----------

def test_reader_starts_in_app_slice(monkeypatch):
    probes = []
    monkeypatch.setattr(cli.shutil, "which", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(cli.subprocess, "run",
                        lambda args, **k: probes.append(args) or types.SimpleNamespace(returncode=0))
    prefix = cli.app_scope()
    assert prefix[0] == "/usr/bin/systemd-run"
    assert {"--user", "--scope", "--slice=app.slice"} <= set(prefix)
    assert probes == [prefix + ["true"]]                  # tried out before it is relied on


@pytest.mark.parametrize("broken", ["missing", "refused", "hangs"])
def test_reader_still_starts_without_a_usable_systemd(monkeypatch, broken):
    def run(args, **k):
        if broken == "hangs":
            raise cli.subprocess.TimeoutExpired(args, 5)
        return types.SimpleNamespace(returncode=1)
    monkeypatch.setattr(cli.shutil, "which", lambda n: None if broken == "missing" else f"/usr/bin/{n}")
    monkeypatch.setattr(cli.subprocess, "run", run)
    assert cli.app_scope() == []


def test_start_reader_puts_the_scope_in_front_of_uv(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(cli, "app_scope", lambda: ["systemd-run", "--scope"])
    monkeypatch.setattr(cli.shutil, "which", lambda n: "/usr/bin/uv")
    monkeypatch.setattr(cli.subprocess, "Popen", lambda args, **k: started.append((args, k)))
    monkeypatch.setattr(cli, "reader_up", lambda s: True)
    cli.start_reader(tmp_path / "s.sock")
    args, kw = started[0]
    assert args[:4] == ["systemd-run", "--scope", "/usr/bin/uv", "run"]
    assert kw["start_new_session"]                        # still one group stop_worker can end


# ---------- the memory-mapped copy of the model ----------

@pytest.fixture
def voice(tmp_path, monkeypatch):
    """A tiny stand-in model, its pinned hashes, and a converter that counts its runs."""
    sha = lambda b: hashlib.sha256(b).hexdigest()
    src = tmp_path / "src"
    for rel, data in {"onnx/a.onnx": b"weights", "onnx/tts.json": b"{}"}.items():
        (src / rel).parent.mkdir(parents=True, exist_ok=True)
        (src / rel).write_bytes(data)
    monkeypatch.setattr(speakd, "load_manifest", lambda path=speakd.MODEL_MANIFEST: (
        {"onnx/a.onnx": sha(b"weights"), "onnx/tts.json": sha(b"{}")} if path == speakd.MODEL_MANIFEST
        else {"onnx/a.onnx": sha(b"graph"), "onnx/a.onnx.data": sha(b"mapped")}))
    monkeypatch.setattr(speakd, "MODEL_DIRS", [src])
    monkeypatch.setattr(speakd, "MAPPED_DIR", tmp_path / "cache" / "mapped")
    v = types.SimpleNamespace(src=src, mapped=tmp_path / "cache" / "mapped", runs=[], data=b"mapped")
    def convert(a, b):
        v.runs.append(1)
        (b / "onnx/a.onnx").write_bytes(b"graph"); (b / "onnx/a.onnx.data").write_bytes(v.data)
    v.convert = convert
    return v


def test_model_is_converted_once_then_reused(voice):
    ident = {}
    d, manifest, mapped = speakd.voice_model(ident, convert=voice.convert)
    assert (d, mapped) == (voice.mapped, True)
    assert set(manifest) == {"onnx/a.onnx", "onnx/a.onnx.data", "onnx/tts.json"}
    assert ident == speakd.model_identity(d, manifest)    # a reload can trust unchanged files
    assert speakd.voice_model({}, convert=voice.convert)[0] == voice.mapped
    assert voice.runs == [1]
    assert (voice.src / "onnx/a.onnx").read_bytes() == b"weights"     # the original is untouched


def test_tampered_copy_is_never_loaded(voice):
    speakd.voice_model({}, convert=voice.convert)
    (voice.mapped / "onnx/a.onnx.data").write_bytes(b"tamper")
    d, _, mapped = speakd.voice_model({}, convert=voice.convert)
    assert mapped and (d / "onnx/a.onnx.data").read_bytes() == b"mapped" and voice.runs == [1, 1]


def test_unexpected_conversion_falls_back_and_is_not_retried(voice):
    voice.data = b"another CPU's idea"
    ident = {}
    d, manifest, mapped = speakd.voice_model(ident, convert=voice.convert)
    assert (d, mapped) == (voice.src, False) and not voice.mapped.exists()
    assert ident == speakd.model_identity(d, manifest)
    assert speakd.voice_model({}, convert=voice.convert)[2] is False
    assert voice.runs == [1]                              # doesn't convert again on every start


def test_failed_conversion_falls_back_and_leaves_nothing_behind(voice):
    def full(a, b):
        (b / "onnx/a.onnx.data").write_bytes(b"half"); raise OSError("No space left on device")
    assert speakd.voice_model({}, convert=full)[0] == voice.src
    assert list(voice.mapped.parent.iterdir()) == []
    assert speakd.voice_model({}, convert=voice.convert)[2] is True    # works once there's room


def test_low_disk_space_skips_the_copy(voice, monkeypatch):
    monkeypatch.setattr(speakd.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=10 ** 6))
    assert speakd.voice_model({}, convert=voice.convert)[0] == voice.src and voice.runs == []


def test_pinned_mapped_manifest_covers_every_onnx_file():
    pinned = speakd.load_manifest(speakd.MAPPED_MANIFEST)
    graphs = {r for r in speakd.load_manifest() if r.endswith(".onnx")}
    assert set(pinned) == graphs | {g + ".data" for g in graphs}


# ---------- letting go sooner when memory is short ----------

def meminfo(tmp_path, available, total=16_000_000):
    f = tmp_path / "meminfo"
    f.write_text(f"MemTotal: {total} kB\nMemFree: 1 kB\nMemAvailable: {available} kB\n")
    return f


def test_memory_is_low_below_a_fifth(tmp_path):
    assert speakd.memory_is_low(meminfo(tmp_path, 2_000_000))
    assert not speakd.memory_is_low(meminfo(tmp_path, 8_000_000))
    assert not speakd.memory_is_low(tmp_path / "missing")


def test_model_is_released_sooner_when_memory_is_low(monkeypatch):
    d = speakd.Daemon.__new__(speakd.Daemon)
    released = []
    d.tts = object(); d.unload = lambda: released.append(1)
    monkeypatch.setattr(speakd, "memory_is_low", lambda: False)
    assert not d.rest(30) and released == []
    assert not d.rest(speakd.UNLOAD_AFTER) and released == [1]
    monkeypatch.setattr(speakd, "memory_is_low", lambda: True)
    assert not d.rest(1) and released == [1]              # a short grace for the next press
    assert not d.rest(speakd.UNLOAD_AFTER_LOW) and released == [1, 1]
    assert d.rest(speakd.IDLE_EXIT)                       # True: time to quit
