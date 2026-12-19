"""The int8 vector estimator: made once from the verified model, used only when it
matches int8.sha256 exactly, and never a reason not to read (full precision is used)."""
import hashlib, sys, threading, types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
import speakup as speakd
import quantize

sha = lambda b: hashlib.sha256(b).hexdigest()
VE = "onnx/vector_estimator.onnx"


@pytest.fixture
def int8(tmp_path, monkeypatch):
    """Pinned hashes for a tiny stand-in int8 file, and a builder that counts its runs."""
    monkeypatch.setattr(speakd, "INT8_DIR", tmp_path / "cache" / "int8")
    real = speakd.load_manifest
    monkeypatch.setattr(speakd, "load_manifest", lambda path=speakd.MODEL_MANIFEST: (
        {VE: sha(b"graph"), VE + ".data": sha(b"int8")} if path == speakd.INT8_MANIFEST else real(path)))
    v = types.SimpleNamespace(dir=tmp_path / "cache" / "int8", runs=[], data=b"int8",
                              source=lambda: tmp_path / "verified-model")

    def build(src, dst):
        v.runs.append(src)
        (dst / "onnx").mkdir(parents=True, exist_ok=True)
        (dst / VE).write_bytes(b"graph"); (dst / (VE + ".data")).write_bytes(v.data)
    v.build = build
    return v


def test_made_once_from_the_verified_model_then_reused(int8):
    ident = {}
    path, manifest = speakd.int8_estimator(ident, int8.source, int8.build)
    assert path == int8.dir / VE and ident == speakd.model_identity(int8.dir, manifest)
    assert speakd.int8_estimator({}, int8.source, int8.build)[0] == path
    assert int8.runs == [int8.source()]


def test_tampered_copy_is_never_loaded(int8):
    speakd.int8_estimator({}, int8.source, int8.build)
    (int8.dir / (VE + ".data")).write_bytes(b"tamper")
    path, _ = speakd.int8_estimator({}, int8.source, int8.build)
    assert (int8.dir / (VE + ".data")).read_bytes() == b"int8" and len(int8.runs) == 2


def test_unexpected_conversion_falls_back_and_is_not_retried(int8):
    int8.data = b"another CPU's idea"
    assert speakd.int8_estimator({}, int8.source, int8.build) is None
    assert not int8.dir.exists()
    assert speakd.int8_estimator({}, int8.source, int8.build) is None
    assert len(int8.runs) == 1                         # doesn't convert again on every start


def test_failed_conversion_falls_back_and_leaves_nothing_behind(int8):
    def broken(src, dst):
        (dst / "half").write_bytes(b"x"); raise OSError("No space left on device")
    assert speakd.int8_estimator({}, int8.source, broken) is None
    assert list(int8.dir.parent.iterdir()) == []
    assert speakd.int8_estimator({}, int8.source, int8.build) is not None   # works next time


def test_low_disk_space_skips_the_copy(int8, monkeypatch):
    monkeypatch.setattr(speakd.shutil, "disk_usage", lambda p: types.SimpleNamespace(free=10 ** 6))
    assert speakd.int8_estimator({}, int8.source, int8.build) is None and int8.runs == []


def test_pinned_int8_manifest_is_the_vector_estimator_and_its_weights():
    assert set(speakd.load_manifest(speakd.INT8_MANIFEST)) == {VE, VE + ".data"}
    assert quantize.NAME == Path(VE).name


# ---------- the reader ----------

def reader(tmp_path, monkeypatch, int8_result, conf=None, int8_loads=True):
    """A daemon with stand-ins for the model files; records which vector estimator loaded."""
    loads = []

    def load_voice(model_dir, n, mapped, vector_estimator=None):
        if vector_estimator and not int8_loads:
            raise RuntimeError("bad int8 graph")
        loads.append(vector_estimator)
        return types.SimpleNamespace(model=types.SimpleNamespace(dp_ort=object()))
    calls = []

    def int8_estimator(ident, source, build=None):
        calls.append(1)
        if int8_result:
            ident.update({"f": 1})
        return int8_result
    monkeypatch.setattr(speakd, "voice_model", lambda ident: (tmp_path, {}, True))
    monkeypatch.setattr(speakd, "model_identity", lambda d, m: {"f": 1} if d == speakd.INT8_DIR else {})
    monkeypatch.setattr(speakd, "int8_estimator", int8_estimator)
    monkeypatch.setattr(speakd, "load_voice", load_voice)
    d = speakd.Daemon.__new__(speakd.Daemon)
    d.conf = dict(speakd.DEFAULTS, **(conf or {})); d.lock = threading.Lock()
    d.tts = d.margin = d.model_dir = d.model_id = d.manifest = d.int8 = None; d.mapped = False
    return d, loads, calls


