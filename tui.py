#!/usr/bin/env python3
"""Agent Office in a terminal: the Terminal look (office/themes/terminal.py) drawn with characters instead of
cairo, see office/cells.py. Python 3.9 or later, nothing else to install.

  python3 tui.py            the sessions of this machine: on a Mac found like mac.py does (AGENT_OFFICE_HOST
                            adds those of a Linux machine), on Linux from the status writer
  python3 tui.py --demo     a made-up office, reads nothing

Mouse:  as in the window: click, drag to pin, right-click for a menu, hold still for the details. The wheel scrolls.
Keys:   ? lists them.
Over SSH a click opens nothing on the machine it runs on: a session in tmux takes over this terminal until you
detach, or the tmux around the office switches to it; for all else there is a message.
The settings are the window's (settings.json). Its other look, Orbital Lab, needs the window.

The office is black like the window, also on a light or translucent terminal. The terminal is asked for its
name (XTVERSION; inside tmux, tmux knows it): one that is known to draw the 2 x 4 block characters of Unicode 16
itself gets those, any other the 2 x 2 ones that every font has. One that has a name, or says so in COLORTERM,
gets 24-bit colours, any other the 256 colours."""
import base64
import codecs
import contextlib
import dataclasses
import errno
import functools
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import threading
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
from office import cells, demo, kit, model, pins, render, tmux  # noqa: E402
from office.desk import APP, DEMO, FRAME_MS, HOLDS, POLL_MS, WEB, Desk, bot_desktop, claude_link  # noqa: E402
from office.themes import terminal  # noqa: E402
from office.themes.terminal import AMBER, BRIGHT, CH, CW, DIM, FG  # noqa: E402

BLOCKS = {"ghostty": (1, 2), "kitty": (0, 40), "foot": (1, 20), "VTE": (7800, 0)}   # draw the 2 x 4 blocks themselves since


QUICK_S = 0.03                  # from a change to the next frame
UNKNOWN = "tmux does not tell whether you are at this machine"
TIP_S, GONE_S = 0.6, 15         # the pointer rests this long: a tooltip, for so long; it may have left the terminal

HELP = """\
arrows, Tab     choose a session, an inbox row or the bot
Enter           open it, like a click
Space           its details
c               its compact control
p               pin it where it is, or unpin it
-  +            move it one place and pin it there
m               its menu
o               the office's menu
t               the other characters
h, Ctrl+H       private mode: hide the texts
U               unpin all sessions
PgUp PgDn Home End, wheel   scroll
Esc             close, cancel
q, Ctrl+C       quit"""


