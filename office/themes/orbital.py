"""Orbital Lab, the card view (the first look; Terminal is the default): the lab, characters and cards of
office/render.py in order of importance. What waits on you is a strip at the top; sessions
that need you or are working get the full cards, most urgent first; resting sessions shrink to
slim cards (name, why it rests, context) so they do not fill the window."""
import math
from dataclasses import dataclass, field

from .. import kit, pins, render
from ..render import (BOARD_HEAD, BOARD_ROW, CARD_H, CARD_W, CARD_W_MAX, CYAN, DIM, FAINT, GAP, HEAD,
                      BOT_W, PAD, PANEL1, STATE_COL, TXT, rgb, rrect, text)

REST_W, REST_H, REST_GAP, LABEL_H = 300, 54, 8, 20
G_MAX = 2.0


@dataclass
class Layout:
    g: float
    wd: float
    hd: float
    card_w: float = CARD_W
    cards: list = field(default_factory=list)      # full cards (x, y), same order as .active
    active: list = field(default_factory=list)     # [(session, mode)]
    rest: list = field(default_factory=list)       # [(session, mode, x, y)]
    rest_w: float = REST_W
    labels: list = field(default_factory=list)     # (text, x, y)
    board: tuple = (0, 0, 0, 0)
    board_rows: int = 0
    gauges_w: float = 330
    bot: tuple = None
    sub_w: float = 200
    pinned: set = field(default_factory=set)       # ids of the pinned sessions
    split: float = 0                               # y where the resting part begins


def _grid_h(n, cols, h, gap):
    rows = math.ceil(n / cols) if n else 0
    return rows * h + max(0, rows - 1) * gap


