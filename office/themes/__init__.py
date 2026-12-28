"""Looks of the office window. A theme is an object with

    NAME, LABEL
    layout(W, H, off, private=False)                    -> L (any object with .g = scale)
    draw_static(cr, L, off, compact, toast, private)    -> hit areas, topmost first
    draw_dynamic(cr, L, off, t, hover, major)           the animated layer, every frame
    places(L)                                           -> where the sessions sit, for pins.target()
    drag()                                              -> colours of what is dragged: accent, box, text; or none
    water(surf, L)                                      -> its empty cells, for the koi; without it there are none

cr is in design units (the caller scales by L.g). A hit area is (kind, obj, (x, y, w, h)) in
design units; kinds: "session", "pin", "compact", "compact-off" (obj = Session), "item" (obj = Item),
"bot" (obj = None). hover is a session's sid, "bot" or None; major is the 0..1 strength
of the "WE MAJOR" moment. A theme module lists its theme objects in THEMES."""
import importlib
import sys
import traceback

from .. import koi

DEFAULT = "terminal"                    # Orbital Lab stays one click away
_MODULES = ("terminal", "orbital")      # menu order
_RENAMED = {"orbital2": "orbital"}      # names an older settings.json may still hold
_themes = None


def all_themes():
    """{name: theme}, in menu order. A module that fails to import is skipped, not fatal."""
    global _themes
    if _themes is None:
        _themes = {}
        for m in _MODULES:
            try:
                for th in importlib.import_module(f"{__name__}.{m}").THEMES:
                    _themes[th.NAME] = th
            except ModuleNotFoundError as e:
                if e.name != f"{__name__}.{m}":
                    traceback.print_exc()
            except Exception:
                print(f"agent-office: theme module {m} failed to load", file=sys.stderr)
                traceback.print_exc()
    return _themes


def get(name):
    """The look of that name; an unknown name means the default one (or any, should that one not load)."""
    th = all_themes()
    return th.get(_RENAMED.get(name, name)) or th.get(DEFAULT) or next(iter(th.values()))


def other(failed):
    """The look to show when those named in `failed` raised: the default first; None when none is left."""
    th = all_themes()
    return next((n for n in (DEFAULT, *th) if n in th and n not in failed), None)


def render_png(theme, off, W, H, path, t=0.4, compact=None, toast="", private=False, scale=1.0,
               major=0.0, hover=None, koi_after=0.0, seed=None, dye=(koi.KINDS,)):
    """One frame to a PNG, through the same calls the window makes. koi_after: the koi, after so many seconds."""
    import cairo
    L = theme.layout(W, H, off, private)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(W * scale), int(H * scale))
    cr = cairo.Context(surf)
    cr.scale(scale * L.g, scale * L.g)
    hits = theme.draw_static(cr, L, off, compact or {}, toast, private)
    pond = None
    if koi_after and scale == 1 and hasattr(theme, "water"):
        pond = koi.Pond(seed)
        pond.dye(*dye)
        pond.water(*theme.water(surf, L))
        for _ in range(int(koi_after / koi.SWIM_S)):
            pond.step(koi.SWIM_S)
            pond.cells()                                # it tells how much of each is to be seen
    theme.draw_dynamic(cr, L, off, t, hover, major)
    if pond:
        cr.identity_matrix()
        for cells in pond.cells():
            koi.paint(cr, cells, round(L.ox * L.g), round(L.oy * L.g), L.cw)
    surf.write_to_png(path)
    return L, hits
