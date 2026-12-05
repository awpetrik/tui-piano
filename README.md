# TUI Piano

A ten-key piano that runs in the terminal. The numpad plays a C major scale from C4 to E5, with synthesized tones and a live oscilloscope above the keyboard.

Built with the Python standard library only. No packages to install.

## Requirements

- Python 3.8 or newer on macOS or Linux (the program uses `curses` from the standard library)
- A terminal of at least 56 columns by 18 rows
- For audio, one of `afplay` (macOS), `paplay`, `aplay`, or `ffplay`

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

Pressing a key again before the previous note has faded retriggers it, so notes can overlap. Holding a key relies on the terminal's key repeat.

## Options

| Option | Effect |
| --- | --- |
| `--no-sound` | Draw the interface and handle input without starting audio |
| `--frames=N` | Exit after `N` frames, used for smoke tests |
| `-h`, `--help` | Print usage |

## Audio

The program renders ten WAV files on first run, one per note. Each tone is built from six slightly detuned partials with individual exponential decay, a short attack, and a brief noise transient. The files are cached in the system temp directory under `tui-piano-cache-v1`, so later runs start immediately.

Playback uses the first available player in this order: `afplay`, `paplay`, `aplay`, `ffplay`. Every note plays in its own process, with at most 16 processes alive at once. When the limit is reached, the oldest process is killed. If no player is found, the interface still runs and the footer reports it.

The black keys drawn between the white keys are visual context only. They are not playable.

## Terminal behavior

The terminal reports key presses, not key releases. The highlight on a key is a 170 ms timer, and sound decay is handled by the audio process. The numpad must send plain digits, which is the default in common terminals. If the terminal sends keypad escape sequences instead, use the top-row number keys.

## Troubleshooting

### No sound

Check which player is installed:

```sh
command -v afplay paplay aplay ffplay
```

If the list is empty, install one of them. On Debian-based systems, `pulseaudio-utils` provides `paplay` and `alsa-utils` provides `aplay`.

### The numpad moves the cursor

NumLock is off, or the terminal is in application keypad mode. Turn NumLock on or use the top-row number keys.

### The interface does not fit

The minimum size is 56 columns by 18 rows. Resize the terminal or reduce the font size.

## Development

`--frames` allows a bounded run for automated checks:

```sh
python3 piano.py --no-sound --frames=60
```

The whole application lives in `piano.py`. Layout is recalculated on every frame, and colors fall back to reverse video when the terminal reports no color support.
