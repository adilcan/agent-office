#!/usr/bin/env python3
"""Agent Office in a terminal: the Terminal look (office/themes/terminal.py) drawn with characters instead of
cairo, see office/cells.py. Python 3.9 or later, nothing else to install.

  python3 tui.py            the sessions of this machine: on a Mac found like mac.py does (AGENT_OFFICE_HOST
                            adds those of a Linux machine), on Linux from the status writer
  python3 tui.py --demo     a made-up office, reads nothing

Mouse:  as in the window: click, drag to pin, right-click for a menu, hold still for the details. The wheel scrolls.
Keys:   ? lists them.
A click on a session in tmux opens it in here: in a pane beside the office (office/pane.py), or in a small terminal
as a tab. Over SSH a click opens nothing on the machine it runs on: for a session elsewhere there is a message.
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
from office import cells, demo, kit, koi, model, palettes, pane, pins, render, tmux  # noqa: E402
from office.desk import APP, DEMO, FRAME_MS, HOLDS, POLL_MS, WEB, Desk, bot_desktop, claude_link  # noqa: E402
from office.themes import terminal  # noqa: E402
from office.themes.terminal import CH, CW  # noqa: E402  (its colours change: terminal.AMBER, ...)

BLOCKS = {"ghostty": (1, 2), "kitty": (0, 40), "foot": (1, 20), "VTE": (7800, 0)}   # draw the 2 x 4 blocks themselves since


QUICK_S = 0.03                  # from a change to the next frame
SSH = bool(os.environ.get("SSH_CONNECTION"))
UNKNOWN = "tmux does not tell whether you are at this machine"
TIP_S, GONE_S = 0.6, 15         # the pointer rests this long: a tooltip, for so long; it may have left the terminal
OFFICE_MIN, PANE_MIN = 44, 80   # columns of the office beside a session, and of that; for less there are tabs
DEAF_S = 0.5                    # a session has ended while somebody typed: for so long the office does not listen
SWITCH = "\x1d"                 # Ctrl+]: Claude Code, tmux and shells have no use for it
TAB = " Office "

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
k, K            the koi: there or not; how many, a menu
l               the colours, a menu
h, Ctrl+H       private mode: hide the texts
U               unpin all sessions
Ctrl+]          the keys to the open session, and back
<  >  x         move its border, close it (it keeps running)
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


@functools.lru_cache(maxsize=4096)
def only256(look):
    """The SGR codes of a session's cell for a terminal with 256 colours."""
    return re.sub(r"([34]8);2;(\d+);(\d+);(\d+)", lambda m: "%s;5;%d" % (m[1], near256([int(v) for v in m.groups()[1:]])), look)


def steady(ch):
    """Whether every terminal moves on by the cells that the layout counts for ch."""
    return ch < "\u0300" or "\u2500" <= ch <= "\u25ff" or "\u2800" <= ch <= "\u28ff" or "\U0001cd00" <= ch <= "\U0001cde5"


