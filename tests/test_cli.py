import importlib.machinery, importlib.util, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "daemon"))
loader = importlib.machinery.SourceFileLoader("speakup_cli", str(ROOT / "bin" / "speakup"))
spec = importlib.util.spec_from_loader("speakup_cli", loader)
cli = importlib.util.module_from_spec(spec); loader.exec_module(cli)


def test_selection_read_has_a_time_limit():
    t = time.monotonic()
    out = cli.read_capped(["sleep", "30"], timeout=0.5)   # a clipboard owner that never answers
    assert out == b"" and time.monotonic() - t < 2


def test_selection_read_is_capped():
    out = cli.read_capped(["yes", "x"], limit=1000, timeout=2)
    assert len(out) == 1000


def test_shortcut_stops_without_reading_selection(monkeypatch, tmp_path):
    (tmp_path / cli.private_run.STATE_NAME).write_text('{"status": "speaking"}')
    monkeypatch.setattr(cli, "reader_up", lambda sock: True)
    assert cli.reading(tmp_path) is True
    monkeypatch.setattr(cli, "reader_up", lambda sock: False)   # reader not running: nothing to stop
    assert cli.reading(tmp_path) is False


def test_reader_up_follows_the_listener(tmp_path):
    import socket
    sock = tmp_path / "s.sock"
    assert cli.reader_up(sock) is False                     # missing
    srv = socket.socket(socket.AF_UNIX); srv.bind(str(sock)); srv.listen()
    assert cli.reader_up(sock) is True                      # listening
    srv.close()
    assert sock.exists() and cli.reader_up(sock) is False   # stale file, nobody listening


def test_plugin_dir_holds_the_reader():
    assert (cli.PLUGIN_DIR / "daemon" / "speakup.py").is_file()


def test_parse_keys():
    assert cli.parse_keys("SUPER + CTRL + SLASH") == (68, "SLASH")
    assert cli.parse_keys("super+alt+r") == (72, "R")
    import pytest
    for bad in ("SUPER + CTRL", 'SUPER + "x"', "SUPER + ) + os.execute"):
        with pytest.raises(ValueError):
            cli.parse_keys(bad)


def _bind(mm, key, desc):
    return {"modmask": mm, "key": key, "description": desc}


def test_plan_shortcut():
    keys = "SUPER + CTRL + SLASH"
    assert cli.plan_shortcut([], keys) == "bind"
    assert cli.plan_shortcut([_bind(68, "SLASH", cli.SHORTCUT_DESC)], keys) == "rebind"
    assert cli.plan_shortcut([_bind(68, "SLASH", "Read selection aloud")], keys) == "skip"   # v2 block
    assert cli.plan_shortcut([_bind(68, "slash", "Something else")], keys) == "skip"        # user's own
    assert cli.plan_shortcut([_bind(68, "V", "Clipboard")], keys) == "bind"


def test_lua_bind_quotes_the_command():
    lua = cli.lua_bind("SUPER + CTRL + SLASH")
    assert lua.startswith('hl.bind("SUPER + CTRL + SLASH", hl.dsp.exec_cmd(')
    assert f'description = "{cli.SHORTCUT_DESC}"' in lua
    assert str(cli.PLUGIN_DIR / "bin" / "speakup") in lua and "python3 -I" in lua
