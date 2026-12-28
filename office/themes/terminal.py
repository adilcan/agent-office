"""Terminal, the btop-flavoured look, kept quiet. The arrangement of Orbital Lab -- what waits
on you on top, then the sessions that need you or work, then the resting ones -- on a strict
character grid: one monospace size, three thin frames with their titles in the border, block
meters, a small dotted cpu graph, pastel colours on a black screen (the author's terminal palette is
"Dark Pastel"). The characters stay pixel sprites.

Everything is placed in cells (col, row). A cell is CW x CH design units and the scale is
chosen so that it is a whole number of screen pixels wide, like a real terminal: lines stay
crisp, and what does not divide evenly becomes a small margin around the grid. The text is
never larger than in a terminal (CELL_MAX): room that is left over becomes air, not size."""
import functools
import math
import random
import re
import struct
import unicodedata
from dataclasses import dataclass, field

from .. import kit, pins, render
from ..model import RES_EVERY
from ..render import Pango, PangoCairo, cairo, rgb

FONT = "DejaVu Sans Mono"           # what the terminal shows (Ptyxis, "Monospace 12")
CW, CH = 8, 16                      # a character cell in design units: twice as tall as wide
CELL_MAX, CELL_EASY, CELL_MIN = 10, 8, 3    # cell width in screen pixels: the largest (a terminal's), the
                                            # smallest that still beats a tight layout, the smallest at all
BLOCK_MIN, BLOCK_MAX = 44, 100      # width of a session on deck, in cells
ENTRY_MIN, ENTRY_MAX = 40, 96       # ... and of a resting one
GUTTER = 3                          # blank cells between two columns
TEXT_MAX = 88                       # longest line of text
TL_MIN, TL_MAX = 2, 4               # lines of activity text of a session on deck
HEAD_ROWS, INBOX_ROWS, INBOX_MORE = 4, 4, 6     # rows of the header; inbox rows, with spare height
GRAPH_MIN, GRAPH_MAX = 12, 60       # width of the cpu graph in cells: two samples a cell
HIDDEN = "•••••• (hidden — Ctrl+H)"

# colours: a black screen, light text, pastel colours -- the ones of the first Terminal look, a meter goes from
# green over yellow to red along its length. dye() puts those of a palette in their place, and these back.
BG = "#000000"
BRIGHT, FG, SOFT, DIM, FAINT, OFF = "#eeeeee", "#cccccc", "#a4a4a4", "#8c8c8c", "#5e5e5e", "#333333"
GREEN, AMBER, RED = "#77ca9b", "#d8c56a", "#e05a5a"
BLUE, VIOLET, PINK, GOLD, CYAN = "#6f9bd8", "#9a86d6", "#d77fb0", "#e8c45a", "#62c0d0"
FRAME = {"inbox": "#80506a", "deck": "#556d59", "rest": "#5c588d"}
TITLE = {"deck": "#8fbfa3", "rest": "#a79ad0"}      # a frame's title: its colour, a little lighter
STATE = {"busy": GREEN, "idle": BLUE, "doze": VIOLET, "approval": RED, "question": AMBER}
LOAD = ((0.0, "#77ca9b"), (0.5, "#cbc06c"), (1.0, "#dc4c4c"))          # a meter, by position
CTX = ((0.0, "#77ca9b"), (0.5, "#cbc06c"), (0.8, "#dc4c4c"), (1.0, "#dc4c4c"))   # context: red from ~70 %
KIND = {"slack": ("S", VIOLET), "gmail": ("M", RED), "session": ("C", CYAN)}
COMPACT = {None: "compact", "armed": "confirm?", "wait": "saving…", "ready": "paste /compact ▸",
           "error": "failed ✕"}
COMPACT_COL = {"armed": RED, "error": RED, "ready": GREEN, "wait": CYAN}
COMPACT_IDLE = "#a8668a"            # the control at rest: a word, not a button
NAP, FLASH, BOX = "#c9ced6", "#f3e2ad", "#101010"   # a sleeper's name; the banner, every other time; a box on top
_CLASSIC = {name: globals()[name] for name in (
    "BG", "BRIGHT", "FG", "SOFT", "DIM", "FAINT", "OFF", "GREEN", "AMBER", "RED", "BLUE", "VIOLET", "PINK", "GOLD", "CYAN",
    "FRAME", "TITLE", "STATE", "LOAD", "CTX", "KIND", "COMPACT_COL", "COMPACT_IDLE", "NAP", "FLASH", "BOX")}


def dye(p=None):
    """The colours of a palette (office/palettes.py) for all that the look draws from now on; None: its own."""
    globals().update(_shades(p) if p else _CLASSIC)
    render.TINTS = _tints(p) if p else None


def _tints(p):
    """The dotted cast in a palette: its accents and what lies between them, the main one for the coordinator."""
    mix, (s0, s1, s2, s3) = kit.mix, p["steps"]
    ok, warn, red, cyan, blue, pink = (p[k] for k in ("ok", "warn", "red", "cyan", "blue", "magenta"))
    return {
        "coord": s2, "acc": [s2, s0, ok, warn, blue, pink],     # in the order of render.ACC_COLORS, BODY_COLORS
        "body": [mix(pink, s3, 0.35), blue, ok, mix(warn, s3, 0.3), pink, mix(s2, warn, 0.5), s0, mix(s2, s3, 0.4),
                 mix(blue, s1, 0.5), mix(s3, s2, 0.2), s1, mix(pink, s2, 0.4)],
        "pal": {"G": ok, "g": kit.mix(ok, p["ink"][0], 0.35), "K": mix(p["ink"][3], p["dim"], 0.2), "H": p["dim"]},
        "throne": {"Y": warn, "y": mix(warn, p["ink"][0], 0.4), "R": mix(s2, p["ink"][0], 0.45), "r": mix(s2, p["ink"][0], 0.65), "J": s0},
        "mail": {"K": mix(s2, p["ink"][0], 0.4), "M": s2, "D": mix(s2, p["ink"][0], 0.75), "R": red, "P": p["dim"]}}


def _shades(p):
    """One line colour for the frames, the accent only where the eye should go: the inbox, the coordinator."""
    mix, (bg, box, _, edge), (s0, s1, s2, s3) = kit.mix, p["ink"], p["steps"]
    text, dim, ok, warn, red, cyan, blue = (p[k] for k in ("text", "dim", "ok", "warn", "red", "cyan", "blue"))
    line, violet = mix(edge, dim, 0.25), mix(blue, p["magenta"], 0.5)
    return {
        "BG": bg, "BRIGHT": mix(text, "#ffffff", 0.45), "FG": mix(text, dim, 0.12), "SOFT": mix(text, dim, 0.5),
        "DIM": mix(dim, text, 0.15), "FAINT": mix(dim, bg, 0.35), "OFF": edge,
        "GREEN": ok, "AMBER": warn, "RED": red, "BLUE": blue, "VIOLET": violet, "CYAN": cyan,
        "PINK": s2, "GOLD": s3 if s2 == red else s2,
        "FRAME": {"inbox": mix(line, s2, 0.45), "deck": line, "rest": line}, "TITLE": {"deck": s1, "rest": s0},
        "STATE": {"busy": ok, "idle": blue, "doze": violet, "approval": red, "question": warn},
        "LOAD": ((0.0, ok), (0.5, warn), (1.0, red)), "CTX": ((0.0, ok), (0.5, warn), (0.8, red), (1.0, red)),
        "KIND": {"slack": ("S", violet), "gmail": ("M", red), "session": ("C", cyan)},
        "COMPACT_COL": {"armed": red, "error": red, "ready": ok, "wait": cyan}, "COMPACT_IDLE": mix(dim, s2, 0.35),
        "NAP": mix(text, dim, 0.25), "FLASH": s3, "BOX": box}


