# Changelog

## 3.5.0

A livelier orb that costs less to draw.

- **A fluid inside the orb.** The accent disc is replaced by a moving surface in your theme's accent colour and its two neighbouring hues. Loudness over a phrase brightens and speeds it; each syllable swells it. It is one small shader (`shaders/fluid.frag`, shipped compiled as `fluid.frag.qsb`; a test rebuilds it and checks the bytes match). If it can't load, the old disc is shown.
- **The orb moves.** It springs open, sways while the first sentence is being voiced, hops as each sentence starts, and sinks a little while paused. These follow the shell's animation setting, so they go when animations are off.
- **The orb sits at the top of the screen**, just under the bar. The reading bar stays near the bottom; Shrink and Expand glide between the two. The "Select some text first" hint now shows under the orb.
- **About half the drawing cost in the orb.** The travelling light used to be repainted and blurred again on every frame. For the orb it is now painted once and turned. Measured in a test shell running only the reader, speaking in the orb: about 5 to 7% of one core, against about 10.6% before.
- **Fixed: the resume triangle.** The orb showed nothing in its centre while paused; it now shows the triangle.

## 3.4.0

A quicker first word, and a lighter voice model. Times are from the key press to the first word on a 12-core laptop, against 3.3.0.

- **Faster start after a break: about 2.3 s instead of about 3.6 s.** Checking the voice model's 400 MB against its hashes took over a second on every start. The reader now records each verified file's device, inode, size, modification and change time in `~/.cache/speakup/verified.json`, and hashes again only when a pinned hash or any of those has changed. This is the check a reload already made within one run, kept between runs. The first start after updating still hashes once.
- **An int8 voice model.** The part of the model that runs on every step (the vector estimator) is converted once to 8-bit weights: 65 MB instead of 256 MB, about 180 MB less in process monitors while reading, and about 15% less time per sentence. It's made on your machine from the verified original (about 5 seconds, once), kept in `~/.cache/speakup/int8` and checked against pinned hashes in `daemon/int8.sha256`; if it can't be made or doesn't match, full precision is used as before. The part that produces the sound (the vocoder) is not converted, because it doesn't survive it. `int8 = false` in `config.toml` turns it off. This adds the `onnx` package to the locked environment, so the first read after updating rebuilds it.
- **Long opening sentences start sooner.** A first sentence over 60 characters is cut at a comma, semicolon or colon within its first 15 to 60 characters, so its opening words play while the rest is voiced: about 0.3 s sooner. Before, only sentences over 90 characters were cut, and later. Sentences are never cut between words.
- **3 CPU threads by default instead of 4.** With the int8 model that's the same speed for about a fifth less CPU. Your `config.toml` already has a `threads` line, so an existing setup keeps its 4 until you change it.

## 3.3.0

Lighter while the machine is busy, for example during a large build. Measured on a 16 GB laptop with an Android build running, reading the same text as 3.2.0.

- **About 70 MB of private memory while reading, down from about 480 MB.** The voice model's weights are now used straight from the disk cache (memory-mapped) instead of being copied into the reader. Process monitors still show about 480 MB in total, but the system can drop the model's part at once without swapping. On the first read after updating, SpeakUp makes a converted copy in `~/.cache/speakup/mapped` (about 400 MB of disk). It's checked against pinned hashes in `daemon/mapped.sha256`; if it can't be made or doesn't match, the original files are used as before.
- **Half the CPU time.** The voice's threads sleep while they wait instead of spinning.
- **Out of the compositor's way.** The shortcut used to start the reader inside Hyprland's own control group, which Omarchy never swaps and gives five times the CPU share of apps. It now starts in `app.slice`, like any other app. Without a usable `systemd-run` it starts as before.
- **Lets go sooner when memory is short.** With less than a fifth of RAM available, the model is released within about 10 seconds of the last read instead of after a minute.

## 3.2.0

- **Much lighter between reads.** After 1 quiet minute the reader lets go of the voice model and hands the memory back to the system: about 75 MB instead of about 500 MB. The next read loads it again in about a second (about 1.2 s to the first word). The reader still quits after 3 quiet minutes. Before reloading, the model files are hashed again unless every file's device, inode, size and modification time are unchanged since they were last verified.
- **Fewer CPU threads.** The voice runs on 4 threads by default, as fast as before on a 12-core laptop with far less CPU load. Set `threads` (1–16) in `config.toml` to change it.
- **Orb view.** Shrink the bar into a small glowing orb at the bottom of the screen, with no text. The light travels around it once per sentence and an accent disc inside swells with the voice. Hover for small controls (voice, speed, Stop, Expand); click the orb to pause or resume; scroll on it for speed. With nothing selected, the orb shakes and shows a short hint above it.
- **Every word at high speeds.** Above 1.4× the voice model starts to swallow words. Faster speeds are now voiced at 1.4× and the audio is sped up afterwards with ffmpeg (part of Omarchy) without changing pitch, so nothing is skipped. If ffmpeg is missing, SpeakUp voices at full speed as before.
- **Steady memory across reloads.** The reader keeps glibc to two memory pools, so releasing and reloading the model no longer leaves 20–40 MB more behind each time.
- **The view is remembered.** `view = "bar"` or `"orb"` in `config.toml`, and every read opens the way the last one was left. `speakup view orb|bar|toggle` switches it from the command line, without starting the reader.

