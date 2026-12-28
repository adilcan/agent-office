"""The Terminal look as characters: a canvas for tui.py that takes the few drawing calls the look makes on
a cairo context and turns them into cells. Text goes where it is put; a frame's strokes become box-drawing
characters, small dots braille; everything else that is smaller than a cell becomes blocks, 2 x 4 in a cell --
as fine as the sprites on deck are in the window -- of which a cell can show two colours.

One cell is terminal.CW x terminal.CH units, as in the look itself, so its layout holds unchanged."""
import functools
import math

from . import render
from .themes import terminal
from .themes.terminal import CH, CW, wcw

SW, SH = CW // 2, CH // 4                   # a block: a cell has 2 x 4
BRAILLE = (0x01, 0x08, 0x02, 0x10, 0x04, 0x20, 0x40, 0x80)      # its dots, in the order of the blocks
LINE = " ╴╶─╵╯╰┴╷╮╭┬│┤├┼"                   # by the arms it has: 1 left, 2 right, 4 up, 8 down
LAMP, BAR = "▪", "▎"                        # of a meter, with air around it (■ fills the cell in most fonts); of one who waits
MARKS = {render.PIN: "⚲", render.SCREEN: "▣"}


def _rgb(c):
    return tuple(round(v * 255) for v in c[:3])


NIGHT = BANDS = None                         # the background; it behind what the pointer is on, the keys, both


def _octants():
    """{mask: character} of the blocks of a cell, bit i = block i, line by line (Unicode 16). Where a pattern has
    no character that every terminal with octants knows, it is missing: its complement has one."""
    old = {0: " ", 5: "▘", 10: "▝", 15: "▀", 80: "▖", 85: "▌", 90: "▞", 95: "▛", 160: "▗", 165: "▚", 170: "▐",
           175: "▜", 192: "▂", 240: "▄", 245: "▙", 250: "▟", 252: "▆", 255: "█"}
    odd = {1, 2, 3, 20, 40, 63, 64, 128}
    new = iter(range(0x1CD00, 0x1CDE6))
    return {m: old.get(m) or chr(next(new)) for m in range(256) if m not in odd}


OCTANTS = _octants()


def _blend(a, b, t):
    return b if t >= 1 else tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def _far(a, b):
    return 2 * (a[0] - b[0]) ** 2 + 4 * (a[1] - b[1]) ** 2 + 3 * (a[2] - b[2]) ** 2


def _weight(c):
    """How much it matters that a colour stays what it is: the black around a sprite, then a strong colour, then a grey."""
    return 256 if c == NIGHT else 64 + max(c) - min(c)


def dusk():
    """After terminal.dye(): the background is another."""
    global NIGHT, BANDS
    NIGHT, white = _rgb(render.rgb(terminal.BG)), (255,) * 3
    band = _blend(NIGHT, white, 0.06)
    BANDS = band, _blend(NIGHT, white, 0.16), _blend(band, white, 0.16)
    blocks.cache_clear()


@functools.lru_cache(maxsize=20000)
def blocks(px, fine):
    """(character, its colour, the colour behind it) nearest to the 8 colours of a cell. Not fine: with the
    2 x 2 blocks that every font has. Of two that share one, the darker shows (eyes), but no hole in a sprite;
    their mean would make mud of it."""
    if not fine:
        half = [max(p) if min(p) == NIGHT else min(p, key=sum) for p in (px[0::2][:2], px[1::2][:2], px[0::2][2:], px[1::2][2:])]
        px = tuple(half[:2] * 2 + half[2:] * 2)
    kinds = sorted(set(px), key=lambda c: (-px.count(c), c))
    if len(kinds) == 1:
        return " ", kinds[0], kinds[0]
    back, col = min(((a, b) for i, a in enumerate(kinds) for b in kinds[i + 1:]),
                    key=lambda p: sum(_weight(c) * min(_far(c, p[0]), _far(c, p[1])) for c in px))
    mask = sum(1 << i for i, c in enumerate(px) if _far(c, col) < _far(c, back))
    if mask not in OCTANTS:
        mask, col, back = 255 - mask, back, col
    return OCTANTS[mask], col, back


