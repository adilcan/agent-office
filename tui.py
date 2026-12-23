#!/usr/bin/env python3
"""Agent Office in a terminal: the Terminal look (office/themes/terminal.py) drawn with characters instead of
cairo, see office/cells.py. Python 3.9 or later, nothing else to install.

  python3 tui.py            the sessions of this machine: on a Mac found like mac.py does (AGENT_OFFICE_HOST
                            adds those of a Linux machine), on Linux from the status writer
  python3 tui.py --demo     a made-up office, reads nothing

Keys:   q or Ctrl+C quits, Ctrl+Z suspends.
The settings are the window's (settings.json). Its other look, Orbital Lab, needs the window.

The office is black like the window, also on a light or translucent terminal. The terminal is asked for its
name (XTVERSION; inside tmux, tmux knows it): one that is known to draw the 2 x 4 block characters of Unicode 16
itself gets those, any other the 2 x 2 ones that every font has. One that has a name, or says so in COLORTERM,
gets 24-bit colours, any other the 256 colours."""
import contextlib
import errno
import functools
import os
import re
import select
import signal
import subprocess
import sys
import termios
import time
import traceback
import tty

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.modules["cairo"] = None             # also where it is installed: nothing here draws with it, nor loads GTK

if sys.platform == "darwin":
    from office import macos  # noqa: E402  first: it moves XDG_RUNTIME_DIR
else:
    macos = None
from office import cells, demo  # noqa: E402
from office.desk import DEMO, FRAME_MS, POLL_MS, TOAST_S, Desk  # noqa: E402
from office.model import Reader  # noqa: E402
from office.themes import terminal  # noqa: E402

BLOCKS = {"ghostty": (1, 2), "kitty": (0, 40), "foot": (1, 20), "VTE": (7800, 0)}   # draw the 2 x 4 blocks themselves since


class Look(terminal.Terminal):
    """The Terminal look on cells of a given size: it is the layout that has to fit, not the text."""
    SIZES = (True, (cells.CW,)), (False, (cells.CW,))

    @staticmethod
    def _px(cw, rc):
        return cells.SW                 # a block for every pixel of a sprite

    @staticmethod
    def _bot_scale(L, sc):
        return cells.SW / 1.5 / 2.4     # three of his pixels to two blocks: larger does not fit


# ---------------------------------------------------------------- the terminal

@functools.lru_cache(maxsize=4096)
def sgr(fg, bg, bold, true):
    if true:
        return "\x1b[%s;38;2;%d;%d;%d;48;2;%d;%d;%dm" % ("0;1" if bold else "0", *fg, *bg)
    return "\x1b[%s;38;5;%d;48;5;%dm" % ("0;1" if bold else "0", near256(fg), near256(bg))


def near256(c):
    """The nearest of the 6 x 6 x 6 colours and 24 greys that terminals with 256 colours share."""
    steps = (0, 95, 135, 175, 215, 255)
    i = [min(range(6), key=lambda k: abs(steps[k] - v)) for v in c]
    g = max(0, min(23, round((sum(c) / 3 - 8) / 10)))

    def off(d):
        return sum((a - b) ** 2 for a, b in zip(c, d))
    return 16 + 36 * i[0] + 6 * i[1] + i[2] if off([steps[k] for k in i]) <= off([8 + 10 * g] * 3) else 232 + g


def steady(ch):
    """Whether every terminal moves on by the cells that the layout counts for ch."""
    return ch < "\u0300" or "\u2500" <= ch <= "\u25ff" or "\u2800" <= ch <= "\u28ff" or "\U0001cd00" <= ch <= "\U0001cde5"


