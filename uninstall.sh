#!/usr/bin/env bash
# Removes the SpeakUp reader. The overlay itself: omarchy plugin remove io.github.ratandeepbansal.speakup
set -euo pipefail
BINDINGS="$HOME/.config/hypr/bindings.lua"

systemctl --user disable --now speakup.socket 2>/dev/null || true
systemctl --user stop speakup.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/speakup.socket" "$HOME/.config/systemd/user/speakup.service" "$HOME/.local/bin/speakup"
systemctl --user daemon-reload
rm -rf "$HOME/.local/share/speakup"

if grep -qF -e '-- >>> speakup' "$BINDINGS" 2>/dev/null; then
  cp "$BINDINGS" "$BINDINGS.bak.$(date +%s)"
  sed -i '/^$/N;/\n-- >>> speakup/{s/^\n//};/-- >>> speakup/,/-- <<< speakup/d' "$BINDINGS"
  hyprctl reload >/dev/null || true
fi

read -r -p "Also delete the downloaded voice model (~400 MB, ~/.cache/supertonic3)? [y/N] " a
[[ $a == [yY]* ]] && rm -rf "$HOME/.cache/supertonic3"
echo "SpeakUp removed. Settings stay in ~/.config/speakup."
