#!/usr/bin/env python3
"""Remove SpeakUp's marked block from a Hyprland bindings file.

Writes <file>.speakup-new and exits 0 only when exactly one complete block
exists. Exits 2 when there is no block, 1 when the markers are incomplete or
ambiguous (the file is then left alone).
"""
import sys

START, END = "-- >>> speakup", "-- <<< speakup"


def remove_block(text):
    """Return text without the block, None if there is none; raise ValueError if unsafe."""
    lines = text.split("\n")
    starts = [i for i, l in enumerate(lines) if l.strip() == START]
    ends = [i for i, l in enumerate(lines) if l.strip() == END]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or not 0 < ends[0] - starts[0] <= 5:
        raise ValueError("incomplete or ambiguous SpeakUp block")
    a, b = starts[0], ends[0]
    if a > 0 and lines[a - 1].strip() == "":
        a -= 1                                    # the blank line the installer added
    del lines[a:b + 1]
    return "\n".join(lines)


if __name__ == "__main__":
    path = sys.argv[1]
    try:
        out = remove_block(open(path).read())
    except ValueError:
        sys.exit(1)
    if out is None:
        sys.exit(2)
    with open(path + ".speakup-new", "w") as f:
        f.write(out)
