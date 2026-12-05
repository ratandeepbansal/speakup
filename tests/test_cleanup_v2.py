import importlib.util, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cleanup_v2", ROOT / "tools" / "cleanup_v2.py")
c2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(c2)


def released(path, commit="e444a80"):
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{path}"],
                          capture_output=True, check=True).stdout


import pytest as _pt

SHIPPED = c2.VENV_MANIFEST


@_pt.fixture(autouse=True)
def _shipped_manifest():
    yield
    c2.VENV_MANIFEST = SHIPPED


def legacy_home(tmp_path):
    units = tmp_path / ".config/systemd/user"; units.mkdir(parents=True)
    (units / "speakup.socket").write_bytes(released("systemd/speakup.socket"))
    (units / "speakup.service").write_bytes(released("systemd/speakup.service"))
    (tmp_path / ".local/bin").mkdir(parents=True)
    (tmp_path / ".local/bin/speakup").write_bytes(released("bin/speakup"))
    data = tmp_path / ".local/share/speakup"
    site = data / "venv/lib/python3.12/site-packages/supertonic"; site.mkdir(parents=True)
    (site / "__init__.py").write_text("")
    rec = site.parent / "supertonic-1.3.1.dist-info"; rec.mkdir()
    (rec / "RECORD").write_text("supertonic/__init__.py,,\n")
    (data / "venv/bin").mkdir(); (data / "venv/pyvenv.cfg").write_text("home = /usr/bin\n")
    m = tmp_path / "venv-manifest.sha256"           # this test's stand-in for the shipped list
    m.write_text(c2.build_manifest(data / "venv")); c2.VENV_MANIFEST = m
    (data / "speakup.py").write_bytes(released("daemon/speakup.py"))
    (data / "private_run.py").write_bytes(released("daemon/private_run.py"))
    return tmp_path


def run(home, effective=None, stop_rc=0, active_after_stop=False):
    """effective: unit name -> dict of systemd properties, or None when the query fails."""
    units = home / ".config/systemd/user"
    if effective is None:
        effective = {n: {"FragmentPath": str(units / n), "DropInPaths": "", "ActiveState": "active"}
                     for n in ("speakup.socket", "speakup.service")}
    calls, stopped = [], set()
    def systemctl(*a):
        calls.append(a)
        if a[0] in ("stop", "disable"):
            if stop_rc == 0 and not active_after_stop:
                stopped.add(a[-1])
            return stop_rc
        return 0
    def unit_state(name):
        st = effective.get(name, {"FragmentPath": "", "DropInPaths": "", "ActiveState": "inactive"})
        if st is None:
            return None
        if name in stopped:
            st = dict(st, ActiveState="inactive")
        if st["FragmentPath"] == str(units / name) and not (units / name).exists():
            st = dict(st, FragmentPath="")         # file deleted and daemon reloaded
        return st
    report = c2.cleanup(home, systemctl=systemctl, unit_state=unit_state)
    return report, calls


def test_removes_an_untouched_legacy_install(tmp_path):
    home = legacy_home(tmp_path)
    report, calls = run(home)
    assert not (home / ".config/systemd/user/speakup.service").exists()
    assert not (home / ".config/systemd/user/speakup.socket").exists()
    assert not (home / ".local/bin/speakup").exists()
    assert not (home / ".local/share/speakup").exists()
    assert ("disable", "--now", "speakup.socket") in calls


def test_keeps_anything_that_is_not_the_legacy_install(tmp_path):
    home = legacy_home(tmp_path)
    (home / ".config/systemd/user/speakup.service").write_text("[Service]\nExecStart=/my/own\n")
    (home / ".local/bin/speakup").unlink()
    (home / ".local/bin/speakup").symlink_to("/somewhere/else")        # e.g. v3's optional link
    (home / ".local/share/speakup/notes.txt").write_text("mine")        # user data in the folder
    report, calls = run(home)
    assert (home / ".config/systemd/user/speakup.service").read_text().startswith("[Service]")
    assert ("stop", "speakup.service") not in calls
    assert (home / ".local/bin/speakup").is_symlink()
    assert (home / ".local/share/speakup/notes.txt").exists()
    assert any("left alone" in line for line in report)
    assert not (home / ".config/systemd/user/speakup.socket").exists()  # the untouched one still goes


