"""A session's terminal for tui.py: a control client (tmux -C) of the session's tmux, on pipes. tmux stays the terminal
emulator. It says that something changed, gives the pane's screen as text with colours, and takes keys, all without
making tui.py wait. What a session writes is not trusted: of its screen only characters and colours get out of here,
of the rest only kitty images, put together anew."""
import contextlib
import functools
import os
import re
import subprocess
import time

from . import tmux
from .themes.terminal import wcw

BLANK = " ", "0"
IMAGE = "\U0010eeee"                    # stands for a part of a kitty image; its colour is the image's number

# ---------------------------------------------------------------- the screen: rows of (character, SGR), "" after a wide one

TOKEN = re.compile(r"\x1b\[([\d;:]*)m|\x1b\]8;[^\x1b]*\x1b\\|([\x0e\x0f\t])|"
                   r"([^\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]+)")      # left out: links, and what turns a line around
ACS = dict(zip("`afgjklmnopqrstuvwxyz{|}~", "◆▒°±┘┐┌└┼⎺⎻─⎼⎽├┤┴┬│≤≥π≠£·"))       # line drawing, between SO and SI
PLAIN = (), "", "", "", False           # a pen: attributes, colour, colour behind, of the underline; line drawing


@functools.lru_cache(maxsize=4096)
def turn(pen, codes):
    """The pen after an SGR sequence, of the kinds that capture-pane writes."""
    attrs, fg, bg, line, acs = pen
    p = codes.split(";")
    while p:
        c = p.pop(0)
        if c in ("38", "48", "58"):
            n = 2 if p[:1] == ["5"] else 4
            c, p = ";".join([c, *p[:n]]), p[n:]
        n = int(re.match(r"\d*", c)[0] or 0)
        if n == 0:
            attrs, fg, bg, line = (), "", "", ""
        elif n in (38, 39) or 30 <= n <= 37 or 90 <= n <= 97:
            fg = "" if n == 39 else c
        elif n in (48, 49) or 40 <= n <= 47 or 100 <= n <= 107:
            bg = "" if n == 49 else c
        elif n in (58, 59):                                 # with colons: who does not know it skips all of it
            line = c.replace(";2;", ":2::").replace(";", ":")
        elif n < 10:
            attrs += ("53" if c == "5:3" else c,)           # tmux takes its overline apart like the kinds of underline
    return attrs, fg, bg, line, acs


@functools.lru_cache(maxsize=4096)
def sgr(pen):
    return ";".join(["0", *pen[0], *filter(None, pen[1:4])])


def width(ch):
    """An older Python takes the block characters it does not know for wide."""
    return 1 if "\U0001cc00" <= ch <= "\U0001cebf" else wcw(ch)


def joins(ch, last, new):
    """Whether ch is one character with what came before it: a family, a skin colour, a flag."""
    return last[-1:] == "\u200d" or new and "\U0001f3fb" <= ch <= "\U0001f3ff" and width(last[:1] or " ") == 2 or \
        "\U0001f1e6" <= ch <= "\U0001f1ff" and len(last) == 1 and "\U0001f1e6" <= last <= "\U0001f1ff"


def cells(text, pen, new):
    """A line of capture-pane -e as cells, and the pen for the next one. new: a tmux that adds a skin colour to the
    hand before it, and gives what U+FE0F makes an emoji two cells."""
    out = []
    for m in TOKEN.finditer(text):
        if m[1] is not None:
            pen = turn(pen, m[1])
        elif m[2] == "\t":
            out += [(" ", sgr(pen))] * (8 - len(out) % 8)
        elif m[2]:
            pen = *pen[:4], m[2] == "\x0e"
        for ch in m[3] or "":
            if pen[4]:
                ch = ACS.get(ch, ch)
            w, at = width(ch), len(out) - (2 if out and not out[-1][0] else 1)
            if out and (not w or joins(ch, out[at][0], new)):
                out[at] = out[at][0] + ch, out[at][1]
                if at == len(out) - 1 and (w or new and ch == "\ufe0f"):
                    out.append(("", out[at][1]))
            elif w:
                out += [(ch, sgr(pen)), ("", sgr(pen))][:w]
    return out, pen


# ---------------------------------------------------------------- the keys

