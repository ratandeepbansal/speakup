# SpeakUp 3: One-Command Install Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `omarchy plugin add <url> --enable` is the whole install: the reader, the voice environment and the shortcut all come from the plugin folder.
**Architecture:** The reader runs via `uv run --frozen --script` against a hash-locked script lockfile. The client starts it on demand (flock-guarded) instead of systemd. The QML plugin registers the shortcut at runtime through `hyprctl eval` and re-applies it after Hyprland config reloads.
**Tech Stack:** Python 3.12 (uv script metadata + lock), Quickshell QML (Process, Hyprland events), Hyprland Lua `hl.bind`.
**Spec:** docs/superpowers/specs/2026-12-05-one-command-install-design.md

## Global Constraints
- Reader always runs as `uv run --frozen --script <plugin>/daemon/speakup.py`, with `requires-python = "==3.12.*"` and `dependencies = ["supertonic==1.3.1"]`.
- No systemd units, no install.sh, no automatic writes to `bindings.lua`.
- Default key `SUPER + CTRL + SLASH`, description `Read selection aloud`. Config key `shortcut` (`""` disables).
- Keep every v2.2.2 guarantee: private runtime dir checks, 0600 state, selection-only reading with a 2 s limit and a 200 KB cap, stop-first, request caps and deadlines, AHEAD=3, the stop/playback lock.
- Plugin id stays `io.github.ratandeepbansal.speakup`. Version 3.0.0.

## Review Focus
- Two presses in quick succession while cold → exactly one reader process (flock); the second client still gets a reply.
- The key is already bound (the v2 block or the user's own) → the runtime bind is skipped and the key fires once.
- Hyprland `configreloaded` → the binding is back within a second.
- `uv` missing or the first build fails → a notification says what's missing, and the bar doesn't stay on "loading" forever.
- The plugin is disabled or removed → the runtime binding is unbound.

---

### Task 1: Reader runs from the plugin via uv
**Files:** Modify `daemon/speakup.py` (inline metadata header, flock), create `daemon/speakup.py.lock`; delete `requirements.in`, `requirements.lock`, `systemd/`, `install.sh`. Test `tests/test_daemon.py`.
**Interfaces:** Produces `acquire_single_instance(run_dir: Path) -> int | None` (fd, or None when another reader holds `speakup.lock`).
- [ ] Test `test_second_instance_is_refused`: the first call returns an fd, the second returns None, and after closing the first fd a new call succeeds.
- [ ] Implement with `fcntl.flock(LOCK_EX | LOCK_NB)` on `run_dir/"speakup.lock"`, opened 0600. `__main__` exits 0 when None.
- [ ] Generate the lock: `uv lock --script daemon/speakup.py`. Verify `uv run --frozen --script daemon/speakup.py` starts and binds the socket.
- [ ] Run pytest → PASS. Commit.

### Task 2: Client starts the reader on demand
**Files:** Modify `bin/speakup`. Test `tests/test_cli.py`.
**Interfaces:** Consumes Task 1. Produces `reader_up(sock: Path) -> bool` and `start_reader(plugin_dir: Path) -> None`. `PLUGIN_DIR = Path(__file__).resolve().parents[1]`. `private_run` is imported from `PLUGIN_DIR/"daemon"`.
- [ ] Tests: `reader_up` is False for a missing path and for a stale socket file with no listener, and True for a listening socket. `cold()` is replaced by `not reader_up()`.
- [ ] Implement `start_reader`: `Popen(["uv","run","--frozen","--script",str(PLUGIN_DIR/"daemon/speakup.py")], start_new_session=True, stdio→DEVNULL)`, then poll `reader_up` for up to 90 s. If `uv` is missing → notify "SpeakUp needs uv (pacman -S uv)" and exit 1.
- [ ] Run pytest → PASS. Commit.

### Task 3: Runtime shortcut in the plugin
**Files:** Modify `Reader.qml`.
**Interfaces:** Consumes `bin/speakup` by absolute path.
- [ ] Implement `applyShortcut()`: read `shortcut` from the config (FileView on `~/.config/speakup/config.toml`, default `SUPER + CTRL + SLASH`). Run `hyprctl binds -j`; skip if the modmask and key are taken by a bind whose description isn't ours. Otherwise run `hyprctl eval 'hl.bind("<keys>", hl.dsp.exec_cmd("python3 -I <plugin>/bin/speakup"), { description = "Read selection aloud" })'`. Keys are validated against `^[A-Z_ +0-9a-z]+$` before interpolation.
- [ ] Re-apply on `Hyprland.rawEvent` with name `configreloaded`; on `Component.onDestruction` run `hl.unbind`.
- [ ] Verify: after `omarchy restart shell`, `hyprctl binds -j` shows the bind (when no v2 block exists); `hyprctl reload` → still present; disabling the plugin → gone.
- [ ] Overlay buttons call `python3 -I <plugin>/bin/speakup` by absolute path. Commit.

### Task 4: Cleanup script, docs, release
**Files:** Create `tools/cleanup-v2.sh`; modify `README.md`, `CHANGELOG.md`, `manifest.json` (3.0.0); remove `uninstall.sh` (its block logic moves into the cleanup script).
- [ ] cleanup-v2.sh: disables and removes the speakup.socket/service units, `~/.local/share/speakup`, `~/.local/bin/speakup`, and the bindings block via `tools/remove_block.py`, relaying its message.
- [ ] Verify on this machine: run the cleanup, re-add the plugin from GitHub with `omarchy plugin add … --enable` only, press the key → reads. Idle exit after 180 s → no process.
- [ ] Commit, push, open the store's "Verify and publish a newer upstream commit" form with the HEAD SHA.
