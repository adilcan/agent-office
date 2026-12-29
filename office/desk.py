"""What the window (app.py) and the terminal app (tui.py) have in common behind the drawing: the settings,
the compact requests, what is known about the office between two polls. No GTK in here."""
import json
import os
import sys
import time

from . import koi, palettes, pins, render
from .model import REQUESTS
from .themes import terminal

DEMO = "--demo" in sys.argv[1:] or bool(os.environ.get("AGENT_OFFICE_DEMO"))   # made-up office, reads nothing
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONF = os.environ.get("AGENT_OFFICE_CONF") or os.path.expanduser("~/.config/agent-office/settings.json")
POLL_MS, FRAME_MS = 2000, 200
MAJOR_S = 8.0                   # how long the bot's "WE MAJOR" banner shows
MAJOR_EVERY_S = 5 * 60          # it shows this often, on the clock (:00, :05, ...), read or not -- and when the inbox empties
ARM_S, WAIT_S, ERROR_S, READY_S = 5, 15 * 60, 90, 60 * 60
TOAST_S = 15
DRAG_PX = 8                     # the pointer moved this far with the button down: a drag, not a click
HOLDS = ("session", "pin", "compact", "compact-off")     # hit areas that belong to a session
WEB, APP = "https://claude.ai/code/", "claude://code/"       # + a session's Remote Control id


def claude_link(url):
    """The page of a session as a link into the Claude app; "" for any other page."""
    return APP + url[len(WEB):] if url.startswith(WEB + "session_") else ""


def bot_desktop():
    return render.BOT_APP if render.BOT_APP.endswith(".desktop") else render.BOT_APP.lower() + ".desktop"


def load_conf():
    try:
        with open(CONF) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_conf(conf):
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    tmp = f"{CONF}.{os.getpid()}.tmp"               # its own: a window and a tui.py may save at the same moment
    with open(tmp, "w") as f:
        json.dump(conf, f)
    os.replace(tmp, CONF)


def write_json(path, data):
    d, base = os.path.split(path)
    tmp = os.path.join(d, f".{base}.tmp")          # the coordinator only looks at *.json
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


class Compact:
    """compact requests, keyed by sid. phase: armed -> wait -> ready|error -> (done)."""

    def __init__(self):
        self.st = {}
        if not DEMO:
            self.restore()

    def restore(self):
        try:
            names = os.listdir(REQUESTS)
        except OSError:
            return
        now = time.time()
        for n in names:
            if not n.endswith(".json") or n.startswith("."):
                continue
            ts = n[:-5]
            if any(os.path.exists(os.path.join(REQUESTS, ts + e)) for e in (".done", ".expired")):
                continue
            try:
                with open(os.path.join(REQUESTS, n)) as f:
                    req = json.load(f)
                if req.get("action") == "compact" and now - float(req["ts"]) < READY_S:
                    self.st[req["sid"]] = {"phase": "wait", "ts": ts, "name": req["session"],
                                           "pid": req["pid"], "t": float(req["ts"])}
            except (OSError, ValueError, KeyError):
                continue

    def click(self, s):
        """Returns 'handoff' when the saved request should be handed to the user now."""
        c = self.st.get(s.sid)
        now = time.time()
        if c is None:
            self.st[s.sid] = {"phase": "armed", "t": now, "name": s.name, "pid": s.pid}
        elif c["phase"] == "armed":
            ts = f"{now:.3f}"
            os.makedirs(REQUESTS, exist_ok=True)
            write_json(os.path.join(REQUESTS, ts + ".json"),
                       {"action": "compact", "session": s.name, "sid": s.sid, "pid": s.pid, "ts": float(ts)})
            c.update(phase="wait", ts=ts, t=now)
        elif c["phase"] == "ready":
            return "handoff"
        elif c["phase"] == "error":
            self.finish(s.sid, ".done")
        return None

    def finish(self, sid, ext):
        c = self.st.pop(sid, None)
        if c and c.get("ts"):
            try:
                write_json(os.path.join(REQUESTS, c["ts"] + ext), {"ts": time.time()})
            except OSError:
                pass

    def poll(self):
        """True when any phase changed."""
        now, changed = time.time(), False
        for sid, c in list(self.st.items()):
            ph = c["phase"]
            if ph == "armed" and now - c["t"] > ARM_S:
                del self.st[sid]
                changed = True
            elif ph == "wait":
                saved = os.path.join(REQUESTS, c["ts"] + ".saved")
                if os.path.exists(saved):
                    try:
                        with open(saved) as f:
                            res = json.load(f)
                    except (OSError, ValueError):
                        continue                    # half-written; next poll
                    if res.get("ok"):
                        c.update(phase="ready", t=now)
                    else:
                        c.update(phase="error", t=now, reason=str(res.get("reason") or "failed"))
                    changed = True
                elif now - c["t"] > WAIT_S:
                    self.finish(sid, ".expired")
                    changed = True
            elif ph == "error" and now - c["t"] > ERROR_S:
                self.finish(sid, ".done")
                changed = True
            elif ph == "ready" and now - c["t"] > READY_S:
                self.finish(sid, ".expired")
                changed = True
        return changed