class Screen:
    """The terminal: taken over by enter(), given back by leave(), changed cell by cell by show()."""

    def __init__(self):
        self.fd, self.was, self.shown = os.dup(1), None, []
        self.true, self.fine = os.environ.get("COLORTERM") in ("truecolor", "24bit"), False
        self.answers = None                                 # whether it did when last asked; None: not asked yet
        self.tmux = self.images = False
        self.raw = self.extended = False                    # what keys() and extend() have set
        self.cursor = None
        self.input = Input()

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
        mode[0] &= ~(termios.IXON | termios.ICRNL)          # else Ctrl+S freezes the office, and Enter is a Ctrl+J
        mode[3] &= ~termios.IEXTEN
        termios.tcsetattr(0, termios.TCSANOW, mode)
        self.keys(self.raw)
        # the other screen, no cursor, no wrapping; all of the mouse, and pasted text marked as such
        self.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1000h\x1b[?1003h\x1b[?1006h\x1b[?2004h")
        self.shown, self.cursor = [], None
        if self.answers is None:
            self.ask()

    def leave(self):
        if self.was is None:
            return
        with contextlib.suppress(OSError):                  # gone, or frozen: that must not hold us
            self.extend(False, 2)
            self.write("\x1b[?2026l\x1b[?2004l\x1b[?1006l\x1b[?1003l\x1b[?1000l\x1b[0m\x1b[0 q\x1b[?7h\x1b[?25h\x1b[?1049l", 2)
            if self.answers:                                # until it has seen that, it may still report the mouse
                self.write("\x1b[c", 1)
                self.answer()
        with contextlib.suppress(termios.error):
            termios.tcflush(0, termios.TCIFLUSH)            # what it still had to say is not for the shell
            termios.tcsetattr(0, termios.TCSANOW, self.was)
        self.was = None

    def keys(self, raw):
        """raw: Ctrl+C, Ctrl+Z and Ctrl+\\ are keys like the others; else they are signals to the office."""
        self.raw = raw
        with contextlib.suppress(termios.error):
            mode = termios.tcgetattr(0)
            mode[3] = mode[3] & ~termios.ISIG if raw else mode[3] | termios.ISIG
            termios.tcsetattr(0, termios.TCSANOW, mode)

    def extend(self, on, wait=None):
        """Whether it tells Shift+Enter from Enter (modifyOtherKeys), as a tmux with extended-keys asks it to."""
        if on != self.extended:
            self.extended = on
            self.write("\x1b[>4;1m" if on else "\x1b[>4m", wait)

    def ask(self):
        """Its name, where the cursor is after a 2 x 4 block (an old tmux drops those), and what every terminal
        answers, to know when to stop waiting. The office is drawn after that: whoever opens a session there has seen
        it, so the answers are in front of all that is typed into one."""
        self.write("\x1b[>q\r\U0001cd00\x1b[6n\x1b[c")
        got = self.answer()
        self.input.feed(got)                                # the start of a paste may be in there
        got = got.decode("utf-8", "replace")
        name = (re.search(r"\x1bP>\|([^\x1b]*)", got) or ["", ""])[1]
        self.true, self.images = self.true or bool(name), bool(name)        # a nameless one might print an image's data
        self.tmux = name.startswith("tmux")
        if self.tmux and os.environ.get("TMUX"):
            try:
                name = tmux.client("client_termtype")
            except (OSError, ValueError, subprocess.SubprocessError):
                name = ""
        m = re.match(r"(\w+)[ (](\d+)(?:\.(\d+))?", name)
        self.fine = bool(m) and (int(m[2]), int(m[3] or 0)) >= BLOCKS.get(m[1], (1 << 30,)) and bool(re.search(r"\x1b\[\d+;2R", got))

    def answer(self):
        """What the terminal says until it has answered to CSI c."""
        self.answers, got, end = False, b"", time.monotonic() + ANSWER_S
        while select.select([0], [], [], max(0, end - time.monotonic()))[0]:
            more = os.read(0, 1024)
            got += more
            self.answers = bool(re.search(rb"\x1b\[\?[\d;]*c", got))
            if self.answers or not more:
                break
        return got

    def size(self):
        try:
            cols, rows = os.get_terminal_size(self.fd)
        except OSError:
            cols = rows = 0
        return cols or 80, rows or 24

    def image(self, command):
        """A kitty command, past the tmux around us if there is one (its allow-passthrough)."""
        if self.images:
            self.write("\x1bPtmux;%s\x1b\\" % command.replace("\x1b", "\x1b\x1b") if self.tmux else command)

    def show(self, rows, cursor=None):
        """Writes the cells that differ from what is there: (character, colour, colour behind, bold), or of a session
        (character, SGR codes). cursor: its column, row and shape."""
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
                    out.append(sgr(*look, self.true) if len(look) > 1 else
                               "\x1b[%sm" % (look[0] if self.true or ch[0] == pane.IMAGE else only256(look[0])))
                    pen = look
                out.append(ch)
                at = x + 1 if steady(ch) else -1
        if out or cursor != self.cursor:
            if self.cursor:                                 # it does not run along
                out.insert(0, "\x1b[?25l")
            if cursor:
                out.append("\x1b[%d;%dH\x1b[%d q\x1b[?25h" % (cursor[1] + 1, cursor[0] + 1, cursor[2]))
            self.write("\x1b[?2026h" + "".join(out) + "\x1b[?2026l")        # all at once, where it can
        self.shown, self.cursor = rows, cursor


# ---------------------------------------------------------------- keys and mouse

TOKENS = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])|\x1b\[M...|"                                 # 1-4: mouse; an old one
                    r"\x1b[\[O]([0-?]*[ -/]*[@-~])|"                                              # 5: a key with a name
                    r"(\x1b[\[O](?![0-?]*[ -/]*(?:[@-~]|\Z))|\x1b(?=\x1b)|\x1b[^\x1b\[O]|[^\x1b])", re.S)       # 6: others
ANSWER = re.compile(r"\x1b[P\]X^_][^\x1b\x07]*(\x1b\\|\x07|\x1b?\Z)")    # late, no keys. 1: its end, empty while it is to come
ANSWER_S = 3                                         # we wait for it, also at the end of a slow line
NAMES = {"A": "up", "B": "down", "C": "right", "D": "left", "Z": "back", "H": "home", "F": "end", "1~": "home", "4~": "end",
         "7~": "home", "8~": "end", "5~": "pgup", "6~": "pgdn", "1;2A": "-", "1;2D": "-", "1;2B": "+", "1;2C": "+"}
HALF = re.compile(r"\x1b\[?$|\x1b\[<[\d;]*([Mm]|$)|\x1b\[2(0(0(~|$)|$)|$)")      # the start of a mouse report or a paste
SAME = {"\t": "tab", "\r": "enter", "\n": "enter", " ": "space", "i": "space", "\x1b": "esc", "\x08": "h", "H": "h", "T": "t"}
PASTE, PASTED = "\x1b[200~", "\x1b[201~"             # around pasted text
PASTE_MAX = 1 << 20                                  # characters of it


class Input:
    """Bytes of the terminal as [("mouse", button, column, row, went up), ("key", name or None, its bytes) or
    ("paste", all of the text, or None: too long)]. The bytes are a str that encodes back to them (surrogateescape)."""

    def __init__(self):
        self.buf, self.decode = "", codecs.getincrementaldecoder("utf-8")("surrogateescape").decode
        self.pasting, self.pasted, self.late = False, "", ""
        self.given = 0                                      # of buf, what rest() took for keys already

    def feed(self, data, raw=False):
        """raw: the keys are for a session, which gets every byte."""
        self.buf += self.decode(data)
        if self.late and HALF.match(self.late + self.buf):
            self.buf, self.given = self.late + self.buf, len(self.late)
        self.late = ""
        out, at = [], 0
        while True:
            if self.pasting:                                # nothing of it is a key, however many reads it takes
                end = self.buf.find(PASTED, at)
                upto = end if end >= 0 else max(at, len(self.buf) - len(PASTED) + 1)
                self.pasted = (self.pasted + self.buf[at:upto])[:PASTE_MAX + 1]
                at = upto
                if end < 0:
                    break
                out.append(("paste", self.pasted if len(self.pasted) <= PASTE_MAX else None))
                self.pasting, self.pasted, at = False, "", end + len(PASTED)
            answer = None if raw else ANSWER.match(self.buf, at)
            m = answer or TOKENS.match(self.buf, at)
            if not m or answer and m[1] in ("", "\x1b"):
                break
            at = m.end()
            if answer:
                continue
            if m[0] == PASTE:
                self.pasting = True
            elif m[1]:
                out.append(("mouse", int(m[1]), int(m[2]) - 1, int(m[3]) - 1, m[4] == "m"))
            elif m[5]:
                out.append(("key", NAMES.get(m[5]), m[0]))
            elif m[6]:
                out.append(("key", SAME.get(m[6], m[6]), m[0]))
        self.buf = self.buf[at:]
        self.given = max(0, self.given - at)
        return out

    def patience(self, raw):
        """How long the start of something waits for the rest. A session wants Esc and Alt+[ now; in the office an
        Esc takes a little longer."""
        return (0.03 if len(self.buf) < 3 else 1) if raw else 0.1 if self.buf == "\x1b" else 1

    def rest(self, waited, raw):
        """Nothing came after it. Pasted text may take longer. A session gets what may have been typed, that is all but
        half a mouse report; in the office half of something is no key."""
        if self.pasting or waited < self.patience(raw):
            return []
        self.late, self.buf = self.buf, ""
        new = self.late[self.given:]
        if not new or (self.late.startswith("\x1b[<") if raw else self.late != "\x1b"):
            return []
        return [("key", "esc" if new == "\x1b" else None, new)]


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
        self.screen, self.theme, self.input = screen, Look(), screen.input
        self.dirty = self.quit = self.seek = self.details = self.help = False
        self.scroll = self.head = self.room = self.tall = 0
        self.mouse, self.moved, self.slid = None, 0.0, 0.0      # the pointer's cell; when it last moved, and an edge scrolled
        self.sel = self.menu = self.ssh = None
        self.pane = self.guest = None                       # the open session: its terminal, what the last poll has of it
        self.typing = self.beside = False                   # the keys go to it; there is room for both
        self.spot, self.width = (0, 0, 0, 0), 0             # its column, row, columns and rows; the columns asked for
        self.held = None                                    # what the button went down on: office, border, bar or pane
        self.deaf = 0                                       # until then what is typed was meant for a session
        self.view, self.panes = [], {}
        if not macos and not DEMO:                          # on a Mac its reader does that
            self.panes = tmux.tmux_panes()
            threading.Thread(target=self.watch, daemon=True).start()
        self.base = None                                    # the last frame without the koi and what lies on top
        self.start(demo.Reader() if DEMO else macos.Reader(report=False) if macos else model.Reader())

    # ------------------------------------------------------------ data
    def watch(self):
        """Not in the loop that draws: tmux may take its time."""
        while True:
            time.sleep(POLL_MS / 1000)
            self.panes = tmux.tmux_panes()

    def read(self):
        off, panes = super().read(), self.panes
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
        if self.pane:                                       # who is in it: none when Claude Code was left for its shell
            self.guest = next((s for s in self.off.sessions if s.tmux and s.tmux[:2] == self.pane.at[:2]), None)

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
        cols, rows = self.place(*self.screen.size())
        if self.pane and self.typing and not self.beside:
            self.dirty = False
            self.compose()
            return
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
                    self.cache.text(x * CW, 0, hint, terminal.DIM)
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
            view.text(0, self.room * CH, terminal.fit(" " + note, cols), terminal.AMBER)
        self.base = view, toast, hit
        if self.koi:
            self.pond.water(cols, self.room, *self.taken(view))
        self.show_koi()
        self.dirty = False

    # ------------------------------------------------------------ the koi
    def swims(self):
        """Whether they get frames of their own; a slow line has them move with the office's."""
        return self.koi and self.base and not SSH and not (self.pane and self.typing and not self.beside)

    def show_koi(self):
        """The last frame of the office, the koi in its empty cells, and what lies on top of both."""
        base, toast, hit = self.base
        view = base.copy()
        if self.koi:
            self.swim()
            major = self.major()
            for r, c, ch, col in (cell for one in self.pond.cells() for cell in one):
                if not (major and r < self.L.head):         # the banner is over the title
                    view.cells[r][c] = ch, col, base.cells[r][c][2], False
        self.over(view, toast, hit)
        self.view = view.cells
        self.compose()

    def taken(self, view):
        """The cells with something in them, a number for each row, also those that a sprite may move into; and those
        with a border."""
        rows = [sum(1 << c for c, (ch, _, back, _) in enumerate(row) if ch != " " or back != cells.NIGHT and back not in cells.BANDS)
                for row in view.cells[:self.room]]

        def place(r):
            return r if r < self.head else r - self.scroll if r - self.scroll >= self.head else None
        live, lines = (terminal.bits(parts, view.cols, self.room, place) for parts in (self.theme.live(self.L), self.theme.borders(self.L)))
        return [a | b for a, b in zip(rows, live)], lines

    def place(self, cols, rows):
        """Who gets which part of the terminal; returns the office's columns and rows."""
        self.beside = bool(self.pane) and cols > OFFICE_MIN + PANE_MIN
        if not self.pane:
            return cols, rows
        w = min(max(self.width or cols * 3 // 5, PANE_MIN), cols - 1 - OFFICE_MIN) if self.beside else cols
        self.spot = cols - w, 1, w, max(1, rows - 1)
        if self.held != "border":                           # its program draws all of it again for every size
            self.pane.fit(self.spot[2:])
        self.pane.every = 0.03 if self.beside or self.typing else 1
        return (cols - w - 1, rows) if self.beside else (cols, max(1, rows - 1))

    def compose(self):
        """The office and the open session: side by side, or the one with the keys below the tabs."""
        if not self.pane:
            self.screen.show(self.view)
            return
        x, y, w, h = self.spot
        self.pane.fresh, cursor = False, None
        if self.beside or self.typing:
            rows, at = self.pane.view(w, h)
            if at and self.typing and at[0] < w and at[1] < h:
                cursor = x + at[0], y + at[1], self.pane.shape()
        else:
            rows = self.view
        rows = [self.bar(w), *rows]
        if self.beside:
            line = cells.Canvas(1, 1)
            line.text(0, 0, "┃" if self.typing else "│", terminal.AMBER if self.typing else terminal.DIM)
            rows = [left + line.cells[0] + right for left, right in zip(self.view, rows)]
        self.screen.show(rows, cursor)

    def bar(self, cols):
        """The row above the session, bright when it has the keys: with tabs that of the office too."""
        cv, tab = cells.Canvas(cols, 1), 0 if self.beside else len(TAB)
        s, toast = self.guest, self.toast if time.time() < self.toast_until else ""
        name = f" {s.name} · {s.state}" if s else " Claude Code has ended here"
        hint = f"{'Ctrl+] office' if self.typing else 'Ctrl+] or click: type here'}  × "
        if self.pane.back:
            hint = f"↑ {self.pane.back} lines  {hint}"
        if toast and self.typing and tab:                   # the office is not there to show it
            name = " " + toast
        for at, text, on in [(0, TAB, not self.typing)] * bool(tab) + [(tab, name, self.typing)]:
            cv.set_source_rgba(*render.rgb(terminal.AMBER if on else terminal.OFF))
            cv.rectangle(at * CW, 0, (cols - at) * CW, CH)
            cv.fill()
            cv.text(at * CW, 0, terminal.fit(text, cols - at - 3), terminal.BG if on else terminal.FG, on)
        x = cols - terminal.cells(hint)
        if x < tab + terminal.cells(name) + 2:
            hint, x = "× ", cols - 2
        cv.text(x * CW, 0, hint, terminal.BG if self.typing else terminal.FG)
        return cv.cells[0]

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
                        view.text(x0 * CW, (r - self.scroll) * CH, "━" * (x1 - x0) or "┃", terminal.AMBER, True)
            col, row = self.mouse or (0, 0)
            self.box(view, col + 2, row + 1, [self.drag_label(s, at, slot)], terminal.AMBER)
        elif self.menu:
            m = self.menu
            m.box = self.box(view, m.col, m.row, [label for label, _ in m.entries], terminal.AMBER, m.at, raw=True)
        elif self.help:
            self.box(view, 2, 1, HELP.splitlines(), terminal.AMBER, raw=True)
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
                self.box(view, 0, view.rows, [toast], terminal.AMBER)

    def box(self, view, col, row, lines, color=None, pick=None, above=0, raw=False):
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
        view.box(col, row, w, h, color or terminal.DIM)
        for i, line in enumerate(lines[first:first + n]):
            on = first + i == pick
            view.text((col + 2) * CW, (row + 1 + i) * CH, line, terminal.AMBER if on else terminal.BRIGHT if pick is not None else terminal.FG, on)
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
        if self.pane:
            if not self.for_office(button, col, row, up):
                self.mouse = None                           # the office has no pointer
                self.set_hover(None)
                return
            col, row = min(col, self.L.cols - 1), row if self.beside else max(0, row - 1)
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

    def for_office(self, button, col, row, up):
        """Whether the mouse is the office's; if not, it is dealt with here. What the button went down on has it
        until the button is up again."""
        x, y, w, h = self.spot
        part = self.held or ("border" if self.beside and col == x - 1 else "office" if self.beside and col < x else
                             "bar" if row < y else "pane" if self.beside or self.typing else "office")
        press = not up and not button & 96
        self.held = part if press else None if up else self.held
        if part == "border":
            if self.held and button & 32:
                self.width = x + w - 1 - col
            self.redraw()
        elif press and part == "bar" and col >= x + w - 3:
            self.close_pane()
        elif press:
            self.give(part == "pane" or part == "bar" and (self.beside or col >= len(TAB)))
        if part == "pane" and self.pane and (self.typing or button & 64):
            self.pane.mouse(button, max(0, min(col - x, w - 1)), max(0, min(row - y, h - 1)), up, w, h)
        return part == "office"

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
            entries += [(mark(self.koi) + "Koi", lambda: self.set_koi(not self.koi)),
                        ("  How many koi…", lambda: self.open_counts(col, row)),
                        ("  Colours…", lambda: self.open_colors(col, row)),
                        (mark(self.private) + "Private mode", lambda: self.set_private(not self.private)),
                        ("  Unpin all sessions", self.unpin_all), ("  Keys", self.show_help),
                        ("  Quit Agent Office", self.leave)]
        self.menu = Menu(col, row, entries)
        self.redraw()

    def open_counts(self, col, row):
        now = str(self.koi_count or "auto")
        self.menu = Menu(col, row, [(("● " if name == now else "  ") + label, lambda name=name: self.set_koi_count(name))
                                    for name, label in koi.COUNTS.items()], list(koi.COUNTS).index(now) if now in koi.COUNTS else 0)
        self.redraw()

    def open_colors(self, col, row):
        self.menu = Menu(col, row, [(("● " if name == self.colors else "  ") + label, lambda name=name: self.set_colors(name))
                                    for name, label in palettes.CHOICES.items()], list(palettes.CHOICES).index(self.colors))
        self.redraw()

    def wear(self):
        super().wear()
        cells.dusk()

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
        elif key == "k":
            self.set_koi(not self.koi)
        elif key == "K":
            self.open_counts(2, 1)
        elif key == "l":
            self.open_colors(2, 1)
        elif key == "U":
            self.unpin_all()
        elif key == "o":
            self.open_menu(None, 2, 1)
        elif key in (SWITCH, "<", ">", "x"):
            if not self.pane:
                self.say("No session is open here: a click or Enter opens one that runs in tmux.")
            elif key == SWITCH:
                self.give(True)
            elif key == "x":
                self.close_pane()
            elif self.beside:
                self.width = max(PANE_MIN, self.spot[2] + (4 if key == "<" else -4))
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

    def here(self, s):
        """Whether it opens in here. One that iTerm2 shows is left to that, where that can be seen."""
        return s.tmux and (not getattr(s, "iterm", False) or self.far())

    def focus(self, s):
        if s.pid > 0 and not s.host and not alive(s.pid):
            self.say(f"{s.name} has ended.")
        elif self.here(s):
            self.open_pane(s)
        elif not self.far():
            super().focus(s)
        elif link_of(s):
            self.open_link(link_of(s))
        else:
            self.say(f"{s.name} does not run in tmux" + (", or not on this machine" if s.host else "")
                     + (f", and {UNKNOWN}." if self.far() == UNKNOWN else ": over SSH there is no way to show it here."))

    # ------------------------------------------------------------ the open session
    def open_pane(self, s):
        if self.private:
            self.say("Private mode hides what sessions say: leave it (h) to open one.")
            return
        if self.pane and self.pane.at[:2] != s.tmux[:2]:
            self.close_pane()
        if not self.pane:
            try:
                self.pane = pane.Pane(s.tmux)
            except OSError as e:
                self.say(f"{s.name}: {e}")
                return
        self.guest = s
        self.give(True)

    def close_pane(self, msg=""):
        """Its session goes on. With a message it has ended by itself: what is typed until that can be seen is not for us."""
        typing = self.typing
        self.pane.close()
        self.pane = self.held = None
        self.give(False)
        if msg:
            self.say(msg)
            if typing:
                self.frame()
                self.deaf = time.monotonic() + DEAF_S

    def give(self, typing):
        """The keys to the open session, or back to the office."""
        if typing:
            self.menu, self.help, self.details = None, False, False
            self.drop_drag()
            self.pane.take()
        self.typing = typing
        self.redraw()

    def from_pane(self):
        """What its tmux says."""
        p = self.pane
        p.read()
        while p.images:
            self.screen.image(p.images.pop(0))
        if p.gone:
            self.close_pane(f"{self.guest.name if self.guest else 'The session'}: {p.gone}.")
        elif p.fresh and not self.dirty:
            self.compose()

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
        if self.private and s.tmux:                         # it cannot be opened: later, then
            self.focus(s)
            return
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
        if not DEMO and self.here(s):
            return "open it here"
        if DEMO or not self.far():
            return super().click_does(s)
        return "get its link" if link_of(s) else "nothing, it does not run in tmux"

    def set_private(self, on):
        if on:
            self.toast_until = 0                            # it may hold a link
            if self.pane:
                self.close_pane()
        super().set_private(on)

    # ------------------------------------------------------------
    def run(self, wake):
        polled = drawn = came = time.monotonic()
        while not self.quit:
            now = time.monotonic()
            raw = self.typing or now < self.deaf
            if raw != self.screen.raw:
                self.screen.keys(raw)
            self.screen.extend(self.typing and self.pane.info.get("extended-keys", "off") != "off")
            if now - polled >= POLL_MS / 1000:
                polled = now
                self.poll()
            due = drawn + (QUICK_S if self.dirty else FRAME_MS / 1000)
            if now >= due:
                drawn = now
                self.frame()
                due = now + FRAME_MS / 1000
            if self.swims():                                # between two frames of the office
                if now >= self.swam + koi.SWIM_S:
                    self.show_koi()
                due = min(due, self.swam + koi.SWIM_S)
            if self.input.buf and not self.input.pasting:   # the Esc key, or the start of another one
                due = min(due, came + self.input.patience(self.typing))
            p = self.pane
            if p and now >= p.due():
                p.ask()
            ready, room, _ = select.select([0, wake, *([p.fd] if p else [])], [p.into] if p and p.out else [], [],
                                           max(0, min(due, p.due() if p else due) - time.monotonic()))
            if wake in ready:
                os.read(wake, 1024)
                self.dirty = True                           # another size, most likely; or we were away, and back
                self.screen.shown = []                      # in the middle of a frame
            if room:
                p.flush()
            if p and p.fd in ready:
                self.from_pane()
            events = []
            if 0 in ready:
                data = os.read(0, 4096)
                if not data:                                # the terminal is gone
                    return
                came, events = time.monotonic(), self.input.feed(data, self.typing)
            elif self.input.buf:
                events = self.input.rest(time.monotonic() - came, self.typing)
            for what, *args in events if came >= self.deaf else []:
                if self.typing and what != "mouse" or what == "paste":
                    self.to_pane(what, *args)
                    continue
                if self.dirty and not (what == "mouse" and args[0] & 32):
                    self.frame()                            # it counts on what the one before it changed
                if what == "mouse":
                    self.on_mouse(*args)
                elif args[0]:
                    self.on_key(args[0])
                if self.quit:
                    break

    def to_pane(self, what, *args):
        """Typed or pasted text. What was pasted into the office stays without effect."""
        if not self.typing:
            return
        if what == "key":
            if args[1] == SWITCH:
                self.give(False)
            else:
                self.pane.key(args[1])
        elif args[0] is None:
            self.say("Not pasted: more than a million characters.")
        else:
            self.pane.paste(args[0])


def main():
    if not (sys.stdin.isatty() and sys.stdout.isatty()) or os.environ.get("TERM", "dumb") == "dumb":
        sys.exit("tui.py draws on a terminal: start it in one, without redirecting its input or output.")
    screen, office, (r, w) = Screen(), None, os.pipe()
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
        office = Office(screen)
        office.run(r)
    except KeyboardInterrupt:
        pass
    except OSError as e:
        if e.errno not in (errno.EIO, errno.ENXIO, errno.EPIPE):        # these: the terminal is gone
            raise
    finally:
        for n in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT, signal.SIGTSTP, signal.SIGCONT):
            signal.signal(n, signal.SIG_IGN)
        if office and office.pane:
            office.pane.close()
        screen.leave()
        sys.stdout.flush()
        os.dup2(screen.fd, 1)
        os.dup2(err, 2)                                     # for a traceback


if __name__ == "__main__":
    main()
