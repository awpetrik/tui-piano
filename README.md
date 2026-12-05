# TUI Piano

A ten-key piano that runs in the terminal. The numpad plays a C major scale from C4 to E5, with synthesized tones and a live oscilloscope above the keyboard.

Built with the Python standard library only. No packages to install.

## Requirements

- Python 3.8 or newer on macOS or Linux (the program uses `curses` from the standard library)
- A terminal of at least 56 columns by 18 rows
- For audio, one of `afplay` (macOS), `paplay`, `aplay`, or `ffplay`
- For MP3 recording, `ffmpeg` or `lame`

## Install

```sh
git clone https://github.com/awpetrik/tui-piano.git
cd tui-piano
```

There is no build step.

## Usage

```sh
python3 piano.py
```

Run without audio to check the interface:

```sh
python3 piano.py --no-sound
```

### Controls

| Input | Action |
| --- | --- |
| Numpad `1` to `0` | Play a note |
| Top-row number keys | Play the same notes, useful when the numpad is not detected |
| `r` | Start or stop recording |
| `q` or `Esc` | Quit |

### Note map

| Key | Note |
| --- | --- |
| `1` | C4 |
| `2` | D4 |
| `3` | E4 |
| `4` | F4 |
| `5` | G4 |
| `6` | A4 |
| `7` | B4 |
| `8` | C5 |
| `9` | D5 |
| `0` | E5 |

Notes can overlap. A held key does not restrike: the note is struck once, and the highlight follows the key until it is released. Terminals that report key releases give exact behavior; elsewhere a short gate folds key repeat into the held note. See [Terminal behavior](#terminal-behavior).

## Recording

Press `r` to start recording and `r` again to save. The footer shows a red REC marker with the elapsed time while a take is active. Quitting during a take saves it before the program exits.

Files are written to `~/Music/tui-piano/` by default, named `piano-YYYYMMDD-HHMMSS.mp3` in local time. A numeric suffix is added if a file with the same name already exists. Use `--record-dir` to write to another directory:

```sh
python3 piano.py --record-dir ~/Desktop/takes
```

A take contains the notes triggered while recording, mixed with the same timing as playback. Notes that were already ringing when recording started are not included. Recording works with or without `--no-sound`. The mix is rendered after the take stops, so saving can take a moment for long recordings. Levels are reduced only when the summed notes would clip. Empty takes are discarded.

The output is a mono MP3 at 44.1 kHz, encoded with `ffmpeg` when available and `lame` otherwise. If neither encoder is installed, the program reports the problem and does not start a take.

## Options

| Option | Effect |
| --- | --- |
| `--no-sound` | Draw the interface and handle input without starting audio |
| `--record-dir=PATH` | Directory for recorded MP3 files, default `~/Music/tui-piano` |
| `--frames=N` | Exit after `N` frames, used for smoke tests |
| `-h`, `--help` | Print usage |

## Audio

The program renders ten WAV files on first run, one per note. Each tone is built from six slightly detuned partials with individual exponential decay, a short attack, and a brief noise transient. The files are cached in the system temp directory under `tui-piano-cache-v1`, so later runs start immediately.

Playback uses the first available player in this order: `afplay`, `paplay`, `aplay`, `ffplay`. Every note plays in its own process, with at most 16 processes alive at once. When the limit is reached, the oldest process is killed. If no player is found, the interface still runs and the footer reports it.

The black keys drawn between the white keys are visual context only. They are not playable.

## Terminal behavior

Terminals normally report key presses only, and a held key arrives as key repeat. At startup the program asks for the kitty keyboard protocol, which adds press, repeat and release events. Ghostty, kitty, WezTerm, foot and recent iTerm2 support it. With release events, holding a key plays one note, the highlight clears when the key is released, and a deliberate restrike on the same key works immediately.

Terminals without the protocol, Terminal.app among them, keep the fallback: repeats within 200 ms are folded into a single strike. On those terminals a deliberate restrike on the same key needs a gap of at least 200 ms. Different keys are never gated. The capability probe adds at most 250 ms to startup on terminals that do not answer it.

The numpad must send plain digits, which is the default when NumLock is on. If the terminal sends keypad escape sequences instead, use the top-row number keys.

## Troubleshooting

### No sound

Check which player is installed:

```sh
command -v afplay paplay aplay ffplay
```

If the list is empty, install one of them. On Debian-based systems, `pulseaudio-utils` provides `paplay` and `alsa-utils` provides `aplay`.

### The numpad moves the cursor

NumLock is off, or the terminal is in application keypad mode. Turn NumLock on or use the top-row number keys.

### Recording does not start

The interface reports `recording needs ffmpeg or lame` when neither encoder is installed. Install one of them and restart the program so the check runs again:

```sh
command -v ffmpeg lame
```

### The interface does not fit

The minimum size is 56 columns by 18 rows. Resize the terminal or reduce the font size.

## Development

`--frames` allows a bounded run for automated checks:

```sh
python3 piano.py --no-sound --frames=60
```

The whole application lives in `piano.py`. Layout is recalculated on every frame, and colors fall back to reverse video when the terminal reports no color support.

## Credits

Built by [awpetrik](https://github.com/awpetrik). Source, issues and releases: [github.com/awpetrik/tui-piano](https://github.com/awpetrik/tui-piano).
