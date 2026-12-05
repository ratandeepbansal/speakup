#!/usr/bin/env bash
# Removes the SpeakUp reader. The overlay itself: omarchy plugin remove io.github.ratandeepbansal.speakup
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BINDINGS="$HOME/.config/hypr/bindings.lua"

systemctl --user disable --now speakup.socket 2>/dev/null || true
systemctl --user stop speakup.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/speakup.socket" "$HOME/.config/systemd/user/speakup.service" "$HOME/.local/bin/speakup"
systemctl --user daemon-reload
rm -rf "$HOME/.local/share/speakup"
if [[ -n ${XDG_RUNTIME_DIR:-} ]]; then rm -f "$XDG_RUNTIME_DIR/speakup-state.json"; fi

# Remove the shortcut only when exactly one intact, unedited block exists.
if [[ -f $BINDINGS ]]; then
  rc=0; python3 "$HERE/tools/remove_block.py" "$BINDINGS" || rc=$?
  case $rc in
    0) hyprctl reload >/dev/null 2>&1 || true
       echo "Removed the Super + Ctrl + / shortcut (backup kept next to $BINDINGS)." ;;
    1) echo "The SpeakUp block in $BINDINGS was edited or is incomplete, so it was left alone."
       echo "Remove the lines between '-- >>> speakup' and '-- <<< speakup' yourself." ;;
    3) echo "$BINDINGS changed while uninstalling, so it was left alone. Run this again." ;;
  esac
fi

a=""
[[ -t 0 ]] && read -r -p "Also delete the downloaded voice model (~400 MB, ~/.cache/supertonic3)? [y/N] " a
if [[ $a == [yY]* ]]; then rm -rf "$HOME/.cache/supertonic3"; fi
echo "SpeakUp removed. Settings stay in ~/.config/speakup."
