"""Koi under the Terminal look: a few of them swim behind the office, drawn in braille dots (2 x 4 to a cell, one
colour a cell). They never touch what is written: only empty cells show them, and they grow dim close to a text.
They like open water, but pass below the texts too, on their way from one pool to the next.

Nothing to install for them: Pond.cells() gives characters. tui.py shows them as they are, the window (app.py)
draws their dots with paint()."""
import math
import random

BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))     # of a braille cell, [row][column]
JOINTS = 12                         # of a spine, the nose first
SPEED = 7.0                         # dots a second; a cell is 2 wide and 4 high
TURN = 0.75                         # radians a second at most
SWIM_S = 0.08                       # from one picture of them to the next
REACH = 9                           # how far the water knows its distance to a text, in cells
NEAR = (0.0, 0.5, 0.8)              # brightness by that distance (a row counts as two), 1 further away
FADE_IN = 1.8                       # seconds from dark
GLOW = 0.92                         # the brightest a koi gets: the texts stay in front
CELLS_EACH, MOST = 900, 5           # one koi for so many empty cells, unless Pond.many() was told how many
LIMIT = 20                          # more than that nobody gets
COUNTS = {"auto": "Automatic", **{str(n): str(n) for n in (1, 2, 3, 4, 6, 8, 12)}}      # what the menus offer
HIDES = 0.05                        # one of which no more than this part would show dives out of sight
KINDS = (                           # (body from head to tail, patches): the evening colours, then two real ones
    (((150, 178, 255), (158, 136, 250), (232, 120, 214)), (255, 214, 236)),
    (((250, 238, 240), (246, 226, 232), (255, 196, 214)), (244, 104, 92)),
    (((255, 190, 222), (206, 132, 240), (104, 146, 255)), (255, 240, 250)),
    (((255, 206, 120), (250, 170, 92), (240, 132, 96)), (255, 244, 220)),
)


def number(v):
    """How many koi a setting asks for, 0 .. LIMIT; None: as many as suit the office."""
    try:
        return max(0, min(LIMIT, int(v)))
    except (TypeError, ValueError, OverflowError):
        return None


