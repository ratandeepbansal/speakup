#!/usr/bin/env python3
"""Remove what SpeakUp 1.x/2.x installed outside the plugin folder, and nothing else.

Every item is checked against legacy-v2.sha256 (each file as a released version shipped it)
before it is stopped or deleted. Anything that doesn't match, such as a replacement unit, a
symlink or extra files in the data folder, is left alone and reported.
"""
import base64, hashlib, os, re, time, shutil, stat, subprocess, sys
from pathlib import Path

MANIFEST = Path(__file__).resolve().with_name("legacy-v2.sha256")
DATA_ENTRIES = {"venv", "venv.new", "speakup.py", "private_run.py", "__pycache__"}
# What `uv venv` creates at the top of an environment; anything else means it isn't ours.
VENV_ENTRIES = {"bin", "lib", "lib64", "include", "share", "pyvenv.cfg", ".gitignore",
                "CACHEDIR.TAG", ".lock"}
PYCACHE = re.compile(r"(speakup|private_run)\.cpython-\d+\.pyc")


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
    # The reader script is what proves SpeakUp made this folder: it must be present.
    if not regular_file_matches(data / "speakup.py", k.get("data:speakup.py", set())):
        return False, "speakup.py is missing or isn't a version SpeakUp shipped"
    if "private_run.py" in names and not regular_file_matches(
            data / "private_run.py", k.get("data:private_run.py", set())):
        return False, "private_run.py isn't a version SpeakUp shipped"
    for name in ("venv", "venv.new", "__pycache__"):
        if name in names and not plain_dir(data / name):
            return False, f"{name} isn't a plain folder"
    for name in ("venv", "venv.new"):
        if name in names and not venv_is_speakups(data / name):
            return False, f"{name} isn't the environment SpeakUp created"
    if "__pycache__" in names:
        extra = [n for n in os.listdir(data / "__pycache__") if not PYCACHE.fullmatch(n)]
        if extra:
            return False, f"__pycache__ holds files SpeakUp didn't create: {', '.join(sorted(extra))}"
    return True, ""


# Files `uv venv` writes itself (they hold the environment's own paths, so no fixed hash).
GENERATED = {"pyvenv.cfg", ".gitignore", "CACHEDIR.TAG", ".lock", "bin/activate_this.py",
             "bin/activate", "bin/activate.bat", "bin/activate.csh", "bin/activate.fish",
             "bin/activate.nu", "bin/activate.ps1", "bin/activate.xsh", "bin/deactivate.bat",
             "bin/pydoc.bat"}
PY_LINK = re.compile(r"bin/python(3(\.\d+)?)?")


PACKAGES = Path(__file__).resolve().with_name("legacy-v2-packages.txt")


def _norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def legacy_packages():
    """(normalized name, version) of every package a released SpeakUp installed."""
    out = set()
    for line in PACKAGES.read_text().splitlines():
        if "==" in line and not line.startswith("#"):
            name, version = line.strip().split("==", 1)
            out.add((_norm(name), version))
    return out


def _record_hashes(venv):
    """Every installed file as its package's RECORD lists it: venv-relative path -> sha256 hex
    ("" for the RECORD file itself, which can't list its own hash). Only packages a released
    SpeakUp installed are trusted; another package's RECORD vouches for nothing, so its files
    stay unverified however consistent its own hashes are."""
    out, allowed = {}, legacy_packages()
    for record in venv.glob("lib/python3.*/site-packages/*.dist-info/RECORD"):
        name, _, version = record.parent.name[:-len(".dist-info")].rpartition("-")
        if (_norm(name), version) not in allowed:
            continue
        site = record.parent.parent
        for line in record.read_text(errors="replace").splitlines():
            parts = line.rsplit(",", 2)
            if len(parts) != 3 or not parts[0]:
                continue
            rel = os.path.relpath(os.path.normpath(site / parts[0]), venv)
            digest = ""
            if parts[1].startswith("sha256="):
                b64 = parts[1][7:]
                digest = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4)).hex()
            out[rel] = digest
    return out


def unverified_files(venv):
    """Files in the environment that its packages' RECORDs (with matching SHA-256) and uv's
    own generated files don't account for. Empty means everything is SpeakUp's install."""
    venv, records, bad = Path(venv), _record_hashes(Path(venv)), []

    def recorded(rel):
        digest = records.get(rel)
        if digest is None:
            return False
        path = venv / rel
        if digest == "":
            return rel.endswith(".dist-info/RECORD")
        return hashlib.sha256(path.read_bytes()).hexdigest() == digest

    for root, dirs, files in os.walk(venv):
        for d in list(dirs):
            if os.path.islink(os.path.join(root, d)):
                dirs.remove(d)
                rel = os.path.relpath(os.path.join(root, d), venv)
                if rel != "lib64":
                    bad.append(rel)
        for f in files:
            path = os.path.join(root, f)
            rel = os.path.relpath(path, venv)
            if os.path.islink(path):
                ok = bool(PY_LINK.fullmatch(rel))
            elif rel in GENERATED:
                ok = True
            elif rel in records:
                ok = recorded(rel)
            elif os.path.basename(root) == "__pycache__" and f.endswith(".pyc"):
                src = os.path.join(os.path.dirname(os.path.dirname(rel)), f.split(".")[0] + ".py")
                ok = src in records and recorded(src)
            else:
                ok = False
            if not ok:
                bad.append(rel)
    return sorted(bad)


