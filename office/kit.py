"""Helpers shared by the looks in office/themes/: the wording of what a session is doing,
the order of urgency, the state of a compact button, colour mixing."""
import cairo

from .render import ago, is_coord, mode_of, rgb  # noqa: F401


def mix(a, b, t):
    """Colour t of the way from a to b."""
    ca, cb = rgb(a), rgb(b)
    return "#%02x%02x%02x" % tuple(round(255 * (ca[i] + (cb[i] - ca[i]) * t)) for i in range(3))


def scratch():
    """A throw-away context for measuring text outside a draw call."""
    return cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8))


def story(s, m, now):
    """(main, sub kind, sub) for a session in mode m. sub kind: "you" = what you last
    asked, "todo" = its current todo, "" = nothing."""
    you = ("you", s.last_ask) if s.last_ask else ("", "")
    todo = ("todo", s.todo + (f"  ({s.todo_done}/{s.todo_total})" if s.todo_total else "")) if s.todo else None
    if m == "approval":
        return (s.doing or "Waiting for your approval in its tab.",) + you
    if m == "question":
        return (s.last_reply or "Asked you a question — open its tab to answer.",) + you
    if m == "busy":
        if s.doing:
            main = s.doing + (f"  · {ago(now - s.doing_ts)}" if s.doing_ts else "")
            return (main,) + (todo or you)
        return (f"Working on: {s.last_ask}" if s.last_ask else "Working…",) + (todo or ("", ""))
    main = s.last_reply or (f"Turn finished {ago(now - s.turn_end)} ago — waiting for your next message."
                            if s.turn_end else "Idle — waiting for your next message.")
    return (main,) + you


def by_urgency(off):
    """[(session, mode)]: needs-you first (approval, then longest wait), then working
    (coordinator first), then resting, most recently active first."""
    def key(p):
        s, m = p
        if m in ("approval", "question"):
            return (0, m != "approval", s.since or off.now, s.name.lower())
        if m == "busy":
            return (1, not is_coord(s), 0, s.name.lower())
        return (2, False, -(s.since or 0), s.name.lower())
    return sorted(((s, mode_of(s, off.now)) for s in off.sessions), key=key)


def compact_state(s, c):
    """(phase, clickable) of the compact control of session s; c = its request state or None."""
    phase = (c or {}).get("phase")
    return phase, (s.state == "idle" and not phase) or phase in ("armed", "ready", "error")
