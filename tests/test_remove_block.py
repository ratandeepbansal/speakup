import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from remove_block import remove_block

BIND = 'o.bind("SUPER + CTRL + SLASH", "Read selection aloud", "speakup")'

def test_removes_one_intact_block_and_its_blank_line():
    text = f"a\nb\n\n-- >>> speakup\n{BIND}\n-- <<< speakup\nc"
    assert remove_block(text) == "a\nb\nc"

def test_no_block_returns_none():
    assert remove_block("a\nb") is None

@pytest.mark.parametrize("text", [
    f"a\n-- >>> speakup\n{BIND}\nrest of the user's config\nmore",           # missing end
    f"a\n{BIND}\n-- <<< speakup\nb",                                          # missing start
    f"-- >>> speakup\n{BIND}\n-- <<< speakup\n-- >>> speakup\n{BIND}\n-- <<< speakup",  # two blocks
    f"-- <<< speakup\n{BIND}\n-- >>> speakup",                                # reversed
    "-- >>> speakup\n" + "x\n" * 20 + "-- <<< speakup",                       # suspiciously long
])
def test_unsafe_blocks_are_refused(text):
    with pytest.raises(ValueError):
        remove_block(text)