def test_a_modified_reader_keeps_the_data_folder(tmp_path):
    home = legacy_home(tmp_path)
    (home / ".local/share/speakup/speakup.py").write_text("# edited\n")
    run(home)
    assert (home / ".local/share/speakup/speakup.py").exists()


def test_symlinked_data_folder_is_left_alone(tmp_path):
    home = legacy_home(tmp_path)
    real = tmp_path / "elsewhere"; (home / ".local/share/speakup").rename(real)
    (home / ".local/share/speakup").symlink_to(real)
    run(home)
    assert (real / "speakup.py").exists()


def test_data_folder_needs_the_legacy_reader(tmp_path):
    home = legacy_home(tmp_path)
    (home / ".local/share/speakup/speakup.py").unlink()
    (home / ".local/share/speakup/private_run.py").unlink()     # just a generic venv left
    run(home)
    assert (home / ".local/share/speakup/venv").exists()


def test_foreign_files_inside_allowed_subfolders_keep_the_folder(tmp_path):
    for extra in ("venv/notes.txt", "__pycache__/mine.cpython-312.pyc"):
        home = legacy_home(tmp_path / extra.replace("/", "_"))
        f = home / ".local/share/speakup" / extra
        f.parent.mkdir(parents=True, exist_ok=True); f.write_text("mine")
        run(home)
        assert f.exists(), extra


def test_venv_without_supertonic_keeps_the_folder(tmp_path):
    import shutil
    home = legacy_home(tmp_path)
    shutil.rmtree(home / ".local/share/speakup/venv/lib")
    run(home)
    assert (home / ".local/share/speakup/speakup.py").exists()


def test_unit_systemd_loads_from_elsewhere_is_not_stopped(tmp_path):
    home = legacy_home(tmp_path)
    units = home / ".config/systemd/user"
    report, calls = run(home, {
        "speakup.socket": {"FragmentPath": "/etc/systemd/user/speakup.socket", "DropInPaths": "",
                           "ActiveState": "active"},
        "speakup.service": {"FragmentPath": str(units / "speakup.service"),
                            "DropInPaths": str(units / "speakup.service.d/override.conf"),
                            "ActiveState": "active"}})
    assert calls == []                                          # neither is stopped
    assert (units / "speakup.socket").exists() and (units / "speakup.service").exists()
    assert sum("left alone" in line for line in report) >= 2


def test_failed_query_leaves_units_and_data_alone(tmp_path):
    home = legacy_home(tmp_path)
    report, calls = run(home, {"speakup.socket": None, "speakup.service": None})
    assert calls == []
    assert (home / ".config/systemd/user/speakup.socket").exists()
    assert (home / ".config/systemd/user/speakup.service").exists()
    assert (home / ".local/share/speakup").exists()          # the reader may still be running


def test_failed_stop_keeps_the_unit_and_its_files(tmp_path):
    for kw in ({"stop_rc": 1}, {"active_after_stop": True}):
        home = legacy_home(tmp_path / str(len(kw) + list(kw)[0].__len__()))
        report, _ = run(home, **kw)
        assert (home / ".config/systemd/user/speakup.service").exists(), kw
        assert (home / ".local/share/speakup").exists(), kw
        assert any("still" in line or "couldn't stop" in line for line in report), kw


def test_preserved_unit_keeps_the_reader_folder(tmp_path):
    home = legacy_home(tmp_path)
    (home / ".config/systemd/user/speakup.socket").write_text("[Socket]\nListenStream=/my/own\n")
    report, _ = run(home)
    assert (home / ".config/systemd/user/speakup.socket").exists()
    assert (home / ".local/share/speakup").exists()
    assert any("still" in l and "speakup" in l for l in report if "left alone" in l and "share" in l)


