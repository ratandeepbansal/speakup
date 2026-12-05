"""The private runtime directory SpeakUp's socket and state file live in.

Both the CLI and the reader use only $XDG_RUNTIME_DIR, and only after checking
that it is a real directory owned by this user and closed to everyone else.
There is no fallback to a shared location such as /tmp.
"""
import json, os, stat, tempfile
from pathlib import Path

SOCK_NAME = "speakup.sock"
STATE_NAME = "speakup-state.json"


class NoPrivateDir(RuntimeError):
    pass


def runtime_dir(env=None):
    """Return the verified private runtime directory, or raise NoPrivateDir."""
    raw = (env if env is not None else os.environ).get("XDG_RUNTIME_DIR", "")
    if not raw or not os.path.isabs(raw):
        raise NoPrivateDir("XDG_RUNTIME_DIR is not set")
    try:
        st = os.lstat(raw)
    except OSError as e:
        raise NoPrivateDir(f"XDG_RUNTIME_DIR is unavailable: {e}")
    if not stat.S_ISDIR(st.st_mode):
        raise NoPrivateDir("XDG_RUNTIME_DIR is not a directory")
    if st.st_uid != os.getuid():
        raise NoPrivateDir("XDG_RUNTIME_DIR belongs to another user")
    if st.st_mode & 0o077:
        raise NoPrivateDir("XDG_RUNTIME_DIR is open to other users")
    return Path(raw)


def check_socket(path):
    """The socket must be a socket owned by this user, not a link to elsewhere."""
    st = os.lstat(path)
    if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
        raise NoPrivateDir(f"{path} is not this user's SpeakUp socket")


def write_state(directory, state):
    """Atomically replace the overlay's state file (0600), staged under a random name."""
    fd, tmp = tempfile.mkstemp(prefix=".speakup-state.", dir=directory)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state, f)
        os.replace(tmp, Path(directory) / STATE_NAME)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
