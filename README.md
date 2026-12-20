# SpeakUp

Select text anywhere on [Omarchy](https://omarchy.org), press **Super + Ctrl + /**, and hear it read aloud. The voices are [Supertonic 3](https://github.com/supertone-inc/supertonic) and run entirely on your machine.

> I use text-to-speech a lot, and I wanted something that works system-wide: in the browser, the terminal, a PDF, anywhere I can select text. Nothing I found did that on Omarchy, so I made this.

<p align="center"><img src="demo.gif" alt="The SpeakUp bar reading two sentences: each word lights as it is spoken while a light travels once around the border per sentence" width="800"></p>

While it reads, a small bar at the bottom of the screen shows the sentence and lights each word as it's spoken. A glow in your theme's accent colour travels once around the edge per sentence along a track in the theme's muted colour, so you can see how far along you are, with a faint halo that follows the voice. The bar follows your Omarchy theme.

- **Voice:** click to cycle through 10 voices (F1–F5, M1–M5), or scroll on it
- **− / +:** reading speed, 0.7× to 2×
- **Pause** and **Stop**, or press the shortcut again to stop
<p align="center">
  <img src="preview.png" alt="The full bar: the sentence with its spoken words lit, voice and speed controls, Pause, Stop and Shrink" height="160">
  &nbsp;
  <img src="preview-orb.png" alt="The same reader shrunk to a small orb: a dark circle with a green fluid moving inside and the light travelling around its edge" height="160">
</p>
<p align="center"><sub>The full bar, and the same read shrunk to the orb</sub></p>

- **Shrink:** turns the bar into a small orb at the top of the screen, with no text. A fluid in your theme's accent colour moves inside it with the voice, and the light still travels around it once per sentence. Hover over the orb for its controls (voice, speed, Stop, Expand), click it to pause or resume, and scroll on it to change speed. SpeakUp remembers which view you used last and opens in it next time.

## Install

```bash
omarchy plugin add https://github.com/ratandeepbansal/speakup.git --enable
```

That's all. Select some text anywhere and press **Super + Ctrl + /**.

The first press takes about a minute: uv builds SpeakUp's Python environment from the plugin's lockfile, and the voice model (about 400 MB) downloads from Hugging Face. After that, nothing leaves your machine.

- **Nothing outside the plugin folder:** no installer, no background service, no edits to your config files.
- **Shortcut:** the plugin adds it to Hyprland while it's running. If the key is already taken, it leaves your binding alone. To pick another key, add `shortcut = "SUPER + ALT + R"` to `~/.config/speakup/config.toml`, or `shortcut = ""` to turn it off. Then run `hyprctl reload`.

Needs: `uv`, `wl-clipboard`, PipeWire (`pw-play`), and `ffmpeg` for speeds above 1.4×. All of them come with Omarchy.

To update, run `omarchy plugin update io.github.ratandeepbansal.speakup`. If the reader on screen looks unchanged afterwards, run `omarchy restart shell`: the shell keeps the reader loaded and can go on showing the old one until it restarts.

### Coming from SpeakUp 2

Version 2 installed a service, a command and a block in `bindings.lua`. Version 3 doesn't need any of them. Remove them once, after updating:

```bash
~/.config/omarchy/plugins/io.github.ratandeepbansal.speakup/tools/cleanup-v2.sh
```

Until then, your old shortcut keeps working, and the plugin doesn't add a second one.

## Light when idle

SpeakUp holds almost no memory when you're not using it. Your first press starts the reader. After 1 quiet minute it lets go of the voice model and keeps under 100 MB, and after 3 quiet minutes it quits. When less than a fifth of your RAM is available, it lets go within about 10 seconds instead.

It's also built to stay out of the way of a heavy build:

- **Little memory of its own:** while reading, about 70 MB is private to the reader. The voice model (about 400 MB) is used straight from the disk cache, so process monitors count it, but the system can drop it at any moment without swapping.
- **Less CPU:** 3 threads that sleep between steps instead of spinning. Set `threads` in the config file to change the number.
- **An ordinary app to the system:** the reader runs in `app.slice` like your other apps, not inside the compositor's protected group.

| | Time to first word |
|---|---|
| Very first press (environment and model download) | about a minute |
| First press after a break (reader starts) | about 2.5 s |
| Press 1 to 3 minutes after the last read (model reloads) | about 1.2 s |
| Presses within a minute | about 0.5 s |

Times were measured with `speakup "text"` on a 12-core laptop; reading the selection adds a moment.

Long text starts playing as soon as the first sentence is ready. The rest is rendered while you listen.

## Command line

The plugin doesn't add a terminal command. To get one:

```bash
ln -s ~/.config/omarchy/plugins/io.github.ratandeepbansal.speakup/bin/speakup ~/.local/bin/speakup
```

```bash
speakup                  # read the selection, or stop if reading
speakup --clipboard      # read the clipboard instead
speakup "any text"       # read this
speakup pause | stop
speakup voice M2         # or: next, prev
speakup speed 1.3        # or: +, -
speakup view orb         # or: bar, toggle
```

Your voice and speed are remembered between reads. Settings are saved in `~/.config/speakup/config.toml`, including `lang` for any of Supertonic's 31 languages, `steps` for quality (5–12), `view` (`bar` or `orb`), `threads` for how many CPU threads the voice uses (1–16, default 3), `int8 = false` to use the full-precision voice model instead of the lighter int8 one, and `glow = false` if you'd rather the edge stay still.

## Privacy

- **Selection only:** the shortcut reads only what you've selected. If nothing is selected, it tells you so. It never falls back to your clipboard; use `speakup --clipboard` when you want that.
- **Private hand-off:** text passes from the reader to the bar through a file only you can read (`$XDG_RUNTIME_DIR/speakup-state.json`, mode 0600). It never appears in command-line arguments other programs can list. SpeakUp refuses to run if that folder isn't private to you, and never falls back to `/tmp`.
- **Limits:** one request holds up to 50,000 characters. The reader prepares at most three sentences of audio ahead and stops working while paused, so a long article never fills memory.
- **Pinned dependencies:** the reader always runs as `uv run --frozen --script`, which installs only the exact versions in `daemon/speakup.py.lock` and checks every download against its recorded hash.
- **Verified model:** before loading, every model file is checked against `daemon/model.sha256` (one pinned Hugging Face revision). A cache that doesn't match is never loaded. The memory-mapped copy SpeakUp makes from those files is checked the same way, against `daemon/mapped.sha256`; if it doesn't come out identical, the original files are used. The same goes for the int8 part SpeakUp makes (`daemon/int8.sha256`). Once files have passed, later starts skip the hashing only while every file's device, inode, size, modification and change time are exactly as recorded.

## Uninstall

```bash
omarchy plugin remove io.github.ratandeepbansal.speakup
```

This removes the shortcut and the code. Four things stay, in case you reinstall:

- the voice model, `~/.cache/supertonic3` (about 400 MB)
- SpeakUp's memory-mapped copy of it, `~/.cache/speakup` (about 400 MB)
- uv's cached environment: `uv cache clean` removes it, along with uv's other caches
- your settings, `~/.config/speakup`

## License

MIT. The Supertonic model has its own license. See [supertone-inc/supertonic](https://github.com/supertone-inc/supertonic).