class Desk:
    """The state of an office on a screen, whatever that is, and what the pointer does there. A screen adds how it
    opens things: open_link(url), open_remote(url), open_bot(), spawn(argv), copy(text)."""

    def start(self, reader):
        self.conf = load_conf()
        self.reader = reader
        self.private = bool(self.conf.get("private", False))
        render.set_cast(self.conf.get("cast"))
        self.koi = bool(self.conf.get("koi", True))
        self.pond, self.swam = koi.Pond(), 0.0      # when they last moved
        self.koi_count = koi.number(os.environ.get("AGENT_OFFICE_KOI") or self.conf.get("koi_count"))
        if self.koi_count == 0:
            self.koi, self.koi_count = False, None
        self.pond.many(self.koi_count)
        self.colors = palettes.now(self.conf.get("colors"))
        if self.colors not in palettes.CHOICES:
            self.colors = palettes.DESKTOP
        self.cache, self.cache_key = None, None
        self.wear()
        self.compact = Compact()
        self.pins = pins.clean(self.conf.get("pins"))
        self.off = self.read()
        self.hits, self.L = [], None
        self.drawn = self.off                       # what the hit areas were made from
        self.press, self.drag = None, None          # what the button went down on; (session, x, y) while dragged
        self.menu_sid = None
        self.hover = None
        self.toast, self.toast_until = "", 0
        self.t0 = time.monotonic()
        self.inbox_prev = len(self.off.items) if self.off.pending_ok else None   # 0 at start: no banner
        self.major_at = -100.0
        self.major_mark = int(time.time() // MAJOR_EVERY_S)     # the mark we are in: the banner comes at the next

    def read(self):
        off = self.reader.read()
        off.pins = self.pins
        return off

    def poll(self):
        self.off = self.read()
        self.compact.poll()
        if self.off.pending_ok:                     # unreadable pending.json never counts as "zero"
            n = len(self.off.items)
            if self.inbox_prev and n == 0:
                self.major_at = time.monotonic()
                print(f"WE MAJOR: inbox {self.inbox_prev} -> 0", flush=True)
            self.inbox_prev = n
        return True

    def major(self):
        """Banner strength 0..1 for MAJOR_S after it was triggered, quick fade in/out."""
        el = time.monotonic() - self.major_at
        if not 0 <= el < MAJOR_S:
            return 0.0
        return max(0.0, min(1.0, el / 0.3, (MAJOR_S - el) / 0.6))

    def tick(self):
        if self.colors == palettes.DESKTOP and palettes.stamp() != self.stamp:
            self.wear()
            self.redraw()
        mark = int(time.time() // MAJOR_EVERY_S)    # every 5 min on the clock, whether the inbox was read or not
        if mark != self.major_mark:
            self.major_mark = mark
            self.major_at = time.monotonic()
            print(f"WE MAJOR: {time.strftime('%H:%M:%S')}", flush=True)

    def static_key(self, w, h, sf):
        o = self.off
        toast = self.toast if time.time() < self.toast_until else ""
        sess = tuple((s.sid, s.name, s.state, s.why, s.context, s.last_ask, s.last_reply, s.doing,
                      s.todo, s.todo_done, int(s.cpu), s.rss >> 22, int((o.now - s.since) // 60) if s.since else 0,
                      int((o.now - s.doing_ts) // 60) if s.doing_ts else 0, render.mode_of(s, o.now), bool(s.clients))
                     for s in o.sessions)
        items = tuple((i.id, i.who, i.what, render.since_label(i.since, o.now)) for i in o.items)
        comp = tuple(sorted((k, v["phase"]) for k, v in self.compact.st.items()))
        usage = json.dumps(o.usage, sort_keys=True)
        return (w, h, sf, sess, items, comp, usage, int(o.sys_cpu), o.mem_used >> 26,
                o.status_age > 180, toast, self.private, json.dumps(o.pins), o.bot_unread, self.theme.NAME, render.CAST)

    def renew_hits(self):
        """After a poll that left the picture as it was (the same static_key): the same areas, for the sessions and
        rows as they are now. Their tooltip and their click use more than the picture shows."""
        if self.drawn is not self.off:
            now = {id(a): b for a, b in zip(self.drawn.sessions + self.drawn.items, self.off.sessions + self.off.items)}
            self.hits = [(kind, now.get(id(obj), obj), area) for kind, obj, area in self.hits]
            self.drawn = self.off

    def hit(self, x, y):
        if self.drag:                               # nothing else reacts to the pointer meanwhile
            return None, None
        for kind, obj, (hx, hy, hw, hh) in self.hits:
            if hx <= x < hx + hw and hy <= y < hy + hh:
                return kind, obj
        return None, None

    def say(self, msg):
        self.toast, self.toast_until = msg, time.time() + TOAST_S
        self.redraw()

    def redraw(self):
        """Something changed: draw a frame before the next one is due."""

    def cursor(self, name):
        """The shape of the pointer."""

    def inside(self, x, y):
        return True

    def set_private(self, on):
        self.private = on
        self.conf["private"] = on
        save_conf(self.conf)
        self.redraw()

    def set_cast(self, name, save=True):
        """Who plays the sessions: the Claudes or the critters; an unknown name means the default."""
        render.set_cast(name)
        self.cache_key = None
        if save:
            self.conf["cast"] = render.CAST
            save_conf(self.conf)
        self.redraw()

    def set_colors(self, name):
        """The Terminal look's: its own, a palette, or whichever the desktop has (office/palettes.py)."""
        name = palettes.now(name)
        self.colors = name if name in palettes.CHOICES else palettes.DESKTOP
        self.conf["colors"] = self.colors
        save_conf(self.conf)
        self.wear()
        self.redraw()

    def wear(self):
        self.stamp = palettes.stamp()               # first: a change while we read is a change
        self.palette = p = palettes.find(self.colors)
        terminal.dye(p)
        self.pond.dye(koi.kinds(p), koi.rgb(terminal.BG))
        self.cache_key = None

    def set_koi_count(self, name):
        """A number, 0 for none; anything else: as many as suit the office."""
        n = koi.number(name)
        if n != 0:
            self.koi_count = n
            self.conf["koi_count"] = n or "auto"
            self.pond.many(n)
        self.set_koi(n != 0)                        # saves

    def set_koi(self, on):
        """The koi behind the Terminal look (office/koi.py)."""
        self.koi = on
        self.conf["koi"] = on
        save_conf(self.conf)
        self.redraw()

    def swim(self):
        """The koi move on by the time that has passed."""
        now = time.monotonic()
        self.pond.step(now - self.swam)
        self.swam = now

    # ------------------------------------------------------------ the pointer
    def set_hover(self, sid):
        if sid != self.hover:
            self.hover = sid
            self.redraw()

    def point(self, x, y):
        if self.drag:
            return
        kind, obj = self.hit(x, y)
        self.cursor("pointer" if kind and kind != "compact-off" else None)
        self.set_hover("bot" if kind == "bot" else obj.sid if kind in HOLDS else None)

    def press_at(self, x, y):
        self.drop_drag()
        self.press = (x, y, *self.hit(x, y))

    def drag_by(self, dx, dy):
        if not self.press:
            return
        x, y, kind, obj = self.press
        if not self.drag:
            if kind not in HOLDS or max(abs(dx), abs(dy)) <= DRAG_PX:
                return
            if render.is_coord(obj):
                self.press = None
                self.say(f"{obj.name} always sits first on deck.")
                return
            self.set_hover(obj.sid)
            self.cursor("grabbing")
        self.drag = (obj, x + dx, y + dy)
        self.redraw()

    def release(self, dx, dy):
        press, drag = self.press, self.drag
        self.drop_drag()
        if drag:
            s, x, y = drag
            if self.inside(x, y):                           # outside: never mind
                at, slot, _ = self.target(s, x, y)
                self.pin(s, at, slot)
        elif press and max(abs(dx), abs(dy)) <= DRAG_PX:
            self.act(*press[2:])

    def drop_drag(self):
        if self.drag:
            self.cursor(None)
            self.set_hover(None)
            self.redraw()
        self.press = self.drag = None

    def target(self, s, x, y):
        """(part, slot, line to show) for s at the pointer, in window pixels."""
        g = self.L.g
        at, slot, bar = pins.target(self.theme.places(self.L), s.sid, x / g, y / g)
        return at, slot, bar and tuple(v * g for v in bar)

    def drag_label(self, s, at, slot):
        place = slot + 1 + (at == pins.DECK and sum(render.is_coord(o) for o in self.off.sessions))
        return f"{s.name}  →  {'on deck' if at == pins.DECK else 'resting'}, place {place}"

    def pin_menu(self, s):
        """A session's own menu: (label, the part to pin it in; None: unpin)."""
        at, _ = pins.spot(self.off, s.sid) or (pins.DECK, 0)
        return [("Unpin", None) if s.sid in pins.owners(self.off) else ("Pin here", at),
                ("Pin in resting", pins.REST) if at == pins.DECK else ("Pin on deck", pins.DECK)]

    # ------------------------------------------------------------ pins
    def set_pins(self, new, msg):
        self.pins = self.off.pins = new
        if not DEMO:                                # the demo's sessions are not worth remembering
            self.conf["pins"] = new
            save_conf(self.conf)
        self.say(msg)

    def pin(self, s, at, slot):
        s = self.current(s)
        if s:
            self.set_pins(pins.place(self.off, s, at, slot),
                          f"{s.name} pinned {'on deck' if at == pins.DECK else 'in resting'}. A click on its pin undoes that.")

    def unpin(self, sid):
        s = next((s for s in self.off.sessions if s.sid == sid), None)
        if s:
            self.set_pins(pins.remove(self.off, sid), f"{s.name} unpinned.")

    def unpin_all(self):
        self.set_pins([], "All sessions unpinned.")

    def pin_from_menu(self, at):
        """Where it is, or at the top of the other part."""
        s = next((s for s in self.off.sessions if s.sid == self.menu_sid), None)
        now = s and pins.spot(self.off, s.sid)
        if now:
            self.pin(s, at, now[1] if now[0] == at else 0)

    # ------------------------------------------------------------ clicks
    def current(self, s):
        """The session as the last poll has it: the button may have been down since an earlier one. None, with a
        message, when it has ended. Of two processes with the same sid (resumed twice) the same one, if it is there."""
        def same(o):
            return (o.host, o.pid) == (s.host, s.pid)
        found = [o for o in self.off.sessions if o.sid == s.sid and (s.sid or same(o))]
        if not found:
            self.say(f"{s.name} has ended.")
        return max(found, key=same, default=None)

    def act(self, kind, obj):
        """A click."""
        if kind == "pin":
            self.unpin(obj.sid)
            return
        if kind in ("session", "compact"):
            obj = self.current(obj)
            if not obj:
                return
        if DEMO and kind:
            self.say("Demo office: nothing to open here.")
        elif kind == "bot":
            self.open_bot()
        elif kind == "session":
            c = self.compact.st.get(obj.sid)
            if c and c["phase"] == "ready":
                self.handoff(obj)
            else:
                self.focus(obj)
        elif kind == "compact":
            if self.compact.click(obj) == "handoff":
                self.handoff(obj)
            else:
                c = self.compact.st.get(obj.sid)
                if c and c["phase"] == "armed":
                    self.say(f"Compact {obj.name}? Click CONFIRM? within {ARM_S}s.")
                elif c and c["phase"] == "wait":
                    self.say(f"Asked the coordinator to save {obj.name}'s notes first…")
        elif kind == "compact-off":
            self.say("Compact works on idle sessions only.")
        elif kind == "item":
            if obj.link:
                self.open_link(obj.link)
            elif obj.session:
                s = self.current(obj.session)
                if s:
                    self.focus(s)
        self.redraw()

    def focus(self, s):
        if s.host:                                          # on another machine: over Remote Control
            if s.url:
                self.open_remote(s.url)
            else:
                self.say(f"{s.name}: Remote Control is off in this session.")
            return
        self.spawn(["/usr/bin/python3", "-I", os.path.join(HERE, "focus.py"), str(s.pid), s.name, s.state,
                    self.activation_token()])

    def activation_token(self, info=None):
        return ""

    def handoff(self, s):
        self.copy("/compact")
        self.focus(s)
        self.compact.finish(s.sid, ".done")
        self.say(f"{s.name}: /compact copied — Ctrl+Shift+V, then Enter")

    # ------------------------------------------------------------ what a tooltip says
    def tip(self, kind, obj):
        if kind == "session":
            c = self.compact.st.get(obj.sid)
            extra = ""
            if c:
                extra = {"armed": "\nCompact: click CONFIRM? to go ahead",
                         "wait": "\nCompact: the coordinator is saving its notes",
                         "ready": "\nCompact: notes saved — click to open the tab with /compact on the clipboard",
                         "error": f"\nCompact failed: {c.get('reason', '')}"}[c["phase"]]
            detail = "" if self.private else "\n" + "\n".join(
                x for x in (obj.doing and f"doing: {obj.doing}", obj.last_reply and f"last reply: {obj.last_reply}",
                            obj.last_ask and f"you asked: {obj.last_ask}") if x)
            return (f"{obj.name}  ·  pid {obj.pid}{detail}\nclick: {self.click_does(obj)}"
                    f"{'' if render.is_coord(obj) else '  ·  drag: move and pin it'}{extra}")
        if kind == "pin":
            return f"{obj.name} is pinned here. Click: unpin"
        if kind == "bot":
            return (f"{render.BOT_NAME.capitalize()} — a note is waiting for you. Click: open {render.BOT_APP}" if self.off.bot_unread
                    else f"{render.BOT_NAME.capitalize()} — chilling. Click: open {render.BOT_APP}")
        if kind in ("compact", "compact-off"):
            return ("Compact: the coordinator first saves this session's open work to memory, then you get\n"
                    "its tab with /compact on the clipboard (Ctrl+Shift+V, Enter). Idle sessions only.")
        if kind == "item":
            tail = obj.link or ("click: go to the session" if obj.session else "")
            return f"{obj.who}: {obj.what}\n{tail}".strip()
        return None

    def click_does(self, s):
        return "open it in the Claude app" if s.host else "bring its tab to front"
