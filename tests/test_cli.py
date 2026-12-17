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
    assert lua.startswith('speakup_shortcut = hl.bind("SUPER + CTRL + SLASH", hl.dsp.exec_cmd(')
    assert f'description = "{cli.SHORTCUT_DESC}"' in lua
    assert str(cli.PLUGIN_DIR / "bin" / "speakup") in lua and "python3 -I" in lua


def test_start_reader_waits_while_the_build_is_still_running(monkeypatch, tmp_path):
    sock = tmp_path / "s.sock"
    class Slow:                                     # uv still building after the start timeout
        returncode = None
        def poll(self): return None
    t0 = time.monotonic()
    monkeypatch.setattr(cli, "START_TIMEOUT", 0.3)
    monkeypatch.setattr(cli.shutil, "which", lambda n: "/usr/bin/uv")
    monkeypatch.setattr(cli, "app_scope", lambda: [])
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: Slow())
    monkeypatch.setattr(cli, "reader_up", lambda s: time.monotonic() - t0 > 1.0)
    cli.start_reader(sock)                          # must not raise at 0.3 s


def test_shortcut_changes_are_serialized(monkeypatch, tmp_path):
    import fcntl, os
    monkeypatch.setattr(cli.private_run, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "configured_shortcut", lambda: "SUPER + CTRL + SLASH")
    held = []
    def fake_run(args, **k):
        fd = os.open(tmp_path / "speakup-shortcut.lock", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB); held.append(False)
        except BlockingIOError:
            held.append(True)
        finally:
            os.close(fd)
        class R: stdout = "[]" if "binds" in args else "ok"
        return R()
    monkeypatch.setattr(cli.subprocess, "run", fake_run)
    cli.shortcut("apply")
    assert held and all(held)


def test_keys_are_normalized_before_reaching_lua():
    assert cli.normalize_keys(" super+ctrl +slash\n") == "SUPER + CTRL + SLASH"
    assert cli.lua_bind("super+ctrl+slash").startswith('speakup_shortcut = hl.bind("SUPER + CTRL + SLASH",')


def test_unload_only_disables_our_own_binding():
    assert cli.lua_bind("SUPER + CTRL + SLASH").startswith("speakup_shortcut = hl.bind(")
    # Never unbind by key combination: that would also remove someone else's binding on it.
    assert "hl.unbind" not in cli.UNBIND_LUA and "set_enabled(false)" in cli.UNBIND_LUA
    qml = (cli.PLUGIN_DIR / "Reader.qml").read_text()
    assert cli.UNBIND_LUA in qml and "hl.unbind" not in qml


def test_apply_clears_only_verified_leftovers(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.private_run, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "configured_shortcut", lambda: "SUPER + CTRL + SLASH")
    def run_with(binds):
        evals = []
        def fake_run(args, **k):
            class R: stdout = json.dumps(binds) if "binds" in args else "ok"
            if "eval" in args: evals.append(args[-1])
            return R()
        monkeypatch.setattr(cli.subprocess, "run", fake_run)
        cli.shortcut("apply")
        return evals
    import json
    ours = {"modmask": 68, "key": "SLASH", "description": cli.SHORTCUT_DESC}
    assert run_with([ours, ours])[0] == 'hl.unbind("SUPER + CTRL + SLASH")'   # all ours: clear leftovers
    user = {"modmask": 68, "key": "SLASH", "description": "User binding"}
    assert not any("unbind" in e or "bind(" in e for e in run_with([ours, user]))  # someone else's: hands off


def test_giving_up_kills_the_started_worker(monkeypatch, tmp_path):
    class Stuck:
        pid, returncode = 4242, None
        def poll(self): return None
        def wait(self, timeout=None): return 0
    killed = []
    monkeypatch.setattr(cli, "BUILD_LIMIT", 0.3)
    monkeypatch.setattr(cli.shutil, "which", lambda n: "/usr/bin/uv")
    monkeypatch.setattr(cli, "app_scope", lambda: [])
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: Stuck())
    monkeypatch.setattr(cli, "reader_up", lambda s: False)
    monkeypatch.setattr(cli.os, "killpg", lambda pg, sig: killed.append((pg, sig)))
    import pytest, signal
    with pytest.raises(RuntimeError):
        cli.start_reader(tmp_path / "s.sock")
    assert (4242, signal.SIGTERM) in killed                 # its whole process group


def test_an_exited_worker_is_never_signalled(monkeypatch):
    class Gone:
        pid = 4242
        def poll(self): return 0
    killed = []
    monkeypatch.setattr(cli.os, "killpg", lambda pg, sig: killed.append(pg))
    cli.stop_worker(Gone())
    assert killed == []
