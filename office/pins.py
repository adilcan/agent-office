"""Where the sessions sit: the coordinator first on deck, pinned ones at the place they were given,
the others around them in the order of urgency.

A pin is {"sid", "name", "at": "deck" | "rest", "slot"}; slot counts from 0 within its part of the
office, the coordinator left out. The window keeps the list in its settings and hands it to the
looks as off.pins. A pin outlives its session: when that one is resumed, it is back in its place."""
from .kit import by_urgency, is_coord

DECK, REST = "deck", "rest"
ACTIVE = ("approval", "question", "busy")
KEEP = 60                           # pins remembered at most, the oldest go first


def clean(v):
    """The usable pins of a list read from the settings file."""
    return [p for p in (v if isinstance(v, list) else []) if isinstance(p, dict) and p.get("sid")
            and p.get("at") in (DECK, REST) and isinstance(p.get("slot"), int) and p["slot"] >= 0][-KEEP:]


def owners(off):
    """{sid: pin} of the open sessions: by id, else by name (/clear gives a session a new id)."""
    ids = {p["sid"]: p for p in off.pins}
    ours = [s for s in off.sessions if s.sid and not is_coord(s)]
    out = {s.sid: ids[s.sid] for s in ours if s.sid in ids}
    spare = {p.get("name"): p for p in off.pins if p["sid"] not in out}
    for s in ours:
        if s.sid not in out and (s.real or s.name) in spare:
            out[s.sid] = spare.pop(s.real or s.name)
    return out


def arrange(off):
    """([(session, mode)] on deck, the same for the resting ones), each in the order shown."""
    own, first = owners(off), []
    free, fixed = {DECK: [], REST: []}, {DECK: [], REST: []}
    for s, m in by_urgency(off):
        if is_coord(s):
            first.append((s, m))
        elif s.sid in own:
            fixed[own[s.sid]["at"]].append((own[s.sid]["slot"], (s, m)))
        else:
            free[DECK if m in ACTIVE else REST].append((s, m))
    for at, row in free.items():
        last = -1
        for slot, pair in sorted(fixed[at], key=lambda f: f[0]):
            last = min(max(slot, last + 1), len(row))
            row.insert(last, pair)
    first.sort(key=lambda p: bool(p[0].host))           # the other machine's after our own
    return first + free[DECK], free[REST]


def _rows(off):
    return {at: [s for s, _ in pairs if not is_coord(s)] for at, pairs in zip((DECK, REST), arrange(off))}


def spot(off, sid):
    """(part, slot) where a session sits now; None when it is gone."""
    return next(((at, i) for at, row in _rows(off).items() for i, s in enumerate(row) if s.sid == sid), None)


def place(off, s, at, slot):
    """The pins once s was put at that slot: the pinned ones after it move on by one."""
    own = owners(off)
    row = [o for o in _rows(off)[at] if o.sid != s.sid]
    slot = max(0, min(slot, len(row)))
    row.insert(slot, s)
    now = {id(own[o.sid]): i for i, o in enumerate(row) if o.sid in own and o.sid != s.sid}
    out = [dict(p, slot=now.get(id(p), p["slot"])) for p in remove(off, s.sid)]
    return (out + [{"sid": s.sid, "name": s.real or s.name, "at": at, "slot": slot}])[-KEEP:]


def remove(off, sid):
    """The pins without the one of that session."""
    mine = owners(off).get(sid)
    return [p for p in off.pins if p is not mine]


def target(places, sid, x, y):
    """Where the session sid would go when dropped at (x, y): (part, slot, bar). places is what a
    look's places() returned; bar = (x0, y0, x1, y1), the line to show there, None in an empty part."""
    deck, rest, split = places
    at, row = (DECK, deck) if y < split else (REST, rest)
    if not row:
        return at, 0, None

    def far(r):
        rx, ry, rw, rh = r[1]
        return max(rx - x, 0, x - rx - rw) ** 2 + max(ry - y, 0, y - ry - rh) ** 2
    i = min(range(len(row)), key=lambda k: far(row[k]))
    s, (rx, ry, rw, rh) = row[i]
    side = len({round(r[0]) for _, r in row}) > 1           # columns: left or right of it, else above or below
    after = is_coord(s) or (x > rx + rw / 2 if side else y > ry + rh / 2)
    slot = sum(not is_coord(o) and o.sid != sid for o, _ in row[:i + after])
    if side:
        bx = rx + rw + 5 if after else rx - 5
        return at, slot, (bx, ry, bx, ry + rh)
    by = ry + rh + 3 if after else ry - 3
    return at, slot, (rx, by, rx + rw, by)
