import os, sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from remove_block import remove_block, replace_if_unchanged
import remove_block as rb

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


def test_a_save_made_just_before_the_swap_is_put_back(tmp_path):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original)
    new = remove_block(original)
    saved = original + 'o.bind("SUPER + J", "Saved meanwhile", "x")\n'
    def concurrent_save():                        # an editor saves by renaming over the file
        t = tmp_path / ".editor-tmp"; t.write_text(saved); os.replace(t, f)
    out = replace_if_unchanged(str(f), original.encode(), new.encode(), _before_swap=concurrent_save)
    assert out.code == 3 and "back in place" in out.message
    assert f.read_text() == saved
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bindings.lua"]   # no staging leftovers


def test_replacement_keeps_displaced_file_as_backup_and_keeps_mode(tmp_path):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original); os.chmod(f, 0o640)
    out = replace_if_unchanged(str(f), original.encode(), remove_block(original).encode())
    assert out.code == 0 and out.kept_at and ".bak." in out.kept_at
    assert f.read_text() == "a\n" and f.stat().st_mode & 0o777 == 0o640
    backups = [p for p in tmp_path.iterdir() if p.name.startswith("bindings.lua.bak.")]
    assert len(backups) == 1 and backups[0].read_text() == original


def test_failed_rollback_reports_where_the_save_is(tmp_path, monkeypatch):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original)
    new = remove_block(original)
    saved = original + 'o.bind("SUPER + J", "Saved meanwhile", "x")\n'
    def concurrent_save():
        t = tmp_path / ".editor-tmp"; t.write_text(saved); os.replace(t, f)
    real, calls = rb.exchange, []
    def exchange_then_fail(a, b):
        calls.append(1)
        if len(calls) == 2:
            raise OSError(5, "Input/output error")   # the rollback swap fails
        real(a, b)
    monkeypatch.setattr(rb, "exchange", exchange_then_fail)
    out = replace_if_unchanged(str(f), original.encode(), new.encode(), _before_swap=concurrent_save)
    assert out.code == 4
    assert out.kept_at and not os.path.basename(out.kept_at).startswith(".")   # visible name
    assert Path(out.kept_at).read_text() == saved                              # the user's edit
    assert out.kept_at in out.message and "removed" in out.message
    assert f.read_text() == new                                                # actual state reported


def test_backup_rename_failure_still_reports_the_backup(tmp_path, monkeypatch):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original)
    real_rename = os.rename
    monkeypatch.setattr(rb.os, "rename", lambda a, b: (_ for _ in ()).throw(OSError(1, "nope")))
    out = replace_if_unchanged(str(f), original.encode(), remove_block(original).encode())
    monkeypatch.setattr(rb.os, "rename", real_rename)
    assert out.code == 0 and Path(out.kept_at).read_text() == original and out.kept_at in out.message


def test_cli_message_for_failed_swap_says_left_alone(tmp_path, monkeypatch, capsys):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original)
    monkeypatch.setattr(rb, "exchange", lambda a, b: (_ for _ in ()).throw(OSError(22, "Invalid argument")))
    with pytest.raises(OSError):
        replace_if_unchanged(str(f), original.encode(), remove_block(original).encode())
    assert f.read_text() == original and [p.name for p in tmp_path.iterdir()] == ["bindings.lua"]


UNDECODABLE = b"o.bind(\"SUPER + J\", \"caf\xe9\", \"x\")\n\xff\xfe not utf-8\n"


def _concurrent_binary_save(f, tmp_path):
    def save():
        t = tmp_path / ".editor-tmp"; t.write_bytes(UNDECODABLE); os.replace(t, f)
    return save


def test_undecodable_concurrent_save_is_put_back(tmp_path):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original)
    out = replace_if_unchanged(str(f), original.encode(), remove_block(original).encode(),
                               _before_swap=_concurrent_binary_save(f, tmp_path))
    assert out.code == 3
    assert f.read_bytes() == UNDECODABLE
    assert [p.name for p in tmp_path.iterdir()] == ["bindings.lua"]


def test_undecodable_save_with_failed_rollback_is_disclosed(tmp_path, monkeypatch):
    f = tmp_path / "bindings.lua"
    original = f"a\n\n{BLOCK}\n"
    f.write_text(original)
    real, calls = rb.exchange, []
    def exchange_then_fail(a, b):
        calls.append(1)
        if len(calls) == 2:
            raise OSError(5, "Input/output error")
        real(a, b)
    monkeypatch.setattr(rb, "exchange", exchange_then_fail)
    out = replace_if_unchanged(str(f), original.encode(), remove_block(original).encode(),
                               _before_swap=_concurrent_binary_save(f, tmp_path))
    assert out.code == 4 and out.kept_at in out.message
    assert not os.path.basename(out.kept_at).startswith(".")
    assert Path(out.kept_at).read_bytes() == UNDECODABLE


def test_undecodable_bindings_are_left_alone(tmp_path):
    import subprocess
    f = tmp_path / "bindings.lua"
    data = f"a\n\n{BLOCK}\n".encode() + b"\xff\n"
    f.write_bytes(data)
    tool = Path(__file__).resolve().parents[1] / "tools" / "remove_block.py"
    r = subprocess.run([sys.executable, str(tool), str(f)], capture_output=True, text=True)
    assert r.returncode == 1 and "left alone" in r.stdout
    assert f.read_bytes() == data and [p.name for p in tmp_path.iterdir()] == ["bindings.lua"]