class Screen:
    """The terminal: taken over by enter(), given back by leave(), changed cell by cell by show()."""

    def __init__(self):
        self.fd, self.was, self.shown = sys.stdout.fileno(), None, []
        self.true, self.fine = os.environ.get("COLORTERM") in ("truecolor", "24bit"), False
        self.asked = False

    def write(self, s, wait=None):
        data = s.encode("utf-8", "replace")
        while data:
            if not select.select([], [self.fd], [], wait)[1]:
                raise TimeoutError("the terminal does not take anything")
            data = data[os.write(self.fd, data):]

    def enter(self):
        self.was = termios.tcgetattr(0)
        tty.setcbreak(0)
        self.write("\x1b[?1049h\x1b[?25l\x1b[?7l")          # the other screen, no cursor, no wrapping
        self.shown = []
        if not self.asked:
            self.asked = True
            self.ask()

    def leave(self):
        if self.was is None:
            return
        with contextlib.suppress(OSError):                  # gone, or frozen: that must not hold us
            self.write("\x1b[?2026l\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l", 2)
        with contextlib.suppress(termios.error):
            termios.tcflush(0, termios.TCIFLUSH)            # what it still had to say is not for the shell
            termios.tcsetattr(0, termios.TCSANOW, self.was)
        self.was = None

    def ask(self):
        """Its name, where the cursor is after a 2 x 4 block (an old tmux drops those), and what every terminal
        answers, to know when to stop waiting."""
        self.write("\x1b[>q\r\U0001cd00\x1b[6n\x1b[c")
        got, end = "", time.monotonic() + 1
        while not re.search(r"\x1b\[\?[\d;]*c", got) and select.select([0], [], [], max(0, end - time.monotonic()))[0]:
            more = os.read(0, 1024)
            if not more:
                break
            got += more.decode("utf-8", "replace")
        name = (re.search(r"\x1bP>\|([^\x1b]*)", got) or ["", ""])[1]
        self.true = self.true or bool(name)
        if name.startswith("tmux") and os.environ.get("TMUX"):
            try:
                name = subprocess.run(["tmux", "display-message", "-p", "#{client_termtype}"], stdin=subprocess.DEVNULL,
                                      capture_output=True, text=True, timeout=2).stdout
            except (OSError, ValueError, subprocess.SubprocessError):
                name = ""
        m = re.match(r"(\w+)[ (](\d+)(?:\.(\d+))?", name)
        self.fine = bool(m) and (int(m[2]), int(m[3] or 0)) >= BLOCKS.get(m[1], (1 << 30,)) and bool(re.search(r"\x1b\[\d+;2R", got))

    def size(self):
        try:
            cols, rows = os.get_terminal_size(self.fd)
        except OSError:
            cols = rows = 0
        return cols or 80, rows or 24

    def show(self, rows):
        """Writes the cells that differ from what is there."""
        if [len(r) for r in rows] != [len(r) for r in self.shown]:
            self.shown = [[None] * len(r) for r in rows]
            self.write("\x1b[0m\x1b[2J")
        out, pen = [], None
        for y, (new, old) in enumerate(zip(rows, self.shown)):
            if new == old:
                continue
            at = -1
            for x, cell in enumerate(new):
                if cell == old[x] or not cell[0]:           # "": the second half of a wide character
                    continue
                if at != x:
                    out.append(f"\x1b[{y + 1};{x + 1}H")
                ch, *look = cell
                if look != pen:
                    out.append(sgr(*look, self.true))
                    pen = look
                out.append(ch)
                at = x + 1 if steady(ch) else -1
        if out:
            self.write("\x1b[?2026h" + "".join(out) + "\x1b[?2026l")        # all at once, where it can
        self.shown = rows


# ---------------------------------------------------------------- the office

