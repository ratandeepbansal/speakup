import importlib.util, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cleanup_v2", ROOT / "tools" / "cleanup_v2.py")
c2 = importlib.util.module_from_spec(spec); spec.loader.exec_module(c2)


def released(path, commit="e444a80"):
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{path}"],
                          capture_output=True, check=True).stdout


def legacy_home(tmp_path):
    units = tmp_path / ".config/systemd/user"; units.mkdir(parents=True)
    (units / "speakup.socket").write_bytes(released("systemd/speakup.socket"))
    (units / "speakup.service").write_bytes(released("systemd/speakup.service"))
    (tmp_path / ".local/bin").mkdir(parents=True)
    (tmp_path / ".local/bin/speakup").write_bytes(released("bin/speakup"))
    data = tmp_path / ".local/share/speakup"
    site = data / "venv/lib/python3.12/site-packages/supertonic"; site.mkdir(parents=True)
    (site / "__init__.py").write_text("")
    import base64, hashlib                       # a RECORD that vouches for it, as pip/uv write
    digest = base64.urlsafe_b64encode(hashlib.sha256(b"").digest()).rstrip(b"=").decode()
    rec = site.parent / "supertonic-1.3.1.dist-info"; rec.mkdir()
    (rec / "RECORD").write_text(f"supertonic/__init__.py,sha256={digest},0\n"
                                "supertonic-1.3.1.dist-info/RECORD,,\n")
    (data / "venv/bin").mkdir(); (data / "venv/pyvenv.cfg").write_text("home = /usr/bin\n")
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


import shutil as _sh, pytest as _pt


@_pt.fixture(scope="module")
def real_venv(tmp_path_factory):
    """A genuine uv environment (from uv's local cache), to check RECORD verification on."""
    v = tmp_path_factory.mktemp("rv") / "venv"
    if subprocess.run(["uv", "venv", "-q", "-p", "3.12", str(v)]).returncode != 0:
        _pt.skip("uv venv unavailable")
    env = dict(__import__("os").environ, VIRTUAL_ENV=str(v))
    if subprocess.run(["uv", "pip", "install", "-q", "--offline", "idna"], env=env).returncode != 0:
        _pt.skip("idna not in uv's cache")
    return v


def test_untouched_environment_verifies(real_venv):
    assert c2.unverified_files(real_venv) == []


def test_files_added_or_changed_inside_the_environment_are_found(real_venv, tmp_path):
    v = tmp_path / "venv"; _sh.copytree(real_venv, v, symlinks=True)
    site = next(v.glob("lib/python3.*/site-packages"))
    (site / "notes.txt").write_text("mine")
    (v / "share").mkdir(); (v / "share" / "keep.md").write_text("mine")
    (site / "idna" / "core.py").write_text("# edited")
    found = c2.unverified_files(v)
    assert any(p.endswith("notes.txt") for p in found)
    assert any(p.endswith("keep.md") for p in found)
    assert any(p.endswith("idna/core.py") for p in found)


def test_unverifiable_environment_is_moved_aside_not_deleted(tmp_path):
    home = legacy_home(tmp_path)
    data = home / ".local/share/speakup"
    (data / "venv/share").mkdir(); (data / "venv/share/keep.md").write_text("mine")
    report, _ = run(home)
    assert not data.exists()
    kept = list((home / ".local/share").glob("speakup.moved-aside.*"))
    assert len(kept) == 1 and (kept[0] / "venv/share/keep.md").read_text() == "mine"
    assert any(str(kept[0]) in line for line in report)


def _fake_package(site, name, version, files):
    import base64, hashlib
    di = site / f"{name}-{version}.dist-info"; di.mkdir()
    lines = []
    for rel, data in files.items():
        (site / rel).parent.mkdir(parents=True, exist_ok=True); (site / rel).write_bytes(data)
        d = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        lines.append(f"{rel},sha256={d},{len(data)}")
    (di / "RECORD").write_text("\n".join(lines + [f"{di.name}/RECORD,,"]) + "\n")


def test_packages_speakup_never_shipped_are_not_trusted(real_venv, tmp_path):
    v = tmp_path / "venv"; _sh.copytree(real_venv, v, symlinks=True)
    site = next(v.glob("lib/python3.*/site-packages"))
    _fake_package(site, "userpkg", "1.0", {"userpkg/__init__.py": b"x = 1\n"})      # valid RECORD
    _fake_package(site, "numpy", "0.0.1", {"numpy_fake/core.py": b"y = 2\n"})       # wrong version
    found = c2.unverified_files(v)
    assert any("userpkg/__init__.py" in p for p in found)
    assert any("numpy_fake/core.py" in p for p in found)
    assert c2.unverified_files(real_venv) == []          # idna 3.21 is a shipped package