## 3.1.6

- **Reading text with symbols:** characters the voice can't pronounce, such as icon-font glyphs copied from web pages and apps, the image placeholder `￼` (U+FFFC) and box-drawing lines like `│`, are now skipped instead of stopping the whole read with "SpeakUp stopped reading". Letters with accents and other scripts are kept.

## 3.1.5

- **Upgrade cleanup, the reader's cache folder:** entries in the old data folder's `__pycache__` are no longer accepted by name. Each must be a regular file, not a folder, link, pipe or device, of bounded size, with a compiled-Python header that matches the verified reader source. Anything else leaves the folder untouched.

## 3.1.4

- **Upgrade cleanup, nothing in the old environment is trusted:** the cleanup now carries its own list of every file SpeakUp 2.x's installer created (`tools/legacy-v2-venv.sha256`, generated from the released lockfile), and each file must match it byte for byte, ignoring only the folder's location. `RECORD` files no longer vouch for anything; they're checked like every other file. Only regular files are read, without following links or waiting, so a pipe or device can't stall the cleanup. Compiled `.pyc` files must belong to a verified source file. Anything else means the folder is moved aside, not deleted.

## 3.1.3

- **Upgrade cleanup, package provenance:** only the packages a released SpeakUp installed are trusted: the exact name and version from every 1.x/2.x `requirements.lock`, now listed in `tools/legacy-v2-packages.txt`. A package you added, or a different version of a known one, vouches for nothing, even if its own hashes are consistent. Its files count as unverified, so the old folder is moved aside instead of deleted.

## 3.1.2

- **Upgrade cleanup, nested files:** every file inside the old environment must now be accounted for before anything is deleted. Package files must be listed in their package's `RECORD` with a matching SHA-256, compiled `.pyc` files must sit next to a verified source file, and only the files `uv venv` generates are accepted by name. If anything else is there, such as a file you added under `lib` or `share`, nothing is deleted: the old folder is moved aside to `~/.local/share/speakup.moved-aside.<time>`, and the cleanup says so.

## 3.1.1

- **A calmer glow in your theme's colours.** The border is drawn in the theme's `muted` colour as a track, and a short light in the theme's `accent` travels along it once per sentence. The extra-bright head is gone, and the tail is about a fifth of the border.
- The halo is thinner and much fainter (about a third of its old strength) and no longer grows in size. It follows the voice phrase by phrase instead of pulsing on every syllable. The loading comet is slower (3.2 s a lap) and dimmer.

## 3.1.0

- **The glow follows the voice.** While speaking, the light travels the border once per sentence, starting at top centre and running clockwise, so its position shows how far through the sentence you are. It moves at an even pace along the edge, even on the wide card. The halo swells and settles with the voice's actual loudness, which the reader measures 30 times a second from each sentence's audio. It rises quickly and falls slowly, so it pulses with speech instead of flickering.
- **Loading** shows a slow comet, one lap every 2.4 s. **Paused** freezes the light where it is and lets the halo sink to a slowly breathing ember.
- The light now has a direction: a bright head, a long trailing tail and only a short glow ahead. `glow = false` still keeps it still.

## 3.0.8

- **Stalled starts:** when the client gives up waiting, it now stops the uv process it started and everything under it (SIGTERM, then SIGKILL), instead of leaving it running. The reader also has its own 900 s startup watchdog: if it can't verify, download or load the model in time, it exits and releases the single-instance lock, so a stalled reader can't block later starts.

## 3.0.7

- **Upgrade cleanup, reader folder:** `~/.local/share/speakup` is deleted only once no legacy unit can still use it. Both unit files must be gone, and after the reload systemd must report that neither `speakup.socket` nor `speakup.service` is loaded from any path, has drop-ins, or is running. A unit that was preserved, couldn't be disabled or stopped, or couldn't be queried keeps the folder.

## 3.0.6

- **Last words no longer clipped:** at faster speeds, Supertonic's predicted length was too short and the end of each sentence was cut off. Every sentence now gets 0.5 s of extra time, so the final word is spoken in full.

## 3.0.5

- **Upgrade cleanup, systemd status:** if the systemd query fails (non-zero exit, or `FragmentPath`, `DropInPaths` or `ActiveState` missing), the unit is left alone instead of being treated as unloaded. After stopping a unit, the cleanup checks the exit status and asks systemd again; unless the unit is confirmed inactive, its file stays. The old data folder is kept whenever `speakup.service` can't be confirmed inactive.