def test_socket_that_could_not_be_disabled_keeps_the_reader_folder(tmp_path):
    home = legacy_home(tmp_path)
    units = home / ".config/systemd/user"
    calls = []
    def systemctl(*a):
        calls.append(a)
        return 1 if a[:1] == ("disable",) else 0
    def unit_state(name):
        path = units / name
        frag = str(path) if path.exists() else ""
        return {"FragmentPath": frag, "DropInPaths": "",
                "ActiveState": "active" if name == "speakup.socket" else "inactive"}
    c2.cleanup(home, systemctl=systemctl, unit_state=unit_state)
    assert (units / "speakup.socket").exists()
    assert (home / ".local/share/speakup").exists()


def test_unit_loaded_from_elsewhere_keeps_the_reader_folder(tmp_path):
    home = legacy_home(tmp_path)
    run(home, {"speakup.socket": {"FragmentPath": "", "DropInPaths": "", "ActiveState": "inactive"},
               "speakup.service": {"FragmentPath": "/etc/systemd/user/speakup.service",
                                   "DropInPaths": "", "ActiveState": "inactive"}})
    assert (home / ".local/share/speakup").exists()



import os, signal, shutil as _sh


@_pt.fixture(scope="module")
def real_venv(tmp_path_factory):
    """A genuine uv environment (from uv's local cache) and its manifest."""
    v = tmp_path_factory.mktemp("rv") / "venv"
    if subprocess.run(["uv", "venv", "-q", "-p", "3.12", str(v)]).returncode != 0:
        _pt.skip("uv venv unavailable")
    env = dict(os.environ, VIRTUAL_ENV=str(v))
    if subprocess.run(["uv", "pip", "install", "-q", "--offline", "idna"], env=env).returncode:
        _pt.skip("idna not in uv's cache")
    subprocess.run([str(v / "bin/python"), "-c", "import idna"], check=True)   # makes .pyc files
    m = v.parent / "m.sha256"; m.write_text(c2.build_manifest(v))
    return v, m


def _copy(real_venv, tmp_path):
    v = tmp_path / "elsewhere" / "venv"; _sh.copytree(real_venv[0], v.parent / "x", symlinks=True)
    (v.parent / "x").rename(v)               # a different location, as on another machine
    for f in v.rglob("*"):                   # put the new location where the old one was
        if f.is_file() and not f.is_symlink():
            b = f.read_bytes(); n = b.replace(os.fsencode(str(real_venv[0])), os.fsencode(str(v)))
            if n != b: f.write_bytes(n)
    c2.VENV_MANIFEST = real_venv[1]
    return v, next(v.glob("lib/python3.*/site-packages"))


def test_untouched_environment_verifies_at_any_location(real_venv, tmp_path):
    v, _ = _copy(real_venv, tmp_path)
    assert c2.unverified_files(v) == []


def test_files_added_or_changed_inside_the_environment_are_found(real_venv, tmp_path):
    v, site = _copy(real_venv, tmp_path)
    (site / "notes.txt").write_text("mine")
    (v / "share").mkdir(); (v / "share" / "keep.md").write_text("mine")
    (site / "idna" / "core.py").write_text("# edited")
    found = c2.unverified_files(v)
    assert {"lib/python3.12/site-packages/notes.txt", "share/keep.md",
            "lib/python3.12/site-packages/idna/core.py"} <= set(found)


def test_an_edited_record_vouches_for_nothing(real_venv, tmp_path):
    import base64, hashlib
    v, site = _copy(real_venv, tmp_path)
    (site / "idna" / "mine.py").write_bytes(b"x = 1\n")
    d = base64.urlsafe_b64encode(hashlib.sha256(b"x = 1\n").digest()).rstrip(b"=").decode()
    rec = next(site.glob("idna-*.dist-info")) / "RECORD"
    rec.write_text(rec.read_text() + f"idna/mine.py,sha256={d},6\n")
    found = c2.unverified_files(v)
    assert "lib/python3.12/site-packages/idna/mine.py" in found
    assert str(rec.relative_to(v)) in found


