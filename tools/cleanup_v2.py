#!/usr/bin/env python3
"""Remove what SpeakUp 1.x/2.x installed outside the plugin folder, and nothing else.

Every item is checked against legacy-v2.sha256 (each file as a released version shipped it)
before it is stopped or deleted. Anything that doesn't match, such as a replacement unit, a
symlink or extra files in the data folder, is left alone and reported.
"""
import hashlib, os, re, time, shutil, stat, subprocess, sys
from pathlib import Path

MANIFEST = Path(__file__).resolve().with_name("legacy-v2.sha256")
DATA_ENTRIES = {"venv", "venv.new", "speakup.py", "private_run.py", "__pycache__"}
# What `uv venv` creates at the top of an environment; anything else means it isn't ours.
VENV_ENTRIES = {"bin", "lib", "lib64", "include", "share", "pyvenv.cfg", ".gitignore",
                "CACHEDIR.TAG", ".lock"}
PYCACHE = re.compile(r"(speakup|private_run)\.cpython-\d+(?:\.opt-[12])?\.pyc")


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
        bad = [n for n in os.listdir(data / "__pycache__")
               if not reader_pyc_ok(data / "__pycache__" / n, data)]
        if bad:
            return False, f"__pycache__ holds files SpeakUp didn't create: {', '.join(sorted(bad))}"
    return True, ""


def reader_pyc_ok(path, data):
    """A compiled copy of speakup.py or private_run.py (both already verified): a regular file,
    not a link or folder, of bounded size, with a CPython header naming that source's size."""
    m = PYCACHE.fullmatch(path.name)
    if not m:
        return False
    try:
        size = os.lstat(data / f"{m[1]}.py").st_size
    except OSError:
        return False
    blob = _read_regular(path, 4 * size + 65536)
    return (blob is not None and len(blob) >= 16 and blob[2:4] == b"\r\n"
            and int.from_bytes(blob[12:16], "little") == size)


VENV_MANIFEST = Path(__file__).resolve().with_name("legacy-v2-venv.sha256")
VENV_TOKEN = b"@VENV@"
PYC_312 = re.compile(r"(?P<stem>[^/.]+)\.cpython-312(\.opt-[12])?\.pyc")
MAGIC_312 = b"\xcb\r\r\n"
PYVENV_KEYS = {"home", "implementation", "uv", "version_info", "include-system-site-packages",
               "prompt", "version"}


def normalize(rel, data, venv):
    """File content with the environment's own location taken out, so a file can be compared
    with the one SpeakUp 2.x's installer created anywhere. A RECORD loses its bin/ lines: they
    hold hashes of scripts whose first line names the environment's location."""
    data = data.replace(os.fsencode(str(venv)), VENV_TOKEN)
    if rel.endswith(".dist-info/RECORD"):
        data = b"".join(l for l in data.splitlines(True) if not l.startswith(b"../../../bin/"))
    return data


def _read_regular(path, limit):
    """The bytes of a regular file of at most `limit` bytes, or None. Never follows a link and
    never blocks: a FIFO, socket or device is refused before anything is read."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        with os.fdopen(fd, "rb", closefd=False) as f:
            data = f.read(limit + 1)
        return data if len(data) <= limit else None
    finally:
        os.close(fd)


def build_manifest(venv):
    """The manifest text for an environment (used to generate legacy-v2-venv.sha256)."""
    venv, lines = Path(venv), []
    for root, dirs, files in os.walk(venv):
        dirs.sort()
        for f in sorted(files):
            path = os.path.join(root, f)
            rel = os.path.relpath(path, venv)
            if os.path.islink(path) or "__pycache__" in rel.split(os.sep) or rel == "pyvenv.cfg":
                continue
            data = normalize(rel, Path(path).read_bytes(), venv)
            lines.append(f"{hashlib.sha256(data).hexdigest()} {len(data)} {rel}")
    return "\n".join(lines) + "\n"


def venv_manifest():
    """venv-relative path -> (normalized size, sha256) of every file the 2.x installer made."""
    out = {}
    for line in VENV_MANIFEST.read_text().splitlines():
        if line and not line.startswith("#"):
            digest, size, rel = line.split(" ", 2)
            out[rel] = (int(size), digest)
    return out


def _pyvenv_ok(path):
    data = _read_regular(path, 1024)
    if data is None:
        return False
    for line in data.decode("utf-8", "replace").splitlines():
        if line.strip() and line.partition("=")[0].strip() not in PYVENV_KEYS:
            return False
    return True


def unverified_files(venv):
    """Everything in the environment that isn't, byte for byte, what SpeakUp 2.x's installer
    created (legacy-v2-venv.sha256). Nothing inside the environment is trusted to say what
    belongs there, RECORD files included. Empty means it is exactly SpeakUp's install."""
    venv, known, bad = Path(venv), venv_manifest(), []
    verified = set()

    def matches(rel):
        size, digest = known[rel]
        slack = len(os.fsencode(str(venv))) * 64          # room for the location, put back
        data = _read_regular(venv / rel, size + slack)
        if data is None:
            return False
        data = normalize(rel, data, venv)
        return len(data) == size and hashlib.sha256(data).hexdigest() == digest

    pycs = []
    for root, dirs, files in os.walk(venv):
        for d in list(dirs):
            full = os.path.join(root, d)
            rel = os.path.relpath(full, venv)
            if os.path.islink(full):
                dirs.remove(d)
                if not (rel == "lib64" and os.readlink(full) == "lib"):
                    bad.append(rel)
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, venv)
            mode = os.lstat(full).st_mode
            if stat.S_ISLNK(mode):
                ok = rel == "bin/python" or (rel in ("bin/python3", "bin/python3.12")
                                             and os.readlink(full) == "python")
            elif not stat.S_ISREG(mode):
                ok = False
            elif rel == "pyvenv.cfg":
                ok = _pyvenv_ok(full)
            elif rel in known:
                ok = matches(rel)
                if ok:
                    verified.add(rel)
            elif os.path.basename(root) == "__pycache__" and PYC_312.fullmatch(f):
                pycs.append(rel)
                continue
            else:
                ok = False
            if not ok:
                bad.append(rel)
    for rel in pycs:          # compiled at run time: only next to a verified source, for it
        src = os.path.join(os.path.dirname(os.path.dirname(rel)),
                           PYC_312.fullmatch(os.path.basename(rel))["stem"] + ".py")
        ok = False
        if src in verified:
            size = known[src][0]
            data = _read_regular(venv / rel, 4 * size + 65536)
            ok = (data is not None and len(data) >= 16 and data[:4] == MAGIC_312
                  and int.from_bytes(data[12:16], "little") == size)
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