def rgb(c):
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def kinds(p):
    """KINDS in the colours of a palette (office/palettes.py): one white with patches of the accent, and its company."""
    if not p:
        return KINDS
    s0, s1, s2, s3 = map(rgb, p["steps"])
    warm = tuple((a + b) // 2 for a, b in zip(s2, s3))
    return ((s3, s3, warm), s2), ((s2, s2, warm), s3), ((s0, s1, s1), s3), ((s1, s1, s0), s2)


def _width(u):
    """Half the width of the body at u, 0 the nose .. 1 where the tail fin starts, as a part of its widest."""
    return math.sin(math.pi * (0.02 + 0.98 * u) ** 0.62) ** 0.7 * (1 - 0.1 * u) + 0.16 * u


class Koi:
    def __init__(self, rnd, kind, x, y):
        self.long = rnd.uniform(25, 31)                         # dots, without the tail fin
        self.half = self.long * 0.135
        self.pace = rnd.uniform(0.85, 1.15)
        spots = [(u + rnd.uniform(-0.04, 0.04), rnd.uniform(-0.5, 0.5), rnd.uniform(0.09, 0.14)) for u in (0.14, 0.43, 0.72)]
        self.spots = spots
        self.paint(*kind)
        self.a, self.bend, self.want = rnd.uniform(-math.pi, math.pi), 0.0, 0.0
        self.phase, self.think, self.goal, self.bored = rnd.uniform(0, 6), 0.0, None, 0.0
        self.up, self.seen = 0.0, 0.0                           # 0: too deep to be seen; how much of it is not hidden
        gap = self.long / (JOINTS - 1)
        self.spine = [(x - i * gap * math.cos(self.a), y - i * gap * math.sin(self.a)) for i in range(JOINTS)]

    def paint(self, body, patch):
        """What does not change as it swims. skin: for steps along the spine (joint, how far to the next one, [(dots
        to the side, colour)]), the colours of the fins."""
        (head, mid, tail), self.skin, steps = body, [], int(self.long * 1.25)
        for i in range(steps + 1):
            u = i / steps
            k = min(int(u * (JOINTS - 1)), JOINTS - 2)
            a, b, t = (head, mid, u * 2) if u < 0.5 else (mid, tail, u * 2 - 1)
            base = [p + (q - p) * t for p, q in zip(a, b)]
            wide, dots = self.half * _width(u), []
            n = max(1, round(wide * 1.3))
            for v in (j / n for j in range(-n, n + 1)):
                spot = any((u - su) ** 2 + (0.14 * (v - sv)) ** 2 < sr * sr for su, sv, sr in self.spots)
                dots.append((wide * v, [c * (1 - 0.35 * v * v) for c in (patch if spot else base)]))
            self.skin.append((k, u * (JOINTS - 1) - k, dots))
        self.fin = [[c * (0.78 - 0.045 * i) for c in tail] for i in range(8)]
        self.side = [c * 0.6 for c in mid]


class Pond:
    def __init__(self, seed=None):
        self.rnd = random.Random(seed)
        self.cols = self.rows = 0
        self.near, self.lines = [[]], []    # [distance][row]: a bit for each cell that is no further from a text
        self.fish, self.kinds, self.night = [], KINDS, (0, 0, 0)
        self.t = 0.0
        self.count = None                   # None: by the empty cells

    def many(self, n):
        self.count = n
        if self.cols:
            self.stock()

    def dye(self, kinds, night=(0, 0, 0)):
        """night: the background, which they fade into."""
        self.kinds, self.night = kinds, night
        for i, f in enumerate(self.fish):
            f.paint(*kinds[i % len(kinds)])

    # ------------------------------------------------------------ the water
    def water(self, cols, rows, taken, lines):
        """taken: a number for each row, bit i set where cell i has something in it. lines: the same for those with
        only a frame's border. It hides what is right below it, but is not something to keep away from."""
        old, taken = (self.cols, self.rows), [t & ~n for t, n in zip(taken, lines)]
        self.lines = lines
        if old == (cols, rows) and taken == self.near[0]:
            return
        self.cols, self.rows, full = cols, rows, (1 << cols) - 1
        near = [taken]
        for _ in range(REACH):
            a, b = near[-1], near[-2] if len(near) > 1 else [0] * rows      # one step aside, or a row up or down: two
            near.append([(a[r] | a[r] << 1 | a[r] >> 1 | (b[r - 1] if r else 0) | (b[r + 1] if r + 1 < rows else 0)) & full
                         for r in range(rows)])
        self.near = near
        if old != (cols, rows):
            sx, sy = cols / (old[0] or cols), rows / (old[1] or rows)
            for f in self.fish:             # they stay where they were in it, as long as they are
                x, y = f.spine[0]
                dx, dy, f.goal = x * sx - x, y * sy - y, None
                f.spine = [(a + dx, b + dy) for a, b in f.spine]
        self.stock()

    def stock(self):
        n = self.count
        if n is None:
            n = self.cols * self.rows - sum(bin(v).count("1") for v in self.near[0])
            n = min(MOST, max(min(len(self.fish), -(-n // CELLS_EACH)), n // CELLS_EACH, 2))     # none comes and goes at the limit
        del self.fish[n:]
        while len(self.fish) < n:
            x, y = self.pool()
            self.fish.append(Koi(self.rnd, self.kinds[len(self.fish) % len(self.kinds)], x, y))

    def room(self, x, y):
        """How far the nearest text is from a dot, 0 .. REACH; less than nothing outside."""
        c, r = int(x // 2), int(y // 4)
        if not (0 <= c < self.cols and 0 <= r < self.rows):
            return -4
        return next((d for d, rows in enumerate(self.near) if rows[r] >> c & 1), REACH)

    def pool(self):
        """A place with open water, the best of a few."""
        spots = [(self.rnd.uniform(4, max(5, self.cols * 2 - 4)), self.rnd.uniform(4, max(5, self.rows * 4 - 4))) for _ in range(60)]
        return max(spots, key=lambda p: self.room(*p) + self.rnd.uniform(0, 1.5)
                   - sum(5 for f in self.fish if math.dist(p, f.goal or f.spine[0]) < f.long * 1.5))

    # ------------------------------------------------------------ swimming
    def step(self, dt):
        dt = min(max(dt, 0.0), 0.25)        # after a pause they go on from where they were
        self.t += dt
        for f in self.fish:
            f.think -= dt
            f.bored -= dt
            x, y = f.spine[0]
            if f.goal is None or f.bored <= 0 or math.dist(f.goal, (x, y)) < 12:
                f.goal, f.bored = self.pool(), self.rnd.uniform(15, 35)
            if f.think <= 0:
                f.think, f.want = 0.3, self.choose(f, x, y)
            f.bend += (f.want - f.bend) * min(1.0, dt * 2.2)
            f.a += f.bend * dt
            pace = f.pace * SPEED * (0.85 + 0.3 * abs(f.bend) + 0.15 * math.sin(self.t * 0.4 + f.half))
            f.phase += dt * (1.4 + pace * 0.28)
            way = f.a + 0.16 * math.sin(f.phase)                # the nose swings a little, the rest follows it
            x, y = x + pace * dt * math.cos(way), y + pace * dt * math.sin(way)
            gap, spine = f.long / (JOINTS - 1), [(x, y)]
            last = f.a
            for px, py in f.spine[1:]:                          # each joint is pulled by the one before it
                a = math.atan2(y - py, x - px)
                off = (a - last + math.pi) % math.tau - math.pi
                a = last + max(-0.4, min(0.4, off))             # ... which it cannot fold back on
                x, y, last = x - gap * math.cos(a), y - gap * math.sin(a), a
                spine.append((x, y))
            f.spine = spine
            f.up += (max(0.0, min(1.0, (f.seen - HIDES) / 0.25)) - f.up) * min(1.0, dt * 1.6)

    def choose(self, f, x, y):
        """The turn, in radians a second, that leads to the best water."""
        to = math.atan2(f.goal[1] - y, f.goal[0] - x)

        def worth(turn):
            a = f.a + turn * 1.6
            v = sum(min(self.room(x + n * math.cos(a), y + n * math.sin(a)), 6) for n in (10, 20, 30)) * 0.3
            v += 1.3 * math.cos(to - a) - 0.7 * abs(turn) + self.rnd.uniform(0, 0.5)
            for o in self.fish:
                if o is not f and math.dist((x + 16 * math.cos(a), y + 16 * math.sin(a)), o.spine[4]) < 16:
                    v -= 3
            return v
        return max((-TURN, -TURN / 2, 0.0, TURN / 2, TURN), key=worth)

    # ------------------------------------------------------------ drawing
    def cells(self, free=None):
        """For each koi [(row, column, character, (r, g, b))]; free(row, column): whether that cell is empty right now."""
        school, rise = [], min(1.0, self.t / FADE_IN) ** 2
        for f in self.fish:
            got, out = {}, []
            school.append(out)
            for x, y, col in self._dots(f):
                c, r = int(x // 2), int(y // 4)
                cell = got.get((r, c))
                if cell is None:
                    cell = got[r, c] = [0, 0.0, 0.0, 0.0, 0]
                bit = BITS[int(y) & 3][int(x) & 1]
                if not cell[0] & bit:
                    cell[0] |= bit
                    cell[1] += col[0]
                    cell[2] += col[1]
                    cell[3] += col[2]
                    cell[4] += 1
            shown = 0
            for (r, c), (bits, red, green, blue, n) in got.items():
                d = self.room(c * 2, r * 4)
                if d <= 0 or self.lines[r] >> c & 1 or free and not free(r, c):
                    continue
                shown += 1 if d > 1 else 0.5
                wave = 0.5 + 0.5 * math.sin(c * 0.075 + r * 0.16 - self.t * 1.1)    # a slow band of light, corner to corner
                shine = wave * wave * wave
                level = (0.55 + 0.45 * shine) * GLOW * rise * f.up * (NEAR[d] if d < len(NEAR) else 1.0)
                if level > 0.04:
                    white = shine * 0.15
                    out.append((r, c, chr(0x2800 + bits), tuple(
                        min(255, round((v / n * (1 - white) + 255 * white) * level + b * (1 - level)))
                        for v, b in zip((red, green, blue), self.night))))
            f.seen = shown / len(got)
        return school

    def _dots(self, f):
        """(x, y, colour) of a koi's dots, what lies on top first."""
        sp, gap, half = f.spine, f.long / (JOINTS - 1), f.half
        for k, m, dots in f.skin:                               # the body
            (x0, y0), (x1, y1) = sp[k], sp[k + 1]
            x, y = x0 + (x1 - x0) * m, y0 + (y1 - y0) * m
            nx, ny = (y1 - y0) / gap, (x0 - x1) / gap
            for off, col in dots:
                yield x + nx * off, y + ny * off, col
        x, y = sp[-1]                                           # the tail fin: two lobes of rays, trailing behind the body
        a = math.atan2(sp[-1][1] - sp[-3][1], sp[-1][0] - sp[-3][0])
        for ray in (-0.6, -0.46, -0.32, -0.12, 0.12, 0.32, 0.46, 0.6):
            px, py, n = x, y, int(f.long * (0.16 + 0.42 * abs(ray)))
            for i in range(1, n + 1):
                b = a + ray * (1 - 0.35 * i / n) + 0.5 * math.sin(f.phase - 2.2 - 0.09 * i)
                px, py = px + math.cos(b), py + math.sin(b)
                yield px, py, f.fin[min(7, 8 * i // n)]
        k = 3                                                   # the fins at its sides, rowing slowly
        x, y = sp[k]
        a = math.atan2(sp[k + 1][1] - sp[k - 1][1], sp[k + 1][0] - sp[k - 1][0])
        row = 0.18 * math.sin(f.phase * 0.5)
        for side in (-1, 1):
            for ray in (0.5, 0.7, 0.9, 1.1):
                b = a + side * (ray + row)
                for i in range(int(half * 0.8), int(half + f.long * (0.26 - 0.2 * abs(ray - 0.8)))):
                    yield x + i * math.cos(b), y + i * math.sin(b), f.side


def paint(cr, cells, x, y, cw):
    """Cells as dots on a cairo context that counts in screen pixels: the grid starts at (x, y), a cell is cw wide."""
    d = max(1, round(cw * 0.3))
    pad = (cw // 2 - d) // 2
    for r, c, ch, col in cells:
        bits = ord(ch) - 0x2800
        cr.set_source_rgb(*(v / 255 for v in col))
        for j, row in enumerate(BITS):
            for i, bit in enumerate(row):
                if bits & bit:
                    cr.rectangle(x + c * cw + i * (cw // 2) + pad, y + r * 2 * cw + j * cw // 2 + pad, d, d)
        cr.fill()
