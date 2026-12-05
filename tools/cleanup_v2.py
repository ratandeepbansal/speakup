#!/usr/bin/env python3
"""Remove what SpeakUp 1.x/2.x installed outside the plugin folder, and nothing else.

Every item is checked against legacy-v2.sha256 (each file as a released version shipped it)
before it is stopped or deleted. Anything that doesn't match, such as a replacement unit, a
symlink or extra files in the data folder, is left alone and reported.
"""
import hashlib, os, shutil, stat, subprocess, sys
from pathlib import Path

MANIFEST = Path(__file__).resolve().with_name("legacy-v2.sha256")
DATA_ENTRIES = {"venv", "venv.new", "speakup.py", "private_run.py", "__pycache__"}


def known():
    out = {}
    for line in MANIFEST.read_text().splitlines():
        if line.strip() and not line.startswith("#"):
            digest, role = line.split()
            out.setdefault(role, set()).add(digest)
    return out


def regular_file_matches(path, digests):
    """True only for a regular file (not a symlink) whose SHA-256 is one we shipped."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return False
        return hashlib.sha256(Path(path).read_bytes()).hexdigest() in digests
    except OSError:
        return False


def plain_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def data_is_legacy(data, k):
    if not plain_dir(data):
        return False, "not a plain folder"
    names = set(os.listdir(data))
    extra = names - DATA_ENTRIES
    if extra:
        return False, f"it holds files SpeakUp didn't install: {', '.join(sorted(extra))}"
    for name in ("speakup.py", "private_run.py"):
        if name in names and not regular_file_matches(data / name, k.get(f"data:{name}", set())):
            return False, f"{name} isn't a version SpeakUp shipped"
    for name in ("venv", "venv.new", "__pycache__"):
        if name in names and not plain_dir(data / name):
            return False, f"{name} isn't a plain folder"
    for name in ("venv", "venv.new"):
        if name in names and not (data / name / "pyvenv.cfg").is_file():
            return False, f"{name} isn't a Python environment"
    return True, ""


def _systemctl(*args):
    subprocess.run(["systemctl", "--user", *args], capture_output=True)


def cleanup(home, systemctl=_systemctl):
    k, report = known(), []
    home = Path(home)
    units = home / ".config/systemd/user"
    removed_unit = False
    for name, stop in (("speakup.socket", ("disable", "--now", "speakup.socket")),
                       ("speakup.service", ("stop", "speakup.service"))):
        path = units / name
        if not os.path.lexists(path):
            continue
        if regular_file_matches(path, k.get(f"unit:{name}", set())):
            systemctl(*stop)
            path.unlink()
            removed_unit = True
            report.append(f"removed {path}")
        else:
            report.append(f"left alone {path}: it isn't the unit SpeakUp installed")
    if removed_unit:
        systemctl("daemon-reload")

    cli = home / ".local/bin/speakup"
    if os.path.lexists(cli):
        if regular_file_matches(cli, k.get("cli", set())):
            cli.unlink()
            report.append(f"removed {cli}")
        else:
            report.append(f"left alone {cli}: it isn't the command SpeakUp installed")

    data = home / ".local/share/speakup"
    if os.path.lexists(data):
        ok, why = data_is_legacy(data, k)
        if ok:
            shutil.rmtree(data)
            report.append(f"removed {data}")
        else:
            report.append(f"left alone {data}: {why}")
    return report


if __name__ == "__main__":
    for line in cleanup(Path.home()):
        print(line)
    sys.exit(0)
