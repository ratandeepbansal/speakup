#!/usr/bin/env python3
"""Remove SpeakUp's marked block from a Hyprland bindings file.

Prints what happened, with where each version of the file now is. Exit codes:
0 removed; 1 left alone (block edited or incomplete, or no atomic swap);
2 no block; 3 a concurrent save was put back; 4 the shortcut was removed but a
displaced file couldn't be restored or checked; it is kept at the printed path.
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
    """Raw bytes: comparisons never depend on the file decoding cleanly."""
    with open(path, "rb") as f:
        return f.read()


class Outcome:
    """What happened to the bindings file, in words the user can act on."""
    def __init__(self, code, message, kept_at=None):
        self.code, self.message, self.kept_at = code, message, kept_at


def keep_visible(hidden, path):
    """Give a displaced file a visible name next to the bindings; return where it is."""
    visible = f"{path}.speakup-recovered.{int(time.time())}"
    try:
        os.rename(hidden, visible)
        return visible
    except OSError:
        return hidden                           # couldn't rename: report the hidden path itself


def replace_if_unchanged(path, original, new, _before_swap=None):
    """`original` and `new` are bytes; see _replace for the guarantees."""
    return _replace(path, original, new, _before_swap)


def _replace(path, original, new, _before_swap):
    """Swap `new` in for `path` only if it still holds `original`.

    The swap is atomic, so the file it displaces is exactly the one that was
    there, and that file is what gets checked. Every outcome after the swap,
    including a failed rollback, is reported with where each version now is.
    """
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".bindings.speakup.", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(new)
        shutil.copymode(path, tmp)
        if _before_swap:
            _before_swap()                      # tests: simulate a save right here
        exchange(tmp, path)                     # path: new text; tmp: what was displaced
    except BaseException:
        os.unlink(tmp)                          # nothing was swapped: the file is untouched
        raise

    try:
        displaced = read(tmp)
    except Exception as e:
        where = keep_visible(tmp, path)
        return Outcome(4, f"Removed the shortcut, but couldn't check the previous {path} ({e}). "
                          f"It is kept at {where}.", where)

    if displaced == original:
        backup = f"{path}.bak.{int(time.time())}"
        try:
            os.rename(tmp, backup)
        except Exception:
            backup = tmp
        return Outcome(0, f"Removed the shortcut. The previous file is kept at {backup}.", backup)

    # A save landed after we read the file: swap it back into place.
    try:
        exchange(tmp, path)
    except Exception as e:
        where = keep_visible(tmp, path)
        return Outcome(4, f"A save made during uninstall was displaced and couldn't be put back ({e}). "
                          f"{path} now has the SpeakUp shortcut removed from the older text; "
                          f"your save is kept at {where}. Copy any edits you need from it.", where)
    try:
        back = read(tmp)
    except Exception:
        back = None
    if back == new:
        os.unlink(tmp)
        return Outcome(3, f"{path} changed during uninstall. Your save is back in place and the "
                          f"shortcut was left in it. Run uninstall again to remove it.")
    where = keep_visible(tmp, path)
    return Outcome(3, f"{path} changed during uninstall. Your save is back in place; another save "
                      f"that arrived meanwhile is kept at {where}.", where)


if __name__ == "__main__":
    path = sys.argv[1]
    original = read(path)
    try:
        new = remove_block(original.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        print(f"The SpeakUp block in {path} was edited or is incomplete, so the file was left alone. "
              "Remove the lines between '-- >>> speakup' and '-- <<< speakup' yourself.")
        sys.exit(1)
    if new is None:
        sys.exit(2)
    try:
        outcome = replace_if_unchanged(path, original, new.encode("utf-8"))
    except OSError as e:                        # the swap itself failed: nothing changed
        print(f"Couldn't update {path} safely ({e}), so it was left alone.")
        sys.exit(1)
    print(outcome.message)
    sys.exit(outcome.code)
