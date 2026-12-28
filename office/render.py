"""Cairo drawing shared by the looks in office/themes/ ("orbital lab" world): palette, text,
pixel sprites, the header, a session card, the inbox panel, the animated critter scenes,
The personal bot and its banner. The looks decide where things go (their layout()) and call these.

Everything is in design units; the caller scales by the layout's g. Two layers keep an
always-on window cheap: a look's draw_static() output is cached and redrawn only when data
or size changes, its draw_dynamic() (critters, consoles, glows) runs every frame.

Characters are original pixel sprites defined below (round "bean" critters with a
per-session colour and accessory) -- no third-party art.
"""
import colorsys
import contextlib
import datetime as dt
import functools
import hashlib
import math
import os
import random

try:
    import cairo
except ModuleNotFoundError:             # tui.py draws without it: cr is then a cells.Canvas
    cairo = Pango = PangoCairo = None
else:
    import gi

    gi.require_foreign("cairo")
    gi.require_version("Pango", "1.0")
    gi.require_version("PangoCairo", "1.0")
    from gi.repository import Pango, PangoCairo

BOT_NAME = os.environ.get("AGENT_OFFICE_BOT", "").strip()[:8] or "your bot"     # the cloud's name tag
BOT_APP = os.environ.get("AGENT_OFFICE_BOT_APP", "").strip() or "ChatGPT"      # what a click on it opens

from .model import COORDINATOR, dozing  # noqa: E402

SANS, MONO = "Ubuntu Sans", "Ubuntu Sans Mono"
S = 3                                   # sprite pixel size (scene design space)
HEAD, PAD, GAP = 56, 12, 10
CARD_W, CARD_H, CARD_W_MAX = 340, 136, 540
BOARD_HEAD, BOARD_ROW = 34, 26

# palette
BG0, BG1 = "#060a14", "#0b1222"
PANEL0, PANEL1 = "#101a2d", "#0a1120"
TXT, DIM, FAINT = "#e6f0ff", "#9fb0cf", "#62708f"
CYAN, LIME, MAGENTA, AMBER, RED, VIOLET = "#22d3ee", "#a3e635", "#f472b6", "#fbbf24", "#fb4d6d", "#a78bfa"
INK = "#1d1f2e"
STATE_COL = {"busy": CYAN, "idle": "#5b7bb0", "doze": VIOLET, "approval": RED, "question": AMBER}

BODY = [
    "....KKKKKK....",
    "..KKBBBBBBKK..",
    ".KBBBBBBBBBBK.",
    ".KBBBBBBBBBBK.",
    "KBBBBBBBBBBBBK",
    "KBBBWEBBWEBBBK",
    "KBBBEEBBEEBBBK",
    "KBPPBBKKBBPPBK",
    "KBBBBBBBBBBBBK",
    "KBBBBBBBBBBBBK",
    ".KbBBBBBBBBbK.",
    "..KbbbbbbbbK..",
    "...KKK..KKK...",
]
NUB = [".KK.", "KBBK", "KBBK", ".KK."]
MUG = ["KKKK..", "KWWKK.", "KWWK.K", "KWWKK.", ".KK..."]
ACCESSORIES = [
    None,
    (7, -4, ["AA", "AA", ".K", ".K"]),                                      # antenna
    (3, -3, ["GGG.GGG", ".GGKGG.", "...K..."]),                             # sprout
    (2, -1, [".K......K.", "KAK....KAK"]),                                  # cat ears
    (9, -1, ["AA.AA", "AAKAA", "AA.AA"]),                                   # bow
    (1, -2, [".....WW.....", "...KKKKKK...", ".KKAAAAAAKK.",
             "KAAAAAAAAAAK", "KWWWWWWWWWWK"]),                              # beanie
    (0, -1, ["...KKKKKKKK...", "..K........K..", ".K..........K.", ".K..........K.",
             "KK..........KK", "AA..........AA", "AA..........AA", "KK..........KK"]),  # headphones
    (3, 4, ["KKKKKKKK", "K..KK..K", "K..KK..K", ".KK..KK."]),                # visor glasses
]
# The second cast: every session as a little Claude, after the Claude Code mascot (a block of
# a body, two eye slits, an arm at each side, four legs). Same 14x13 grid as the critters, so the
# looks place both alike: the body is 12 wide from column 1, its top on row 3, feet on row 12.
CLAUDE = [
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "BBEBBBBBBEBB",
    "BBEBBBBBBEBB",
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "B.B......B.B",
    "B.B......B.B",
]
CLAUDE_NAP = [                          # asleep: crouched on short legs, eyes shut
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "BEEBBBBBBEEB",
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "BBBBBBBBBBBB",
    "B.B......B.B",
]
CLAUDE_ARM = ["BB", "BB"]
CLAUDE_MUG = ["KKK.", "KWKK", "KWKK", "KKK."]         # a small cup, held at its side
CLAUDE_ORANGE = "#d77757"               # the mascot's own colour: the coordinator wears it
CLAUDE_HATS = [                         # the critters' accessories, in the same order, fitted to a flat head;
    None,                               # no ink outlines: they would vanish on a dark background
    (6, 0, ["AA", "AA", "bb"]),                                             # antenna
    (3, 0, ["GGG.GGG", ".GGgGG.", "...g..."]),                              # sprout
    (1, 1, ["B..........B", "BB........BB"]),                               # cat ears
    (8, 1, ["AA.AA", "AAaAA", "AA.AA"]),                                    # bow
    (1, -1, [".....WW.....", "...aaaaaa...", ".aaAAAAAAaa.",
             "aAAAAAAAAAAa", "WWWWWWWWWWWW"]),                              # beanie
    (0, 2, ["..HHHHHHHHHH..", ".H..........H.", "AA..........AA",
            "AA..........AA", "AA..........AA"]),                           # headphones
    (2, 5, ["KKKKKKKKKK", "KKK....KKK"]),                                   # shades
]
CASTS = {"claude": "Claudes", "dots": "Dotted Claudes", "critters": "Critters"}     # who plays the sessions; the first is the default
CAST = "claude"
GOLD = "#fcd34d"
# the bot: the ChatGPT companion -- a relaxed little cloud (own drawing)
BOT = [
    ".......OOOOO........",
    ".....OOWWWWWOOOO....",
    "...OOWWWWWWWWWWWOO..",
    "..OWWWWWWWWWWWWWWWO.",
    ".OWWWWWWWWWWWWWWWWWO",
    "OWWWWWWWWWWWWWWWWWWO",
    "OWWWWLLWWWWLLWWWWWWO",
    "OWWWWEEWWWWEEWWWWWWO",
    "OWWWWEEWWWWEEWWWWWWO",
    "OWWWWWWWWWWWWWWWWWWO",
    ".OSSWWWWWWWWWWWWSSO.",
    "..OOSSSOOSSSSOOSSO..",
    "....OOO..OOOO..OO...",
]
BOT_PAL = {"O": "#b9c3d6", "W": "#ffffff", "S": "#e3e8f0", "L": "#8d97ab", "E": "#111111"}
# the bot's throne (31x18 cells, drawn 3 cells down), armrests (in front of him), crown, pixel joint
THRONE = [
    "..YY....................YY.....",
    "..YYYYYYYYYYYYYYYYYYYYYYYY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRrRRRRRRRRRRRRRRRRRRrRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRrRRRRRRRRRRRRRRRRRRrRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "..YRRRRRRRRRRRRRRRRRRRRRRY.....",
    "YYYYYYYYYYYYYYYYYYYYYYYYYYYY...",
    "YrrrrrrrrrrrrrrrrrrrrrrrrrrY...",
    "yyyyyyyyyyyyyyyyyyyyyyyyyyyy...",
    ".yy......................yy....",
    ".yy......................yy....",
]
ARMRESTS = [
    "YYYY....................YYYY...",
    "YyyY....................YyyY...",
    ".YY......................YY....",
    ".YY......................YY....",
    ".YY......................YY....",
]
KING_CROWN = [
    "Y..Y..Y",
    "YYYJYYY",
    "yyyyyyy",
]
JOINT = [                       # filter (tan) at the mouth, paper outside the cloud, ember at the end
    "ccccJJJJJ",
    "..ccjjjjj",
]
THRONE_PAL = {"Y": "#f5c542", "y": "#b8862b", "R": "#b3264f", "r": "#7a1736", "J": "#38bdf8",
              "c": "#d9a066", "j": "#bdb6a6"}