class Look(terminal.Terminal):
    """The Terminal look on cells of a given size: it is the layout that has to fit, not the text."""
    SIZES = (True, (CW,)), (False, (CW,))

    @staticmethod
    def _px(cw, rc):
        return cells.SW                 # a block for every pixel of a sprite

    @staticmethod
    def _bot_scale(L, sc):
        return cells.SW / 1.5 / 2.4     # three of his pixels to two blocks: larger does not fit

    @staticmethod
    def _lit(cr, L, c, r, w, h):
        # whole cells: a letter that is half in the band would become a block
        cr.set_source_rgba(1, 1, 1, 0.06)
        cr.rectangle(L.x(c - 1), L.y(r), (w + 2) * CW, h * CH)
        cr.fill()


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
        self.fd, self.was, self.shown = os.dup(1), None, []
        self.true, self.fine = os.environ.get("COLORTERM") in ("truecolor", "24bit"), False
        self.asked = self.answers = self.lent = False
        self.said = ""

    def write(self, s, wait=None):
        data = s.encode("utf-8", "replace")
        while data:
            if not select.select([], [self.fd], [], wait)[1]:
                raise TimeoutError("the terminal does not take anything")
            data = data[os.write(self.fd, data):]

    def enter(self):
        self.was = termios.tcgetattr(0)
        tty.setcbreak(0)
        mode = termios.tcgetattr(0)
        mode[0] &= ~termios.IXON                            # else Ctrl+S freezes the office
        mode[3] &= ~termios.IEXTEN
        termios.tcsetattr(0, termios.TCSANOW, mode)
        # the other screen, no cursor, no wrapping; all of the mouse, and pasted text marked as such
        self.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1000h\x1b[?1003h\x1b[?1006h\x1b[?2004h")
        self.shown = []
        if not self.asked:
            self.asked = True
            self.ask()

    def leave(self):
        if self.was is None:
            return
        with contextlib.suppress(OSError):                  # gone, or frozen: that must not hold us
            self.write("\x1b[?2026l\x1b[?2004l\x1b[?1006l\x1b[?1003l\x1b[?1000l\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l", 2)
            if self.answers:                               # until it has seen that, it may still report the mouse
                self.write("\x1b[c", 1)
                self.answer(0.5)
        with contextlib.suppress(termios.error):
            termios.tcflush(0, termios.TCIFLUSH)            # what it still had to say is not for the shell
            termios.tcsetattr(0, termios.TCSANOW, self.was)
        self.was = None

    def ask(self):
        """Its name, where the cursor is after a 2 x 4 block (an old tmux drops those), and what every terminal
        answers, to know when to stop waiting."""
        self.write("\x1b[>q\r\U0001cd00\x1b[6n\x1b[c")
        got = self.said = self.answer(1)
        self.answers = bool(got)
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

    @staticmethod
    def answer(wait):
        """What the terminal says until it has answered to CSI c."""
        got, end = "", time.monotonic() + wait
        while not re.search(r"\x1b\[\?[\d;]*c", got) and select.select([0], [], [], max(0, end - time.monotonic()))[0]:
            more = os.read(0, 1024)
            if not more:
                break
            got += more.decode("utf-8", "replace")
        return got

    def lend(self, argv, env):
        """The terminal to another program until that ends; returns what it complained about, if it failed."""
        self.leave()
        self.lent = True
        with tempfile.TemporaryFile() as err:
            p = subprocess.Popen(argv, stdin=0, stdout=self.fd, stderr=err, env=env)
            try:
                while True:
                    _, st = os.waitpid(p.pid, os.WUNTRACED)
                    if not os.WIFSTOPPED(st):
                        break
                    os.kill(p.pid, signal.SIGTERM)          # tmux' own Ctrl+Z: there is no shell to come back from
                    os.kill(p.pid, signal.SIGCONT)
                p.returncode = st
            finally:
                if p.returncode is None:                    # we have to go: it cleans up the terminal first
                    p.terminate()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        p.wait(2)
                self.lent = False
            err.seek(0)
            msg = err.read().decode("utf-8", "replace").strip()
        self.enter()
        return st and (msg or f"{os.path.basename(argv[0])} failed")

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


# ---------------------------------------------------------------- keys and mouse

TOKEN = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])"                                    # 1-4: the mouse
                   r"|\x1b\[M...|\x1b[P\]X^_].*?(?:\x1b\\|\x07)"                           # an old mouse; answers that come late
                   r"|\x1b[\[O]([0-?]*[ -/]*[@-~])|(\x1b(?=\x1b)|\x1b[^\x1b\[OP\]X^_]|[^\x1b])", re.S)   # 5: named keys; 6: others
NAMES = {"A": "up", "B": "down", "C": "right", "D": "left", "Z": "back", "H": "home", "F": "end", "1~": "home", "4~": "end",
         "7~": "home", "8~": "end", "5~": "pgup", "6~": "pgdn", "1;2A": "-", "1;2D": "-", "1;2B": "+", "1;2C": "+"}
SAME = {"\t": "tab", "\r": "enter", "\n": "enter", " ": "space", "i": "space", "\x1b": "esc", "\x08": "h", "H": "h", "T": "t"}
PASTE, PASTED = "\x1b[200~", "\x1b[201~"             # around pasted text; [ 2 0 1 ~ are no keys, a piece may come late


class Input:
    """Bytes of the terminal as [("mouse", button, column, row, went up) or ("key", name)]."""

    def __init__(self):
        self.buf, self.decode = "", codecs.getincrementaldecoder("utf-8")("replace").decode
        self.pasting, self.late = False, ""

    def feed(self, data):
        new = self.decode(data)
        self.buf += new
        if self.late:                                       # rest() gave up on the start of this
            self.late += new
            if self.late.startswith(PASTE):
                self.buf, self.late = self.late, ""
            elif not PASTE.startswith(self.late):
                self.late = ""
        out, at = [], 0
        while True:
            if self.pasting:                                # nothing of it is a key, however many reads it takes
                end = self.buf.find(PASTED, at)
                if end < 0:
                    at = max(at, len(self.buf) - len(PASTED) + 1)
                    break
                self.pasting, at = False, end + len(PASTED)
            m = TOKEN.match(self.buf, at)
            if not m:
                break
            at = m.end()
            if m[0] == PASTE:
                self.pasting = True
            elif m[1]:
                out.append(("mouse", int(m[1]), int(m[2]) - 1, int(m[3]) - 1, m[4] == "m"))
            elif m[5] in NAMES:
                out.append(("key", NAMES[m[5]]))
            elif m[6]:
                out.append(("key", SAME.get(m[6], m[6])))
        self.buf = self.buf[at:]
        return out

    def rest(self, waited):
        """Nothing came after it: an Esc of its own, or half of something to forget. Pasted text may take longer."""
        if self.pasting or waited < (0.1 if self.buf == "\x1b" else 1):
            return []
        buf, self.buf = self.buf, ""
        self.late = buf
        return [("key", "esc")] if buf == "\x1b" else []