class Orbital:
    NAME, LABEL = "orbital", "Orbital Lab"

    def layout(self, W, H, off, private=False):
        W, H = max(W, 100), max(H, 100)
        active, rest = pins.arrange(off)
        nb = min(len(off.items), 4)
        board_h = BOARD_HEAD + nb * BOARD_ROW + 8 if nb else 0
        best = None
        for ca in range(1, max(1, len(active)) + 1):
            for cr_ in range(1, max(1, len(rest)) + 1):
                need_w = 2 * PAD + max(ca * CARD_W + (ca - 1) * GAP, cr_ * REST_W + (cr_ - 1) * REST_GAP)
                need_h = (HEAD + PAD + (board_h + GAP if nb else 0)
                          + (LABEL_H + _grid_h(len(active), ca, CARD_H, GAP) + GAP if active else 0)
                          + (LABEL_H + _grid_h(len(rest), cr_, REST_H, REST_GAP) if rest else 0) + PAD)
                g = min(W / need_w, H / need_h, G_MAX)
                if best is None or g > best[0] + 1e-6:
                    best = (g, ca, cr_)
        g, ca, cr_ = best
        L = Layout(g=g, wd=W / g, hd=H / g, active=active, pinned=set(pins.owners(off)))
        avail = L.wd - 2 * PAD
        y = HEAD + PAD
        if nb:
            L.board, L.board_rows = (PAD, y, avail, board_h), nb
            y += board_h + GAP
        if active:
            L.labels.append((f"ON DECK · {len(active)}", PAD + 2, y))
            y += LABEL_H
            L.card_w = min(CARD_W_MAX, (avail - (ca - 1) * GAP) / ca)
            used = min(ca, len(active))
            x0 = PAD + (avail - (used * L.card_w + (used - 1) * GAP)) / 2
            for i in range(len(active)):
                L.cards.append((x0 + (i % ca) * (L.card_w + GAP), y + (i // ca) * (CARD_H + GAP)))
            y += _grid_h(len(active), ca, CARD_H, GAP) + GAP
        L.split = y
        if rest:
            L.labels.append((f"RESTING · {len(rest)}", PAD + 2, y))
            y += LABEL_H
            L.rest_w = (avail - (cr_ - 1) * REST_GAP) / cr_
            for i, (s, m) in enumerate(rest):
                L.rest.append((s, m, PAD + (i % cr_) * (L.rest_w + REST_GAP), y + (i // cr_) * (REST_H + REST_GAP)))
        render.header_slots(L)
        return L

    @staticmethod
    def places(L):
        return ([(s, (x, y, L.card_w, CARD_H)) for (s, _), (x, y) in zip(L.active, L.cards)],
                [(s, (x, y, L.rest_w, REST_H)) for s, _, x, y in L.rest], L.split)

    def draw_static(self, cr, L, off, compact=None, toast="", private=False):
        compact, hits = compact or {}, []
        render.draw_background(cr, L)
        render.draw_header(cr, L, off, toast, private)
        for lab, x, y in L.labels:
            text(cr, lab, x, y + 3, 8, FAINT, True, mono=True, spacing=1.5)
        for i, (s, m) in enumerate(L.active):
            render.draw_card(cr, L, i, s, off, compact.get(s.sid), private, hits)
        for s, m, x, y in L.rest:
            self._rest(cr, L, s, m, x, y, off, compact.get(s.sid), private, hits)
        if not off.sessions:
            text(cr, "No Claude sessions open.", 0, HEAD + 40, 11, DIM, width=L.wd, align="c")
        if L.board_rows:
            render.draw_board(cr, L, off, hits, private=private)
        if L.bot:
            hits.insert(0, ("bot", None, (L.bot[0], 0, BOT_W, HEAD)))
        return hits

    def _rest(self, cr, L, s, m, x, y, off, c, private, hits):
        w, h = L.rest_w, REST_H
        lg_col = "#3a4868" if m == "idle" else "#2a3350"
        rrect(cr, x, y, w, h, 6)
        cr.set_source_rgba(*rgb(PANEL1, 0.92))
        cr.fill_preserve()
        cr.set_source_rgba(*rgb(lg_col, 0.9))
        cr.set_line_width(1)
        cr.stroke()
        tx, tw = x + 54, w - 54 - 10
        since = kit.ago(off.now - s.since) if s.since else ""
        chip = {"idle": "IDLE ", "doze": "ASLEEP ", "busy": "WORKING"}.get(m, m.upper() + " ") + (since if m != "busy" else "")
        cw, _ = render.measure(cr, chip, 7.5, True, True, 0.6)
        text(cr, chip, x + w - 10 - cw, y + 9, 7.5, STATE_COL[m], True, mono=True, spacing=0.6)
        ctx_w = 74                                          # context meter sits left of the state chip
        bx = x + w - 10 - cw - 12 - ctx_w
        render.bar(cr, bx, y + 13, 40, 5, s.context, render.level(s.context, 50, 70), segs=8)
        text(cr, f"{s.context}%", bx + 45, y + 9, 7.5, TXT, mono=True)
        pinned = s.sid in L.pinned
        nw, _ = text(cr, s.name, tx, y + 6, 10.5, "#d5def0", True,
                     width=bx - tx - 10 - (17 if pinned else 0) - (17 if s.clients else 0))
        if s.clients:
            render.draw_screen(cr, tx + nw + (23 if pinned else 6), y + 8, 1.6, CYAN)
        if pinned:
            render.draw_pin(cr, tx + nw + 6, y + 8, 1.6, render.AMBER)
            hits.append(("pin", s, (tx + nw + 2, y + 3, 17, 20)))
        main = "••••••  (hidden — Ctrl+H)" if private else kit.story(s, m, off.now)[0]
        phase, clickable = kit.compact_state(s, c)
        pcol = {"armed": render.RED, "error": render.RED, "ready": render.LIME, "wait": CYAN}.get(phase, render.MAGENTA)
        label = render.COMPACT_LABEL[phase]
        pw = render.measure(cr, label, 7, True, True, 0.6)[0] + 16
        text(cr, main, tx, y + 28, 8.5, "#a9b7d3", width=tw - pw - 10)
        pill_w, pill_h = render.pill(cr, x + w - 10 - pw, y + 26, label, pcol, filled=phase in ("armed", "ready"),
                                     enabled=clickable or phase == "wait", size=7)
        if clickable:
            hits.append(("compact", s, (x + w - 10 - pw, y + 26, pill_w, pill_h)))
        hits.append(("session", s, (x, y, w, h)))

    def draw_dynamic(self, cr, L, off, t, hover=None, major=0.0):
        if L.bot:
            render.draw_bot(cr, L.bot[0], L.bot[1], t, hover == "bot")
        if major > 0:
            if L.bot:                                     # a speech bubble at the left of his throne
                render.draw_major(cr, major, t, x=L.bot[0] - 1, cy=L.bot[1] + 27)
            else:
                render.draw_major(cr, major, t, centre=L.wd / 2)
        fleet_of = {s.sid: [render.mode_of(o, off.now) for o in off.sessions if o is not s]
                    for s, _ in L.active if render.is_coord(s)}
        for (s, m), (x, y) in zip(L.active, L.cards):
            rh = CARD_H - 16
            cr.save()
            rrect(cr, x + 8, y + 8, 104, rh, 5)
            cr.clip()
            cr.translate(x + 8, y + 8 + (rh - 104) / 2 + 6)
            render.draw_scene(cr, s, m, t, fleet_of.get(s.sid))
            cr.restore()
            if m in ("approval", "question"):
                a = 0.35 + 0.35 * (0.5 + 0.5 * math.sin(t * 4))
                cr.set_source_rgba(*rgb(STATE_COL[m], a))
                cr.set_line_width(2.5)
                rrect(cr, x - 1.5, y - 1.5, L.card_w + 3, CARD_H + 3, 8)
                cr.stroke()
            if hover is not None and hover == s.sid:
                self._hover(cr, x, y, L.card_w, CARD_H)
        for s, m, x, y in L.rest:                           # a small critter: mug when idle, asleep after 20 min
            cr.save()
            rrect(cr, x + 4, y + 4, 46, REST_H - 8, 4)
            cr.clip()
            cr.translate(x + 9, y + 12)
            cr.scale(0.72, 0.72)
            render.draw_critter(cr, 6, 6, s.name, "wait" if m in ("approval", "question") else m, t)
            if m == "busy":
                render.draw_typing(cr, 6, 6, s.name, t)
            cr.restore()
            if hover is not None and hover == s.sid:
                self._hover(cr, x, y, L.rest_w, REST_H)

    def _hover(self, cr, x, y, w, h):
        cr.set_source_rgba(*rgb(CYAN, 0.9))
        cr.set_line_width(1.6)
        rrect(cr, x + 0.5, y + 0.5, w - 1, h - 1, 7)
        cr.stroke()


THEMES = [Orbital()]