KEYS = {"A": "Up", "B": "Down", "C": "Right", "D": "Left", "H": "Home", "F": "End", "P": "F1", "Q": "F2", "R": "F3", "S": "F4",
        "Z": "BTab", "1~": "Home", "2~": "IC", "3~": "DC", "4~": "End", "5~": "PPage", "6~": "NPage", "7~": "Home", "8~": "End",
        **{f"{n}~": f"F{i}" for i, n in enumerate((11, 12, 13, 14, 15, 17, 18, 19, 20, 21, 23, 24), 1)}}
CHARS = {9: "Tab", 13: "Enter", 27: "Escape", 32: "Space", 127: "BSpace"}


def quoted(data):
    """Bytes as an argument of a tmux command."""
    return '"' + re.sub(rb"[^A-Za-z0-9 ]", lambda m: b"\\%03o" % ord(m[0]), data).decode() + '"'


# ---------------------------------------------------------------- the images

WRAPPED = re.compile(rb"\x1bPtmux;((?:[^\x1b]|\x1b[^\\])*)\x1b\\")          # how a program sends something past tmux
KITTY = re.compile(rb"\x1b_G([\w=,-]*)(?:;([\w+/=]*))?\x1b\\")
WRAP_MAX, IMAGE_MAX = 1 << 20, 1 << 26  # tmux itself takes no longer sequence; the data of one image


def image(keys):
    """The keys of a kitty command as we pass them on, or "": an image for placeholders with its data in the command.
    No files (t), no answer (q=2: it would arrive as typed text), nothing at the cursor, nothing deleted or only placed."""
    a = keys.get("a", "t")
    if keys.get("t", "d") != "d" or not re.fullmatch(r"[1-9]\d{0,9}", keys.get("i", "")) or \
            not (a == "t" or a == "T" and keys.get("U") == "1"):
        return ""
    keep = [f"{k}={v}" for k, v in keys.items() if k in tuple("fsvipcrUxywhzXY") and re.fullmatch(r"-?\d{1,10}", v)
            or k + v == "oz"]
    return ",".join([f"a={a}", "q=2", *keep])


# ---------------------------------------------------------------- the pane

RESIZE = "resize-window -t %s -x %d -y %d"
OURS = "#{==:#{window-size},manual}"    # what resize-window sets; once it is anything else, somebody wants it so


