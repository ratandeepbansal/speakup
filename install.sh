#!/usr/bin/env bash
# Installs the SpeakUp reader. Safe to run again.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA="$HOME/.local/share/speakup"
UNITS="$HOME/.config/systemd/user"
BINDINGS="$HOME/.config/hypr/bindings.lua"
KEY="SUPER + CTRL + SLASH"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
# Ask before changing user config. --yes answers yes; no terminal means no.
ask() {
  [[ ${ASSUME_YES:-0} == 1 ]] && return 0
  [[ -t 0 ]] || return 1
  read -r -p "$1 [Y/n] " a; [[ -z $a || $a == [yY]* ]]
}
[[ ${1:-} == "--yes" || ${1:-} == "-y" ]] && ASSUME_YES=1

[[ $(uname -m) == x86_64 ]] || { echo "SpeakUp's locked dependencies are built for x86_64 only." >&2; exit 1; }

for cmd in uv wl-paste pw-play omarchy-shell python3; do
  command -v "$cmd" >/dev/null || { echo "Missing '$cmd'. Install it and run this again." >&2; exit 1; }
done

say "Setting up the reader in $DATA"
mkdir -p "$DATA" "$UNITS" "$HOME/.local/bin"
# Always build a fresh environment from the locked, hash-checked set, then swap it
# in, so nothing from an earlier install is reused.
systemctl --user stop speakup.service 2>/dev/null || true
rm -rf "$DATA/venv.new"
uv venv -q -p 3.12 "$DATA/venv.new"
VIRTUAL_ENV="$DATA/venv.new" uv pip install -q --require-hashes --reinstall -r "$HERE/requirements.lock"
rm -rf "$DATA/venv"
mv "$DATA/venv.new" "$DATA/venv"
install -m 644 "$HERE/daemon/speakup.py" "$HERE/daemon/private_run.py" "$DATA/"
install -m 755 "$HERE/bin/speakup" "$HOME/.local/bin/speakup"

say "Installing the on-demand service"
install -m 644 "$HERE/systemd/speakup.socket" "$HERE/systemd/speakup.service" "$UNITS/"
systemctl --user daemon-reload
systemctl --user stop speakup.service 2>/dev/null || true
systemctl --user enable --now speakup.socket

say "Adding the shortcut"
if grep -qF -e '-- >>> speakup' "$BINDINGS" 2>/dev/null; then
  echo "Shortcut already set up."
elif omarchy menu keybindings --print 2>/dev/null | grep -q '^SUPER CTRL + SLASH '; then
  echo "Super + Ctrl + / is already used. Add your own binding to $BINDINGS, for example:"
  echo "  o.bind(\"SUPER + ALT + R\", \"Read selection aloud\", \"speakup\")"
elif ! ask "Add the Super + Ctrl + / shortcut to $BINDINGS? (a backup is made first)"; then
  echo "Skipped. To add it yourself, put this in $BINDINGS:"
  echo "  o.bind(\"$KEY\", \"Read selection aloud\", \"$HOME/.local/bin/speakup\")"
else
  cp "$BINDINGS" "$BINDINGS.bak.$(date +%s)"
  cat >> "$BINDINGS" <<LUA

-- >>> speakup
o.bind("$KEY", "Read selection aloud", "$HOME/.local/bin/speakup")
-- <<< speakup
LUA
  hyprctl reload >/dev/null && hyprctl configerrors
fi

say "Turning on the overlay"
PLUGIN_ID="$(jq -r .id "$HERE/manifest.json")"
omarchy plugin enable "$PLUGIN_ID" >/dev/null 2>&1 || true
omarchy restart shell >/dev/null 2>&1 || true

say "Done. Select text anywhere and press Super + Ctrl + /"
echo "The voice model (~400 MB) downloads the first time you use it."
