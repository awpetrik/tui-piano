#!/usr/bin/env python3
"""TUI Piano: ten white keys, triggered from the numpad.

Stdlib only. Tones are synthesized into a small WAV cache once, then played
with whichever system player exists (afplay, paplay, aplay, ffplay).

    python3 piano.py              # play
    python3 piano.py --no-sound   # silent mode
"""

import array
import curses
import math
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave

SAMPLE_RATE = 24000
NOTE_SECONDS = 1.8
HOLD_GATE = 0.2
KITTY_FLAGS = 0b1011
AUTHOR = "awpetrik"
REPO_URL = "https://github.com/awpetrik/tui-piano"
CREDIT = "by %s  ·  %s" % (AUTHOR, REPO_URL.split("://", 1)[1])
TABLE_BITS = 12
TABLE_SIZE = 1 << TABLE_BITS
SINE = [math.sin(2.0 * math.pi * i / TABLE_SIZE) for i in range(TABLE_SIZE)]
PARTIAL_BLOCKS = "▁▂▃▄▅▆▇"

# (numpad label, note name, octave, frequency)
NOTES = (
    ("1", "C", 4, 261.63),
    ("2", "D", 4, 293.66),
    ("3", "E", 4, 329.63),
    ("4", "F", 4, 349.23),
    ("5", "G", 4, 392.00),
    ("6", "A", 4, 440.00),
    ("7", "B", 4, 493.88),
    ("8", "C", 5, 523.25),
    ("9", "D", 5, 587.33),
    ("0", "E", 5, 659.26),
)
KEY_TO_INDEX = {note[0]: i for i, note in enumerate(NOTES)}
BLACK_AFTER = frozenset((0, 1, 3, 4, 5, 7, 8))


# ---------------------------------------------------------------------------
# Sound synthesis
# ---------------------------------------------------------------------------