JOINT_PAL = {"c": "#d9a066", "J": "#f6f3ec", "j": "#bdb6a6"}
MAILBOX = [
    "........RR.",
    "..KKKKK.RRR",
    ".KMMMMMK.R.",
    "KMMMMMMMKR.",
    "KMDDDDDMKR.",
    "KMMMMMMMK..",
    "KKKKKKKKK..",
    "....PP.....",
    "....PP.....",
]
MAILBOX_PAL = {"K": "#9d174d", "M": "#f472b6", "D": "#3b0a24", "R": "#fb4d6d", "P": "#8b95a8"}
BOT_W = 132                   # header slot: throne block + badge/label
BODY_COLORS = ["#f7a8b8", "#9ad0f5", "#a8e6a1", "#ffd479", "#c7a8f7", "#ffb27a",
               "#7fdcc9", "#f59a9a", "#b5c7ff", "#e8c39e", "#d4f07a", "#f5a3e0"]
ACC_COLORS = ["#fb4d6d", "#22d3ee", "#a3e635", "#fbbf24", "#a78bfa", "#f472b6"]
KIND = {"slack": ("S", "#a855f7"), "gmail": ("M", "#fb4d6d"), "session": ("C", "#22d3ee")}
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


# ---------------------------------------------------------------- helpers

@functools.lru_cache(maxsize=512)
def rgb(h, a=1.0):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)) + (a,)


def shade(h, f=0.82):
    r, g, b, _ = rgb(h)
    hh, ll, ss = colorsys.rgb_to_hls(r, g, b)
    r, g, b = colorsys.hls_to_rgb(hh, ll * f, ss)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def look(name):
    d = hashlib.sha256(name.encode()).digest()
    body = BODY_COLORS[d[0] % len(BODY_COLORS)]
    acc = None if name.upper() == COORDINATOR else ACCESSORIES[d[1] % len(ACCESSORIES)]
    return body, ACC_COLORS[d[2] % len(ACC_COLORS)], acc


def set_cast(name):
    """Choose who plays the sessions, a name in CASTS (anything else: the default)."""
    global CAST
    CAST = name if name in CASTS else next(iter(CASTS))
    return CAST


def mug_at():
    """(column, row) of an idle one's mug in the body grid -- for a look that draws its own steam."""
    return (13, 7) if CAST == "critters" else (13, 5)


def reach():
    """How far the cast reaches around its 14x13 body grid, in sprite cells -- for a look that
    sizes them itself: above (hats over row 0), left (an arm), the right end while it works or
    waves (busy) and with its mug (mug); z: cells a look needs beside a sleeper for its "z" (a
    Claude lies low and leaves the room over itself)."""
    if CAST != "critters":
        return {"above": 1, "left": 1, "busy": 15, "mug": 17, "z": 0}
    return {"above": 4, "left": 2, "busy": 18, "mug": 19, "z": 1}


@functools.lru_cache(maxsize=1024)
def _sprite(rows, pal):
    pal = dict(pal)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(len(r) for r in rows), len(rows))
    c = cairo.Context(surf)
    c.set_antialias(cairo.ANTIALIAS_NONE)
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if ch in pal:
                c.set_source_rgba(*rgb(pal[ch]))
                c.rectangle(x, y, 1, 1)
                c.fill()
    return surf


# "Dotted Claudes": the same drawings as dots with some air between them, like the koi and the lotus of lotus-look,
# lighter at the top and with a band of light passing over them. TINTS: their colours, from the palette that
# terminal.dye() was given; None: the ones that the Claudes have.
TINTS = None
_spots, _corner = None, (0, 0)  # while such a figure is drawn: {(column, row): its colour, None: an eye}, where it is


@contextlib.contextmanager
def figure(cr, ox, oy, t=0.0):
    """All that grid() draws meanwhile is one figure with its corner at (ox, oy): dots, if the cast is the dotted one."""
    global _spots, _corner
    if CAST != "dots":
        yield
        return
    _spots, _corner = {}, (ox, oy)
    try:
        yield
    finally:
        got, _spots = _spots, None
    if not got:
        return
    items = _known(tuple(got.items()))
    if cairo is None:
        return cr.dots(items, _phase(t, *cr.at[:2]), ox, oy, S)
    k, phase = cr.user_to_device_distance(S, 0)[0], _phase(t, *cr.user_to_device(ox, oy))   # k: screen pixels from dot to dot
    d = max(1, round(k * 0.6))
    if abs(k - round(k)) > 0.01:
        for (i, j), col in lit(items, phase).items():
            if col:
                cr.set_source_rgb(*col)
                cr.rectangle(ox + (i + 0.2) * S, oy + (j + 0.2) * S, S * 0.6, S * 0.6)
                cr.fill()
        return
    surf, i, j = _lit_image(items, phase)
    cr.save()
    cr.translate(ox + i * S, oy + j * S)
    cr.scale(S, S)
    cr.rectangle(0, 0, surf.get_width(), surf.get_height())
    cr.clip()
    pat = cairo.SurfacePattern(surf)
    pat.set_filter(cairo.FILTER_NEAREST)
    cr.set_source(pat)
    cr.mask(_dot_mask(round(k), d))
    cr.restore()


PHASES = 26                     # steps of the band of light, about one a frame


def _phase(t, x, y):
    """Where the light is for a figure at that place of the screen."""
    return int((t * 1.1 - x * 0.0075 - y * 0.008) / math.tau * PHASES) % PHASES


@functools.lru_cache(maxsize=1024)
def _known(items):
    """The same figure as one object, so that the caches do not keep a copy of it for each light."""
    return items


