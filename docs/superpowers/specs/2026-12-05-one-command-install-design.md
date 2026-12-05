# SpeakUp 3: one-command install: design

## Intent
`omarchy plugin add https://github.com/ratandeepbansal/speakup.git --enable` is the whole install, so the store can drop the `manual-setup` label. Removing the plugin removes SpeakUp. It stays as light as v2 (0 MB when idle) and keeps every reviewed safety and privacy guarantee.

## Approaches
- **A. Self-contained plugin (picked).** The plugin runs everything from its own folder: uv builds the locked environment on first use, the client starts the reader on demand, and the shell registers the shortcut at runtime.
- B. Launch install.sh from the bar ("Finish setup"). Rejected: a setup step remains, so the label most likely stays.
- C. AUR package. Rejected: still two steps, through a different store.

## Design
- **Reader environment.** `daemon/speakup.py` carries inline script metadata (`requires-python ==3.12.*`, `supertonic==1.3.1`) with a uv script lockfile, `daemon/speakup.py.lock`, which records 102 hashes. It always runs as `uv run --frozen --script`, so uv installs only the locked set and refuses any hash mismatch (verified). The first run builds the environment (about a minute, plus the ~400 MB model download); later starts take about 0.25 s. `requirements.lock` and the per-user venv are removed.
- **Starting the reader.** No systemd units. The client (`bin/speakup`, run with system `python3 -I`) connects to `$XDG_RUNTIME_DIR/speakup.sock`. If nothing answers, it starts the reader detached and waits up to 90 s for the socket. The reader takes an exclusive `flock` on `$XDG_RUNTIME_DIR/speakup.lock`, so two quick presses can't start two readers; the second one exits. Idle exit after 180 s stays. "Is it running?" comes from the socket and lock, not systemctl.
- **Shortcut.** At shell start, the plugin runs `hyprctl eval` with `hl.bind("SUPER + CTRL + SLASH", hl.dsp.exec_cmd("python3 -I <plugin>/bin/speakup"), { description = "Read selection aloud" })`. It skips the bind when `hyprctl binds -j` shows that key already taken, so it never clashes with a user's own binding. Hyprland drops runtime binds when its config reloads, so the plugin re-applies the bind on Hyprland's `configreloaded` event. It unbinds when the plugin unloads. The key can be changed with `shortcut = "SUPER + ALT + R"` in `~/.config/speakup/config.toml`, or turned off with `shortcut = ""`.
- **Overlay controls.** Voice, speed, pause and stop run the plugin's own client by its absolute path.
- **Unchanged from v2.2.2:** the private runtime directory checks, the 0600 state file, selection-only reading with a 2 s limit and the size cap, stop-first, request caps and deadlines, bounded buffering, the stop/playback lock, the edge glow, and voice and speed memory.
- **Terminal command (optional).** The README shows how to link `<plugin>/bin/speakup` into `~/.local/bin`. Nothing is added automatically.
- **Removal.** `omarchy plugin remove io.github.ratandeepbansal.speakup` unbinds the key and removes the code. The README lists the two caches (uv environment, voice model) and the settings folder, for anyone who wants them gone too.
- **Moving from v2.** `tools/cleanup-v2.sh` removes the old systemd units, venv, `~/.local/bin/speakup` and the bindings block, reusing the reviewed, byte-safe `remove_block.py`. Until then, the runtime bind sees the old binding and skips itself, so the key never fires twice.

## Left to the builder
Exact log messages, README wording, and how the first-run wait is shown on the bar (it reuses "loading", with the text breathing).
