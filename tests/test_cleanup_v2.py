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
    data = tmp_path / ".local/share/speakup"; (data / "venv").mkdir(parents=True)
    (data / "venv/pyvenv.cfg").write_text("home = /usr/bin\n")
    (data / "speakup.py").write_bytes(released("daemon/speakup.py"))
    (data / "private_run.py").write_bytes(released("daemon/private_run.py"))
    return tmp_path


def run(home):
    calls = []
    report = c2.cleanup(home, systemctl=lambda *a: calls.append(a))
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