class Pane:
    INFO = ("window_id", "window_width", "window_height", "pane_width", "pane_height", "pane_dead", "pane_in_mode",
            "history_size", "alternate_on", "cursor_x", "cursor_y", "cursor_flag", "cursor_shape", "cursor_blinking",
            "mouse_any_flag", "mouse_button_flag", "mouse_all_flag", "mouse_sgr_flag", "extended-keys", "pane_key_mode",
            "variation-selector-always-wide")

    def __init__(self, at):
        self.at = at
        sock, self.id, self.session = at
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        # to the session, not to the pane: that would select it for every terminal. -E: the session keeps its environment.
        # pause-after: tmux drops what we are too slow for instead of keeping it
        self.proc = subprocess.Popen([tmux.TMUX, "-u", "-S", sock, "-C", "attach-session", "-E", "-f", "pause-after=1", "-t",
                                      self.session], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     bufsize=0, env=dict(env, TERM=tmux.OURS), start_new_session=True)
        self.fd, self.into = self.proc.stdout.fileno(), self.proc.stdin.fileno()
        os.set_blocking(self.fd, False)
        os.set_blocking(self.into, False)
        self.buf, self.out = b"", bytearray()
        self.block, self.tag, self.screen_next = None, b"", False       # the answer that is coming in
        self.info, self.rows, self.seen = {}, [], {}
        self.own = ""                                                   # the window-size of its window, if it has its own
        self.stale, self.asked, self.waiting = True, 0.0, False         # changed since we asked for the screen; when; no answer yet
        self.every = 0.03                                               # so often at most, in seconds
        self.fresh, self.gone, self.why = False, "", ""                 # for tui.py: a new screen; why it is over
        self.back = 0                                                   # lines scrolled up
        self.want, self.sent = None, None
        self.window = self.after = None                                 # that we have resized; what will undo it
        self.raw, self.images = b"", []
        self.part_of, self.parts, self.size = "", [], 0                 # the image that is coming in
        mine = next((os.ttyname(fd) for fd in (0, 1, 2) if os.isatty(fd)), "")
        self.query = "@pane " + "|".join(["#{%s}" % k for k in self.INFO] + ["#{P:#{?#{==:#{pane_tty},%s},1,}}" % mine])

    # ------------------------------------------------------------ the pipes
    def tell(self, line):
        self.out += line.encode() + b"\n"
        self.flush()

    def flush(self):
        try:
            while self.out:
                del self.out[:os.write(self.into, self.out[:1 << 16])]
        except BlockingIOError:
            pass
        except OSError:                                     # it has ended: read() finds that too
            self.out.clear()

    def read(self):
        try:
            data = os.read(self.fd, 1 << 16)
        except BlockingIOError:
            return
        if not data:
            self.gone = self.gone or self.why or "its tmux client has ended"
        *lines, self.buf = (self.buf + data).split(b"\n")
        for line in lines:
            self.line(line)

    def line(self, line):
        kind, _, rest = line.partition(b" ")
        if self.block is not None:
            if rest == self.tag and kind in (b"%end", b"%error"):
                block, self.block = self.block, None
                self.answer(block, kind == b"%end")
            else:
                self.block.append(line)
        elif kind == b"%begin":
            self.tag, self.block = rest, []
        elif kind == b"%extended-output":
            who, _, data = rest.partition(b" : ")
            if who.split(b" ")[0] == self.id.encode():
                self.stale = True
                self.scan(data)
        elif kind == b"%exit":
            self.gone = self.why or rest.decode("utf-8", "replace") or "its tmux session has ended"
        elif kind[:1] == b"%":                              # its size, its window, ...: rare enough to look
            self.stale = True
            if kind == b"%pause" and rest == self.id.encode():
                self.raw, self.part_of, self.parts = b"", "", []
                self.tell(f"refresh-client -A '{self.id}:continue'")

    def answer(self, block, ok):
        screen, self.screen_next = self.screen_next, False
        text = block[0].decode("utf-8", "replace") if block else ""
        if not ok:
            if screen:
                self.gone = "its pane is closed"
            elif not self.info:
                self.why = text
        elif screen:
            self.waiting, self.fresh = False, True
            self.draw(block)
        elif text.startswith("window-size"):                # with a * after it when that is the one of all windows
            self.own = text.partition("window-size ")[2]
        elif text.startswith("@pane "):
            self.screen_next = True
            *values, office = text[6:].split("|")
            old, self.info = self.info, {k: int(v) if v.isdigit() else v for k, v in zip(self.INFO, values)}
            self.info["office"] = office
            if not self.info["window_id"] or self.info["pane_dead"]:
                self.gone = "its program has ended"
                return
            if self.back and old:                           # new lines came in below what is shown
                more = max(0, self.info["history_size"] - old["history_size"])
                self.back, self.stale = min(self.back + more, self.info["history_size"]), self.stale or more > 0
            self.resize()

    # ------------------------------------------------------------ its screen
    def due(self):
        """When to ask for the screen."""
        return self.asked + self.every if self.stale and not self.waiting else float("inf")

    def ask(self):
        self.stale, self.waiting, self.asked = False, True, time.monotonic()
        part = f" -S -{self.back} -E {self.info['pane_height'] - 1 - self.back}" if self.back else ""
        self.tell(f"show-options -wA -t {self.id} window-size\n"
                  f"display-message -p -t {self.id} '{self.query}'\ncapture-pane -p -e -N -t {self.id}{part}")

    def draw(self, block):
        """Lines that were there before, anywhere, are not read again."""
        pen, seen, self.rows = PLAIN, {}, []
        for line in block:
            key = line, pen
            seen[key] = row, pen = self.seen.get(key) or cells(line.decode("utf-8", "replace"), pen,
                                                               bool(self.info["variation-selector-always-wide"]))
            self.rows.append(row)
        self.seen = seen

    def view(self, cols, rows):
        """As much of the screen as fits, with the cursor in it; and where that is, or None."""
        i = self.info
        if not i:
            return [[BLANK] * cols for _ in range(rows)], None
        cx, cy = min(i["cursor_x"], i["pane_width"] - 1), i["cursor_y"]
        x, y = self.corner(cols, rows)
        out, end = [], min(x + cols, i["pane_width"])
        for row in self.rows[y:y + rows]:
            part = row[x:end]
            if x and part and not part[0][0]:               # half a wide character at an edge
                part[0] = BLANK
            if part and len(row) > end and not row[end][0]:
                part[-1] = BLANK
            out.append(part + [BLANK] * (cols - len(part)))
        out += [[BLANK] * cols for _ in range(rows - len(out))]
        return out, (cx - x, cy - y) if i["cursor_flag"] and not self.back else None

    def corner(self, cols, rows):
        """The first column and row that show, where the pane is larger than its place."""
        i = self.info
        return max(0, min(i["cursor_x"], i["pane_width"] - 1) - cols + 1), max(0, i["cursor_y"] - rows + 1)

    def shape(self):
        """Of the cursor, for DECSCUSR; an older tmux does not tell."""
        n = {"block": 2, "underline": 4, "bar": 6}.get(self.info["cursor_shape"], 0)
        return n - 1 if n and self.info["cursor_blinking"] else n

    def fit(self, size):
        """Its window in this size, (columns, rows), as long as we are there."""
        if size != self.want:
            self.want, self.stale = size, True

    def take(self):
        """The keys are here again: the size too, if somebody changed it meanwhile."""
        self.sent, self.stale = None, True

    def resize(self):
        """By what tmux has just said about the window. Not the one that shows the office, nor one that somebody gave a
        size by hand. Not by the size of our client: tmux would resize every window by that."""
        size, i = self.want, self.info
        if not size or i["office"] or size in (self.sent, (i["window_width"], i["window_height"])) or \
                self.window not in (None, i["window_id"]):
            return
        line = RESIZE % (i["window_id"], *size)
        if self.window:
            line = f"if-shell -F -t {self.window} '{OURS}' '{line}'"
        elif self.own == "manual":
            return
        else:
            self.window = i["window_id"]
            undo = [tmux.TMUX, "-S", self.at[0], "if-shell", "-F", "-t", self.window, OURS,
                    RESIZE % (self.window, i["window_width"], i["window_height"]) +
                    f" ; set-option -w{'' if self.own else 'u'} -t {self.window} window-size {self.own}"]
            # it waits until we close its input, or end in any way, also killed
            self.after = subprocess.Popen(["/bin/sh", "-c", 'read x; exec "$@"', "sh", *undo], stdin=subprocess.PIPE,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        self.sent, self.stale = size, True
        self.tell(line)

    # ------------------------------------------------------------ what goes to it
    def live(self):
        """Typed text is for the program, not for a copy mode or the lines further up."""
        if self.back:
            self.back, self.stale = 0, True
        if self.info.get("pane_in_mode"):
            self.info["pane_in_mode"] = 0
            self.tell(f"copy-mode -q -t {self.id}")

    def send(self, data):
        self.live()
        self.tell(f"send-keys -t {self.id} -H {data.hex(' ')}")

    def key(self, raw):
        """Named keys by their name: tmux knows in which form the program wants them. All else as it came."""
        m = re.fullmatch(r"\x1b[\[O](?:(\d+)(?:;(\d+))?(?:;(\d+))?)?([A-Z~u])", raw)
        if not m:
            self.send(raw.encode("utf-8", "surrogateescape"))
            return
        n, mod, code, end = int(m[1] or 1), int(m[2] or 1), int(m[3] or 0), m[4]
        if end == "u":
            n, code = 27, n
        with_ = "".join(k for bit, k in ((4, "C-"), (2, "M-"), (1, "S-")) if mod - 1 & bit)
        if n == 27 and code:                                # Shift+Enter and the like
            if not self.info.get("pane_key_mode") and with_ not in ("", "M-"):      # before 3.5 send-keys would type the name,
                if self.info.get("extended-keys", "off") != "off":                  # and tmux drops such a key, or sends this
                    self.send(b"\x1b[%d;%du" % (code, mod))
                return
            name = CHARS.get(code) or chr(min(code, 0x10ffff))
        else:
            name = KEYS.get(f"{n}~" if end == "~" else end)
        if name:
            self.live()
            self.tell(f"send-keys -t {self.id} {quoted((with_ + name).encode('utf-8', 'replace'))}")

    def paste(self, text):
        """As one paste, if the program knows that. Other sessions can read tmux's buffers: ours is there for this one
        line only, which tmux runs through at once. The if-shell: a tmux 3.3 crashes when it pastes into a dead pane, and
        should the pasting fail, the rest still runs."""
        name, data = f"agent-office-{os.getpid()}", text.encode("utf-8", "surrogateescape").replace(b"\0", b"")
        self.live()
        self.tell(f"set-buffer -b {name} -- {quoted(data)} ; if-shell -F -t {self.id} '#{{?pane_dead,,1}}' "
                  f"{{ paste-buffer -p -r -b {name} -t {self.id} }} ; delete-buffer -b {name}")

    def mouse(self, button, col, row, up, cols, rows):
        """At a cell of its place, which has cols x rows: for the program, if it wants to know; else the wheel scrolls."""
        i = self.info
        if not i:
            return
        x, y = self.corner(cols, rows)
        x, y = min(col + x, i["pane_width"] - 1), min(row + y, i["pane_height"] - 1)
        wants = i["mouse_any_flag"]
        if button & 32:                                     # moved
            wants = i["mouse_all_flag"] or button & 3 < 3 and i["mouse_button_flag"]
        if wants:
            if i["mouse_sgr_flag"]:
                self.send(b"\x1b[<%d;%d;%d%s" % (button, x + 1, y + 1, b"m" if up else b"M"))
            elif max(x, y) < 223:
                self.send(b"\x1b[M" + bytes((32 + (button | 3 if up else button) & 255, 33 + x, 33 + y)))
        elif button & 64 and button & 3 < 2:
            if i["alternate_on"]:                           # less, man: terminals send arrows there
                self.tell(f"send-keys -t {self.id} -N 3 {'Down' if button & 1 else 'Up'}")
            else:
                self.back, self.stale = max(0, min(self.back + (-3 if button & 1 else 3), i["history_size"])), True

    def close(self):
        """The session goes on without us. A second time does nothing."""
        if not self.proc.stdin.closed:
            self.flush()
            self.proc.stdin.close()
        try:
            self.proc.wait(0.2)
        except subprocess.TimeoutExpired:                   # its tmux hangs
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()
        if self.after:
            self.after.stdin.close()
            with contextlib.suppress(subprocess.TimeoutExpired):        # then it does its work when tmux is back
                self.after.wait(0.2)

    # ------------------------------------------------------------ its images
    def scan(self, data):
        """Finds images in what the program wrote, however it is cut into pieces."""
        if not self.raw and b"\\033P" not in data and not data.endswith(b"\\033"):
            return
        new = re.sub(rb"\\([0-3][0-7]{2})", lambda m: bytes((int(m[1], 8),)), data)
        self.raw += new
        ends = b"\x1b\\" in self.raw[-len(new) - 1:]       # else it is not worth reading all of a long one again
        while True:
            at = self.raw.find(b"\x1bPtmux;")
            m = ends and WRAPPED.match(self.raw, max(0, at))
            if not m:
                if at < 0:                                  # its last bytes may be the start of one
                    at = max(self.raw.rfind(b"\x1b"), len(self.raw) - 6)
                    at = at if b"\x1bPtmux;".startswith(self.raw[at:]) else len(self.raw)
                self.raw = self.raw[at:] if len(self.raw) - at < WRAP_MAX else b""
                return
            self.raw = self.raw[m.end():]
            for ctl, data in KITTY.findall(m[1].replace(b"\x1b\x1b", b"\x1b")):
                self.part(dict(k.split("=", 1) for k in ctl.decode().split(",") if "=" in k), data.decode())

    def part(self, keys, data):
        """A command, or one more piece of it: they go on together, so that nothing comes between them."""
        if set(keys) - {"m", "q", "i"}:
            self.part_of, self.parts, self.size = image(keys), [], 0
        if not self.part_of:
            return
        if data:
            self.parts.append(data)
            self.size += len(data) + 100                    # what a short one takes in memory, about
        if self.size > IMAGE_MAX:
            self.part_of, self.parts = "", []
        elif keys.get("m") != "1":
            for n, data in enumerate(self.parts, 1):
                more = f"m={int(n < len(self.parts))}"
                self.images.append(f"\x1b_G{self.part_of + ',' + more if n == 1 else more + ',q=2'};{data}\x1b\\")
            self.part_of, self.parts = "", []