# ---------------------------------------------------------------- the office

@dataclasses.dataclass
class Menu:
    col: int
    row: int
    entries: list                   # (label, what it does)
    at: int = 0
    pressed: bool = False
    box: tuple = (0, 0, 0, 0, 0)    # where it was drawn


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def printable(name):
    """Without control characters, which would reach a terminal's title, and without half an emoji, where it was cut."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", name).encode("utf-8", "replace").decode()


def link_of(s):
    """The page of a session, for a browser anywhere."""
    url = getattr(s, "web", "") or s.url
    return WEB + url[len(APP):] if url.startswith(APP) else url


def bottom(L):
    return max((sum(part[:2]) for part in (L.inbox, L.deck, L.rest_box) if part), default=L.empty_row + 1)


class Office(macos.Clicks if macos and not DEMO else Desk):
    """Screen rows and rows of the office differ by self.scroll below the header, which stays; the hit areas,
    and everything of Desk, count in the office's."""

    def __init__(self, screen):
        self.screen, self.theme, self.input = screen, Look(), Input()
        self.input.feed(screen.said.encode())               # the start of a paste may be in there
        self.dirty = self.quit = self.seek = self.details = self.help = False
        self.scroll = self.head = self.room = self.tall = 0
        self.mouse, self.moved, self.slid = None, 0.0, 0.0      # the pointer's cell; when it last moved, and an edge scrolled
        self.sel = self.menu = self.going = self.ssh = None
        self.start(demo.Reader() if DEMO else macos.Reader(report=False) if macos else model.Reader())

    # ------------------------------------------------------------ data
    def read(self):
        off = super().read()
        panes = {} if macos or DEMO else tmux.tmux_panes()
        for i in off.items:
            i.who = printable(i.who)                        # a session's row has its name
        for s in off.sessions:
            s.name = printable(s.name)
            s.tmux = getattr(s, "tmux", ())                 # on a Mac its reader knows
            if panes and not s.host:
                s.tmux, shown = panes.get(tmux.tty_of(s.pid), ((), []))
                s.clients = len(shown)
        return off

    def poll(self):
        self.ssh = None
        try:
            super().poll()
        except Exception as e:                              # one odd file: the office stays as it was
            traceback.print_exc()
            self.say("cannot read the sessions" + self.why(repr(e)))

    def why(self, msg):
        """The end of a message that says what failed: it may quote a link or another text."""
        return "." if self.private else f": {msg}"

    def far(self):
        """Over SSH, or tmux does not tell (UNKNOWN): nothing may open on this machine's screen."""
        if self.ssh is None:
            over = tmux.over_ssh()
            self.ssh = UNKNOWN if over is None else over
        return self.ssh

    def redraw(self):
        self.dirty = True

    # ------------------------------------------------------------ one frame
    def frame(self):
        self.tick()
        cols, rows = self.screen.size()
        toast = self.toast if time.time() < self.toast_until else ""
        key = self.static_key(cols, rows, self.screen.fine)
        if key != self.cache_key:
            self.L = L = self.theme.layout(cols * CW, rows * CH, self.off, self.private)
            self.tall = max(rows, bottom(L))
            self.cache, self.cache_key = cells.Canvas(cols, self.tall, self.screen.fine), key
            fits = terminal.cells(toast) <= L.left[1]
            self.hits = self.theme.draw_static(self.cache, L, self.off, self.compact.st, toast if fits else "", self.private)
            for hint in ("? keys", "?"):                    # at the end of the title, if that leaves room
                x = min(sum(L.left), 50) - len(hint)
                if x > 1 and all(c[0] == " " for c in self.cache.cells[0][x - 1:x + len(hint)]):
                    self.cache.text(x * CW, 0, hint, DIM)
                    self.hits.append(("keys", None, (x * CW, 0, len(hint) * CW, CH)))
                    break
            self.drawn = self.off
        self.renew_hits()
        self.room = rows - (self.tall > rows)               # the last row says what is further down
        self.head = self.L.head if self.tall > rows and rows > self.L.head + 6 else 0
        self.slide()
        self.pointer()
        lo, hi = self.head + self.scroll, self.room + self.scroll
        L = self.L if self.tall == rows else dataclasses.replace(
            self.L, blocks=[k for k in self.L.blocks if k.r + k.h > lo and k.r <= hi],
            rest=[e for e in self.L.rest if e.r + 2 > lo and e.r <= hi])
        cv = self.cache.copy()
        self.theme.draw_dynamic(cv, L, self.off, time.monotonic() - self.t0, self.hover, self.major())
        hit = self.selected()
        if hit:
            cv.set_source_rgba(1, 1, 1, 0.16)
            cv.rectangle(*hit[2])
            cv.fill()
        drawn, view = cv.done(), cells.Canvas(cols, rows, self.screen.fine)
        view.cells[:self.room] = drawn[:self.head] + drawn[lo:hi]
        if self.tall > rows:
            up = sum(b.r < lo for b in self.L.blocks + self.L.rest)
            down = sum(b.r + getattr(b, "h", 2) > hi for b in self.L.blocks + self.L.rest)
            note = "  ".join([f"↑ {up} more above"] * bool(up) + [f"↓ {down} more below"] * bool(down)
                             + ["(wheel, PgUp, PgDn)  ? keys"])
            view.text(0, self.room * CH, terminal.fit(" " + note, cols), AMBER)
        self.over(view, toast, hit)
        self.screen.show(view.cells)
        self.dirty = False

    def slide(self):
        """The part of the office that is shown: the chosen session in it, and more of it at the edge a drag is at."""
        now = time.monotonic()
        if self.drag and self.mouse and now - self.slid > 0.1:
            self.slid = now
            self.scroll += (self.mouse[1] >= self.room - 1) - (self.mouse[1] <= self.head)
        hit = self.selected()
        if self.seek and hit:
            top, end = int(hit[2][1] // CH), int((hit[2][1] + hit[2][3]) // CH)
            if top >= self.head or not self.head:
                self.scroll = min(max(self.scroll, end - self.room), top - self.head)
        self.seek = False
        self.scroll = max(0, min(self.scroll, self.tall - self.room))

    def over(self, view, toast, hit):
        """What lies on top: where a drag would go, the menu, the details, a message too long for the header."""
        if self.drag:
            s, x, y = self.drag
            at, slot, bar = self.target(s, x, y)
            if bar:
                x0, y0, x1, y1 = (int(v // n) for v, n in zip(bar, (CW, CH, CW, CH)))
                for r in range(y0, y1 + (x0 != x1)):
                    if self.head <= r - self.scroll < self.room:
                        view.text(x0 * CW, (r - self.scroll) * CH, "━" * (x1 - x0) or "┃", AMBER, True)
            col, row = self.mouse or (0, 0)
            self.box(view, col + 2, row + 1, [self.drag_label(s, at, slot)], AMBER)
        elif self.menu:
            m = self.menu
            m.box = self.box(view, m.col, m.row, [label for label, _ in m.entries], AMBER, m.at, raw=True)
        elif self.help:
            self.box(view, 2, 1, HELP.splitlines(), AMBER, raw=True)
        elif hit and self.details:
            _, _, (x, y, w, h) = hit
            row = (y + h) // CH - (self.scroll if y >= self.head * CH else 0)
            self.box(view, int(x // CW) + 2, int(row), self.tip(*hit[:2]).splitlines(), above=int(h // CH))
        else:
            if self.mouse and TIP_S <= time.monotonic() - self.moved < TIP_S + GONE_S:
                col, row = self.mouse
                text = self.tip(*self.hit(*self.at(col, row)))
                if text:
                    self.box(view, col + 1, row + 1, text.splitlines(), above=1)
                    return
            if toast and terminal.cells(toast) > self.L.left[1]:
                self.box(view, 0, view.rows, [toast], AMBER)

    def box(self, view, col, row, lines, color=DIM, pick=None, above=0, raw=False):
        """Lines in a box at that cell, or above the thing there; moved to where it fits. raw: cut, not wrapped.
        Returns its rectangle and the first line it shows."""
        room = min(72, view.cols - 4)
        if room < 4 or view.rows < 3:
            return 0, 0, 0, 0, 0
        lines = [part for line in lines for part in ([terminal.fit(line, room)] if raw else
                                                     terminal.wrap(terminal.clean(line), room, 6))] or [""]
        n = min(len(lines), view.rows - 2)
        first = max(0, pick - n + 1) if pick is not None else 0         # a menu in a very low terminal
        w, h = max(map(terminal.cells, lines)) + 4, n + 2
        if row + h > view.rows and row - above - h >= 0:
            row -= above + h
        col, row = max(0, min(col, view.cols - w)), max(0, min(row, view.rows - h))
        view.box(col, row, w, h, color)
        for i, line in enumerate(lines[first:first + n]):
            on = first + i == pick
            view.text((col + 2) * CW, (row + 1 + i) * CH, line, AMBER if on else BRIGHT if pick is not None else FG, on)
        return col, row, w, h, first

    # ------------------------------------------------------------ the mouse
    def at(self, col, row):
        """The middle of a cell of the screen, in the office's units; outside it on the last row, if that is a note."""
        if self.press:
            row = min(row, self.room - 1)
        return col * CW + CW / 2, (row + (self.scroll if row >= self.head else 0)) * CH + CH / 2 if row < self.room else -CH

    def pointer(self):
        """The office may have moved below it."""
        if self.mouse and self.L:
            x, y = self.at(*self.mouse)
            if self.press:
                self.drag_by(x - self.press[0], y - self.press[1])
            elif not self.menu:
                self.point(x, y)

    def on_mouse(self, button, col, row, up):
        moved, wheel = button & 32, button & 64
        if moved and self.mouse == (col, row):
            return
        self.mouse = col, row
        if wheel:
            if button & 3 < 2:
                self.wheel(3 if button & 1 else -3)
            return
        right = button & 3 == 2 or button & 19 == 16        # Ctrl+click is a right click on a Mac
        self.moved = time.monotonic() if moved else float("inf")        # a click puts the tooltip away
        if not moved and not up:
            self.sel, self.details = None, False
            if self.toast_long():
                self.toast_until = 0
            if self.help:
                self.help = False
                self.redraw()
                return
        if self.menu:
            self.in_menu(col, row, moved, up)
        elif moved:
            self.pointer()
        elif up:
            self.pointer()                                  # it may have come here in one leap
            if self.press:
                x, y = self.at(col, row)
                self.release(x - self.press[0], y - self.press[1])
        elif right:
            self.drop_drag()
            kind, obj = self.hit(*self.at(col, row))
            self.open_menu(obj if kind in HOLDS else None, col + 1, row + 1)
        elif button & 3 == 0:
            self.press_at(*self.at(col, row))
        if self.menu or not moved:
            self.redraw()

    def toast_long(self):
        return self.L and terminal.cells(self.toast) > self.L.left[1]

    def wheel(self, n):
        self.scroll = max(0, min(self.scroll + n, self.tall - self.room))
        self.redraw()

    # ------------------------------------------------------------ the menus
    def open_menu(self, s, col, row):
        """A session's own; else the office's, which is the window's palette and title bar."""
        if s and not render.is_coord(s):
            self.menu_sid = s.sid
            entries = [(label, lambda at=at: self.pin_from_menu(at) if at else self.unpin(self.menu_sid))
                       for label, at in self.pin_menu(s)]
        else:
            def mark(on):
                return "● " if on else "  "
            entries = [(mark(name == render.CAST) + label, lambda name=name: self.set_cast(name))
                       for name, label in render.CASTS.items()]
            entries += [(mark(self.private) + "Private mode", lambda: self.set_private(not self.private)),
                        ("  Unpin all sessions", self.unpin_all), ("  Keys", self.show_help),
                        ("  Quit Agent Office", self.leave)]
        self.menu = Menu(col, row, entries)
        self.redraw()

    def in_menu(self, col, row, moved, up):
        m = self.menu
        c, r, w, h, first = m.box
        i = first + row - r - 1 if c <= col < c + w and 0 < row - r < h - 1 else None
        if i is not None and i < len(m.entries):
            m.at = i
        if moved:
            return
        if not up:
            m.pressed = True
            if i is None:
                self.menu = None
        elif m.pressed and i is not None:
            self.choose()

    def choose(self):
        m, self.menu = self.menu, None
        m.entries[m.at][1]()
        self.seek = True
        self.redraw()

    def show_help(self):
        self.help = True

    def leave(self):
        self.quit = True

    # ------------------------------------------------------------ the keys
    def places(self):
        """What the keys can choose, in reading order."""
        return sorted((h for h in self.hits if h[0] in ("session", "item", "bot")), key=lambda h: (h[2][1], h[2][0]))

    def selected(self):
        """The hit area of what is chosen; None when it is gone."""
        return self.sel and next(iter(self.called(self.sel[0])[self.sel[1]:]), None)

    def called(self, name):
        """The hit areas of that name; rows may share an id, or have none."""
        return [h for h in self.hits if self.name_of(h) == name]

    @staticmethod
    def name_of(hit):
        return hit[0], getattr(hit[1], "sid", "") or getattr(hit[1], "id", "")

    def select(self, hit):
        if hit:
            name = self.name_of(hit)
            self.sel, self.mouse, self.seek = (name, self.called(name).index(hit)), None, True
            self.set_hover(None)

    def step(self, key):
        """The next one in that direction."""
        spots, now = self.places(), self.selected()
        if not now:
            start = [h for h in spots if h[0] != "bot"] or spots
            self.select(start[-1 if key in ("up", "back") else 0] if start else None)
            return
        if key in ("tab", "back"):
            i = next(i for i, h in enumerate(spots) if h[2] == now[2])
            self.select(spots[(i + (1 if key == "tab" else -1)) % len(spots)])
            return
        x, y, w, h = now[2]

        def far(hit):
            hx, hy, hw, hh = hit[2]
            dx = abs(hx + hw / 2 - x - w / 2)
            ahead = {"down": hy - y - h, "up": y - hy - hh, "right": hx - x - w, "left": x - hx - hw}[key]
            if ahead < 0 or key in ("left", "right") and not (hy < y + h and y < hy + hh):
                return None
            return ahead, dx
        self.select(min((p for p in spots if far(p) is not None), key=far, default=None))

    def on_key(self, key):
        if self.toast_long():
            self.toast_until = 0
        if key == "esc":
            if self.drag or self.press:
                self.drop_drag()
            elif self.menu or self.help or self.details:
                self.menu, self.help, self.details = None, False, False
            else:
                self.sel = None
        elif key == "q":
            self.leave()
        elif self.menu:
            if key in ("up", "down", "tab", "back"):
                self.menu.at = (self.menu.at + (1 if key in ("down", "tab") else -1)) % len(self.menu.entries)
            elif key in ("enter", "space"):
                self.choose()
        elif self.help:
            self.help = False
        elif key in ("up", "down", "left", "right", "tab", "back"):
            self.step(key)
        elif key in ("pgup", "pgdn"):
            self.wheel((self.room - self.head - 2) * (1 if key == "pgdn" else -1))
        elif key in ("home", "end"):
            self.wheel(self.tall if key == "end" else -self.tall)
        elif key == "?":
            self.show_help()
        elif key == "h":
            self.set_private(not self.private)
        elif key == "t":
            names = list(render.CASTS)
            self.set_cast(names[(names.index(render.CAST) + 1) % len(names)])
            self.say(f"Characters: {render.CASTS[render.CAST]}")
        elif key == "U":
            self.unpin_all()
        elif key == "o":
            self.open_menu(None, 2, 1)
        elif key in ("enter", "space", "m", "p", "c", "-", "+"):
            self.with_selected(key)
        self.redraw()

    def with_selected(self, key):
        hit = self.selected()
        if not hit:
            self.say("Choose a session first: arrows or Tab.")
            return
        kind, s, (x, y, w, h) = hit
        if key == "enter":
            self.act(kind, s)
        elif key == "space":
            self.details = not self.details
        elif key == "m":
            row = (y + h) // CH - (self.scroll if y >= self.head * CH else 0)
            self.open_menu(s if kind == "session" else None, int(x // CW) + 2, int(row))
        elif kind != "session":
            self.say("That works on sessions.")
        elif key == "c":
            on = kit.compact_state(s, self.compact.st.get(s.sid))[1] or macos and not DEMO     # there it only explains itself
            self.act("compact" if on else "compact-off", s)
        elif render.is_coord(s):
            self.say(f"{s.name} always sits first on deck.")
        else:
            self.seek, now = True, pins.spot(self.off, s.sid)
            at, slot = now or (pins.DECK, 0)
            if key == "p":
                if s.sid in pins.owners(self.off):
                    self.unpin(s.sid)
                else:
                    self.pin(s, at, slot)
                return
            deck = sum(not render.is_coord(k.s) for k in self.L.blocks)
            slot += 1 if key == "+" else -1
            if at == pins.REST and slot < 0:
                at, slot = pins.DECK, deck
            elif at == pins.DECK and slot >= deck:
                at, slot = pins.REST, 0
            self.pin(s, at, max(0, slot))

    # ------------------------------------------------------------ what a click opens
    def act(self, kind, obj):
        self.ssh = None                                     # whoever clicks now may sit somewhere else than before
        if kind == "keys":
            self.show_help()
        else:
            super().act(kind, obj)

    def focus(self, s):
        if s.pid > 0 and not s.host and not alive(s.pid):
            self.say(f"{s.name} has ended.")
        elif not self.far():
            super().focus(s)
        elif s.tmux:
            self.going = s                                  # once this click is dealt with
        elif link_of(s):
            self.open_link(link_of(s))
        else:
            self.say(f"{s.name} does not run in tmux" + (", or not on this machine" if s.host else "")
                     + (f", and {UNKNOWN}." if self.far() == UNKNOWN else ": over SSH there is no way to show it here."))

    def go(self, s):
        """Over SSH: the session in this terminal, or in the tmux client that shows the office."""
        sock, pane = s.tmux
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        there = [tmux.TMUX, "-u", "-S", sock, "attach-session", "-t", pane]
        if not os.environ.get("TMUX"):
            msg = self.screen.lend(there, env)
            if msg and "unsuitable terminal" in msg:        # not known on this machine, like Ghostty's own
                msg = self.screen.lend(there, dict(env, TERM="xterm-256color"))
            self.mouse = None
            self.poll()
        else:
            try:
                _, name, ours = tmux.client()
                if os.path.realpath(ours) == os.path.realpath(sock):
                    argv = [tmux.TMUX, "-S", sock, "switch-client", "-c", name, "-t", pane]
                else:                                       # another server: this client goes there, and comes back here
                    back = [tmux.TMUX, "-u", "-S", ours, "attach-session", "-t", os.environ["TMUX_PANE"]]
                    argv = [tmux.TMUX, "-S", ours, "detach-client", "-t", name, "-E",
                            f"env -u TMUX {shlex.join(there)}; exec env -u TMUX {shlex.join(back)}"]
                msg = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5).stderr.strip()
            except (OSError, KeyError, ValueError, subprocess.SubprocessError) as e:
                msg = str(e)
        if msg:
            self.say(f"{s.name}: {msg.splitlines()[-1][:200]}")

    def open_link(self, url):
        if self.far():
            self.copy(url)
            self.say((f"Not opened: {UNKNOWN}. The link" if self.far() == UNKNOWN else
                      "Links open on your own machine only. This one") + " was sent to your clipboard" + self.why(url))
        elif not re.match(r"[A-Za-z][\w+.-]*:", url):
            self.say("Not a link" + self.why(url))
        elif macos:
            self.open(url)
        else:
            self.spawn(["xdg-open", url])

    def open_remote(self, url):
        """Only on Linux: in the Claude app when it is there, or the page."""
        try:
            app = subprocess.run(["xdg-mime", "query", "default", "x-scheme-handler/claude"], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            app = ""
        self.open_link(app and claude_link(url) or url)

    def open_bot(self):
        if self.far():
            self.say(f"{render.BOT_APP} not opened: {UNKNOWN}." if self.far() == UNKNOWN else
                     f"{render.BOT_APP} opens on your own machine only, not over SSH.")
        elif macos:
            super().open_bot()
        else:                                               # in a scope of its own, not in this terminal's
            scope = ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"] if shutil.which("systemd-run") else []
            self.spawn([*scope, "gtk-launch", bot_desktop()])

    def spawn(self, argv):
        def run():
            with tempfile.TemporaryFile() as err:
                try:
                    code = subprocess.run(argv, stdin=subprocess.DEVNULL, stderr=err, start_new_session=True).returncode
                    err.seek(0)
                    msg = (err.read().decode("utf-8", "replace").strip().splitlines() or [f"exit status {code}"])[-1] if code else ""
                except OSError as e:
                    msg = str(e)
            if msg:
                self.say("Nothing opened" + self.why(msg[:200]))
        threading.Thread(target=run, daemon=True).start()

    def copy(self, text):
        """To the clipboard: the desktop's own tool, else through the terminal (OSC 52), which may refuse without a word."""
        self.copied = False
        tools = ([["wl-copy"]] if os.environ.get("WAYLAND_DISPLAY") else []) + \
                ([["xclip", "-selection", "clipboard"], ["xsel", "-ib"]] if os.environ.get("DISPLAY") else [])
        if self.far():
            tools = []
        if os.environ.get("TMUX"):                          # it keeps OSC 52 of its programs to itself
            tools.append([tmux.TMUX, "load-buffer", "-w", "-"])
        for argv in tools:
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                if subprocess.run(argv, input=text.encode(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=2).returncode == 0:
                    self.copied = argv[0] != tmux.TMUX
                    return
        self.screen.write(f"\x1b]52;c;{base64.b64encode(text.encode()).decode()}\x07")

    def handoff(self, s):
        if self.far() and not s.tmux:                       # nowhere to go, and its link must not take the clipboard
            self.copy("/compact")
            self.compact.finish(s.sid, ".done")
        else:
            super().handoff(s)
        if not self.copied:
            self.say(f"{s.name}: /compact sent to your terminal's clipboard. If pasting it does nothing, type it.")

    # ------------------------------------------------------------ what the details say
    def tip(self, kind, obj):
        if kind == "keys":
            return None
        if kind == "item" and self.private:
            return terminal.HIDDEN
        text = super().tip(kind, obj)
        if self.private and text:
            text = re.sub("(?s)(Compact failed): .*", r"\1", text)
        if kind == "bot" and self.far():
            text = text.partition(" Click:")[0]
        if kind == "session" and obj.clients and not macos:
            text += f"\ntmux: attached in {obj.clients} terminal{'s' if obj.clients > 1 else ''}"
        return text

    def click_does(self, s):
        if DEMO or not self.far():
            return super().click_does(s)
        if s.tmux:
            return "switch this tmux to it" if os.environ.get("TMUX") else "attach to it here, until you detach"
        return "get its link" if link_of(s) else "nothing, it does not run in tmux"

    def set_private(self, on):
        if on:
            self.toast_until = 0                            # it may hold a link
        super().set_private(on)

    # ------------------------------------------------------------
    def run(self, wake):
        polled = drawn = came = time.monotonic()
        while not self.quit:
            now = time.monotonic()
            if now - polled >= POLL_MS / 1000:
                polled = now
                self.poll()
            due = drawn + (QUICK_S if self.dirty else FRAME_MS / 1000)
            if now >= due:
                drawn = now
                self.frame()
                due = now + FRAME_MS / 1000
            if self.input.buf == "\x1b" and not self.input.pasting:     # the Esc key, or the start of another one
                due = min(due, came + 0.1)
            ready = select.select([0, wake], [], [], max(0, due - time.monotonic()))[0]
            if wake in ready:
                os.read(wake, 1024)
                self.dirty = True                           # another size, most likely; or we were away, and back
                self.screen.shown = []                      # in the middle of a frame
            events = []
            if 0 in ready:
                data = os.read(0, 4096)
                if not data:                                # the terminal is gone
                    return
                came, events = time.monotonic(), self.input.feed(data)
            elif self.input.buf:
                events = self.input.rest(time.monotonic() - came)
            for what, *args in events:
                if self.dirty and not (what == "mouse" and args[0] & 32):
                    self.frame()                            # it counts on what the one before it changed
                self.on_mouse(*args) if what == "mouse" else self.on_key(*args)
                if self.quit:
                    break
            if self.going:
                s, self.going = self.going, None
                self.go(s)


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
        time.sleep(0.1)                                     # here it stops, if there is a shell to bring it back
        if screen.was is None:
            resume(n, _)

    def resume(n, _):                                       # after Ctrl+Z, or when something else had stopped it
        signal.signal(signal.SIGTSTP, suspend)
        if not screen.lent:
            screen.leave()
            screen.enter()

    err = os.dup(2)
    try:
        signal.set_wakeup_fd(w)
        signal.signal(signal.SIGINT, signal.default_int_handler)        # a script may have started us with it ignored
        for n in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
            signal.signal(n, stop)
        signal.signal(signal.SIGTSTP, suspend)
        signal.signal(signal.SIGCONT, resume)
        signal.signal(signal.SIGWINCH, lambda *_: None)     # it wakes select()
        screen.enter()
        with open(os.path.join(macos.CACHE, "tui.log") if macos else os.devnull, "w") as log:
            for fd in (1, 2):                               # what the office prints, or a program it starts, does not
                os.dup2(log.fileno(), fd)                   # belong on the screen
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
        sys.stdout.flush()
        os.dup2(screen.fd, 1)
        os.dup2(err, 2)                                     # for a traceback


if __name__ == "__main__":
    main()
