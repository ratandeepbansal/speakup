#!/usr/bin/env bash
# Removes what SpeakUp 1.x and 2.x installed outside the plugin folder.
# SpeakUp 3 runs entirely from the plugin, so none of this is needed any more.
# Keeps the voice model (~/.cache/supertonic3) and your settings, which SpeakUp 3 reuses.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BINDINGS="$HOME/.config/hypr/bindings.lua"

systemctl --user disable --now speakup.socket 2>/dev/null || true
systemctl --user stop speakup.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/speakup.socket" "$HOME/.config/systemd/user/speakup.service" "$HOME/.local/bin/speakup"
systemctl --user daemon-reload 2>/dev/null || true
rm -rf "$HOME/.local/share/speakup"

# Remove the old shortcut block only when exactly one intact, unedited block exists.
# The helper prints what happened and where every version of the file is.
# Reloading Hyprland lets the plugin add its own runtime shortcut in its place.
if [[ -f $BINDINGS ]]; then
  rc=0; python3 "$HERE/remove_block.py" "$BINDINGS" || rc=$?
  if [[ $rc == 0 || $rc == 4 ]]; then hyprctl reload >/dev/null 2>&1 || true; fi
fi
echo "Old SpeakUp setup removed. The plugin now provides the reader and the shortcut."