AGE = re.compile(r"\s+·\s+(now|\d+[mhd])\Z")       # how story() ends what a session is doing

SPINNER = [                         # braille spinner: dots as (column, row) in a 2x4 cell
    ((0, 0), (0, 1), (1, 0)), ((0, 0), (1, 0), (1, 1)), ((0, 0), (1, 0), (1, 1), (1, 2)),
    ((1, 0), (1, 1), (1, 2)), ((0, 2), (1, 0), (1, 1), (1, 2)), ((0, 2), (1, 1), (1, 2)),
    ((0, 1), (0, 2), (1, 2)), ((0, 0), (0, 1), (0, 2), (1, 2)), ((0, 0), (0, 1), (0, 2)),
    ((0, 0), (0, 1), (0, 2), (1, 0)),
]
BIG = {                             # 5x5 letters for the "WE MAJOR" moment, drawn in half-cell blocks
    "W": ("X...X", "X...X", "X.X.X", "XX.XX", "X...X"),
    "E": ("XXXXX", "X....", "XXXX.", "X....", "XXXXX"),
    "M": ("X...X", "XX.XX", "X.X.X", "X...X", "X...X"),
    "A": (".XXX.", "X...X", "XXXXX", "X...X", "X...X"),
    "J": ("..XXX", "....X", "....X", "X...X", ".XXX."),
    "O": (".XXX.", "X...X", "X...X", "X...X", ".XXX."),
    "R": ("XXXX.", "X...X", "XXXX.", "X..X.", "X...X"),
    " ": ("..",) * 5,
}


# ---------------------------------------------------------------- text on the grid

