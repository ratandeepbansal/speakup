#!/usr/bin/env python3
"""Remove SpeakUp's marked block from a Hyprland bindings file.

Exit codes: 0 removed (the displaced file is kept as .bak), 2 no block,
1 block missing a marker, ambiguous, edited by the user, or no atomic swap
available (file left alone), 3 the file changed while we worked (the user's
save is put back, and any save that raced the recovery is kept beside it).
"""
import ctypes, os, re, shutil, sys, tempfile, time

START, END = "-- >>> speakup", "-- <<< speakup"
# The one line the installer writes between the markers.
BINDING = re.compile(r'^o\.bind\("SUPER \+ CTRL \+ SLASH", "Read selection aloud", "[^"\n]*/speakup"\)$')


def remove_block(text):
    """Return text without the block, None if there is none; raise ValueError if unsafe."""
    lines = text.split("\n")
    starts = [i for i, l in enumerate(lines) if l.strip() == START]
    ends = [i for i, l in enumerate(lines) if l.strip() == END]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or ends[0] - starts[0] != 2:
        raise ValueError("incomplete or ambiguous SpeakUp block")
    a, b = starts[0], ends[0]
    if not BINDING.match(lines[a + 1].strip()):
        raise ValueError("the SpeakUp block was edited")
    if a > 0 and lines[a - 1].strip() == "":
        a -= 1                                    # the blank line the installer added
    del lines[a:b + 1]
    return "\n".join(lines)


def exchange(a, b):
    """Atomically swap two paths (Linux renameat2 RENAME_EXCHANGE)."""
    libc = ctypes.CDLL(None, use_errno=True)
    AT_FDCWD, RENAME_EXCHANGE = -100, 2
    if libc.renameat2(AT_FDCWD, os.fsencode(a), AT_FDCWD, os.fsencode(b), RENAME_EXCHANGE) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))


def read(path):
    with open(path) as f:
        return f.read()


def replace_if_unchanged(path, original, new, _before_swap=None):
    """Swap `new` in for `path` only if it still holds `original`.

    The swap is atomic, so the file it displaces is exactly the one that was
    there; that file is then checked. If a save landed after we read the file,
    it is swapped straight back. Returns "replaced", "kept" (their save restored),
    or the path of a recovery file holding a save that arrived mid-recovery.
    """
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".bindings.speakup.", dir=directory)
    with os.fdopen(fd, "w") as f:
        f.write(new)
    shutil.copymode(path, tmp)
    if _before_swap:
        _before_swap()                          # tests: simulate a save right here
    exchange(tmp, path)                         # path: new text; tmp: what was displaced
    displaced = read(tmp)
    if displaced == original:
        os.rename(tmp, f"{path}.bak.{int(time.time())}")   # the backup is the displaced file
        return "replaced"
    exchange(tmp, path)                         # a save arrived: put it back
    if read(tmp) == new:
        os.unlink(tmp)
        return "kept"
    recovered = f"{path}.speakup-recovered.{int(time.time())}"
    os.rename(tmp, recovered)                   # yet another save arrived meanwhile: keep it too
    return recovered


if __name__ == "__main__":
    path = sys.argv[1]
    original = open(path).read()
    try:
        new = remove_block(original)
    except ValueError:
        sys.exit(1)
    if new is None:
        sys.exit(2)
    try:
        result = replace_if_unchanged(path, original, new)
    except OSError as e:                        # no atomic exchange here: touch nothing
        print(f"Couldn't update {path} safely ({e}).", file=sys.stderr)
        sys.exit(1)
    if result == "replaced":
        sys.exit(0)
    if result != "kept":
        print(f"A save made during uninstall was kept in {result}.", file=sys.stderr)
    sys.exit(3)
