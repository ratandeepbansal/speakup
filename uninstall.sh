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
rm -f "${XDG_RUNTIME_DIR:-/tmp}/speakup-state.json"

# Remove the shortcut only when exactly one complete marked block exists.
if [[ -f $BINDINGS ]]; then
  if python3 "$HERE/tools/remove_block.py" "$BINDINGS"
  then
    cp "$BINDINGS" "$BINDINGS.bak.$(date +%s)"
    mv "$BINDINGS.speakup-new" "$BINDINGS"
    hyprctl reload >/dev/null 2>&1 || true
    echo "Removed the Super + Ctrl + / shortcut."
  elif [[ $? == 1 ]]; then
    echo "The SpeakUp block in $BINDINGS looks edited, so it was left alone."
    echo "Remove the lines between '-- >>> speakup' and '-- <<< speakup' yourself."
  fi
fi

a=""
[[ -t 0 ]] && read -r -p "Also delete the downloaded voice model (~400 MB, ~/.cache/supertonic3)? [y/N] " a
if [[ $a == [yY]* ]]; then rm -rf "$HOME/.cache/supertonic3"; fi
echo "SpeakUp removed. Settings stay in ~/.config/speakup."
