"""A quicker first word: the verified model is remembered between starts, and a long
opening sentence is cut early."""
import hashlib, json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
import speakup as speakd

sha = lambda b: hashlib.sha256(b).hexdigest()


def model(tmp_path, data=b"weights"):
    d = tmp_path / "model"
    (d / "onnx").mkdir(parents=True, exist_ok=True)
    (d / "onnx/a.onnx").write_bytes(data)
    return d, {"onnx/a.onnx": sha(b"weights")}


def counting(monkeypatch):
    runs, real = [], speakd.model_problems
    monkeypatch.setattr(speakd, "model_problems", lambda *a, **k: runs.append(1) or real(*a, **k))
    return runs


# ---------- the verified model is remembered ----------

def test_unchanged_model_is_hashed_once(tmp_path, monkeypatch):
    d, manifest = model(tmp_path)
    runs = counting(monkeypatch)
    first, again = {}, {}
    assert speakd.matches(d, manifest, first) and speakd.matches(d, manifest, again)
    assert runs == [1] and first == again == speakd.model_identity(d, manifest)
    assert oct(speakd.VERIFIED.stat().st_mode & 0o777) == "0o600"


def test_changed_file_is_hashed_again_and_refused(tmp_path, monkeypatch):
    d, manifest = model(tmp_path)
    assert speakd.matches(d, manifest, {})
    runs = counting(monkeypatch)
    (d / "onnx/a.onnx").write_bytes(b"tamper!")              # same size, different bytes
    assert not speakd.matches(d, manifest, {}) and runs == [1]


def test_same_bytes_put_back_with_the_old_mtime_are_still_hashed(tmp_path, monkeypatch):
    d, manifest = model(tmp_path)
    assert speakd.matches(d, manifest, {})
    st = (d / "onnx/a.onnx").stat()
    (d / "onnx/a.onnx").write_bytes(b"tamper!")
    os.utime(d / "onnx/a.onnx", ns=(st.st_atime_ns, st.st_mtime_ns))   # ctime still moved
    runs = counting(monkeypatch)
    assert not speakd.matches(d, manifest, {}) and runs == [1]


def test_new_pins_are_hashed_again(tmp_path, monkeypatch):
    d, manifest = model(tmp_path)
    assert speakd.matches(d, manifest, {})
    runs = counting(monkeypatch)
    assert not speakd.matches(d, {"onnx/a.onnx": sha(b"a newer model")}, {}) and runs == [1]


def test_missing_file_is_refused(tmp_path):
    d, manifest = model(tmp_path)
    assert speakd.matches(d, manifest, {})
    (d / "onnx/a.onnx").unlink()
    assert not speakd.matches(d, manifest, {})


def test_broken_or_foreign_record_only_costs_a_hash(tmp_path, monkeypatch):
    d, manifest = model(tmp_path)
    speakd.VERIFIED.parent.mkdir(parents=True)
    for junk in ("not json", "[1, 2]", json.dumps({str(d): {"pins": speakd.pins_digest(manifest)}}),
                 json.dumps({str(d): {"pins": speakd.pins_digest(manifest), "ident": {"onnx/a.onnx": [1, 2]}}})):
        speakd.VERIFIED.write_text(junk)
        runs = counting(monkeypatch)
        assert speakd.matches(d, manifest, {}) and runs == [1]


def test_record_that_cannot_be_written_does_not_stop_the_read(tmp_path, monkeypatch):
    d, manifest = model(tmp_path)
    blocker = tmp_path / "file-not-folder"
    blocker.write_text("")
    monkeypatch.setattr(speakd, "VERIFIED", blocker / "verified.json")
    assert speakd.matches(d, manifest, {})


def test_a_bad_folder_is_never_recorded(tmp_path):
    d, manifest = model(tmp_path, b"wrong bytes")
    assert not speakd.matches(d, manifest, {}) and not speakd.VERIFIED.exists()


# ---------- the first chunk ----------

def test_short_first_sentence_is_left_whole():
    parts = ["Supertonic is a lightning fast text to speech system.", "Next."]
    assert speakd.first_cut(parts) == parts


def test_first_sentence_is_cut_at_an_early_pause():
    s = "When the storm finally passed, the whole valley was quiet again for the first time."
    assert speakd.first_cut([s, "Next."]) == [
        "When the storm finally passed,", "the whole valley was quiet again for the first time.", "Next."]


def test_a_pause_too_early_or_too_late_is_not_used():
    early = "Well, " + "the committee approved the budget for next year without any further debate"
    late = "The committee approved the budget for next year without any further debate, at last."
    assert speakd.first_cut([early]) == [early] and speakd.first_cut([late]) == [late]


def test_long_sentence_without_a_pause_is_never_cut_between_words():
    s = ("She counted three hundred and forty two steps up to the old lighthouse and then "
         "stopped to catch her breath before going on.")
    assert speakd.first_cut([s, "Next."]) == [s, "Next."]