@functools.lru_cache(maxsize=4096)
def _sampled(rows, pal, size, fx, fy):
    """A pixel sprite as [(block column, block row, colour)], its corner at (fx, fy) in the first block."""
    pal, out = {k: _rgb(render.rgb(v)) for k, v in pal}, {}
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch not in pal:
                continue
            x0, y0 = fx + i * size, fy + j * size
            for by in range(int(y0 // SH), math.ceil((y0 + size) / SH)):
                for bx in range(int(x0 // SW), math.ceil((x0 + size) / SW)):
                    part = ((min(x0 + size, (bx + 1) * SW) - max(x0, bx * SW))
                            * (min(y0 + size, (by + 1) * SH) - max(y0, by * SH)) / (SW * SH))
                    got = out.setdefault((bx, by), {})
                    got[pal[ch]] = got.get(pal[ch], 0) + round(part, 3)
    return [(x, y, max(got, key=lambda c: (got[c], -sum(c)))) for (x, y), got in out.items() if sum(got.values()) >= 0.5]


dusk()


def _near(v):
    return math.ceil(v - 0.5)


@functools.lru_cache(maxsize=4096)
def _dotted(items, phase, size, fx, fy):
    """A dotted figure (render.figure) as [(row, column, character, colour)], its corner at block (fx, fy) of the first
    cell: each block that is half full or more is a dot, but none where it has an eye."""
    parts, got, full = {}, {}, max(1, round(SW / size)) * max(1, round(SH / size))
    for (i, j), col in render.lit(items, phase).items():
        parts.setdefault((fx + int((i + 0.5) * size // SW), fy + int((j + 0.5) * size // SH)), []).append(col)
    for (bx, by), cols in parts.items():
        if None not in cols and 2 * len(cols) >= full:
            cell = got.setdefault((by // 4, bx // 2), [0, []])
            cell[0] |= BRAILLE[by % 4 * 2 + bx % 2]
            cell[1] += cols
    return [(r, c, chr(0x2800 + bits), tuple(round(255 * sum(v) / len(cols)) for v in zip(*cols)))
            for (r, c), (bits, cols) in got.items()]


class Canvas:
    """cols x rows cells, each (character, colour, colour behind it, bold); "" after a wide character."""

    def __init__(self, cols, rows, fine=True):
        self.cols, self.rows, self.fine = cols, rows, fine
        self.cells = [[(" ", NIGHT, NIGHT, False)] * cols for _ in range(rows)]
        self.px = {}                        # (row, column) -> the colours of its 8 blocks
        self.at, self.stack, self.path, self.arms = (0, 0, 1), [], [], []
        self.col, self.a, self.pen = (0, 0, 0), 1, (0, 0)

    def copy(self):
        new = Canvas(0, 0, self.fine)
        new.cols, new.rows, new.cells = self.cols, self.rows, [row[:] for row in self.cells]
        new.px = {k: v[:] for k, v in self.px.items()}
        return new

    def done(self):
        """The rows of cells, the blocks as characters."""
        for (r, c), px in self.px.items():
            self.cells[r][c] = (*blocks(tuple(px), self.fine), False)
        self.px = {}
        return self.cells

    # ------------------------------------------------------------ what a cairo context has
    def save(self):
        self.stack.append(self.at)

    def restore(self):
        self.at = self.stack.pop()

    def translate(self, x, y):
        ox, oy, g = self.at
        self.at = ox + x * g, oy + y * g, g

    def scale(self, g, _):
        self.at = (*self.at[:2], self.at[2] * g)

    def set_source_rgba(self, r, g, b, a=1.0):
        self.col, self.a = _rgb((r, g, b)), a

    def set_line_width(self, w):
        pass

    def paint(self):
        self._fill(0, 0, self.cols * CW, self.rows * CH)

    def rectangle(self, x, y, w, h):
        ox, oy, g = self.at
        self.path.append((ox + x * g, oy + y * g, ox + (x + w) * g, oy + (y + h) * g))

    def fill(self):
        for box in self.path:
            self._fill(*box)
        self.path = []

    def new_sub_path(self):
        pass

    def move_to(self, x, y):
        self.pen = x, y

    def line_to(self, x, y):
        (x0, y0), self.pen = self.pen, (x, y)
        if y == y0:
            self.arms += [(int(y // CH), i // 2, 1 + i % 2) for i in range(int(x0 // SW), math.ceil(x / SW))]
        else:
            h = CH // 2
            self.arms += [(i // 2, int(x // CW), 4 + 4 * (i % 2)) for i in range(int(y0 // h), math.ceil(y / h))]

    def arc(self, x, y, r, a0, a1):
        """A round corner of a frame: a quarter of a circle, from one cell's middle line to the other."""
        dx, dy = round(math.cos(a0) + math.cos(a1)), round(math.sin(a0) + math.sin(a1))
        self.arms.append((int((y + dy * r) // CH), int((x + dx * r) // CW), (2 if dx < 0 else 1) + (8 if dy < 0 else 4)))

    def stroke(self):
        cells = {}
        for r, c, arm in self.arms:
            cells[r, c] = cells.get((r, c), 0) | arm
        for (r, c), arms in cells.items():
            self._put(r, c, LINE[arms], self.col)
        self.arms = []

    # ------------------------------------------------------------ what render.py and terminal.py hand over whole
    def text(self, x, y, s, color, bold=False, alpha=1.0):
        c, r, col, n = round(x / CW), round(y / CH), _rgb(render.rgb(color)), 0
        for ch in s:
            w = wcw(ch)                     # 0: control characters too, they never get into a cell
            if w and c + n + w <= self.cols:
                self._put(r, c + n, ch, col, bold, alpha)
                if w == 2:
                    self._put(r, c + n + 1, "", col)
            n += w
        return n

    def mark(self, rows, x, y, color):
        """The pin or the monitor behind a name: too small for blocks, so a character that looks like it."""
        self._put(int(y // CH), int(x // CW), MARKS[rows], _rgb(render.rgb(color)))

    def sprite(self, rows, pal, x, y, size):
        ox, oy, g = self.at
        size = round(size * g, 3)
        if size in (SW, SW / 2):            # one or two of its pixels to a block: whole blocks; of the small ones
            down = SH / 2 if size < SW else 0       # every other line starts one, so that the eyes are not halved
            ox, oy = _near(ox / SW) * SW, math.floor((oy - down) / SH + 0.5) * SH + down
        x, y = round(ox + x * g, 3), round(oy + y * g, 3)
        bx, by = int(x // SW), int(y // SH)
        for i, j, col in _sampled(tuple(rows), tuple(sorted(pal.items())), size, x - bx * SW, y - by * SH):
            self._block(bx + i, by + j, col, 1)

    def dots(self, items, phase, x, y, size):
        ox, oy, g = self.at
        bx, by = _near((ox + x * g) / SW), _near((oy + y * g) / SH)
        for r, c, ch, col in _dotted(items, phase, round(size * g, 3), bx % 2, by % 4):
            self._put(by // 4 + r, bx // 2 + c, ch, col)

    def box(self, c, r, w, h, color):
        """An empty box over what is there, with a border in that colour and nothing shining through."""
        col, back = _rgb(render.rgb(color)), _rgb(render.rgb(terminal.BOX))
        for y in range(max(0, r), min(self.rows, r + h)):
            row = self.cells[y]
            if 0 < c < self.cols and not row[c][0]:         # it cuts a wide character in two
                row[c - 1] = (" ", *row[c - 1][1:])
            if c + w < self.cols and not row[c + w][0]:
                row[c + w] = (" ", *row[c + w][1:])
            line = "╭─╮" if y == r else "╰─╯" if y == r + h - 1 else "│ │"
            for x in range(max(0, c), min(self.cols, c + w)):
                self.px.pop((y, x), None)
                row[x] = line[(x > c) + (x == c + w - 1)], col, back, False

    # ------------------------------------------------------------ into the cells
    def _put(self, r, c, ch, col, bold=False, alpha=1.0):
        if 0 <= r < self.rows and 0 <= c < self.cols:
            back = self.cells[r][c][2]
            self.px.pop((r, c), None)
            self.cells[r][c] = ch, _blend(back, col, alpha), back, bold

    def _block(self, bx, by, col, a):
        r, c = by // 4, bx // 2
        if 0 <= r < self.rows and 0 <= c < self.cols and (self.cells[r][c][0] not in LINE or self.cells[r][c][0] == " "):
            px = self.px.get((r, c))
            if px is None:
                px = self.px[r, c] = [self.cells[r][c][2]] * 8
            i = by % 4 * 2 + bx % 2
            px[i] = _blend(px[i], col, a)

    def _fill(self, x0, y0, x1, y1):
        w, h, c, r = x1 - x0, y1 - y0, int(x0 // CW), int(y0 // CH)
        if w < SW * 0.7 and h < SH * 0.7:                       # a dot: of the cpu graph, of the spinner
            self._dot((x0 + x1) / 2, (y0 + y1) / 2)
        elif w < SW * 0.7 and h > CH:                           # a thin bar at the left of its cells
            for k in range(r, math.ceil(y1 / CH)):
                self._put(k, c, BAR, self.col, alpha=self.a)
        elif w >= SW and h >= SH and x0 > c * CW and x1 < (c + 1) * CW:     # a lamp of a meter: on its own in its cell
            self._put(r, c, LAMP, self.col)
        else:
            bx, by = range(_near(x0 / SW), max(_near(x0 / SW) + 1, _near(x1 / SW))), range(_near(y0 / SH), max(_near(y0 / SH) + 1, _near(y1 / SH)))
            for r in range(by.start // 4, -(-by.stop // 4)):
                for c in range(bx.start // 2, -(-bx.stop // 2)):
                    if r * 4 >= by.start and r * 4 + 4 <= by.stop and c * 2 >= bx.start and c * 2 + 2 <= bx.stop:
                        self._cell(r, c)
                    else:
                        for j in range(max(by.start, r * 4), min(by.stop, r * 4 + 4)):
                            for i in range(max(bx.start, c * 2), min(bx.stop, c * 2 + 2)):
                                self._block(i, j, self.col, self.a)

    def _cell(self, r, c):
        if 0 <= r < self.rows and 0 <= c < self.cols:
            px = self.px.pop((r, c), None)
            if self.a >= 1:
                self.cells[r][c] = " ", self.col, self.col, False
                return
            # the blocks become a character first: a lighter band must not change its shape
            ch, col, back, bold = (*blocks(tuple(px), self.fine), False) if px else self.cells[r][c]
            self.cells[r][c] = ch, _blend(col, self.col, self.a), _blend(back, self.col, self.a), bold

    def _dot(self, x, y):
        r, c, bx, by = int(y // CH), int(x // CW), int(x // SW), int(y // SH)
        if (r, c) in self.px:
            self._block(bx, by, self.col, self.a)
        elif 0 <= r < self.rows and 0 <= c < self.cols:
            ch, _, back, _ = self.cells[r][c]
            had = ord(ch) - 0x2800 if "\u2800" <= ch <= "\u28ff" else 0
            self._put(r, c, chr(0x2800 + (had | BRAILLE[by % 4 * 2 + bx % 2])), self.col, alpha=self.a)