def venv_is_speakups(venv):
    """A uv-made environment with nothing extra at its top level and Supertonic installed."""
    names = set(os.listdir(venv))
    if "pyvenv.cfg" not in names or names - VENV_ENTRIES:
        return False
    return any(p.is_dir() for p in venv.glob("lib/python3.*/site-packages/supertonic"))


RUNNING = {"active", "activating", "deactivating", "reloading", "refreshing"}


def _systemctl(*args):
    """Run systemctl --user; returns its exit status."""
    try:
        return subprocess.run(["systemctl", "--user", *args], capture_output=True, timeout=30).returncode
    except (OSError, subprocess.SubprocessError):
        return 1


def _unit_state(name):
    """systemd's view of a unit: where it loads it from, drop-ins and whether it runs.
    None when the query fails, so a failure is never mistaken for an unloaded unit."""
    try:
        r = subprocess.run(["systemctl", "--user", "show", "-p", "FragmentPath", "-p", "DropInPaths",
                            "-p", "ActiveState", name], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    props = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
    if r.returncode != 0 or not {"FragmentPath", "DropInPaths", "ActiveState"} <= props.keys():
        return None
    return {k: v.strip() for k, v in props.items()}


def units_gone(units, unit_state):
    """The reader folder may go only once no legacy unit can still use it: both unit files
    removed, and systemd (after the reload) loads neither unit from anywhere and runs neither."""
    for name in ("speakup.socket", "speakup.service"):
        if os.path.lexists(units / name):
            return False, f"{name} is still installed and may use it"
        st = unit_state(name)
        if st is None:
            return False, f"couldn't confirm with systemd that {name} is gone"
        if st["FragmentPath"] or st["DropInPaths"] or st["ActiveState"] in RUNNING:
            return False, f"systemd still has {name} ({st['FragmentPath'] or st['ActiveState']})"
    return True, ""


def cleanup(home, systemctl=_systemctl, unit_state=_unit_state):
    k, report = known(), []
    home = Path(home)
    units = home / ".config/systemd/user"
    removed_unit = False
    for name, stop in (("speakup.socket", ("disable", "--now", "speakup.socket")),
                       ("speakup.service", ("stop", "speakup.service"))):
        path = units / name
        if not os.path.lexists(path):
            continue
        if not regular_file_matches(path, k.get(f"unit:{name}", set())):
            report.append(f"left alone {path}: it isn't the unit SpeakUp installed")
            continue
        st = unit_state(name)
        if st is None:
            report.append(f"left alone {path}: couldn't ask systemd about {name}")
            continue
        fragment, dropins = st["FragmentPath"], st["DropInPaths"]
        if fragment not in ("", str(path)) or dropins:
            # systemd is running a different definition (another path, a mask, or drop-ins):
            # stopping it would stop something that isn't SpeakUp's.
            report.append(f"left alone {path}: systemd loads {name} from "
                          f"{fragment or 'elsewhere'}{' with drop-ins ' + dropins if dropins else ''}")
            continue
        if fragment:                    # loaded from exactly this file: stop it, then confirm
            rc = systemctl(*stop)
            after = unit_state(name)
            if rc != 0 or after is None or after["ActiveState"] in RUNNING:
                report.append(f"left alone {path}: couldn't stop {name}, it may still be running")
                continue
        path.unlink()
        removed_unit = True
        report.append(f"removed {path}")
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
            ok, why = units_gone(units, unit_state)
        unknown = []
        if ok:
            for name in ("venv", "venv.new"):
                if (data / name).is_dir():
                    unknown += [f"{name}/{p}" for p in unverified_files(data / name)]
        if ok and unknown:
            # SpeakUp's install, but with files nothing can vouch for: keep everything,
            # just move it out of the way under a name that says what happened.
            aside = data.parent / f"speakup.moved-aside.{int(time.time())}"
            data.rename(aside)
            report.append(f"moved {data} to {aside}: it holds files SpeakUp didn't install "
                          f"({', '.join(unknown[:3])}{'…' if len(unknown) > 3 else ''})")
            ok, why = False, None
        if ok:
            shutil.rmtree(data)
            report.append(f"removed {data}")
        elif why:
            report.append(f"left alone {data}: {why}")
    return report


if __name__ == "__main__":
    for line in cleanup(Path.home()):
        print(line)
    sys.exit(0)