def test_reader_uses_the_int8_vector_estimator(tmp_path, monkeypatch):
    d, loads, _ = reader(tmp_path, monkeypatch, (Path("/c/int8/onnx/ve.onnx"), {}))
    d._ensure_model()
    assert loads == [Path("/c/int8/onnx/ve.onnx")]


def test_int8_false_uses_full_precision_and_makes_nothing(tmp_path, monkeypatch):
    d, loads, calls = reader(tmp_path, monkeypatch, (Path("/x"), {}), conf={"int8": False})
    d._ensure_model()
    assert loads == [None] and calls == []


def test_int8_that_will_not_load_falls_back(tmp_path, monkeypatch):
    d, loads, _ = reader(tmp_path, monkeypatch, (Path("/x"), {}), int8_loads=False)
    d._ensure_model()
    assert loads == [None] and d.int8 is None


def test_reload_checks_the_int8_files_again_only_when_they_changed(tmp_path, monkeypatch):
    d, loads, calls = reader(tmp_path, monkeypatch, (Path("/x"), {}))
    d._ensure_model()
    d.tts = None; d._ensure_model()
    assert calls == [1]                                 # unchanged: not hashed again
    monkeypatch.setattr(speakd, "model_identity", lambda dd, m: {"f": 2} if dd == speakd.INT8_DIR else {})
    d.tts = None; d._ensure_model()
    assert calls == [1, 1]


def test_save_conf_writes_int8(tmp_path, monkeypatch):
    import tomllib
    monkeypatch.setattr(speakd, "CONF", tmp_path / "config.toml")
    speakd.save_conf(dict(speakd.DEFAULTS))
    assert tomllib.loads((tmp_path / "config.toml").read_text())["int8"] is True
    speakd.save_conf(dict(speakd.DEFAULTS, int8=False))
    assert tomllib.loads((tmp_path / "config.toml").read_text())["int8"] is False


def test_quantizer_writes_a_loadable_memory_mapped_int8_model(tmp_path):
    onnx = pytest.importorskip("onnx")
    ort = pytest.importorskip("onnxruntime")
    pytest.importorskip("onnxruntime.quantization")
    import numpy as np
    from onnx import TensorProto, helper, numpy_helper
    w = numpy_helper.from_array(np.random.default_rng(0).standard_normal((64, 32, 3)).astype("f4"), "w")
    g = helper.make_graph([helper.make_node("Conv", ["x", "w"], ["y"], pads=[1, 1])], "g",
                          [helper.make_tensor_value_info("x", TensorProto.FLOAT, [1, 32, 50])],
                          [helper.make_tensor_value_info("y", TensorProto.FLOAT, [1, 64, 50])], [w])
    (tmp_path / "src" / "onnx").mkdir(parents=True)
    onnx.save(helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)]), str(tmp_path / "src" / VE))
    (tmp_path / "out").mkdir()
    speakd.build_int8(tmp_path / "src", tmp_path / "out")       # the real child process
    out = tmp_path / "out" / VE
    assert sorted(p.name for p in out.parent.iterdir()) == [quantize.NAME, quantize.NAME + ".data"]
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["onnx"]   # no temp left
    x = np.random.default_rng(1).standard_normal((1, 32, 50)).astype("f4")
    full = ort.InferenceSession(str(tmp_path / "src" / VE)).run(None, {"x": x})[0]
    small = ort.InferenceSession(str(out)).run(None, {"x": x})[0]
    assert np.corrcoef(full.ravel(), small.ravel())[0, 1] > 0.99
