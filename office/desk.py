"""What the window (app.py) and the terminal app (tui.py) have in common behind the drawing: the settings,
the compact requests, what is known about the office between two polls. No GTK in here."""
import json
import os
import sys
import time

from . import pins, render
from .model import REQUESTS

DEMO = "--demo" in sys.argv[1:] or bool(os.environ.get("AGENT_OFFICE_DEMO"))   # made-up office, reads nothing
CONF = os.environ.get("AGENT_OFFICE_CONF") or os.path.expanduser("~/.config/agent-office/settings.json")
POLL_MS, FRAME_MS = 2000, 200
MAJOR_S = 8.0                   # how long the bot's "WE MAJOR" banner shows
MAJOR_EVERY_S = 5 * 60          # it shows this often, on the clock (:00, :05, ...), read or not -- and when the inbox empties
ARM_S, WAIT_S, ERROR_S, READY_S = 5, 15 * 60, 90, 60 * 60
TOAST_S = 15
HOLDS = ("session", "pin", "compact", "compact-off")     # hit areas that belong to a session


def load_conf():
    try:
        with open(CONF) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_conf(conf):
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    tmp = CONF + ".tmp"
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
    """The state of an office on a screen, whatever that is."""

    def start(self, reader):
        self.conf = load_conf()
        self.reader = reader
        self.private = bool(self.conf.get("private", False))
        render.set_cast(self.conf.get("cast"))
        self.compact = Compact()
        self.pins = pins.clean(self.conf.get("pins"))
        self.off = self.read()
        self.hits, self.L = [], None
        self.press, self.drag = None, None          # what the button went down on; (session, x, y) while dragged
        self.menu_sid = None
        self.cache, self.cache_key = None, None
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

    def hit(self, x, y):
        if self.drag:                               # nothing else reacts to the pointer meanwhile
            return None, None
        for kind, obj, (hx, hy, hw, hh) in self.hits:
            if hx <= x < hx + hw and hy <= y < hy + hh:
                return kind, obj
        return None, None