class Office(Desk):
    def __init__(self, screen):
        self.screen, self.theme = screen, Look()
        self.start(demo.Reader() if DEMO else macos.Reader(report=False) if macos else Reader())

    def say(self, msg):
        self.toast, self.toast_until = msg, time.time() + TOAST_S

    def read(self):
        off = super().read()
        for s in off.sessions:                              # half an emoji, where a name was cut: no colour for that
            s.name = s.name.encode("utf-8", "replace").decode()
        return off

    def poll(self):
        try:
            super().poll()
        except Exception as e:                              # one odd file: the office stays as it was
            traceback.print_exc()
            self.say(f"cannot read the sessions: {e!r}")
        if macos and not DEMO and self.reader.down():
            self.say(f"{macos.HOST}: {self.reader.remote.error}")

    def frame(self):
        self.tick()
        cols, rows = self.screen.size()
        key = self.static_key(cols, rows, self.screen.fine)
        if key != self.cache_key:
            self.L = self.theme.layout(cols * cells.CW, rows * cells.CH, self.off, self.private)
            self.cache, self.cache_key = cells.Canvas(cols, rows, self.screen.fine), key
            toast = self.toast if time.time() < self.toast_until else ""
            self.hits = self.theme.draw_static(self.cache, self.L, self.off, self.compact.st, toast, self.private)
        cv = self.cache.copy()
        self.theme.draw_dynamic(cv, self.L, self.off, time.monotonic() - self.t0, self.hover, self.major())
        cut = sum(k.r + k.h > rows for k in self.L.blocks) + sum(e.r + 2 > rows for e in self.L.rest)
        if cut:
            note = terminal.fit(f" {cut} more below: this terminal is too low ", cols)
            cv.text(0, (rows - 1) * cells.CH, note.ljust(cols), terminal.AMBER)
        self.screen.show(cv.done())

    def keys(self, data):
        """True: quit. Answers of the terminal that come late are not keys."""
        return "q" in re.sub(r"\x1b(P.*?(\x1b\\|\Z)|\[[0-?]*[ -/]*[@-~]|.)", "", data, flags=re.S)

    def run(self, wake):
        polled = time.monotonic()
        while True:
            now = time.monotonic()
            if now - polled >= POLL_MS / 1000:
                polled = now
                self.poll()
            self.frame()
            ready = select.select([0, wake], [], [], max(0, now + FRAME_MS / 1000 - time.monotonic()))[0]
            if wake in ready:
                os.read(wake, 1024)
            if 0 in ready:
                data = os.read(0, 4096)
                if not data or self.keys(data.decode("utf-8", "replace")):      # nothing: the terminal is gone
                    return


def main():
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or os.environ.get("TERM", "dumb") == "dumb":
        sys.exit("tui.py draws on a terminal: start it in one, without redirecting its input or output.")
    screen, (r, w) = Screen(), os.pipe()
    os.set_blocking(w, False)

    def stop(n, _):
        sys.exit(128 + n)

    def suspend(n, _):
        screen.leave()
        signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTSTP)

    def resume(n, _):                                       # after Ctrl+Z, or when something else had stopped it
        signal.signal(signal.SIGTSTP, suspend)
        screen.leave()
        screen.enter()

    err = sys.stderr
    try:
        signal.set_wakeup_fd(w)
        signal.signal(signal.SIGINT, signal.default_int_handler)        # a script may have started us with it ignored
        for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            signal.signal(n, stop)
        signal.signal(signal.SIGTSTP, suspend)
        signal.signal(signal.SIGCONT, resume)
        signal.signal(signal.SIGWINCH, lambda *_: None)     # it wakes select()
        screen.enter()
        log = open(os.path.join(macos.CACHE, "tui.log") if macos else os.devnull, "w", buffering=1)
        sys.stdout = sys.stderr = log                       # what the office prints does not belong on the screen
        Office(screen).run(r)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        if e.errno not in (errno.EIO, errno.ENXIO, errno.EPIPE):        # these: the terminal is gone
            raise
    finally:
        for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT, signal.SIGTSTP, signal.SIGCONT):
            signal.signal(n, signal.SIG_IGN)
        screen.leave()
        sys.stderr = err                                    # for a traceback


if __name__ == "__main__":
    main()
