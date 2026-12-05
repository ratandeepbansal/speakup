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
