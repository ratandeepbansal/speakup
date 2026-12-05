> Renamed to **SpeakUp** during the build (repo `speakup`, plugin id `ratandeepbansal.speakup`, command `speakup`, units `speakup.socket`/`speakup.service`).

# omarchy-speak Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Package the working local reader as a public, installable Omarchy plugin that holds 0 MB while idle.
**Architecture:** systemd socket activation starts `speakd` on the first connection; it exits after 180 s idle. The QML overlay is the repo root (an Omarchy panel plugin). `install.sh` wires everything else.
**Tech Stack:** Python 3.12 + supertonic (ONNX), systemd user units, Quickshell QML, bash.
**Spec:** docs/superpowers/specs/2026-12-05-omarchy-speak-design.md

## Global Constraints
- Plugin id `ratandeepbansal.speak`; repo `ratandeepbansal/omarchy-speak`, public, MIT.
- Idle exit after 180 s with no command and no playback.
- Hotkey `SUPER + CTRL + SLASH`; never overwrite an existing binding.
- No network calls besides the one-time Hugging Face model download made by supertonic.

## Review Focus
- Socket connection arrives while the model is still loading → client waits (timeout ≥ 60 s), and the overlay shows loading at once.
- Idle timer fires mid-playback or while paused → must not exit (playing or paused counts as busy).
- Re-running install.sh → idempotent: no duplicate binding block, units re-enabled.
- Empty selection → "Select some text first" notice, and the daemon is still able to exit when idle.
- The key is already bound by the user → install prints instructions and skips adding the binding.

---

### Task 1: Daemon: socket activation + idle exit
**Files:** Create `daemon/speakd.py` (from ~/.local/share/speakd/speakd.py), `tests/test_daemon.py`
**Interfaces:** Produces `sentences(text) -> list[str]`, `Daemon.busy() -> bool`, `listen_socket() -> socket` (LISTEN_FDS fd 3, else bind).
- [ ] Tests: `sentences` splits on .!? and keeps every word (joined output contains every input word); `busy()` is True while status loading/speaking or paused.
- [ ] Implement: `listen_socket`; `srv.settimeout(15)` loop that exits when `not busy()` and idle ≥ 180 s; drop warm-up; config path `~/.config/omarchy-speak/config.toml`.
- [ ] Run pytest → PASS. Commit.

### Task 2: Client, units, installer
**Files:** `bin/speak`, `systemd/speakd.socket`, `systemd/speakd.service`, `install.sh`, `uninstall.sh`
- [ ] `speak` pushes `{"status":"loading"}` to the overlay before connecting, with a 90 s socket timeout.
- [ ] install.sh is idempotent and uses a marked block `# >>> omarchy-speak` … `# <<< omarchy-speak`.
- [ ] Verify: run install.sh twice → one block; `systemctl --user is-active speakd.socket` = active; speak works; after 180 s idle `speakd.service` is inactive. Commit.

### Task 3: Plugin, README, publish
**Files:** `manifest.json`, `Reader.qml`, `README.md`, `LICENSE`
- [ ] `omarchy plugin validate .` passes; remove local `rdb.speak` and the old resident service; install via `omarchy plugin add <url> --enable --yes`.
- [ ] `gh repo create ratandeepbansal/omarchy-speak --public --source . --push`. Commit.