def lit(items, phase):
    """{(column, row): (r, g, b), None: an eye} of a figure in that light."""
    top = min(j for (_, j), _ in items)
    tall, out = max(max(j for (_, j), _ in items) - top, 6), {}
    for (i, j), col in items:
        if col is None:
            out[i, j] = None
            continue
        wave = (0.5 + 0.5 * math.sin(i * 0.15 + j * 0.32 - phase * math.tau / PHASES)) ** 3
        white, level = 0.42 * (1 - (j - top) / tall) + 0.12 * wave, 0.8 + 0.2 * wave
        out[i, j] = tuple((v + (1 - v) * white) * level for v in rgb(col)[:3])
    return out


@functools.lru_cache(maxsize=4096)
def _lit_image(items, phase):
    """The same as a tiny image, a pixel a dot, and the column and row of its corner."""
    got = {at: col for at, col in lit(items, phase).items() if col}
    x0, y0 = min(i for i, _ in got), min(j for _, j in got)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(i for i, _ in got) - x0 + 1, max(j for _, j in got) - y0 + 1)
    px, line = memoryview(surf.get_data()).cast("I"), surf.get_stride() // 4
    for (i, j), col in got.items():
        r, g, b = (min(255, round(v * 255)) for v in col)
        px[(j - y0) * line + i - x0] = 0xFF000000 | r << 16 | g << 8 | b
    del px
    surf.mark_dirty()
    return surf, x0, y0


