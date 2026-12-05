# SpeakUp

Select text anywhere on [Omarchy](https://omarchy.org), press **Super + Ctrl + /**, and hear it read aloud. The voices are [Supertonic 3](https://github.com/supertone-inc/supertonic) and run entirely on your machine.

> I use text-to-speech a lot, and I wanted something that works system-wide: in the browser, the terminal, a PDF, anywhere I can select text. Nothing I found did that on Omarchy, so I made this.

While it reads, a small bar at the bottom of the screen shows the sentence and lights each word as it's spoken. A glow of your theme's accent colour travels around its edge. The bar follows your Omarchy theme.

- **Voice:** click to cycle through 10 voices (F1–F5, M1–M5), or scroll on it
- **− / +:** reading speed, 0.7× to 2×
- **Pause** and **Stop**, or press the shortcut again to stop

## Install

```bash
omarchy plugin add https://github.com/ratandeepbansal/speakup.git --enable
~/.config/omarchy/plugins/io.github.ratandeepbansal.speakup/install.sh
```

The installer:

- sets up a private Python environment in `~/.local/share/speakup`
- adds the `speakup` command
- installs an on-demand systemd service
- adds the Super + Ctrl + / shortcut to `~/.config/hypr/bindings.lua`

If that key is already taken, it leaves your bindings alone and tells you how to pick another.

The voice model (about 400 MB) downloads from Hugging Face the first time you use it. After that, nothing leaves your machine.

Needs: `uv`, `wl-clipboard`, PipeWire (`pw-play`). All of them come with Omarchy.

## Light when idle

SpeakUp holds no memory when you're not using it. Systemd starts the reader on your first press, and it quits after 3 quiet minutes.

| | Time to first word |
|---|---|
| First press after a break (model loads) | about 5 s |
| Presses within 3 minutes | about 1.5 s |

Long text starts playing as soon as the first sentence is ready. The rest is rendered while you listen.

## Command line

```bash
speakup                  # read the selection, or stop if reading
speakup "any text"       # read this
speakup pause | stop
speakup voice M2         # or: next, prev
speakup speed 1.3        # or: +, -
```

Your voice and speed are remembered between reads. Settings are saved in `~/.config/speakup/config.toml`, including `lang` for any of Supertonic's 31 languages, `steps` for quality (5–12), and `glow = false` if you'd rather the edge stay still.

## Uninstall

```bash
~/.config/omarchy/plugins/io.github.ratandeepbansal.speakup/uninstall.sh
omarchy plugin remove io.github.ratandeepbansal.speakup
```

## License

MIT. The Supertonic model has its own license. See [supertone-inc/supertonic](https://github.com/supertone-inc/supertonic).
