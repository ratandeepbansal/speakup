# Changelog

## 2.0.0

- **Privacy:** the shortcut reads only the selection. The clipboard is read only with `speakup --clipboard`.
- **Privacy:** state reaches the overlay through a private file (mode 0600), never through process arguments.
- **Limits:** requests are capped at 50,000 characters and 256 KB. The reader stays at most 3 chunks ahead of playback and generates nothing while paused. Stopping removes every temporary file, including one finished mid-cancel.
- **Install:** dependencies are locked to exact versions with hashes (`requirements.lock`, `--require-hashes`).
- **Uninstall:** the shortcut is removed only when exactly one intact marked block exists. Otherwise the file is left alone.
- **New:** an edge glow travels around the reading bar (`glow = false` keeps it still).
- **Fix:** the bar shows your saved voice and speed while the model loads.

## 1.0.0

- First release.