@functools.lru_cache(maxsize=32)
def _dot_mask(k, d):
    """A dot of d x d pixels in each square of k x k, without end; in units of k."""
    tile = cairo.ImageSurface(cairo.FORMAT_ARGB32, k, k)
    c = cairo.Context(tile)
    c.rectangle((k - d) // 2, (k - d) // 2, d, d)
    c.fill()
    pat = cairo.SurfacePattern(tile)
    pat.set_extend(cairo.EXTEND_REPEAT)
    pat.set_filter(cairo.FILTER_NEAREST)
    pat.set_matrix(cairo.Matrix(k, 0, 0, k))
    return pat


def speck(cr, x, y, w, h):
    """A little rectangle of a figure that is not in a sprite: smoke, steam."""
    if CAST == "dots" and cairo is not None:
        x, y, w, h = x + w * 0.2, y + w * 0.2, w * 0.6, h - w * 0.4
    cr.rectangle(x, y, w, h)
    cr.fill()


def grid(cr, ox, oy, rows, pal, dx=0, dy=0):
    """Pixel sprite from a cached tiny image, nearest-neighbour: crisp at any scale."""
    if _spots is not None:
        dx, dy = dx + round((ox - _corner[0]) / S), dy + round((oy - _corner[1]) / S)
        _spots.update({(dx + i, dy + j): pal[ch] for j, row in enumerate(rows) for i, ch in enumerate(row) if ch in pal})
        return None
    if cairo is None:
        return cr.sprite(rows, pal, ox + dx * S, oy + dy * S, S)
    surf = _sprite(tuple(rows), tuple(sorted(pal.items())))
    cr.save()
    cr.translate(ox + dx * S, oy + dy * S)
    cr.scale(S, S)
    pat = cairo.SurfacePattern(surf)
    pat.set_filter(cairo.FILTER_NEAREST)
    cr.set_source(pat)
    cr.rectangle(0, 0, surf.get_width(), surf.get_height())
    cr.fill()
    cr.restore()


def rrect(cr, x, y, w, h, r):
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


_LAYOUTS = {}


def _layout(cr, s, size, bold, width, align, mono, lines, spacing):
    key = (s, round(size, 2), bold, width and round(width, 1), align, mono, lines, spacing)
    lay = _LAYOUTS.get(key)
    if lay is None:
        if len(_LAYOUTS) > 3000:
            _LAYOUTS.clear()
        lay = PangoCairo.create_layout(cr)
        lay.set_font_description(Pango.FontDescription(
            f"{MONO if mono else SANS} {'Bold ' if bold else ''}{size:.2f}"))
        if spacing:
            attrs = Pango.AttrList()
            attrs.insert(Pango.attr_letter_spacing_new(int(spacing * Pango.SCALE)))
            lay.set_attributes(attrs)
        lay.set_text(s, -1)
        if width:
            lay.set_width(int(width * Pango.SCALE))
            lay.set_ellipsize(Pango.EllipsizeMode.END)
            if lines > 1:
                lay.set_wrap(Pango.WrapMode.WORD_CHAR)
                lay.set_height(-lines)
            lay.set_alignment({"l": Pango.Alignment.LEFT, "c": Pango.Alignment.CENTER,
                               "r": Pango.Alignment.RIGHT}[align])
        _LAYOUTS[key] = lay
    else:
        PangoCairo.update_layout(cr, lay)
    return lay


def text(cr, s, x, y, size=9, color=TXT, bold=False, width=None, align="l", mono=False,
         lines=1, spacing=0, alpha=1.0):
    lay = _layout(cr, s, size, bold, width, align, mono, lines, spacing)
    cr.set_source_rgba(*rgb(color, alpha))
    cr.move_to(x, y)
    PangoCairo.show_layout(cr, lay)
    return lay.get_pixel_size()


def measure(cr, s, size=9, bold=False, mono=False, spacing=0):
    return _layout(cr, s, size, bold, None, "l", mono, 1, spacing).get_pixel_size()


def line_count(cr, s, size, width, lines):
    """How many of the allowed lines s takes when wrapped at this width."""
    return _layout(cr, s, size, False, width, "l", False, lines, 0).get_line_count() if s else 0


def ago(sec):
    sec = max(0, int(sec))
    if sec < 60:
        return "now"
    if sec < 3600:
        return f"{sec // 60}m"
    if sec < 86400:
        return f"{sec // 3600}h"
    return f"{sec // 86400}d"


def since_label(since, now):
    """'since' = epoch seconds or ISO date/datetime (naive = local time)."""
    try:
        return ago(now - float(since))
    except (TypeError, ValueError):
        pass
    try:
        d = dt.datetime.fromisoformat(str(since).replace("Z", "+00:00"))
    except ValueError:
        return str(since)[:10]
    if len(str(since)) <= 10:
        return "today" if d.date() == dt.date.fromtimestamp(now) else f"{MONTHS[d.month - 1]} {d.day}"
    return ago(now - d.timestamp())


def reset_label(iso, now):
    try:
        d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
    except (AttributeError, ValueError):
        return ""
    if d.date() == dt.date.fromtimestamp(now):
        return d.strftime("%H:%M")
    return f"{DAYS[d.weekday()]} {d:%H:%M}"


def level(p, warn=60, bad=85):
    return LIME if p < warn else AMBER if p < bad else RED


def mem(b):
    return f"{b / 2**30:.1f}G" if b >= 2**30 else f"{b >> 20}M"


def is_coord(s):
    return s.name.upper() == COORDINATOR


def mode_of(s, now):
    if s.state == "waiting":
        return "approval" if s.why == "approval" else "question"
    if s.state == "busy":
        return "busy"
    return "doze" if dozing(s, now) else "idle"


# ---------------------------------------------------------------- header slots

def header_slots(L):
    """Set what draw_header() needs on a layout that has .wd: gauges_w (two or four gauges),
    bot ((x, y) of the bot's throne, None when the header is too narrow) and sub_w."""
    L.gauges_w = 330 if L.wd - 2 * PAD - 340 >= 330 else 165
    gx = L.wd - PAD - L.gauges_w
    if gx - BOT_W - 6 - PAD >= 190:
        L.bot = (gx - BOT_W, 3)
        L.sub_w = gx - BOT_W - 6 - PAD - 6
    else:
        L.bot = None
        L.sub_w = gx - PAD - 10


# ---------------------------------------------------------------- static layer

_BG = {}


def draw_background(cr, L):
    """Space backdrop, cached per window pixel size (it is the costliest static part)."""
    key = (int(L.wd * L.g), int(L.hd * L.g))
    surf = _BG.get(key)
    if surf is None:
        surf = cairo.ImageSurface(cairo.FORMAT_RGB24, *key)
        c = cairo.Context(surf)
        c.scale(L.g, L.g)
        _paint_background(c, L)
        _BG.clear()
        _BG[key] = surf
    cr.save()
    cr.scale(1 / L.g, 1 / L.g)
    cr.set_source_surface(surf, 0, 0)
    cr.paint()
    cr.restore()


def _paint_background(cr, L):
    lg = cairo.LinearGradient(0, 0, 0, L.hd)
    lg.add_color_stop_rgba(0, *rgb(BG1))
    lg.add_color_stop_rgba(1, *rgb(BG0))
    cr.set_source(lg)
    cr.paint()
    for (fx, fy, col, rad) in ((0.15, 0.25, "#3b1d6e", 0.55), (0.85, 0.75, "#0e4a5c", 0.6)):
        rg = cairo.RadialGradient(L.wd * fx, L.hd * fy, 0, L.wd * fx, L.hd * fy, max(L.wd, L.hd) * rad)
        rg.add_color_stop_rgba(0, *rgb(col, 0.35))
        rg.add_color_stop_rgba(1, *rgb(col, 0))
        cr.set_source(rg)
        cr.paint()
    rnd = random.Random(7)
    for _ in range(int(L.wd * L.hd / 2200)):
        x, y, b = rnd.random() * L.wd, rnd.random() * L.hd, rnd.random()
        cr.set_source_rgba(*rgb("#ffffff", 0.15 + 0.5 * b))
        cr.rectangle(x, y, 1 + (b > 0.92), 1 + (b > 0.92))
        cr.fill()


def hud_panel(cr, x, y, w, h, col, alpha=0.55, brackets=True):
    lg = cairo.LinearGradient(0, y, 0, y + h)
    lg.add_color_stop_rgba(0, *rgb(PANEL0, 0.94))
    lg.add_color_stop_rgba(1, *rgb(PANEL1, 0.94))
    rrect(cr, x, y, w, h, 7)
    cr.set_source(lg)
    cr.fill_preserve()
    cr.set_source_rgba(*rgb(col, alpha))
    cr.set_line_width(1.1)
    cr.stroke()
    if brackets:
        cr.set_source_rgba(*rgb(col, 0.95))
        cr.set_line_width(2)
        b = 10
        for (cx, cy, dx, dy) in ((x, y, 1, 1), (x + w, y, -1, 1), (x, y + h, 1, -1), (x + w, y + h, -1, -1)):
            cr.move_to(cx + dx * 2, cy + dy * (b + 2))
            cr.line_to(cx + dx * 2, cy + dy * 2)
            cr.line_to(cx + dx * (b + 2), cy + dy * 2)
        cr.stroke()


def bar(cr, x, y, w, h, p, col, segs=0):
    cr.set_source_rgba(*rgb("#1a2640"))
    cr.rectangle(x, y, w, h)
    cr.fill()
    fw = w * max(0, min(p, 100)) / 100
    cr.set_source_rgba(*rgb(col))
    cr.rectangle(x, y, fw, h)
    cr.fill()
    if segs:
        cr.set_source_rgba(*rgb(PANEL1))
        for i in range(1, segs):
            cr.rectangle(x + w * i / segs - 0.5, y, 1, h)
        cr.fill()


def pill(cr, x, y, label, col, filled=False, enabled=True, size=7.5):
    tw, th = measure(cr, label, size, True, True, 0.6)
    w, h = tw + 16, 19
    a = 1 if enabled else 0.35
    rrect(cr, x, y, w, h, 4)
    cr.set_source_rgba(*rgb(col, (0.22 if filled else 0.06) * a))
    cr.fill_preserve()
    cr.set_source_rgba(*rgb(col, 0.9 * a))
    cr.set_line_width(1)
    cr.stroke()
    text(cr, label, x + 8, y + (h - th) / 2, size, col, True, mono=True, spacing=0.6, alpha=a)
    return w, h


def draw_header(cr, L, off, toast, private):
    lg = cairo.LinearGradient(0, 0, 0, HEAD)
    lg.add_color_stop_rgba(0, *rgb("#0d1830", 0.96))
    lg.add_color_stop_rgba(1, *rgb("#0a1226", 0.96))
    cr.set_source(lg)
    cr.rectangle(0, 0, L.wd, HEAD)
    cr.fill()
    cr.set_source_rgba(*rgb(CYAN, 0.55))
    cr.rectangle(0, HEAD - 1.5, L.wd, 1.5)
    cr.fill()
    cr.set_source_rgba(*rgb(CYAN, 0.12))
    cr.rectangle(0, HEAD, L.wd, 3)
    cr.fill()
    text(cr, "AGENT OFFICE", PAD + 2, 9, 13, CYAN, True, mono=True, spacing=2.5)
    n = len(off.sessions)
    busy = sum(s.state == "busy" for s in off.sessions)
    wait = sum(s.state == "waiting" for s in off.sessions)
    gauges_w, sub_w = L.gauges_w, L.sub_w
    if toast:
        text(cr, toast, PAD + 2, 32, 8, CYAN, True, width=sub_w, mono=True)
    else:
        sub = f"{n} agent{'s' * (n != 1)} · {busy} working · {wait} waiting"
        if private:
            sub += " · private"
        col = DIM
        if off.status_age > 180:
            sub += f" · data {ago(off.status_age)} old!"
            col = RED
        if measure(cr, "ORBITAL LAB · " + sub, 8, mono=True)[0] <= sub_w:    # narrow header: counts only
            sub = "ORBITAL LAB · " + sub
        text(cr, sub, PAD + 2, 32, 8, col, width=sub_w, mono=True)
    if L.bot:                                     # the bot's name tag (the cloud itself is animated)
        lx, ly = L.bot
        text(cr, f"{BOT_NAME} ›", lx + 82, ly + 33, 8, "#dbe4f5", True, mono=True)
        if off.bot_unread:                        # the coordinator's flag: a note is waiting (never its text)
            sc = 1.9
            cr.save()
            cr.translate(lx + 82, ly + 7)
            cr.scale(sc / S, sc / S)
            grid(cr, 0, 0, MAILBOX, MAILBOX_PAL)
            cr.restore()
            text(cr, "new", lx + 105, ly + 9, 7.5, MAGENTA, True, mono=True)
    gx = L.wd - PAD - gauges_w
    gauges = []
    for key, lab in (("five_hour", "5H"), ("seven_day", "7D")):
        u = off.usage.get(key) or {}
        p = int(u.get("used_percentage") or 0)
        gauges.append((lab, p, f"{p}% ↻{reset_label(u.get('resets_at', ''), off.now)}"))
    if gauges_w >= 330:
        mp = off.mem_used / off.mem_total * 100 if off.mem_total else 0
        gauges.append(("CPU", off.sys_cpu, f"{off.sys_cpu:.0f}%"))
        gauges.append(("RAM", mp, f"{mem(off.mem_used)}/{mem(off.mem_total)}"))
    for i, (lab, p, val) in enumerate(gauges):
        x = gx + (i // 2) * 165
        y = 12 + (i % 2) * 17
        text(cr, lab, x, y - 2, 7.5, FAINT, True, mono=True)
        bar(cr, x + 24, y + 1, 50, 6, p, level(p), segs=10)
        text(cr, val, x + 79, y - 2, 7.5, TXT, mono=True, width=84)


def activity(s, m, now):
    """(glyph, colour, main line, secondary line) for a card."""
    if m == "approval":
        main = s.doing or "Waiting for your approval in its tab."
        return "!", RED, main, (f"› {s.last_ask}" if s.last_ask else "")
    if m == "question":
        main = s.last_reply or "Asked you a question — open its tab to answer."
        return "?", AMBER, main, (f"› {s.last_ask}" if s.last_ask else "")
    if m == "busy":
        if s.doing:
            main = s.doing + (f"  · {ago(now - s.doing_ts)}" if s.doing_ts else "")
        else:
            main = "Working…" + (f" on: {s.last_ask}" if s.last_ask else "")
        if s.todo:
            prog = f" ({s.todo_done}/{s.todo_total})" if s.todo_total else ""
            return "⚙", CYAN, main, f"☐ {s.todo}{prog}"
        return "⚙", CYAN, main, (f"› {s.last_ask}" if s.last_ask and s.doing else "")
    main = s.last_reply or (f"Turn finished {ago(now - s.turn_end)} ago — waiting for your next message."
                            if s.turn_end else "Idle — waiting for your next message.")
    return ("☾" if m == "doze" else "✓"), (VIOLET if m == "doze" else LIME), main, \
        (f"› {s.last_ask}" if s.last_ask else "")


def chip_label(s, m, now):
    since = ago(now - s.since) if s.since else ""
    return {"busy": "WORKING", "idle": f"IDLE {since}", "doze": f"ASLEEP {since}",
            "approval": f"APPROVAL {since}", "question": f"QUESTION {since}"}[m].strip()


COMPACT_LABEL = {None: "COMPACT", "armed": "CONFIRM?", "wait": "SAVING…", "ready": "PASTE /compact ▸",
                 "error": "FAILED ✕"}


PIN = (".XXX.", ".XXX.", ".XXX.", "XXXXX", "..X..", "..X..", "..X..")
SCREEN = (".....", "XXXXX", "X...X", "X...X", "XXXXX", "..X..", ".XXX.")


def draw_pin(cr, x, y, dot, col):
    """The mark of a pinned session: a pushpin of 5x7 dots, dot units each."""
    _dots(cr, PIN, x, y, dot, col)


def draw_screen(cr, x, y, dot, col):
    """The mark of a tmux session that a terminal is attached to: a small monitor, as big as the pin."""
    _dots(cr, SCREEN, x, y, dot, col)


def _dots(cr, rows, x, y, dot, col):
    if cairo is None:
        return cr.mark(rows, x, y, col)
    cr.set_source_rgba(*rgb(col))
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch == "X":
                cr.rectangle(x + i * dot, y + j * dot, dot, dot)
    cr.fill()


def draw_card(cr, L, i, s, off, compact, private, hits):
    x, y = L.cards[i]
    w, h = L.card_w, CARD_H
    m = mode_of(s, off.now)
    col = STATE_COL[m]
    coord = is_coord(s)
    hud_panel(cr, x, y, w, h, GOLD if coord else col, 0.9 if coord else (0.5 if m in ("idle", "doze") else 0.8))
    if coord:                                       # coordinator: second gold frame
        cr.set_source_rgba(*rgb(GOLD, 0.35))
        cr.set_line_width(1)
        rrect(cr, x + 3.5, y + 3.5, w - 7, h - 7, 5)
        cr.stroke()
    # scene recess (the animated scene is drawn by draw_dynamic)
    rx, ry, rw, rh = x + 8, y + 8, 104, h - 16
    cr.set_source_rgba(*rgb("#050913", 0.95))
    rrect(cr, rx, ry, rw, rh, 5)
    cr.fill()
    cr.set_source_rgba(*rgb(CYAN, 0.06))
    cr.set_line_width(0.6)
    for k in range(1, 9):
        cr.move_to(rx + k * 12, ry)
        cr.line_to(rx + k * 12, ry + rh)
    for k in range(1, 10):
        cr.move_to(rx, ry + k * 12)
        cr.line_to(rx + rw, ry + k * 12)
    cr.stroke()
    cr.set_source_rgba(*rgb(col, 0.35))
    cr.set_line_width(1)
    rrect(cr, rx + 0.5, ry + 0.5, rw - 1, rh - 1, 5)
    cr.stroke()
    # text column
    tx = x + 122
    tw = w - 122 - 10
    chip = chip_label(s, m, off.now)                # state chip at the bottom of the scene box
    cw, chh = measure(cr, chip, 7.5, True, True, 0.6)
    cx, cy = rx + (rw - cw - 12) / 2, ry + rh - 21
    rrect(cr, cx, cy, cw + 12, 16, 3)
    cr.set_source_rgba(*rgb(PANEL1, 0.9))
    cr.fill_preserve()
    cr.set_source_rgba(*rgb(col, 0.25))
    cr.fill_preserve()
    cr.set_source_rgba(*rgb(col, 0.85))
    cr.set_line_width(1)
    cr.stroke()
    text(cr, chip, cx + 6, cy + (16 - chh) / 2, 7.5, col, True, mono=True, spacing=0.6)
    if coord:
        nw, _ = text(cr, s.name, tx, y + 8, 11.5, GOLD, True, width=tw - 96 - (26 if s.clients else 0))
        tag = "◆ COORDINATOR"
        tgw, tgh = measure(cr, tag, 7, True, True, 0.6)
        rrect(cr, tx + nw + 8, y + 10, tgw + 10, 14, 3)
        cr.set_source_rgba(*rgb(GOLD, 0.15))
        cr.fill()
        text(cr, tag, tx + nw + 13, y + 10 + (14 - tgh) / 2, 7, GOLD, True, mono=True, spacing=0.6)
        if s.clients:
            draw_screen(cr, tx + nw + tgw + 25, y + 10, 1.7, CYAN)
    else:
        pinned = s.sid in L.pinned
        nw, _ = text(cr, s.name, tx, y + 8, 11.5, TXT, True,
                     width=tw - (18 if pinned else 0) - (18 if s.clients else 0))
        if s.clients:
            draw_screen(cr, tx + nw + (25 if pinned else 7), y + 10, 1.7, CYAN)
        if pinned:
            draw_pin(cr, tx + nw + 7, y + 10, 1.7, AMBER)
            hits.append(("pin", s, (tx + nw + 2, y + 5, 19, 22)))
    glyph, gcol, main, second = activity(s, m, off.now)
    if private:
        main, second = "••••••  (details hidden — Ctrl+H)", ""
    text(cr, glyph, tx, y + 29, 9.5, gcol, True, mono=True)
    text(cr, main, tx + 13, y + 29, 9, "#cfdbf2", width=tw - 13, lines=2)
    if second:
        text(cr, second, tx, y + 63, 8, FAINT, width=tw)
    # stats row
    sy = y + 84
    text(cr, "CTX", tx, sy - 2, 7.5, FAINT, True, mono=True)
    bar(cr, tx + 24, sy + 1, 56, 6, s.context, level(s.context, 50, 70), segs=10)
    text(cr, f"{s.context}%", tx + 84, sy - 2, 7.5, TXT, mono=True)
    text(cr, f"CPU {s.cpu:.0f}%  RAM {mem(s.rss)}", tx + 112, sy - 2, 7.5, DIM, mono=True, width=tw - 112)
    # buttons
    by = y + h - 28
    ow, oh = pill(cr, tx, by, "OPEN ▸", CYAN)
    hits.append(("session", s, (tx, by, ow, oh)))
    phase = (compact or {}).get("phase")
    enabled = (s.state == "idle" and not phase) or phase in ("armed", "ready", "error")
    pcol = {"armed": RED, "error": RED, "ready": LIME, "wait": CYAN}.get(phase, MAGENTA)
    cw2, ch2 = pill(cr, tx + ow + 8, by, COMPACT_LABEL[phase], pcol, filled=phase in ("armed", "ready"),
                    enabled=enabled or phase == "wait")
    if enabled:
        hits.append(("compact", s, (tx + ow + 8, by, cw2, ch2)))
    elif not phase:
        hits.append(("compact-off", s, (tx + ow + 8, by, cw2, ch2)))
    hits.append(("session", s, (x, y, w, h)))


def draw_board(cr, L, off, hits, items=None, private=False):
    """Inbox panel in L.board, L.board_rows rows. items: the rows to show (default: all of
    off.items). private: who / what are hidden (screen sharing); the rows stay clickable."""
    items = off.items if items is None else items
    x, y, w, h = L.board
    hud_panel(cr, x, y, w, h, MAGENTA if items else "#3a4a6b", 0.6)
    tw, _ = text(cr, "INBOX", x + 14, y + 10, 9.5, MAGENTA if items else DIM, True, mono=True, spacing=2)
    n = len(items)
    cr.set_source_rgba(*rgb(MAGENTA if n else "#3a4a6b"))
    rrect(cr, x + 14 + tw + 8, y + 9, 22, 16, 8)
    cr.fill()
    text(cr, str(n), x + 14 + tw + 8, y + 10, 8, "#0a0f1c", True, width=22, align="c", mono=True)
    text(cr, "waiting on you", x + 14 + tw + 38, y + 11, 8, FAINT, mono=True)
    if not n:
        text(cr, "Nothing is waiting on you.", x + 16, y + BOARD_HEAD + 6, 9, DIM)
        return
    rows = L.board_rows
    for i, it in enumerate(items[:rows]):
        ry = y + BOARD_HEAD + i * BOARD_ROW
        rrect(cr, x + 10, ry, w - 20, BOARD_ROW - 4, 4)
        cr.set_source_rgba(*rgb("#16223a", 0.9))
        cr.fill()
        letter, col = KIND.get(it.kind, ("?", FAINT))
        rrect(cr, x + 16, ry + 3, 16, 16, 3)
        cr.set_source_rgba(*rgb(col, 0.25))
        cr.fill_preserve()
        cr.set_source_rgba(*rgb(col))
        cr.set_line_width(1)
        cr.stroke()
        text(cr, letter, x + 16, ry + 4, 8, col, True, width=16, align="c", mono=True)
        if private:
            text(cr, "••••••  (hidden — Ctrl+H)", x + 40, ry + 3.5, 8.5, DIM, width=w - 130)
        else:
            ww, _ = text(cr, it.who, x + 40, ry + 3.5, 8.5, TXT, True, width=min(180, (w - 120) * 0.4))
            text(cr, "— " + it.what, x + 44 + ww, ry + 3.5, 8.5, "#c3cfe6", width=w - 44 - ww - 90)
        text(cr, since_label(it.since, off.now), x + w - 66, ry + 4, 7.5, FAINT, width=48, align="r", mono=True)
        hits.append(("item", it, (x + 10, ry, w - 20, BOARD_ROW - 4)))
    if n > rows:
        text(cr, f"+{n - rows} more", x + w - 90, y + 11, 8, MAGENTA, mono=True, width=76, align="r")


# ---------------------------------------------------------------- dynamic layer

def draw_console(cr, m, t):
    """Scene design space (104 wide); console top at y=50."""
    y = 50
    cr.set_source_rgba(*rgb("#141c2e"))
    cr.rectangle(44, y + 14, 16, 10)
    cr.fill()
    cr.set_source_rgba(*rgb("#1d2942"))
    cr.rectangle(28, y + 24, 48, 3)
    cr.fill()
    cr.set_source_rgba(*rgb("#1c2740"))
    rrect(cr, 12, y, 80, 15, 2)
    cr.fill()
    on = m in ("busy", "approval", "question")
    cr.set_source_rgba(*rgb(CYAN if m != "doze" else VIOLET, 0.9 if m != "doze" else 0.35))
    cr.rectangle(12, y, 80, 1.5)
    cr.fill()
    for k, c in enumerate((LIME, AMBER, CYAN)):     # status leds
        blink = 1 if (m == "busy" and int(t * 4 + k) % 3) or (m != "busy" and k == 0) else 0.25
        if m == "doze":
            blink = 0.2
        cr.set_source_rgba(*rgb(c, blink))
        cr.arc(20 + k * 6, y + 9, 1.6, 0, 2 * math.pi)
        cr.fill()
    if m == "busy":                                 # holo screen with scrolling code
        cr.set_source_rgba(*rgb(CYAN, 0.16))
        cr.rectangle(36, y - 14, 32, 13)
        cr.fill()
        cr.set_source_rgba(*rgb(CYAN, 0.75))
        cr.set_line_width(0.8)
        cr.rectangle(36.5, y - 13.5, 31, 12)
        cr.stroke()
        off = int(t * 6)
        rnd = random.Random()
        for row in range(4):
            rnd.seed(off + row)
            cr.set_source_rgba(*rgb(LIME if (off + row) % 3 else CYAN, 0.85))
            cr.rectangle(39 + rnd.randint(0, 4), y - 12 + row * 3, rnd.randint(8, 22), 1.4)
            cr.fill()
    elif on:                                        # alert screen
        a = 0.25 + 0.2 * (int(t * 3) % 2)
        col = RED if m == "approval" else AMBER
        cr.set_source_rgba(*rgb(col, a))
        cr.rectangle(36, y - 14, 32, 13)
        cr.fill()
        cr.set_source_rgba(*rgb(col, 0.9))
        cr.set_line_width(0.8)
        cr.rectangle(36.5, y - 13.5, 31, 12)
        cr.stroke()
    else:                                           # screen folded down
        cr.set_source_rgba(*rgb("#2a3654"))
        cr.rectangle(38, y - 2.5, 28, 2.5)
        cr.fill()


def draw_critter(cr, ox, oy, name, mode, t, plain=False, rate=3.0):
    """mode: busy | idle | doze | wait. ox/oy = top-left of the 14x13 body grid.
    plain: sprites only -- no steam curl over the mug, no z letters (the look draws its own).
    rate: how fast a busy one works its arms (a critter's hands are draw_typing's)."""
    if CAST != "critters":
        return draw_claude(cr, ox, oy, name, mode, t, plain, rate)
    body, acc_col, acc = look(name)
    pal = {"K": INK, "B": body, "b": shade(body), "W": "#ffffff", "E": INK,
           "P": "#ff8fa3", "A": acc_col, "G": "#3fae5a", "Y": "#f5c542"}
    tick = int(t * 3)
    rows = list(BODY)
    if mode == "doze" or (int(t * 5) + sum(name.encode())) % 31 == 0:    # asleep, or a blink
        rows[5] = rows[5].replace("WE", "BB")
    if mode in ("idle", "doze", "wait"):
        grid(cr, ox, oy, NUB, pal, -2, 8)
    if mode == "doze":
        grid(cr, ox, oy, NUB, pal, 12, 8)
    bob = (tick % 2) if mode == "wait" else 0
    grid(cr, ox, oy - bob, rows, pal)
    if acc:
        grid(cr, ox, oy - bob, acc[2], pal, acc[0], acc[1])
    if mode == "wait":
        grid(cr, ox, oy - bob, NUB, pal, 13 + tick % 2, 1 + tick % 2)
    if mode == "idle":
        grid(cr, ox, oy, MUG, {"K": INK, "W": "#e8f6ff"}, 13, 7)
        grid(cr, ox, oy, NUB, pal, 11, 8)
    if plain:
        return
    if mode == "idle":
        cr.set_source_rgba(*rgb(CYAN, 0.6))
        cr.set_line_width(1.1)
        sx, sy = ox + 14 * S, oy + 6 * S
        for k in range(2):
            ph = (t * 2 + k) % 2
            cr.move_to(sx + k * 5, sy - ph * 3)
            cr.curve_to(sx + k * 5 - 3, sy - 4 - ph * 3, sx + k * 5 + 3, sy - 7 - ph * 3, sx + k * 5, sy - 11 - ph * 3)
        cr.stroke()
    if mode == "doze":
        for k, (zs, dx) in enumerate([(7, 0), (9, 7), (11, 15)]):
            ph = (t * 0.8 + k * 0.33) % 1.0
            text(cr, "z", ox - 6 - dx + 4, oy - 2 - k * 6 - ph * 3, zs, VIOLET, True, alpha=0.9)


def draw_typing(cr, ox, oy, name, t, rate=6.0):
    """A busy critter's hands on the keys; drawn after its desk, so that they lie on it.
    (A Claude types with its own arms, see draw_claude.)"""
    if CAST != "critters":
        return
    pal = {"K": INK, "B": look(name)[0]}
    j = int(t * rate) % 2
    grid(cr, ox, oy, NUB, pal, 0, 10 + j)
    grid(cr, ox, oy, NUB, pal, 10, 11 - j)


def draw_claude(cr, ox, oy, name, mode, t, plain=False, rate=3.0):
    """A session as a little Claude, in the critters' grid and with their modes: busy -- its arms
    go up and down in turns; idle -- a cup in its hand; doze -- crouched, eyes shut; wait -- it
    hops and waves. Its colour and accessory are the ones its critter has."""
    body, acc_col, acc = look(name)
    coord = name.upper() == COORDINATOR
    if coord:
        body = CLAUDE_ORANGE
    dots, tints = CAST == "dots", CAST == "dots" and TINTS
    if tints:
        body = tints["coord"] if coord else tints["body"][BODY_COLORS.index(body)]
        acc_col = tints["acc"][ACC_COLORS.index(acc_col)]
    hat = None if acc is None else CLAUDE_HATS[ACCESSORIES.index(acc)]
    pal = {"K": INK, "B": body, "b": shade(body, 0.7), "W": "#ffffff", "E": INK, "A": acc_col,
           "a": shade(acc_col, 0.7), "G": "#3fae5a", "g": "#2c7d41", "H": "#6b7488"}
    if dots:                                                # an eye is a hole, dark glasses are dim
        pal.update({"E": None, "K": "#3a404c"}, **(tints["pal"] if tints else {}))
    tick = int(t * 3)
    nap = mode == "doze"
    rows = list(CLAUDE_NAP if nap else CLAUDE)
    if not nap and (int(t * 5) + sum(name.encode())) % 31 == 0:          # a blink
        rows[2] = rows[2].replace("E", "B")
    if dots and not nap:                                    # a hole of one dot is too small to be an eye
        rows = [row.replace("BEB", "EEB", 1)[::-1].replace("BEB", "EEB", 1)[::-1] for row in rows]
    top = 4 if nap else 3                                   # row of its head
    lift = (tick % 2) if mode == "wait" else 0              # hopping
    y = oy - lift * S
    left = right = top + 4                                  # the arms' row
    if mode == "busy":
        j = int(t * rate) % 2
        left, right = left - j, right - (1 - j)
    elif mode == "wait":
        right = top + (0 if lift else 1)                    # raised, waving
    with figure(cr, ox, oy, t):
        grid(cr, ox, y, rows, pal, 1, top)
        grid(cr, ox, y, CLAUDE_ARM, pal, -1, left)
        grid(cr, ox, y, CLAUDE_ARM, pal, 13, right)
        if hat:
            grid(cr, ox, y, hat[2], pal, hat[0], hat[1] + top - 3)
        if mode == "idle":
            mx, my = mug_at()
            grid(cr, ox, oy, CLAUDE_MUG, {"K": "#8d9db5", "W": "#eef7ff"}, mx, my)
    if plain:
        return
    if mode == "idle":
        cr.set_source_rgba(*rgb(CYAN, 0.6))
        cr.set_line_width(1.1)
        sx, sy = ox + (mx + 0.7) * S, oy + (my - 1) * S
        for k in range(2):
            ph = (t * 2 + k) % 2
            cr.move_to(sx + k * 5, sy - ph * 3)
            cr.curve_to(sx + k * 5 - 3, sy - 4 - ph * 3, sx + k * 5 + 3, sy - 7 - ph * 3, sx + k * 5, sy - 11 - ph * 3)
        cr.stroke()
    if nap:
        for k, (zs, dx) in enumerate([(7, 0), (9, 7), (11, 15)]):
            ph = (t * 0.8 + k * 0.33) % 1.0
            text(cr, "z", ox - 6 - dx + 4, oy + 10 - k * 6 - ph * 3, zs, VIOLET, True, alpha=0.9)


FLEET_COL = {"busy": CYAN, "idle": "#5b7bb0", "doze": VIOLET, "approval": RED, "question": AMBER}


def draw_fleet(cr, fleet, t):
    """Coordinator's side screens: one dot per other agent, coloured by its state."""
    half = math.ceil(len(fleet) / 2)
    for side, (sx, chunk) in enumerate(((3, fleet[:half]), (77, fleet[half:]))):
        cr.set_source_rgba(*rgb(GOLD, 0.12))
        cr.rectangle(sx, 14, 24, 30)
        cr.fill()
        cr.set_source_rgba(*rgb(GOLD, 0.7))
        cr.set_line_width(0.8)
        cr.rectangle(sx + 0.5, 14.5, 23, 29)
        cr.stroke()
        for k, mm in enumerate(chunk[:20]):
            col = FLEET_COL.get(mm, FAINT)
            a = 1.0 if mm in ("busy", "approval", "question") and int(t * 3 + k) % 2 else 0.8
            cr.set_source_rgba(*rgb(col, a))
            cr.arc(sx + 5 + (k % 4) * 4.7, 19 + (k // 4) * 5, 1.5, 0, 2 * math.pi)
            cr.fill()


def draw_scene(cr, s, m, t, fleet=None):
    """The animated scene of one card, in a 104x104 space."""
    if fleet is not None and m not in ("approval", "question"):
        draw_fleet(cr, fleet, t)
    if m in ("approval", "question"):
        col = RED if m == "approval" else AMBER
        draw_console(cr, m, t)
        draw_critter(cr, 10, 22, s.name, "wait", t)
        a = 0.5 + 0.5 * (int(t * 3) % 2)              # beacon
        cr.set_source_rgba(*rgb(col, a))
        cr.arc(86, 14, 5, 0, 2 * math.pi)
        cr.fill()
        rg = cairo.RadialGradient(86, 14, 0, 86, 14, 16)
        rg.add_color_stop_rgba(0, *rgb(col, 0.45 * a))
        rg.add_color_stop_rgba(1, *rgb(col, 0))
        cr.set_source(rg)
        cr.arc(86, 14, 16, 0, 2 * math.pi)
        cr.fill()
        text(cr, "!" if m == "approval" else "?", 82.5, 7, 9, "#0a0f1c", True, mono=True)
        return
    mode = {"busy": "busy", "idle": "idle", "doze": "doze"}[m]
    draw_critter(cr, 31, 12, s.name, mode, t)
    draw_console(cr, m, t)
    if m == "busy":
        draw_typing(cr, 31, 12, s.name, t)


def draw_bot(cr, x, y, t, hover=False):
    """the bot on his throne with the crown, chilling with a pixel joint; a small smoke curl rises.
    Everything is on one cell grid (P units), so it stays crisp at normal scale."""
    P = 2.4
    breathe = 1 if math.sin(t * 1.1) > 0.3 else 0    # whole-cell bob, keeps the pixels aligned
    cr.save()
    cr.translate(x, y)
    cr.scale(P / S, P / S)
    by, seat, cloud = 3 - breathe, THRONE_PAL, BOT_PAL
    if CAST == "dots":
        seat, cloud = {**seat, **(TINTS["throne"] if TINTS else {})}, {**cloud, "E": None, "L": "#c9d1de"}
    with figure(cr, 0, 0, t):
        grid(cr, 0, 0, THRONE, seat, 0, 3)
        grid(cr, 0, 0, BOT, cloud, 4, by)
        grid(cr, 0, 0, KING_CROWN, seat, 10, by - 3)
        grid(cr, 0, 0, ARMRESTS, seat, 0, 11)
        grid(cr, 0, 0, JOINT, JOINT_PAL, 20, by + 9)
    cr.restore()
    ex, ey = 29, 3 - breathe + 9                    # ember cell (grid coordinates)
    glow = 0.65 + 0.35 * math.sin(t * 2.5)
    cr.set_source_rgba(*rgb("#ff5a1f", glow))
    speck(cr, x + ex * P, y + ey * P, P, 2 * P)
    cr.set_source_rgba(*rgb("#ffd166", glow * 0.9))
    speck(cr, x + ex * P, y + ey * P, P, P)
    for k in range(7):                              # smoke curl: one grey cell per row, drifting up
        ph = (t * 1.6 + k) % 7
        row = ey - 1 - int(ph)
        col = ex + round(math.sin(row * 0.9 + 1.5) * 1.2)
        a = 0.8 * (1 - ph / 7)
        cr.set_source_rgba(*rgb("#dde4f0", a))
        speck(cr, x + col * P, y + row * P, P, P)
    if hover:
        cr.set_source_rgba(*rgb(CYAN, 0.8))
        cr.set_line_width(1.2)
        rrect(cr, x - 4, 2, BOT_W + 4, HEAD - 4, 6)
        cr.stroke()


def draw_major(cr, a, t, x=None, cy=28, centre=None):
    """'WE MAJOR', as the bot says it: a speech bubble that ends at x, its tail pointing on to the
    throne (or, without a throne, a plate centred on `centre`), middle line cy: dark plate, gold
    frame and letters, a few sparkles. Large enough to be seen from across the room."""
    msg = "WE MAJOR"
    size = 15
    tw, th = measure(cr, msg, size, True, True, 1.6)
    k = 0.85 + 0.15 * a                             # small pop as it appears / fades
    w, h = (tw + 28) * k, 31 * k
    x0 = (x - 9 - w) if x is not None else centre - w / 2
    x0, y0 = max(2, x0), cy - h / 2
    cr.save()
    cr.push_group()
    rrect(cr, x0, y0, w, h, 7)
    if x is not None:                               # the tail, towards him
        cr.move_to(x0 + w - 1, cy - 5)
        cr.line_to(x0 + w + 8, cy)
        cr.line_to(x0 + w - 1, cy + 5)
        cr.close_path()
    cr.set_source_rgba(*rgb("#2a0f3d", 0.97))
    cr.fill()
    cr.set_source_rgba(*rgb(GOLD))
    cr.set_line_width(1.6)
    rrect(cr, x0, y0, w, h, 7)
    cr.stroke()
    if x is not None:
        cr.set_source_rgba(*rgb("#2a0f3d"))         # open the frame where the tail leaves it
        cr.rectangle(x0 + w - 1.6, cy - 4.2, 3.2, 8.4)
        cr.fill()
        cr.set_source_rgba(*rgb(GOLD))
        cr.move_to(x0 + w, cy - 5)
        cr.line_to(x0 + w + 8, cy)
        cr.line_to(x0 + w, cy + 5)
        cr.stroke()
    text(cr, msg, x0 + (w - tw) / 2, y0 + (h - th) / 2, size, GOLD if int(t * 2) % 2 else "#fff3b0", True,
         mono=True, spacing=1.6)
    for i in range(8):                              # pixel sparkles around the bubble
        ph = (t * 1.2 + i * 0.37) % 1.0
        sx = x0 - 6 + (w + 12) * ((i * 0.61) % 1.0)
        sy = y0 + h + 4 - ph * (h + 8) if i % 2 else y0 - 3 + ph * 5
        cr.set_source_rgba(*rgb("#fff3b0", 1 - ph))
        cr.rectangle(sx, sy, 2.4, 2.4)
        cr.fill()
    cr.pop_group_to_source()
    cr.paint_with_alpha(a)
    cr.restore()