def test_a_user_package_with_a_valid_record_is_not_trusted(real_venv, tmp_path):
    v, site = _copy(real_venv, tmp_path)
    (site / "userpkg").mkdir(); (site / "userpkg/__init__.py").write_text("x = 1\n")
    di = site / "userpkg-1.0.dist-info"; di.mkdir()
    (di / "RECORD").write_text("userpkg/__init__.py,,\nuserpkg-1.0.dist-info/RECORD,,\n")
    found = c2.unverified_files(v)
    assert "lib/python3.12/site-packages/userpkg/__init__.py" in found


def test_special_files_are_refused_without_blocking(real_venv, tmp_path):
    v, site = _copy(real_venv, tmp_path)
    rec = next(site.glob("idna-*.dist-info")) / "RECORD"
    rec.unlink(); os.mkfifo(rec)                       # opening it for reading would block
    os.mkfifo(site / "pipe")
    signal.alarm(10)
    try:
        found = c2.unverified_files(v)
    finally:
        signal.alarm(0)
    assert str(rec.relative_to(v)) in found and "lib/python3.12/site-packages/pipe" in found


def test_oversized_and_forged_pyc_files_are_refused(real_venv, tmp_path):
    v, site = _copy(real_venv, tmp_path)
    pyc = next((site / "idna" / "__pycache__").glob("core.cpython-312.pyc"))
    pyc.write_bytes(b"not a pyc at all")
    (site / "idna/__pycache__/mine.cpython-312.pyc").write_bytes(pyc.read_bytes())
    found = c2.unverified_files(v)
    assert str(pyc.relative_to(v)) in found
    assert "lib/python3.12/site-packages/idna/__pycache__/mine.cpython-312.pyc" in found


def test_unverifiable_environment_is_moved_aside_not_deleted(tmp_path):
    home = legacy_home(tmp_path)
    data = home / ".local/share/speakup"
    (data / "venv/share").mkdir(); (data / "venv/share/keep.md").write_text("mine")
    report, _ = run(home)
    assert not data.exists()
    kept = list((home / ".local/share").glob("speakup.moved-aside.*"))
    assert len(kept) == 1 and (kept[0] / "venv/share/keep.md").read_text() == "mine"
    assert any(str(kept[0]) in line for line in report)


def test_shipped_manifest_lists_the_released_reader_environment():
    m = c2.venv_manifest()
    assert "lib/python3.12/site-packages/supertonic/__init__.py" in m
    assert "lib/python3.12/site-packages/supertonic-1.3.1.dist-info/RECORD" in m
    assert len(m) > 2000


def _reader_pyc(home):
    import py_compile
    data = home / ".local/share/speakup"
    py_compile.compile(str(data / "speakup.py"), cfile=str(data / "__pycache__/speakup.cpython-312.pyc"))
    return data


def test_genuine_reader_cache_is_removed(tmp_path):
    home = legacy_home(tmp_path); data = _reader_pyc(home)
    run(home)
    assert not data.exists()


def test_cache_entries_are_checked_by_type_and_content_not_name(tmp_path):
    for make in ("dir", "text", "fifo", "link"):
        home = legacy_home(tmp_path / make); data = _reader_pyc(home)
        target = data / "__pycache__/private_run.cpython-312.pyc"
        if make == "dir":
            target.mkdir(); (target / "mine.txt").write_text("keep me")
        elif make == "text":
            target.write_text("my notes")
        elif make == "fifo":
            os.mkfifo(target)
        else:
            target.symlink_to(tmp_path)
        signal.alarm(10)
        try:
            report, _ = run(home)
        finally:
            signal.alarm(0)
        assert data.exists(), make
        assert os.path.lexists(target), make
