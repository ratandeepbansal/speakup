> Renamed to **SpeakUp** during the build (repo `speakup`, plugin id `ratandeepbansal.speakup`, command `speakup`, units `speakup.socket`/`speakup.service`).

# omarchy-speak: design

## Intent
Select text anywhere on Omarchy, press Super + Ctrl + / and hear it read aloud by an on-device Supertonic voice, with a now-reading bar that lights words as they're spoken. It's shared publicly as an Omarchy plugin. It must stay light: nothing held in memory while it isn't being used.

## Goals
- 0 MB when idle. The first press after a break waits about 5 s; presses within 3 minutes of the last reading start in about 1.6 s.
- Anyone can install it with `omarchy plugin add <url>` followed by `install.sh`.
- Behaviour stays as it is today: toggle, voices F1–M5, speed, pause, word highlight, scrolling 3-line window.

## Non-goals and anti-goals
- No cloud TTS and no telemetry.
- The installer never changes the user's files beyond the ones it adds itself, plus one marked block in bindings.lua that can be removed.
- No Superwhisper dependency, and no clash with Right Super.

## Approaches (measured on this machine at load average 13)
- **A. Socket-activated, quits after 3 minutes idle (picked).** Idle 0 MB; first press 4.8 s (longer with a cold disk cache).
- B. Process stays, model is dropped after idle. Idle 71 MB, first press 5.2 s. Rejected: it's heavier than A and no faster.
- C. Always resident, as now. Idle about 500 MB, first press 1.6–3 s. Rejected by the user.

## Design
- **systemd:** `speakd.socket` (ListenStream=%t/speakd.sock) with `speakd.service`, which is not enabled on its own. The daemon takes over the socket fd from systemd via LISTEN_FDS and falls back to binding it itself.
- **Daemon idle exit:** after 180 s with no command and no playback, the daemon tells the overlay `status: idle` and exits. The startup warm-up synthesis is dropped, because cold-start latency now counts.
- **While loading:** the client sends right away; systemd queues the connection while the model loads. The client first tells the overlay "loading" directly, so the bar appears at once with the text breathing.
- **Repo layout:** the plugin files sit at the repo root, since `omarchy plugin add` clones the repo as the plugin: `manifest.json`, `Reader.qml`, `daemon/speakd.py`, `bin/speak`, `systemd/`, `install.sh`, `uninstall.sh`, `README.md`, `LICENSE` (MIT). The plugin id becomes `ratandeepbansal.speak` (author-prefixed, like other community plugins).
- **install.sh:** checks for `uv`, `wl-paste` and `pw-play`; creates a venv in `~/.local/share/omarchy-speak/venv` with `supertonic`; puts `speak` in `~/.local/bin`; installs and enables the socket units; appends the binding block to bindings.lua, unless that key is already bound, in which case it prints how to bind it instead; runs `hyprctl reload`; restarts the shell. The model (about 400 MB) downloads on the first read.
- **Local migration:** the current `rdb.speak` plugin and resident `speakd.service` on this machine are replaced by the published version, so there's one copy.

## Left to the builder
README wording, whether the uninstall script also removes the model cache (it will ask), and exact log messages.
