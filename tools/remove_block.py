#!/usr/bin/env python3
"""Remove SpeakUp's marked block from a Hyprland bindings file.

Exit codes: 0 removed (a .bak copy is kept), 2 no block, 1 block missing a
marker, ambiguous, or edited by the user (file left alone), 3 the file changed
while we worked (left alone).
"""
import os, re, shutil, sys, tempfile, time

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


def replace_if_unchanged(path, original, new):
    """Write `new` over `path` only if it still holds `original`. Returns False if it moved on."""
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".bindings.speakup.", dir=directory)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(new)
        shutil.copymode(path, tmp)
        with open(path) as f:
            if f.read() != original:              # someone saved meanwhile: keep their edit
                os.unlink(tmp)
                return False
        shutil.copy2(path, f"{path}.bak.{int(time.time())}")
        os.replace(tmp, path)
        return True
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


if __name__ == "__main__":
    path = sys.argv[1]
    original = open(path).read()
    try:
        new = remove_block(original)
    except ValueError:
        sys.exit(1)
    if new is None:
        sys.exit(2)
    sys.exit(0 if replace_if_unchanged(path, original, new) else 3)