def render_wav(freq, path):
    """Write one plucked-piano-ish note as a 16-bit mono WAV."""
    count = int(SAMPLE_RATE * NOTE_SECONDS)
    amps = (1.0, 0.52, 0.30, 0.17, 0.09, 0.05)
    ratios = (1.0, 2.002, 3.005, 4.008, 5.011, 6.015)
    decays = (2.2, 2.9, 3.7, 4.5, 5.4, 6.2)
    partials = len(amps)
    phases = [0.0] * partials
    incs = [freq * r / SAMPLE_RATE for r in ratios]
    env = [1.0] * partials
    env_mul = [math.exp(-d / SAMPLE_RATE) for d in decays]
    rng = random.Random(int(freq * 1000))
    fade_start = count - int(0.06 * SAMPLE_RATE)
    samples = [0.0] * count
    peak = 1e-9

    for s in range(count):
        acc = 0.0
        for k in range(partials):
            acc += amps[k] * env[k] * SINE[int(phases[k] * TABLE_SIZE) & (TABLE_SIZE - 1)]
            phases[k] += incs[k]
            if phases[k] >= 1.0:
                phases[k] -= 1.0
            env[k] *= env_mul[k]
        t = s / SAMPLE_RATE
        if t < 0.005:
            acc *= t / 0.005
        if t < 0.02:
            acc += (rng.random() * 2.0 - 1.0) * 0.4 * (1.0 - t / 0.02)
        if s >= fade_start:
            acc *= max(0.0, (count - s) / (count - fade_start))
        samples[s] = acc
        if abs(acc) > peak:
            peak = abs(acc)

    gain = 0.86 * 32767.0 / peak
    pcm = array.array(
        "h", (max(-32768, min(32767, int(v * gain))) for v in samples)
    )
    with wave.open(path, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(pcm.tobytes())


class Sound:
    """Lazy WAV cache + process-per-note playback (afplay etc.)."""

    PLAYERS = (
        ("afplay", ("-v", "0.85")),
        ("paplay", ("--volume=52000",)),
        ("aplay", ("-q",)),
        ("ffplay", ("-nodisp", "-autoexit", "-loglevel", "quiet")),
    )

    def __init__(self, mute=False):
        self.mute = mute
        self.cmd = None
        self.files = {}
        self.procs = []
        self.status = "sound muted"
        if not mute:
            for name, args in self.PLAYERS:
                if shutil.which(name):
                    self.cmd = (name, args)
                    break
            if self.cmd:
                self.status = "audio: %s" % self.cmd[0]
            else:
                self.status = "no audio player"

    def prepare(self):
        cache = os.path.join(tempfile.gettempdir(), "tui-piano-cache-v1")
        os.makedirs(cache, exist_ok=True)
        todo = []
        for i, (_label, _name, _octave, freq) in enumerate(NOTES):
            path = os.path.join(
                cache, "%.2f-%d-%.1f.wav" % (freq, SAMPLE_RATE, NOTE_SECONDS)
            )
            self.files[i] = path
            if not os.path.exists(path) or os.path.getsize(path) < 2000:
                todo.append((freq, path))
        if todo:
            print("♪ tuning %d notes (first run only)..." % len(todo), flush=True)
            for freq, path in todo:
                render_wav(freq, path)

    def play(self, index):
        if not self.cmd:
            return
        path = self.files.get(index)
        if not path:
            return
        self.procs = [p for p in self.procs if p.poll() is None]
        while len(self.procs) >= 16:
            old = self.procs.pop(0)
            try:
                old.kill()
            except OSError:
                pass
        try:
            self.procs.append(
                subprocess.Popen(
                    [self.cmd[0], *self.cmd[1], path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            )
        except OSError:
            self.cmd = None
            self.status = "audio failed"

    def close(self):
        for proc in self.procs:
            if proc.poll() is None:
                try:
                    proc.kill()
                except OSError:
                    pass
        self.procs.clear()


def find_mp3_encoder():
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    if shutil.which("lame"):
        return "lame"
    return None


def default_record_dir():
    return os.path.join(os.path.expanduser("~"), "Music", "tui-piano")


def clock_text(seconds):
    total = int(max(0.0, seconds))
    return "%d:%02d" % (total // 60, total % 60)


def short_path(path):
    home = os.path.expanduser("~")
    if path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


class Recorder:
    """Collect note events, then mix them into one MP3 on stop."""

    def __init__(self, sound, directory=None):
        self.sound = sound
        default = default_record_dir()
        self.directory = os.path.abspath(os.path.expanduser(directory or default))
        self.encoder = find_mp3_encoder()
        self.active = False
        self.started = 0.0
        self.events = []

    def start(self, now):
        self.events = []
        self.started = now
        self.active = True

    def add(self, index, now):
        if self.active:
            self.events.append((max(0.0, now - self.started), index))

    def elapsed(self, now):
        return now - self.started if self.active else 0.0

    def stop(self, now):
        """Stop the take, render it, and return (path, error)."""
        self.active = False
        if not self.events:
            return None, "nothing recorded"
        if not self.encoder:
            return None, "recording needs ffmpeg or lame"
        take_seconds = max(0.0, now - self.started)
        try:
            return self._render(take_seconds), None
        except (KeyError, OSError, wave.Error, subprocess.SubprocessError) as exc:
            return None, "could not save recording: %s" % exc

    def _render(self, take_seconds):
        sources = {}
        for index, path in self.sound.files.items():
            with wave.open(path, "rb") as wav:
                pcm = array.array("h")
                pcm.frombytes(wav.readframes(wav.getnframes()))
            sources[index] = pcm

        last_event = max(offset for offset, _index in self.events)
        duration = max(take_seconds, last_event + NOTE_SECONDS) + 0.2
        total = int(duration * SAMPLE_RATE) + 1
        mix = array.array("f", bytes(4 * total))

        for offset, index in self.events:
            pcm = sources[index]
            start = int(offset * SAMPLE_RATE)
            end = min(start + len(pcm), total)
            for pos in range(start, end):
                mix[pos] += pcm[pos - start] / 32768.0

        peak = 0.0
        for value in mix:
            magnitude = abs(value)
            if magnitude > peak:
                peak = magnitude
        scale = 0.9 / peak if peak > 1.0 else 1.0

        pcm = array.array(
            "h",
            (
                int(max(-32768.0, min(32767.0, value * scale * 32767.0)))
                for value in mix
            ),
        )

        os.makedirs(self.directory, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        base = os.path.join(self.directory, "piano-%s" % stamp)
        target = base + ".mp3"
        suffix = 2
        while os.path.exists(target):
            target = "%s-%d.mp3" % (base, suffix)
            suffix += 1

        fd, wav_path = tempfile.mkstemp(prefix="tui-piano-", suffix=".wav")
        os.close(fd)
        try:
            with wave.open(wav_path, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(SAMPLE_RATE)
                wav.writeframes(pcm.tobytes())

            if self.encoder == "ffmpeg":
                command = [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", wav_path, "-codec:a", "libmp3lame", "-q:a", "2",
                    "-ar", "44100", "-ac", "1", target,
                ]
            else:
                command = [
                    "lame", "--silent", "-V", "2", "--resample", "44.1",
                    wav_path, target,
                ]
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=180
            )
            if result.returncode != 0 or not os.path.exists(target):
                lines = (result.stderr or "encoder failed").strip().splitlines()
                try:
                    os.remove(target)
                except OSError:
                    pass
                raise OSError(lines[-1] if lines else "encoder failed")
        finally:
            try:
                os.remove(wav_path)
            except OSError:
                pass
        return target


# ---------------------------------------------------------------------------
# Screen helpers
# ---------------------------------------------------------------------------

def put(screen, y, x, text, attr=0):
    if not text:
        return
    h, w = screen.getmaxyx()
    if y < 0 or y >= h or x >= w:
        return
    if x < 0:
        text = text[-x:]
        x = 0
    text = text[: max(0, w - x)]
    if not text:
        return
    try:
        screen.addstr(y, x, text, attr)
    except curses.error:
        pass


def center_x(width, text):
    return max(0, (width - len(text)) // 2)


class App:
    def __init__(self, screen, sound, max_frames=0, record_dir=None):
        self.screen = screen
        self.sound = sound
        self.max_frames = max_frames
        self.pressed = {}      # index -> highlight expiry
        self.active = {}       # index -> trigger time
        self.last_hit = {}     # index -> last trigger (debounce)
        self.plays = 0
        self.frames = 0
        self.colors = False
        self.kitty = False
        self.recorder = Recorder(sound, record_dir)
        self.notice = ""
        self.notice_tone = 3
        self.notice_until = 0.0
        self.exit_message = ""
        self._setup_colors()

    # -- colors -------------------------------------------------------------

    def _setup_colors(self):
        try:
            if not curses.has_colors():
                return
            curses.start_color()
            try:
                curses.use_default_colors()
                default = -1
            except curses.error:
                default = curses.COLOR_BLACK
            if curses.COLORS >= 256:
                spec = {
                    1: (16, 255),    # white key
                    2: (16, 81),     # pressed key (bright cyan)
                    3: (51, default),   # accent
                    4: (default, default),  # plain text
                    5: (252, 236),   # black key
                    6: (213, default),  # pink
                    7: (114, default),  # green
                    8: (102, 255),   # gray label on white
                    9: (203, default),  # red recording marker
                }
            else:
                spec = {
                    1: (curses.COLOR_BLACK, curses.COLOR_WHITE),
                    2: (curses.COLOR_BLACK, curses.COLOR_CYAN),
                    3: (curses.COLOR_CYAN, default),
                    4: (default, default),
                    5: (curses.COLOR_WHITE, curses.COLOR_BLACK),
                    6: (curses.COLOR_MAGENTA, default),
                    7: (curses.COLOR_GREEN, default),
                    8: (curses.COLOR_BLACK, curses.COLOR_WHITE),
                    9: (curses.COLOR_RED, default),
                }
            for pair, (fg, bg) in spec.items():
                try:
                    curses.init_pair(pair, fg, bg)
                except curses.error:
                    pass
            self.colors = True
        except curses.error:
            self.colors = False

    def pair(self, number, extra=0):
        if not self.colors:
            return extra
        return curses.color_pair(number) | extra

    # -- layout -------------------------------------------------------------

    def frame(self):
        h, w = self.screen.getmaxyx()
        key_h = 12 if h >= 27 else (10 if h >= 22 else 8)
        kb_h = key_h + 2
        kb_top = h - 2 - kb_h
        cell = max(4, min(9, (w - 4) // len(NOTES)))
        left = (w - cell * len(NOTES)) // 2
        return h, w, cell, left, key_h, kb_top

    # -- drawing ------------------------------------------------------------

    def draw(self):
        screen = self.screen
        screen.erase()
        h, w = screen.getmaxyx()
        now = time.time()

        for index, started in list(self.active.items()):
            if now - started > NOTE_SECONDS:
                del self.active[index]
        for index, until in list(self.pressed.items()):
            if until <= now:
                del self.pressed[index]

        if h < 18 or w < 56:
            self._draw_too_small(h, w)
            return

        _h, _w, cell, left, key_h, kb_top = self.frame()
        self._draw_header(w)
        band_top = 5 if h >= 27 else 4
        band_bottom = kb_top - 2
        scope_h = 4
        if band_bottom - band_top >= scope_h:
            if h >= 27:
                self._draw_rule(4, w)
            scope_top = band_top + (band_bottom - band_top - scope_h) // 2
            self._draw_scope(scope_top, w, now)
        self._draw_status(kb_top - 1, w)
        self._draw_keys(kb_top, left, cell, key_h, now)
        self._draw_footer(h, w, now)
        self._draw_notice(h, w, now)

    def _center(self, row, text, attr, width=None):
        if width is None:
            width = self.screen.getmaxyx()[1]
        put(self.screen, row, center_x(width, text), text, attr)

    def _draw_too_small(self, h, w):
        msg = "terminal too small"
        hint = "needs 56 x 18 - resize, or q to quit"
        self._center(h // 2 - 1, msg, self.pair(6, curses.A_BOLD), w)
        self._center(h // 2 + 1, hint, self.pair(4, curses.A_DIM), w)

    def _draw_header(self, w):
        title = "♬   T U I   P I A N O   ♬"
        self._center(1, title, self.pair(3, curses.A_BOLD), w)
        if w >= 64:
            sub = "C major  ·  numpad 1-0  ·  r records  ·  q quits"
        else:
            sub = "numpad 1-0  ·  r rec  ·  q quits"
        self._center(2, sub, self.pair(4, curses.A_DIM), w)
        self._center(3, CREDIT, self.pair(4, curses.A_DIM), w)

    def _draw_rule(self, row, w):
        width = min(72, max(10, w - 12))
        line = "─" * width
        self._center(row, line, self.pair(4, curses.A_DIM), w)

    def _draw_status(self, row, w):
        if self.active:
            names = "  ".join(
                "%s%d" % (NOTES[i][1], NOTES[i][2])
                for i in sorted(self.active, key=lambda i: NOTES[i][3])
            )
            text = "♪  " + names
            attr = self.pair(3, curses.A_BOLD)
        else:
            text = "♪  ready"
            attr = self.pair(4, curses.A_DIM)
        self._center(row, text, attr, w)

    def _draw_scope(self, top, w, now):
        width = min(w - 8, 100)
        if width < 10:
            return
        left = (w - width) // 2
        rows = 3
        notes = [(NOTES[i][3], t0) for i, t0 in self.active.items()]
        mags = []
        for col in range(width):
            if notes:
                value = 0.0
                for freq, started in notes:
                    age = now - started
                    value += math.sin(
                        2.0 * math.pi * (freq / 180.0) * (col / width) * 1.6
                        + age * 7.0
                    ) * math.exp(-2.6 * age)
                mags.append(abs(value))
            else:
                mags.append(abs(0.18 * math.sin(col * 0.18 - now * 1.4)))
        scale = 1.6
        attr = self.pair(3) if notes else self.pair(4, curses.A_DIM)
        for col, value in enumerate(mags):
            units = int(min(1.0, value / scale) * rows * 8)
            full, part = divmod(units, 8)
            for r in range(min(full, rows)):
                put(self.screen, top + rows - 1 - r, left + col, "█", attr)
            if part and full < rows:
                put(
                    self.screen,
                    top + rows - 1 - full,
                    left + col,
                    PARTIAL_BLOCKS[part - 1],
                    attr,
                )
        baseline = "·" * width
        put(self.screen, top + rows, left, baseline, self.pair(4, curses.A_DIM))

    def _draw_keys(self, top, left, cell, key_h, now):
        screen = self.screen
        inner = cell - 2
        white_top = top + 2
        bottom = white_top + key_h - 1

        for index, (label, name, octave, _freq) in enumerate(NOTES):
            x = left + index * cell
            pressed = self.pressed.get(index, 0.0) > now
            if self.colors:
                fill = self.pair(2 if pressed else 1)
            else:
                fill = curses.A_REVERSE | (curses.A_BOLD if pressed else 0)
            edge = fill

            put(screen, white_top, x, "╭" + "─" * inner + "╮", edge)
            body = "│" + " " * inner + "│"
            for offset in range(1, key_h - 1):
                put(screen, white_top + offset, x, body, fill)
            put(screen, bottom, x, "╰" + "─" * inner + "╯", edge)

            digit_row = white_top + key_h // 2
            name_row = digit_row + 2
            if self.colors:
                digit_attr = self.pair(2, curses.A_BOLD) if pressed else self.pair(1, curses.A_BOLD)
                name_attr = self.pair(2) if pressed else self.pair(8)
                spark_attr = self.pair(2, curses.A_BOLD)
            else:
                digit_attr = name_attr = spark_attr = fill

            label_x = x + max(1, (cell - len(label)) // 2)
            put(screen, digit_row, label_x, label, digit_attr)
            note = "%s%d" % (name, octave)
            note_x = x + max(1, (cell - len(note)) // 2)
            put(screen, name_row, note_x, note, name_attr)
            if pressed and name_row + 2 < bottom:
                put(screen, name_row + 2, x + max(1, (cell - 1) // 2), "♪", spark_attr)

        black_h = min(6, key_h - 2)
        width_b = max(2, (cell - 1) // 2)
        for index in BLACK_AFTER:
            edge_x = left + (index + 1) * cell
            x = edge_x - width_b // 2
            block = " " * width_b
            attr = self.pair(5) if self.colors else curses.A_REVERSE
            for row in range(black_h):
                put(screen, top + row, x, block, attr)

    def _draw_footer(self, h, w, now):
        left_text = " ♪ %s " % self.sound.status
        put(self.screen, h - 1, 1, left_text, self.pair(4, curses.A_DIM))
        if self.recorder.active:
            right_text = "● REC %s " % clock_text(self.recorder.elapsed(now))
            right_attr = self.pair(9, curses.A_BOLD)
            if not self.colors:
                right_attr = curses.A_REVERSE | curses.A_BOLD
        else:
            right_text = "%d notes " % self.plays
            right_attr = self.pair(4, curses.A_DIM)
        put(
            self.screen,
            h - 1,
            max(0, w - len(right_text) - 1),
            right_text,
            right_attr,
        )

    def _draw_notice(self, h, w, now):
        if not self.notice or now >= self.notice_until:
            return
        text = self.notice
        if len(text) > w - 2:
            text = text[: max(1, w - 5)] + "..."
        self._center(h - 2, text, self.pair(self.notice_tone, curses.A_BOLD), w)

    def set_notice(self, text, tone=3, seconds=7.0):
        self.notice = text
        self.notice_tone = tone
        self.notice_until = time.time() + seconds

    # -- keyboard protocol --------------------------------------------------

    def _write_tty(self, data):
        try:
            os.write(sys.stdout.fileno(), data)
        except OSError:
            pass

    def _read_reply(self, budget):
        """Wait for a keyboard protocol reply, returning its flags or None."""
        deadline = time.time() + budget
        buf = b""
        while time.time() < deadline:
            match = re.search(rb"\x1b\[\?(\d+)u", buf)
            if match:
                return int(match.group(1))
            ch = self.screen.getch()
            if 0 <= ch < 256:
                buf = (buf + bytes((ch,)))[-128:]
        return None

    def _enable_key_protocol(self):
        """Ask the terminal to report press, repeat and release events.

        Terminals that implement the kitty keyboard protocol (Ghostty, kitty,
        WezTerm, iTerm2, foot and others) answer the flags query. Everything
        else keeps the legacy path, where a fixed gate folds key repeat into
        a single strike.
        """
        self.screen.timeout(20)
        self._write_tty(b"\x1b[?u")
        reply = self._read_reply(0.25)
        if reply is not None:
            self._write_tty(b"\x1b[>%du\x1b[?u" % KITTY_FLAGS)
            pushed = self._read_reply(0.25)
            if pushed is not None and (pushed & 0b1010) == 0b1010:
                self.kitty = True
            else:
                self._write_tty(b"\x1b[<u")
        self.screen.timeout(33)

    def _collect_sequence(self):
        data = bytearray((27,))
        while True:
            ch = self.screen.getch()
            if not 0 <= ch < 256:
                break
            data.append(ch)
            if len(data) == 2:
                if ch not in (ord("["), ord("O")):
                    break
            elif len(data) == 3 and ch == ord("["):
                continue
            elif 0x40 <= ch <= 0x7E:
                break
        return bytes(data)

    @staticmethod
    def _key_name(code):
        if 57399 <= code <= 57408:
            return str(code - 57399)
        if 48 <= code <= 57:
            return chr(code)
        if 97 <= code <= 122:
            return chr(code)
        if code == 27:
            return "escape"
        return None

    def _parse_sequence(self, data):
        if data == b"\x1b":
            return "escape", "press", 0
        if len(data) < 3 or data[1] != ord("[") or not data.endswith(b"u"):
            return None, None, 0
        body = data[2:-1].decode("ascii", "ignore")
        if not body or body.startswith("?"):
            return None, None, 0
        parts = body.split(";")
        try:
            code = int(parts[0].split(":", 1)[0])
        except ValueError:
            return None, None, 0
        mods = 0
        event = "press"
        if len(parts) > 1:
            sub = parts[1].split(":")
            try:
                mods = max(0, int(sub[0]) - 1)
            except ValueError:
                mods = 0
            if len(sub) > 1 and sub[1]:
                try:
                    event = {1: "press", 2: "repeat", 3: "release"}.get(
                        int(sub[1]), "press"
                    )
                except ValueError:
                    pass
        key = self._key_name(code)
        if key is None:
            return None, None, 0
        return key, event, mods

    def _read_key(self):
        ch = self.screen.getch()
        if ch == -1:
            return None, None, 0
        if ch == 27:
            return self._parse_sequence(self._collect_sequence())
        if ch == 3:
            return "c", "press", 4
        if 0 <= ch < 128:
            return chr(ch).lower(), "text", 0
        return None, None, 0

    # -- input --------------------------------------------------------------

    def handle_input(self, now):
        key, event, mods = self._read_key()
        if key is None:
            return None
        plain = (mods & ~0xC1) == 0
        index = KEY_TO_INDEX.get(key)
        if event == "repeat":
            if self.kitty and index is not None:
                self.pressed[index] = now + 0.22
            return True
        if event == "release":
            if self.kitty and index is not None:
                self.pressed.pop(index, None)
                self.last_hit.pop(index, None)
            return True
        if key == "escape":
            return False
        if key == "q" and plain:
            return False
        if key == "c" and (mods & 4):
            return False
        if key == "r" and plain:
            self.toggle_recording(now)
            return True
        if index is not None:
            self.hit(key, now, event == "text")
        return True

    def toggle_recording(self, now):
        if self.recorder.active:
            self.set_notice("saving recording...", 3, 30)
            self.draw()
            self.screen.refresh()
            path, error = self.recorder.stop(time.time())
            if error:
                self.set_notice(error, 6)
            else:
                self.set_notice("saved %s" % short_path(path), 7, 8)
        else:
            if not self.recorder.encoder:
                self.set_notice("recording needs ffmpeg or lame", 6)
                return
            self.recorder.start(now)
            self.set_notice("recording, press r to save", 3, 2.5)

    def hit(self, label, now, gated=False):
        index = KEY_TO_INDEX.get(label)
        if index is None:
            return
        self.pressed[index] = now + 0.22
        if gated and now - self.last_hit.get(index, 0.0) < HOLD_GATE:
            # Raw text presses carry no event type, so a held key looks like
            # a stream of presses. Fold repeats inside the gate into one
            # strike and keep the highlight lit. Key events with explicit
            # press/repeat/release types skip this path.
            self.last_hit[index] = now
            return
        self.last_hit[index] = now
        self.active[index] = now
        self.plays += 1
        self.recorder.add(index, now)
        self.sound.play(index)

    def run(self):
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        try:
            curses.set_escdelay(25)
        except AttributeError:
            pass
        self.screen.keypad(False)
        self.screen.timeout(33)
        self._enable_key_protocol()
        try:
            while True:
                self.draw()
                self.screen.refresh()
                alive = True
                for _ in range(64):
                    result = self.handle_input(time.time())
                    if result is False:
                        alive = False
                        break
                    if result is None:
                        break
                self.frames += 1
                if not alive or (self.max_frames and self.frames >= self.max_frames):
                    break
        finally:
            if self.kitty:
                self._write_tty(b"\x1b[<u")
                self.kitty = False
        if self.recorder.active:
            self.set_notice("saving recording...", 3, 30)
            self.draw()
            self.screen.refresh()
            path, error = self.recorder.stop(time.time())
            self.exit_message = ("saved %s" % path) if path else (error or "")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

USAGE = (
    "usage: python3 piano.py [--no-sound] [--frames=N] [--record-dir=PATH]\n"
    "source: %s" % REPO_URL
)


def main(argv):
    mute = False
    max_frames = 0
    record_dir = None
    args = list(argv[1:])
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--no-sound":
            mute = True
        elif arg.startswith("--frames="):
            try:
                max_frames = int(arg.split("=", 1)[1])
            except ValueError:
                max_frames = 0
        elif arg == "--record-dir":
            index += 1
            if index >= len(args):
                print("--record-dir needs a path", file=sys.stderr)
                return 2
            record_dir = args[index]
        elif arg.startswith("--record-dir="):
            record_dir = arg.split("=", 1)[1]
        elif arg in ("-h", "--help"):
            print(USAGE)
            return 0
        else:
            print("unknown option: %s" % arg, file=sys.stderr)
            print(USAGE)
            return 2
        index += 1

    sound = Sound(mute)
    try:
        sound.prepare()
    except OSError as exc:
        print("could not prepare audio: %s" % exc, file=sys.stderr)
        sound.status = "audio disabled"
        sound.cmd = None

    if not sys.stdout.isatty():
        print("run this in a real terminal", file=sys.stderr)
        sound.close()
        return 1

    holder = {}

    def _run(screen):
        app = App(screen, sound, max_frames, record_dir)
        holder["app"] = app
        app.run()

    try:
        curses.wrapper(_run)
    except KeyboardInterrupt:
        pass
    finally:
        sound.close()

    app = holder.get("app")
    if app and app.exit_message:
        print(app.exit_message)
    print("♪ bye")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