## 3.0.4

- **Upgrade cleanup, data folder:** the folder is removed only if the old reader script `speakup.py` is present and matches a released version. Each environment must look like the one SpeakUp created: only the top-level entries `uv venv` makes, with Supertonic installed. `__pycache__` may hold only SpeakUp's compiled files. Anything else keeps the folder.
- **Upgrade cleanup, units:** before stopping a unit, the cleanup asks systemd where it actually loads it from (`FragmentPath`) and whether drop-ins apply (`DropInPaths`). It stops and removes the unit only when systemd uses exactly the matched file with no drop-ins.

## 3.0.3

- **Model integrity:** before loading, the reader checks every model file it uses (ONNX models, configs, voices) against `daemon/model.sha256`, which is pinned to the Hugging Face revision Supertonic 1.3.1 downloads. An existing `~/.cache/supertonic3` is reused only if every file matches. Otherwise the reader downloads that revision into `~/.cache/speakup/model`, checks it again, and refuses to load anything that still doesn't match. This adds about a second to a cold start.
- **Upgrade cleanup:** `tools/cleanup-v2.sh` stops and removes each old unit, the old command and the old data folder only if they match a released SpeakUp version (`tools/legacy-v2.sha256`). Replacement units, symlinks and folders holding anything SpeakUp didn't install are left alone and reported.
- **Reading errors:** if rendering or writing a sentence fails, playback stops, the bar returns to idle, the reader is no longer busy, and a notification says why. A half-written audio file is deleted.

## 3.0.2

- **Shortcut:** when every binding on the key combination is SpeakUp's own (checked under the lock), applying the shortcut clears them before binding, so disabled handles from earlier shell restarts don't pile up. A combination that holds anyone else's binding is still left untouched.

## 3.0.1

- **Shortcut removal:** disabling or removing the plugin now disables only SpeakUp's own binding handle in Hyprland, never the key combination. If another binding has taken over the same keys since, it stays bound and working. The client's `shortcut remove` works the same way.

## 3.0.0

- **One-command install:** `omarchy plugin add … --enable` is the whole setup. There's no installer, systemd service, `~/.local/bin` command or `bindings.lua` edit any more.
- **Reader:** runs from the plugin folder with `uv run --frozen --script`, against the hash-locked `daemon/speakup.py.lock`. Pressing the shortcut starts it, and a lock file makes sure only one runs. It still quits after 3 idle minutes.
- **Shortcut:** added to Hyprland at runtime by the plugin, re-added after config reloads, and removed when the plugin is disabled or removed. A combination that's already bound is left alone. Set `shortcut` in `config.toml` to change it, or `""` to turn it off.
- **Upgrading from 2.x:** `tools/cleanup-v2.sh` removes the old service, command and shortcut block (with the same byte-safe checks the uninstaller used).
- **Removed:** `install.sh`, `uninstall.sh`, `requirements.in`, `requirements.lock` and `systemd/`.

## 2.2.2

- **Uninstall:** displaced and restored versions of the bindings are compared as raw bytes, so a save that isn't valid UTF-8 can't crash the helper after the swap. Any unexpected error after the swap goes through the recovery path and reports where the save is. A bindings file that can't be decoded is left alone before anything is touched.

## 2.2.1

- **Uninstall:** every outcome after the swap is reported with where each version of the file now is. If putting a concurrent save back fails, the displaced file gets a visible name (`bindings.lua.speakup-recovered.<time>`). The message then says that the shortcut was removed, what the active file holds, and where the save is (exit code 4). The helper prints its own messages, so the uninstaller can't misreport the outcome.

## 2.2.0

- **Shortcut:** while reading, the shortcut stops at once without reading the selection. The selection read has a 2-second limit as well as its size cap.
- **Uninstall:** the new bindings file is swapped in atomically (`renameat2` `RENAME_EXCHANGE`). The displaced file is checked and kept as the backup. A save made in the meantime is swapped straight back, and one that raced the recovery is kept as a recovery file. Where atomic exchange isn't available, the file is left alone.

## 2.1.0

- **Install:** every install builds a fresh environment from the hash-locked set and swaps it in. Nothing from an earlier install is reused.
- **Private directory:** the CLI and the reader use only a verified `$XDG_RUNTIME_DIR`: a real directory, owned by you, mode 0700. There is no `/tmp` fallback. The CLI checks the socket's type and owner, and the state file is staged under a random name.
- **Stop race:** starting playback and Stop share one lock, so a stopped passage can never start playing.
- **Limits:** the selection is read only up to its cap. Each request is read on its own thread with a 5-second deadline (at most 8 at once), so a stalled client can't delay Stop.
- **Uninstall:** the block must contain exactly SpeakUp's own binding. The replacement is staged under a random name and abandoned if `bindings.lua` changed in the meantime.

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
