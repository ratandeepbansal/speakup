#!/usr/bin/env bash
# Removes what SpeakUp 1.x and 2.x installed outside the plugin folder.
# SpeakUp 3 runs entirely from the plugin, so none of this is needed any more.
# Keeps your settings and the voice model; SpeakUp 3 reuses the model only if it matches daemon/model.sha256.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BINDINGS="$HOME/.config/hypr/bindings.lua"

# Each unit, the command and the data folder are removed only if they are exactly what a
# released SpeakUp installed (checked against legacy-v2.sha256); anything else is left alone.
python3 -I "$HERE/cleanup_v2.py"

# Remove the old shortcut block only when exactly one intact, unedited block exists.
# The helper prints what happened and where every version of the file is.
# Reloading Hyprland lets the plugin add its own runtime shortcut in its place.
if [[ -f $BINDINGS ]]; then
  rc=0; python3 "$HERE/remove_block.py" "$BINDINGS" || rc=$?
  if [[ $rc == 0 || $rc == 4 ]]; then hyprctl reload >/dev/null 2>&1 || true; fi
fi
echo "Done. Anything reported as left alone was not touched."