@functools.lru_cache(maxsize=8192)
def wcw(ch):
    """Cells a character takes: 0 (combining, control), 1 or 2 (wide: CJK, emoji)."""
    if unicodedata.category(ch) in ("Mn", "Me", "Cf", "Cc"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def clean(s):
    """One line of printable text: whitespace runs become single spaces, accents are composed
    with their letters, and what takes no cell of its own is left out."""
    return "".join(ch for ch in unicodedata.normalize("NFC", " ".join(str(s).split())) if wcw(ch))


def cells(s):
    return sum(wcw(ch) for ch in s)


def take(s, n):
    """The longest start of s that fits n cells."""
    used = 0
    for i, ch in enumerate(s):
        used += wcw(ch)
        if used > n:
            return s[:i]
    return s


def fit(s, n):
    """s, cut with an ellipsis when it is wider than n cells."""
    if n <= 0:
        return ""
    return s if cells(s) <= n else take(s, n - 1).rstrip() + "…"


def wrap(s, width, lines):
    """s as at most `lines` lines of `width` cells, broken at spaces; cut text ends in an ellipsis."""
    width, out, cur = max(1, width), [], ""
    words, i = s.split(" "), 0
    while i < len(words) and len(out) <= lines:
        word = words[i]
        room = width - cells(cur) - (1 if cur else 0)
        if cells(word) <= room:
            cur += (" " if cur else "") + word
            i += 1
        elif cells(word) > width and not (cur and room < 4):    # longer than a line: fill up, carry the rest
            head = take(word, room) or word[:1]
            words[i] = word[len(head):]
            out.append(cur + (" " if cur else "") + head)
            cur = ""
        else:
            out.append(cur)
            cur = ""
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = fit(out[-1] + "…", width)
    return out


if cairo:
    _FO = cairo.FontOptions()
    _FO.set_hint_metrics(cairo.HINT_METRICS_OFF)    # advances scale exactly: n glyphs = n cells


class _Type:
    """Draws strings on the cell grid. Glyphs of the font all have the same advance, so a run of
    them is drawn in one go; a character the font lacks (emoji, CJK) is drawn alone, centred in
    its one or two cells, so that it cannot shift what follows."""

    def __init__(self):
        self.ratio = None           # advance / font size
        self._lay, self._has = {}, {}
        self.em = self.dy = self.asc = 0.0

    @staticmethod
    def _make(cr, s, bold, px):
        lay = PangoCairo.create_layout(cr)
        ctx = lay.get_context()
        ctx.set_round_glyph_positions(False)
        PangoCairo.context_set_font_options(ctx, _FO)
        fd = Pango.FontDescription(FONT + (" Bold" if bold else ""))
        fd.set_absolute_size(px * Pango.SCALE)
        lay.set_font_description(fd)
        lay.set_text(s, -1)
        return lay

    def setup(self, g):
        """Font size for the cell, and the row offset that puts a line on whole pixels at scale g."""
        if cairo is None:
            return
        if self.ratio is None:
            lay = self._make(kit.scratch(), "M" * 40, False, 100)
            w, h = lay.get_size()
            self.ratio = w / Pango.SCALE / 4000
            self._line, self._base = h / Pango.SCALE / 100, lay.get_baseline() / Pango.SCALE / 100
            self._font = lay.get_context().load_font(lay.get_font_description())
            self.em = CW / self.ratio
        self.dy = round((CH - self._line * self.em) * g / 2) / g
        self.asc = self._base * self.em

    def _layout(self, cr, s, bold):
        lay = self._lay.get((s, bold))
        if lay is None:
            if len(self._lay) > 1500:                       # ~5 MB at most
                self._lay.clear()
            lay = self._lay[(s, bold)] = self._make(cr, s, bold, self.em)
        else:
            PangoCairo.update_layout(cr, lay)
        return lay

    def _mono(self, ch):
        v = self._has.get(ch)
        if v is None:
            v = self._has[ch] = bool(self._font is not None and self._font.has_char(ch))
        return v

    def put(self, cr, x, y, s, color, bold=False, alpha=1.0):
        """s with the top-left of its first cell at (x, y); returns the cells it took."""
        if cairo is None:
            return cr.text(x, y, s, color, bold, alpha)
        cr.set_source_rgba(*rgb(color, alpha))
        n, start, run = 0, 0, []
        for ch in s:
            w = wcw(ch)
            if w == 1 and (ch < "\u0250" or self._mono(ch)):
                if not run:
                    start = n
                run.append(ch)
            else:
                if run:
                    cr.move_to(x + start * CW, y + self.dy)
                    PangoCairo.show_layout(cr, self._layout(cr, "".join(run), bold))
                    run = []
                if w:                                           # a stranger: alone, centred, on the baseline
                    lay = self._layout(cr, ch, bold)
                    cr.move_to(x + n * CW + (w * CW - lay.get_size()[0] / Pango.SCALE) / 2,
                               y + self.dy + self.asc - lay.get_baseline() / Pango.SCALE)
                    PangoCairo.show_layout(cr, lay)
            n += w
        if run:
            cr.move_to(x + start * CW, y + self.dy)
            PangoCairo.show_layout(cr, self._layout(cr, "".join(run), bold))
        return n


T = _Type()


def story_lines(main, width, lines):
    """(lines, age): main as at most `lines` lines of `width` cells. The age that story() puts at
    the end of what a session is doing ("... · 3m") is returned apart, " · 3m", and room is kept
    for it after the last line -- it never ends up alone on a line or cut off."""
    m = AGE.search(main)
    out = wrap(clean(main[:m.start()]), width, lines) if m else []
    if not out:
        return wrap(clean(main), width, lines), ""
    age = " · " + m.group(1)
    if cells(out[-1]) + cells(age) > width:
        head, _, last = out[-1].rpartition(" ")
        if len(out) < lines and head and cells(last) + cells(age) <= width:
            out[-1:] = [head, last]                         # the last word goes along to a new line
        else:
            out[-1] = take(out[-1], max(1, width - cells(age) - 1)).rstrip(" …") + "…"
    return out, age


# ---------------------------------------------------------------- layout

@dataclass
class Block:
    """A session on deck: w x h cells from (c, r); its critter at the left, text beside it."""
    s: object
    m: str
    c: int
    r: int
    w: int
    h: int
    tl: int                         # lines of activity text
    sub: bool                       # a row for what you asked / its todo
    spin: tuple = None              # cell of the spinner, set by the static layer


@dataclass
class Entry:
    """A resting session: two rows from (c, r), w cells wide."""
    s: object
    m: str
    c: int
    r: int
    w: int


@dataclass
class Layout:
    g: float
    wd: float
    hd: float
    cw: int                         # screen pixels per cell
    cols: int
    rows: int
    ox: float                       # margin around the grid, design units
    oy: float
    left: tuple = (2, 0)            # (col, width) of the title
    meters: tuple = None            # (col, width)
    bot: tuple = None             # (col, row, width, height)
    head: int = HEAD_ROWS           # rows of the header: one more where there is room, for a taller graph
    graph: tuple = None             # (col, row, width, height) of the cpu graph, set by the static layer
    inbox: tuple = None             # (row, height, rows shown)
    deck: tuple = None              # (row, height) of the frame around the sessions on deck
    blocks: list = field(default_factory=list)
    rest_box: tuple = None
    rest: list = field(default_factory=list)
    empty_row: int = 0
    px: int = 3                     # screen pixels per sprite cell: the critters on deck ...
    mini: int = 2                   # ... and the resting ones
    swc: int = 10                   # cells a session on deck keeps free for its critter ...
    indent: int = 6                 # ... and a resting one
    pinned: set = field(default_factory=set)    # ids of the pinned sessions

    @property
    def u(self):
        return 1 / self.g           # one screen pixel

    def x(self, col):
        return self.ox + col * CW

    def y(self, row):
        return self.oy + row * CH

    def lx(self, col):
        """Centre line of a column, moved onto a pixel centre."""
        return (math.floor((self.ox + (col + 0.5) * CW) * self.g) + 0.5) / self.g

    def ly(self, row):
        return (math.floor((self.oy + (row + 0.5) * CH) * self.g) + 0.5) / self.g


def bits(parts, cols, rows, place=lambda r: r):
    """Rectangles of cells as a number for each row, bit i for column i. place: where a row is shown, if it is."""
    out = [0] * rows
    for c, r, w, h in parts:
        for i in map(place, range(r, r + h)):
            if i is not None and 0 <= i < rows:
                out[i] |= ((1 << w) - 1) << c
    return [v & ((1 << cols) - 1) for v in out]


def _split(total, n):
    """n widths that add up to total, the first ones one cell wider if it does not divide."""
    return [total // n + (i < total % n) for i in range(n)]


def _whole(sc, unit, g):
    """The scale nearest below sc at which `unit` design units are a whole number of pixels."""
    return max(1, math.floor(unit * sc * g + 1e-6)) / (unit * g)


def _px(v, g):
    """v, moved onto a whole screen pixel."""
    return round(v * g) / g


def _level(p, warn=60, bad=85):
    return GREEN if p < warn else AMBER if p < bad else RED


def _grad(stops, t):
    """The colour at t (0..1) of a gradient given as ((position, colour), ...)."""
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            return kit.mix(c0, c1, (t - t0) / (t1 - t0) if t1 > t0 else 0)
    return stops[-1][1]


def _columns(C, n_act, n_rest):
    """Numbers of columns (on deck, resting) to try on a grid C cells wide, fewest first: one
    each unless that makes them wider than a line of text should be, then one more resting
    and one more on deck in turns, as long as both keep their smallest width."""
    inner = C - 4

    def span(n, lo, hi):
        most = max(1, min(n, (inner + GUTTER) // (lo + GUTTER)))
        return max(1, min(most, -(-inner // hi))), most

    (ka, a1), (kr, r1) = span(n_act, BLOCK_MIN, BLOCK_MAX), span(n_rest, ENTRY_MIN, ENTRY_MAX)
    out = [(ka, kr)]
    while ka < a1 or kr < r1:
        if kr < r1 and (kr <= ka or ka >= a1):
            kr += 1
        else:
            ka += 1
        out.append((ka, kr))
    return out


class Terminal:
    NAME, LABEL = "terminal", "Terminal"
    # text as large as in a terminal if all of it fits with air around its parts; else
    # smaller text, and only below CELL_EASY a tighter layout
    SIZES = (True, range(CELL_MAX, CELL_EASY - 1, -1)), (False, range(CELL_EASY, CELL_MIN - 1, -1))

    def layout(self, W, H, off, private=False):
        W, H = max(W, 100), max(H, 100)
        act, rest = pins.arrange(off)
        story = {s.sid: kit.story(s, m, off.now) for s, m in act}
        counts = (len(off.items), len(act), len(rest), not private and any(st[2] for st in story.values()))
        pick = options = None
        for air, sizes in self.SIZES:
            for cw in sizes:
                cols, rows = int(W // cw), int(H // (2 * cw))
                options = _columns(cols, len(act), len(rest))
                pick = next(((cw, ka, kr) for ka, kr in options if self._need(*counts, ka, kr, air) <= rows), None)
                if pick:
                    break
            if pick:
                break
        cw, ka, kr = pick or (sizes[-1], *options[-1])
        cols, rows = int(W // cw), int(H // (2 * cw))
        g = cw / CW
        L = Layout(g=g, wd=W / g, hd=H / g, cw=cw, cols=cols, rows=rows,
                   ox=((W - cols * cw) // 2) / g, oy=((H - rows * 2 * cw) // 2) / g,
                   pinned=set(pins.owners(off)))
        rc = render.reach()                                 # the cast's size: critters wear tall hats, Claudes are low
        L.px = self._px(cw, rc)
        L.swc = math.ceil((rc["left"] + max(rc["busy"], rc["mug"])) * L.px / cw) + 2    # ... and its arms, a cell on each side
        L.mini = max(1, (4 * cw + 2) // (rc["above"] + 13))             # body and hat in the two rows of an entry
        L.indent = math.ceil(((rc["left"] + rc["mug"]) * L.mini + 3) / cw) + rc["z"]    # with its mug, and its z
        self._head_slots(L)

        nb = min(len(off.items), INBOX_ROWS)
        ar = math.ceil(len(act) / ka) if act else 0
        rr = math.ceil(len(rest) / kr) if rest else 0
        ka = math.ceil(len(act) / ar) if ar else 1          # rows of the same length
        kr = math.ceil(len(rest) / rr) if rr else 1
        inner = cols - 4
        aw = [min(w, BLOCK_MAX) for w in _split(inner - GUTTER * (ka - 1), ka)]
        ew = [min(w, ENTRY_MAX) for w in _split(inner - GUTTER * (kr - 1), kr)]
        groups = [act[i * ka:(i + 1) * ka] for i in range(ar)]
        main = {sid: HIDDEN if private else st[0] for sid, st in story.items()}
        wants = [max(len(story_lines(main[s.sid], max(1, min(aw[j] - L.swc, TEXT_MAX)), TL_MAX)[0])
                     for j, (s, _) in enumerate(grp)) for grp in groups]     # lines the texts of a row would take
        want_sub = [not private and any(story[s.sid][2] for s, _ in grp) for grp in groups]
        lines = [min(n, TL_MIN) for n in wants]
        subs = [ws and n < TL_MIN for ws, n in zip(want_sub, lines)]    # free where a text row stays empty

        spare = max(0, rows - self._need(*counts, ka, kr, False))
        boxes = bool(nb) + bool(ar) + bool(rr)
        gap_head = gap_box = rest_air = stat_air = pad_deck = pad_rest = 0
        if spare >= 1:                                      # rows that are left, in this order: a blank one
            gap_head, spare = 1, spare - 1                  # under the header, ...
        cost = sum(ws and not sb for ws, sb in zip(want_sub, subs))
        if cost and cost <= spare:                          # ... what you asked, under what they do, ...
            subs, spare = want_sub, spare - cost
        if rr > 1 and rr - 1 <= spare:                      # ... a blank row between the resting ones ...
            rest_air, spare = 1, spare - (rr - 1)
        if boxes > 1 and boxes - 1 <= spare:                # ... and between the frames, ...
            gap_box, spare = 1, spare - (boxes - 1)
        grew = True
        while spare > 0 and grew:                           # ... the text that was cut, ...
            grew = False
            for i in range(ar):
                if spare > 0 and lines[i] < wants[i]:
                    lines[i] += 1
                    spare -= 1
                    grew = True
        if ar and ar <= spare:                              # ... a blank row above their meters, ...
            stat_air, spare = 1, spare - ar
        if spare >= 1 and L.left[1] >= GRAPH_MIN + 8:       # ... a third row for the cpu graph, ...
            L.head, spare = HEAD_ROWS + 1, spare - 1
        while spare > 0 and nb and nb < min(len(off.items), INBOX_MORE):    # ... the rest of the inbox, ...
            nb += 1
            spare -= 1
        if ar and spare >= 2:                               # ... and a blank row inside the frames
            pad_deck, spare = 1, spare - 2
        if rr and spare >= 2:
            pad_rest, spare = 1, spare - 2

        r = L.head + gap_head
        if nb:
            L.inbox = (r, nb + 2, nb)
            r += nb + 2 + gap_box
        if ar:
            top, r = r, r + 1 + pad_deck
            xs = [2 + sum(aw[:i]) + GUTTER * i for i in range(ka)]
            for grp, tl, sub in zip(groups, lines, subs):
                h = max(TL_MIN + 2, 2 + tl + sub + stat_air)
                L.blocks += [Block(s, m, xs[j], r, aw[j], h, tl, sub) for j, (s, m) in enumerate(grp)]
                r += h + 1                                  # a blank row between two; the last one's is the border
            r += pad_deck
            L.deck = (top, r - top)
            r += gap_box
        if rr:
            top, r = r, r + 1 + pad_rest
            xs = [2 + sum(ew[:i]) + GUTTER * i for i in range(kr)]
            for i, (s, m) in enumerate(rest):
                L.rest.append(Entry(s, m, xs[i % kr], r + (i // kr) * (2 + rest_air), ew[i % kr]))
            r += rr * 2 + (rr - 1) * rest_air + pad_rest + 1
            L.rest_box = (top, r - top)
        L.empty_row = r + 1
        return L

    @staticmethod
    def _px(cw, rc):
        """Screen pixels per sprite cell on deck: body, the tallest hat and a hop in 4 rows."""
        return max(1, 8 * cw // (rc["above"] + 14))

    @staticmethod
    def _bot_scale(L, sc):
        return _whole(sc, 2.4, L.g)

    @staticmethod
    def _need(n_items, n_act, n_rest, subs, ka, kr, air):
        """Rows the office takes with ka / kr columns: at least, or with air around its parts."""
        nb = min(n_items, INBOX_ROWS)
        ar = math.ceil(n_act / ka) if n_act else 0
        rr = math.ceil(n_rest / kr) if n_rest else 0
        need = HEAD_ROWS + (nb + 2 if nb else 0) + (ar * (TL_MIN + 3) + 1 if ar else 0) + (rr * 2 + 2 if rr else 0)
        if air:
            need += 1 + max(0, bool(nb) + bool(ar) + bool(rr) - 1) + (ar if subs else 0) + max(0, rr - 1)
        return need

    @staticmethod
    def _head_slots(L):
        """The header, from the right: the bot, the meters, and the title in what is left."""
        a, b = 2, L.cols - 2
        lw, mw = next(((lw, mw) for need, lw, mw in ((80, 21, 32), (62, 12, 32), (45, 12, 16), (26, 12, 0))
                       if b - a >= need), (0, 0))
        if lw:
            L.bot = (b - lw, 0, lw, HEAD_ROWS)
            b -= lw + 2
        if mw:
            L.meters = (b - mw, mw)
            b -= mw + 3
        L.left = (a, max(0, b - a))

    @staticmethod
    def places(L):
        """What pins.target() needs: the sessions on deck and the resting ones, each with its
        rectangle, and the y where the resting part begins."""
        split = L.rest_box[0] if L.rest_box else sum(L.deck) if L.deck else L.empty_row
        return ([(k.s, (L.x(k.c), L.y(k.r), k.w * CW, k.h * CH)) for k in L.blocks],
                [(e.s, (L.x(e.c), L.y(e.r), e.w * CW, 2 * CH)) for e in L.rest], L.y(split))

    @staticmethod
    def drag():
        return None if BG == _CLASSIC["BG"] else (AMBER, BOX, BRIGHT)

    @staticmethod
    def live(L):
        """The parts the dynamic layer draws in, whatever it draws there: (column, row, width, height) in cells."""
        return ([part for part in (L.graph, L.bot) if part] + [(k.c, k.r, L.swc, k.h) for k in L.blocks]
                + [(*k.spin, 1, 1) for k in L.blocks if k.spin] + [(e.c, e.r, L.indent, 2) for e in L.rest])

    @staticmethod
    def borders(L):
        """The borders of the frames without what is written into them, in cells like live()."""
        for r, h in ((part[0], part[1]) for part in (L.inbox, L.deck, L.rest_box) if part):
            yield 0, r, 1, h
            yield L.cols - 1, r, 1, h
            yield 0, r + h - 1, L.cols, 1
            if L.cols > 40:
                yield 14, r, L.cols - 26, 1

    def water(self, surf, L):
        """What the koi need to know (office/koi.py): columns, rows, for each row the cells with something in them
        as bits, and those with a border only. surf is the static layer: a cell where each pixel is background is empty.
        All its lines of pixels are laid over each other as one long number, that is quick and misses nothing."""
        surf.flush()
        data, line, sf = memoryview(surf.get_data()), surf.get_stride(), round(surf.get_device_scale()[0])
        night = int.from_bytes(struct.pack("=I", 0xFF000000 | int(BG[1:], 16)) * (line // 4), "little")
        x0, y0, w, h = round(L.ox * L.g) * sf * 4, round(L.oy * L.g) * sf, L.cw * sf * 4, L.cw * sf * 2
        rows, none = [], bytes(w)
        for r in range(L.rows):
            some = 0
            for y in range(y0 + r * h, min(y0 + r * h + h, surf.get_height())):
                some |= int.from_bytes(data[y * line:(y + 1) * line], "little") ^ night
            some = some.to_bytes(line, "little")
            rows.append(sum(1 << c for c in range(L.cols) if some[x0 + c * w:x0 + c * w + w] != none[:len(some) - x0 - c * w]))
        return L.cols, L.rows, [a | b for a, b in zip(rows, bits(self.live(L), L.cols, L.rows))], bits(self.borders(L), L.cols, L.rows)

    @staticmethod
    def _pin(cr, L, s, col, row, hits):
        """The mark behind a pinned session's name; a click on it takes the pin off."""
        d = max(1, round(L.cw / 5))
        render.draw_pin(cr, L.x(col), L.y(row) + (2 * L.cw - 7 * d) // 2 * L.u, d * L.u, AMBER)
        hits.append(("pin", s, (L.x(col - 1), L.y(row), 3 * CW, CH)))

    @staticmethod
    def _screen(cr, L, col, row):
        """The mark of a tmux session that a terminal is attached to."""
        d = max(1, round(L.cw / 5))
        render.draw_screen(cr, L.x(col), L.y(row) + (2 * L.cw - 7 * d) // 2 * L.u, d * L.u, CYAN)

    # ------------------------------------------------------------ static layer
    def draw_static(self, cr, L, off, compact=None, toast="", private=False):
        compact, hits = compact or {}, []
        T.setup(L.g)
        cr.set_source_rgba(*rgb(BG))
        cr.paint()
        self._head(cr, L, off, toast, private, hits)
        if L.inbox:
            self._inbox(cr, L, off, private, hits)
        if L.deck:
            self._frame(cr, L, *L.deck, FRAME["deck"], [("on deck", TITLE["deck"], False), (f" {len(L.blocks)}", DIM, False)])
            for k in L.blocks:
                self._block(cr, L, k, off, compact.get(k.s.sid), private, hits)
        if L.rest_box:
            self._resting(cr, L, off, compact, private, hits)
        if not off.sessions:
            msg = "no claude sessions open"
            T.put(cr, L.x(max(2, (L.cols - len(msg)) // 2)), L.y(L.empty_row), msg, DIM)
        return hits

    @staticmethod
    def _frame(cr, L, r, h, col, title, right=None):
        """A frame over the whole width, rows r .. r + h - 1, with round corners. title / right:
        [(text, colour, bold), ...], written into the top border at its left / right end."""
        C = L.cols
        xl, xr, yt, yb, rad = L.lx(0), L.lx(C - 1), L.ly(r), L.ly(r + h - 1), CW / 2
        n, m = sum(cells(t[0]) for t in title), sum(cells(t[0]) for t in right or ())
        if n + m + 8 > C:                                   # too narrow for both, then for the title as well
            right, m = None, 0
        if n + 6 > C:
            title, n = (), 0
        cr.set_source_rgba(*rgb(col))
        cr.set_line_width(L.u)
        cr.move_to(L.lx(2 + n) if n else xl + rad, yt)
        cr.line_to(L.lx(C - 3 - m) if m else xr - rad, yt)
        cr.move_to(xl + rad, yb)
        cr.line_to(xr - rad, yb)
        for x in (xl, xr):
            cr.move_to(x, yt + rad)
            cr.line_to(x, yb - rad)
        for cx, cy, a0 in ((xl + rad, yt + rad, math.pi), (xr - rad, yt + rad, 1.5 * math.pi),
                           (xr - rad, yb - rad, 0), (xl + rad, yb - rad, 0.5 * math.pi)):
            cr.new_sub_path()
            cr.arc(cx, cy, rad, a0, a0 + math.pi / 2)
        cr.stroke()
        for x, tab in ((L.x(2), title), (L.x(C - 2 - m), right or ())):
            for txt, tcol, bold in tab:
                x += T.put(cr, x, L.y(r), txt, tcol, bold) * CW

    @staticmethod
    def _meter(cr, L, col, row, n, pct, stops=None):
        """n block cells, as many lit as pct says, coloured by their place along the meter. On
        whole pixels, so that they all look the same."""
        stops = stops or LOAD
        lit = 0 if pct <= 0 else max(1, round(min(pct, 100) / 100 * n))
        cw, u = L.cw, L.u
        gap = 2 if cw >= 6 else 1
        h = max(2, round(cw * 0.7))
        top = round(cw * 1.08 - h / 2)                      # on the middle of the small letters
        for i in range(n):
            cr.set_source_rgba(*rgb(_grad(stops, i / max(1, n - 1)) if i < lit else OFF))
            cr.rectangle(L.x(col + i) + (gap // 2) * u, L.y(row) + top * u, (cw - gap) * u, h * u)
            cr.fill()

    def _head(self, cr, L, off, toast, private, hits):
        n = len(off.sessions)
        busy = sum(s.state == "busy" for s in off.sessions)
        wait = sum(s.state == "waiting" for s in off.sessions)
        c, w = L.left
        x = c + T.put(cr, L.x(c), L.y(0), fit("agent office", w), BRIGHT, True)
        flags = [("  private", DIM)] * private + [(f"  data {kit.ago(off.status_age)} old!", RED)] * (off.status_age > 180)
        for txt, col in flags:
            if x + cells(txt) <= c + w:
                x += T.put(cr, L.x(x), L.y(0), txt, col)
        if toast:
            T.put(cr, L.x(c), L.y(1), fit(clean(toast), w), CYAN)
        else:
            parts = [[(str(n), FG), (" agent" + "s" * (n != 1), DIM)],
                     [(str(busy), GREEN if busy else DIM), (" working", DIM)],
                     [(str(wait), RED if wait else DIM), (" waiting", DIM)]]
            while parts and sum(cells(t) for part in parts for t, _ in part) + 3 * (len(parts) - 1) > w:
                parts.pop(0)                                # too narrow for all: "waiting" is the last to go
            x = c
            for i, part in enumerate(parts):
                if i:
                    x += T.put(cr, L.x(x), L.y(1), " · ", FAINT)
                for txt, col in part:
                    x += T.put(cr, L.x(x), L.y(1), txt, col)
        gw = min(w - 8, GRAPH_MAX)                          # under the counts: the machine's cpu over the last
        L.graph = None                                      # minutes, "cpu" before it and its span after it
        if gw >= GRAPH_MIN:
            gr, gh = 2, L.head - 2
            L.graph = (c + 4, gr, gw, gh)
            T.put(cr, L.x(c), L.y(gr + gh - 1), "cpu", DIM)
            T.put(cr, L.x(c + 5 + gw), L.y(gr + gh - 1), kit.ago(2 * gw * RES_EVERY), FAINT)
        if L.meters:
            mc, mw = L.meters
            wide = mw >= 32
            nm = 10 if wide else 6
            rows = []
            for key, lab in (("five_hour", "5h"), ("seven_day", "7d")):
                use = off.usage.get(key) or {}
                rows.append((lab, int(use.get("used_percentage") or 0),
                             "↻" + render.reset_label(use.get("resets_at", ""), off.now)))
            mp = off.mem_used / off.mem_total * 100 if off.mem_total else 0
            rows += [("cpu", off.sys_cpu, ""),
                     ("ram", mp, f"{off.mem_used / 2**30:.1f}/{off.mem_total / 2**30:.1f}G")]
            for i, (lab, p, extra) in enumerate(rows):
                T.put(cr, L.x(mc), L.y(i), lab, DIM)
                self._meter(cr, L, mc + 4, i, nm, p)
                T.put(cr, L.x(mc + 5 + nm), L.y(i), f"{p:3.0f}%", FG if p < 60 else AMBER if p < 85 else RED)
                if wide and len(extra) > 1:
                    T.put(cr, L.x(mc + 11 + nm), L.y(i), fit(extra, mw - 11 - nm), DIM)
        if L.bot:
            lc, lr, lw, lh = L.bot
            hits.append(("bot", None, (L.x(lc), L.y(lr), lw * CW, lh * CH)))
            if lw >= 20:                                    # his name tag; the cloud itself is animated
                T.put(cr, L.x(lc + 13), L.y(lr + lh - 1), f"{render.BOT_NAME} ›", SOFT)
                if off.bot_unread:                        # the coordinator's flag: a note is waiting (never its text)
                    k = max(1, round(1.5 * L.g)) * L.u / render.S
                    cr.save()
                    cr.translate(L.x(lc + 13), L.y(lr + 1) + 2 * L.u)
                    cr.scale(k, k)
                    with render.figure(cr, 0, 0):
                        render.grid(cr, 0, 0, render.MAILBOX, {**render.MAILBOX_PAL, **((render.TINTS or {}).get("mail", {}))}
                                    if render.CAST == "dots" else render.MAILBOX_PAL)
                    cr.restore()
                    T.put(cr, L.x(lc + 16), L.y(lr + 1), "new", PINK)

    def _inbox(self, cr, L, off, private, hits):
        r, h, nb = L.inbox
        C, n = L.cols, len(off.items)
        self._frame(cr, L, r, h, FRAME["inbox"], [("inbox", PINK, True), (f" {n}", BRIGHT, True)],
                    [(f"+{n - nb} more", PINK, False)] if n > nb else None)
        shown = off.items[:nb]
        who_w = min(max(cells(clean(it.who)) for it in shown), 28, max(8, (C - 18) // 3))
        for i, it in enumerate(shown):
            row, y = r + 1 + i, L.y(r + 1 + i)
            letter, kcol = KIND.get(it.kind, ("?", DIM))
            cr.set_source_rgba(*rgb(kit.mix(kcol, BG, 0.78)))       # a soft tag of its kind
            cr.rectangle(L.x(2), y + L.u, 3 * CW, CH - 2 * L.u)
            cr.fill()
            T.put(cr, L.x(3), y, letter, kcol, True)
            age = render.since_label(it.since, off.now)
            ax = C - 2 - cells(age)
            T.put(cr, L.x(ax), y, age, DIM)
            if private:
                T.put(cr, L.x(6), y, fit(HIDDEN, ax - 8), DIM)
            else:
                T.put(cr, L.x(6), y, fit(clean(it.who), who_w), BRIGHT, True)
                T.put(cr, L.x(8 + who_w), y, fit(clean(it.what), ax - 10 - who_w), FG)
            hits.append(("item", it, (L.x(1), L.y(row), (C - 2) * CW, CH)))

    @staticmethod
    def _compact(s, c):
        """(label, colour, bold, clickable, phase) of the compact control of session s."""
        phase, clickable = kit.compact_state(s, c)
        col = COMPACT_COL.get(phase, COMPACT_IDLE) if clickable or phase == "wait" else FAINT
        return COMPACT[phase], col, phase in ("armed", "ready"), clickable, phase

    def _block(self, cr, L, k, off, c, private, hits):
        s, m = k.s, k.m
        coord = render.is_coord(s)
        tx, tw = k.c + L.swc, max(1, min(k.w - L.swc, TEXT_MAX))
        y = L.y(k.r)
        since = kit.ago(off.now - s.since) if s.since else ""
        state = "  working" if m == "busy" else f"{m} {since}".strip()      # two cells for the spinner
        sx = tx + tw - cells(state)
        if sx > tx + 4:
            T.put(cr, L.x(sx), y, state, STATE[m])
            k.spin = (sx, k.r) if m == "busy" else None
        else:
            sx, k.spin = tx + tw + 2, None
        pinned = s.sid in L.pinned
        name = fit(clean(s.name), sx - 2 - tx - (2 if coord or pinned else 0) - (2 if s.clients else 0))
        end = tx + T.put(cr, L.x(tx), y, name, GOLD if coord else BRIGHT, True)
        if coord:
            T.put(cr, L.x(end + 1), y, "◆", GOLD)
        elif pinned:
            self._pin(cr, L, s, end + 1, k.r, hits)
        if s.clients:
            self._screen(cr, L, end + (3 if coord or pinned else 1), k.r)
        main, kind, sub = kit.story(s, m, off.now)
        if private:
            main, sub = HIDDEN, ""
        text, age = story_lines(main, tw, k.tl)
        for i, line in enumerate(text):
            T.put(cr, L.x(tx), y + (1 + i) * CH, line, FG)
        if age:
            T.put(cr, L.x(tx + cells(text[-1])), y + len(text) * CH, age, DIM)
        if k.sub and sub:                                   # under the text: what you asked / its todo
            T.put(cr, L.x(tx), y + (1 + len(text)) * CH, fit(("☐ " if kind == "todo" else "› ") + clean(sub), tw), DIM)
        row = k.r + k.h - 1                                 # the last row: context, cpu, memory
        y = L.y(row)
        label, ccol, cbold, clickable, phase = self._compact(s, c)
        shown = clickable or bool(phase)                    # no control where there is nothing to press
        room = tw - (cells(label) + 2 if shown else 0)
        cpu, ram = f"{min(s.cpu, 999):.0f}%", render.mem(s.rss) if s.rss else ""
        extras = [("cpu", cpu, FG if s.cpu >= 20 else DIM)] + ([("ram", ram, DIM)] if ram else [])
        nm = 0
        while not nm:                                       # the widest meter with which the rest still fits
            rest_w = sum(6 + cells(v) for _, v, _ in extras)
            nm = next((size for size in (10, 8, 6) if 9 + size + rest_w <= room), 0)
            if not nm and not extras:
                break
            if not nm:
                extras.pop()
        x = tx
        if nm:
            T.put(cr, L.x(x), y, "ctx", DIM)
            self._meter(cr, L, x + 4, row, nm, s.context, CTX)
            x += 5 + nm
        if room >= 4:
            T.put(cr, L.x(x), y, f"{s.context:3d}%", FG if s.context < 50 else _level(s.context, 50, 70))
            x += 4
        for lab, val, vcol in extras:
            T.put(cr, L.x(x + 2), y, lab, FAINT)
            T.put(cr, L.x(x + 6), y, val, vcol)
            x += 6 + cells(val)
        if shown:
            bx = tx + tw - cells(label)
            T.put(cr, L.x(bx), y, label, ccol, cbold)
            if clickable:
                hits.append(("compact", s, (L.x(bx - 1), y, (cells(label) + 2) * CW, CH)))
        hits.append(("session", s, (L.x(k.c), L.y(k.r), k.w * CW, k.h * CH)))

    def _resting(self, cr, L, off, compact, private, hits):
        r, h = L.rest_box
        self._frame(cr, L, r, h, FRAME["rest"], [("resting", TITLE["rest"], False), (f" {len(L.rest)}", DIM, False)])
        meters = min(e.w for e in L.rest) >= L.indent + 52  # context meters where the names keep their room
        for e in L.rest:
            s, m, y = e.s, e.m, L.y(e.r)
            nx, end = e.c + L.indent, e.c + e.w             # its text starts here; one past its last cell
            px = end - 4                                    # first row, right: how full its context is
            T.put(cr, L.x(px), y, f"{s.context:3d}%", SOFT if s.context < 50 else _level(s.context, 50, 70))
            if meters:
                self._meter(cr, L, px - 6, e.r, 5, s.context, CTX)
                px -= 6
            name, room = clean(s.name), px - 1 - nx         # its name, then for how long it has rested
            since = kit.ago(off.now - s.since) if s.since else ""   # if the name leaves room for that
            if m not in ("idle", "doze"):                   # pinned here while it works or waits
                since = "working" if m == "busy" else f"{m} {since}".strip()
            if s.sid in L.pinned:
                room -= 2
            if s.clients:
                room -= 2
            x = nx + T.put(cr, L.x(nx), y, fit(name, room), NAP if m == "doze" else BRIGHT, True)
            if s.sid in L.pinned:
                self._pin(cr, L, s, x + 1, e.r, hits)
                x += 2
            if s.clients:
                self._screen(cr, L, x + 1, e.r)
                x += 2
            if since and cells(name) + 3 + cells(since) <= room:
                x += T.put(cr, L.x(x), y, " · ", FAINT)
                T.put(cr, L.x(x), y, since, STATE[m])
            label, ccol, cbold, clickable, phase = self._compact(s, compact.get(s.sid))
            shown = clickable or bool(phase)                # second row: what it said last, and the control
            bx = end - cells(label)
            if shown:
                T.put(cr, L.x(bx), y + CH, label, ccol, cbold)
            main = HIDDEN if private else clean(kit.story(s, m, off.now)[0])
            T.put(cr, L.x(nx), y + CH, fit(main, (bx - 2 if shown else end) - nx), SOFT)
            if clickable:
                hits.append(("compact", s, (L.x(bx - 1), y + CH, (cells(label) + 1) * CW, CH)))
            hits.append(("session", s, (L.x(e.c), y, e.w * CW, 2 * CH)))

    # ------------------------------------------------------------ dynamic layer
    def draw_dynamic(self, cr, L, off, t, hover=None, major=0.0):
        T.setup(L.g)
        if L.graph:
            self._graph(cr, L, off.cpu_hist)
        if L.bot:
            self._bot(cr, L, t, hover == "bot")
        if major > 0:
            self._major(cr, L, major, t)
        for k in L.blocks:
            self._block_live(cr, L, k, t, hover == k.s.sid)
        for e in L.rest:
            self._entry_live(cr, L, e, t, hover == e.s.sid)

    @staticmethod
    def _graph(cr, L, hist):
        """The machine's cpu as columns of dots, newest at the right: two columns a cell, four
        dots a row (braille density), one sample a column; the whole height is 100 %. Green at
        the bottom to red at the top; where there is no history yet, a dim base line."""
        c, r, w, h = L.graph
        cw, u = L.cw, L.u
        n, hist = 4 * h, hist[-2 * w:]
        d = max(1, round(cw / 4))
        pad = (cw // 2 - d) // 2
        x1, y1 = L.x(c + w), L.y(r + h)                     # right end, bottom
        counts = [max(1, min(n, round(v / 100 * n))) for v in reversed(hist)]
        for j in range(n):
            cols = [i for i, k in enumerate(counts) if k > j]
            if j == 0:
                cr.set_source_rgba(*rgb(OFF))
                for i in range(len(counts), 2 * w):
                    cr.rectangle(x1 - ((i + 1) * (cw // 2) - pad) * u, y1 - ((cw // 2) - pad) * u, d * u, d * u)
                cr.fill()
            if not cols:
                break
            cr.set_source_rgba(*rgb(_grad(LOAD, j / max(1, n - 1))))
            for i in cols:
                cr.rectangle(x1 - ((i + 1) * (cw // 2) - pad) * u, y1 - ((j + 1) * (cw // 2) - pad) * u, d * u, d * u)
            cr.fill()

    def _block_live(self, cr, L, k, t, hovered):
        s, m = k.s, k.m
        cw, u, px = L.cw, L.u, L.px
        x, y = L.x(k.c), L.y(k.r)
        self._waits(cr, L, m, x, y, k.h, t)
        sc, rc = px / (render.S * L.g), render.reach()
        tall = rc["above"] + 14                             # the hat, a hop, the body
        cr.save()
        cr.translate(x + (cw + rc["left"] * px) * u, y + ((k.h * 2 * cw - tall * px) // 2 + (tall - 13) * px) * u)
        cr.scale(sc, sc)
        self._who(cr, s, m, t)
        cr.restore()
        if m == "doze":
            T.put(cr, L.x(k.c + L.swc - 2), y + (k.h - 4) // 2 * CH, "Z" if int(t * 0.8) % 2 else "z", STATE["doze"], False, 0.8)
        if k.spin:                                          # braille spinner in front of "working"
            d = max(1, round(cw / 4))
            x0, y0 = L.x(k.spin[0]), L.y(k.spin[1])
            cr.set_source_rgba(*rgb(STATE[m]))
            for dc, dr in SPINNER[int(t * 2.5) % len(SPINNER)]:
                cr.rectangle(x0 + round((2 * dc + 1) * cw / 4 - d / 2) * u,
                             y0 + round(cw * 1.08 + (dr - 1) * cw / 2 - d / 2) * u, d * u, d * u)
            cr.fill()
        if hovered:
            self._lit(cr, L, k.c, k.r, k.w, k.h)

    @staticmethod
    def _waits(cr, L, m, x, y, h, t):
        """The breathing bar at the side of a session that needs an answer."""
        if m in ("approval", "question"):
            cr.set_source_rgba(*rgb(STATE[m], 0.62 + 0.38 * math.sin(t * 3.2)))
            cr.rectangle(x, y + L.u, max(2, round(L.cw * 0.3)) * L.u, (h * 2 * L.cw - 2) * L.u)
            cr.fill()

    @staticmethod
    def _who(cr, s, m, t):
        """A session's critter in its mode, in sprite units."""
        P = render.S
        if m == "busy":
            render.draw_critter(cr, 0, 0, s.name, "busy", t, plain=True, rate=2.5)
            render.draw_typing(cr, 0, 0, s.name, t, 2.5)
            return
        render.draw_critter(cr, 0, 0, s.name, m if m in ("idle", "doze") else "wait", t, plain=True)
        if m == "idle":                                     # steam: two specks rising from the mug
            mx, my = render.mug_at()
            for i in range(2):
                ph = (t * 0.9 + i * 0.5) % 1
                cr.set_source_rgba(*rgb("#d8d8d8", 0.8 * (1 - ph)))
                render.speck(cr, (mx + 1 + i) * P, (my - 2 - int(ph * 4)) * P, P, P)

    def _entry_live(self, cr, L, e, t, hovered):
        """A resting session's small critter: a mug while idle, asleep after 20 minutes."""
        cw, u, mp, P, rc = L.cw, L.u, L.mini, render.S, render.reach()
        x, y = L.x(e.c), L.y(e.r)
        top = max(-2, (4 * cw - (rc["above"] + 13) * mp) // 2)      # centred in its two rows, room for a hat above
        cr.save()
        cr.translate(x + (1 + rc["left"] * mp) * u, y + (top + rc["above"] * mp) * u)
        cr.scale(mp / (P * L.g), mp / (P * L.g))
        self._who(cr, e.s, e.m, t)
        cr.restore()
        self._waits(cr, L, e.m, x, y, 2, t)
        if e.m == "doze":
            T.put(cr, L.x(e.c + L.indent - 2), y, "Z" if int(t * 0.8) % 2 else "z", STATE["doze"], False, 0.8)
        if hovered:
            self._lit(cr, L, e.c, e.r, e.w, 2)

    @staticmethod
    def _lit(cr, L, c, r, w, h):
        """What the pointer is on: a lighter band, like a selected line."""
        cr.set_source_rgba(1, 1, 1, 0.06)
        cr.rectangle(L.x(c) - CW / 2, L.y(r), (w + 1) * CW, h * CH)
        cr.fill()

    def _bot(self, cr, L, t, hovered):
        lc, lr, lw, lh = L.bot
        sc = self._bot_scale(L, min(12 * CW / 76.0, (lh * CH - 2) / 54.0))
        cr.save()
        cr.translate(_px(L.x(lc) + (12 * CW - 74.4 * sc) / 2, L.g),
                     _px(L.y(lr) + (lh * CH - 52.8 * sc) / 2 + 2.4 * sc, L.g))
        cr.scale(sc, sc)
        render.draw_bot(cr, 0, 0, t)
        cr.restore()
        if hovered:
            self._lit(cr, L, lc, lr, lw - 1, lh)

    @staticmethod
    def _major(cr, L, a, t):
        """"WE MAJOR": gold block letters over the title -- over the meters too where the title
        alone is too narrow -- or one line of reverse video in a small window."""
        msg = "WE MAJOR"
        width = sum(len(BIG[ch][0]) for ch in msg) + len(msg) - 1
        c, w = L.left
        wide = (L.bot[0] - 2 if L.bot else L.cols - 2) - c      # the title and the meters
        big = next((n for n in (w, wide) if n >= width + 2), 0)
        w, r, h = big or wide, 0, L.head
        cr.set_source_rgba(*rgb(BG, a))                     # what the static layer drew there steps aside
        cr.rectangle(L.x(c), L.y(r), w * CW, h * CH)
        cr.fill()
        col = GOLD if int(t * 2) % 2 else FLASH
        if not big:
            msg = fit(f" {msg} ", w)
            x, y = L.x(c + (w - len(msg)) // 2), L.y(r + (h - 1) // 2)
            cr.set_source_rgba(*rgb(col, a))
            cr.rectangle(x, y, len(msg) * CW, CH)
            cr.fill()
            T.put(cr, x, y, msg, BG, True, a)
            return
        c0 = c + (w - width) // 2
        x0, y0 = L.x(c0), L.y(r) + (h * 2 - 5) // 2 * CW    # letters of half-cell blocks, 5 high
        cr.set_source_rgba(*rgb(col, a))
        for ch in msg:
            for j, line in enumerate(BIG[ch]):
                for i, bit in enumerate(line):
                    if bit == "X":
                        cr.rectangle(x0 + i * CW, y0 + j * CW, CW, CW)
            x0 += (len(BIG[ch][0]) + 1) * CW
        cr.fill()
        rnd = random.Random(int(t * 2.5))                   # sparkles in the margins
        for _ in range(6):
            side, row = rnd.random() < 0.5, r + rnd.randrange(h)
            lo, hi = (c, c0 - 2) if side else (c0 + width + 1, c + w - 1)
            if hi > lo:
                T.put(cr, L.x(rnd.randrange(lo, hi)), L.y(row), rnd.choice("*+·"), GOLD, True, a * rnd.uniform(0.4, 1))


THEMES = [Terminal()]
