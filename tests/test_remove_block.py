import os, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from remove_block import remove_block, replace_if_unchanged

BIND = 'o.bind("SUPER + CTRL + SLASH", "Read selection aloud", "/home/me/.local/bin/speakup")'
BLOCK = f"-- >>> speakup\n{BIND}\n-- <<< speakup"


def test_removes_one_intact_block_and_its_blank_line():
    assert remove_block(f"a\nb\n\n{BLOCK}\nc") == "a\nb\nc"


def test_no_block_returns_none():
    assert remove_block("a\nb") is None


@pytest.mark.parametrize("text", [
    f"a\n-- >>> speakup\n{BIND}\nrest of the user's config\nmore",            # missing end
    f"a\n{BIND}\n-- <<< speakup\nb",                                           # missing start
    f"{BLOCK}\n{BLOCK}",                                                       # two blocks
    f"-- <<< speakup\n{BIND}\n-- >>> speakup",                                 # reversed
    f"-- >>> speakup\n{BIND}\no.bind(\"SUPER + K\", \"Mine\", \"x\")\n-- <<< speakup",  # user line added
    "-- >>> speakup\no.bind(\"SUPER + CTRL + SLASH\", \"Read\", \"rm -rf ~\")\n-- <<< speakup",  # edited binding
    "-- >>> speakup\n-- <<< speakup",                                          # emptied
])
def test_unsafe_or_edited_blocks_are_refused(text):
    with pytest.raises(ValueError):
        remove_block(text)


def test_replacement_keeps_a_save_made_meanwhile(tmp_path):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original)
    new = remove_block(original)
    f.write_text(original + "o.bind(\"SUPER + J\", \"Saved meanwhile\", \"x\")\n")  # concurrent save
    assert replace_if_unchanged(str(f), original, new) is False
    assert "Saved meanwhile" in f.read_text() and "speakup" in f.read_text()
    assert [p.name for p in tmp_path.iterdir()] == ["bindings.lua"]                # no staging leftovers


def test_replacement_writes_backup_and_keeps_mode(tmp_path):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original); os.chmod(f, 0o640)
    assert replace_if_unchanged(str(f), original, remove_block(original)) is True
    assert f.read_text() == "a\n" and f.stat().st_mode & 0o777 == 0o640
    assert any(p.name.startswith("bindings.lua.bak.") for p in tmp_path.iterdir())
