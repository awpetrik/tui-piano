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
import shutil
import subprocess
import sys
import tempfile
import time
import wave

SAMPLE_RATE = 24000
NOTE_SECONDS = 1.8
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
        if self.mute or not self.cmd:
            return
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
        self.status = "audio: %s" % self.cmd[0]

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
    def __init__(self, screen, sound, max_frames=0):
        self.screen = screen
        self.sound = sound
        self.max_frames = max_frames
        self.pressed = {}      # index -> highlight expiry
        self.active = {}       # index -> trigger time
        self.last_hit = {}     # index -> last trigger (debounce)
        self.plays = 0
        self.frames = 0
        self.colors = False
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
        self._draw_footer(h, w)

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
            sub = "C major  ·  numpad 1-0  ·  hold to ring  ·  q quits"
        else:
            sub = "C major  ·  numpad 1-0  ·  q quits"
        self._center(2, sub, self.pair(4, curses.A_DIM), w)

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

    def _draw_footer(self, h, w):
        left_text = " ♪ %s " % self.sound.status
        put(self.screen, h - 1, 1, left_text, self.pair(4, curses.A_DIM))
        right_text = "%d notes " % self.plays
        put(
            self.screen,
            h - 1,
            max(0, w - len(right_text) - 1),
            right_text,
            self.pair(4, curses.A_DIM),
        )

    # -- input --------------------------------------------------------------

    def handle_input(self, now):
        ch = self.screen.getch()
        if ch == -1:
            return True
        if ch in (ord("q"), ord("Q"), 3):
            return False
        if ch == 27:
            return self.screen.getch() != -1
        if 48 <= ch <= 57:
            self.hit(chr(ch), now)
        return True

    def hit(self, label, now):
        index = KEY_TO_INDEX.get(label)
        if index is None:
            return
        if now - self.last_hit.get(index, 0.0) < 0.12:
            return
        self.last_hit[index] = now
        self.pressed[index] = now + 0.17
        self.active[index] = now
        self.plays += 1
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
        while True:
            self.draw()
            self.screen.refresh()
            now = time.time()
            alive = self.handle_input(now)
            self.frames += 1
            if not alive or (self.max_frames and self.frames >= self.max_frames):
                break


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

USAGE = "usage: python3 piano.py [--no-sound] [--frames=N]"


def main(argv):
    mute = False
    max_frames = 0
    for arg in argv[1:]:
        if arg == "--no-sound":
            mute = True
        elif arg.startswith("--frames="):
            try:
                max_frames = int(arg.split("=", 1)[1])
            except ValueError:
                max_frames = 0
        elif arg in ("-h", "--help"):
            print(USAGE)
            return 0
        else:
            print("unknown option: %s" % arg, file=sys.stderr)
            print(USAGE)
            return 2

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

    try:
        curses.wrapper(lambda screen: App(screen, sound, max_frames).run())
    except KeyboardInterrupt:
        pass
    finally:
        sound.close()
    print("♪ bye")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
