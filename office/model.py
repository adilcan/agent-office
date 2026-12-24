"""Read-only data layer: what each Claude session is doing and what waits on you.

Sources (all local files, never transcripts, never network):
  status.json   written by your own status writer (format: README): sessions[] + usage
  pending.json  optional: items that wait on you (chat, mail, ...)
  hud cache     claude-hud statusline snapshot per session (context %, every few s);
                file name = sha256(transcript path) -- we hash the path, never open it
  claude-tabs   tab-notify hook markers: <pid>.bell while a prompt waits for you,
                <pid>.notified touched at every turn end
"""
import collections
import glob
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass, field

STATE = os.environ.get("AGENT_OFFICE_STATE") or os.path.expanduser("~/.local/state/claude-supervisor")
COORDINATOR = os.environ.get("AGENT_OFFICE_COORDINATOR", "SUPERVISOR").upper()   # this session sits first, in orange
STATUS = os.path.join(STATE, "status.json")
PENDING = os.path.join(STATE, "pending.json")
REQUESTS = os.path.join(STATE, "requests")
REMOTE = os.path.join(STATE, "remote")      # <host>.json: sessions another machine reports (mac.py)
HUD = os.path.expanduser("~/.claude/plugins/claude-hud/context-cache")
TABS = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "claude-tabs")

DOZE_AFTER = 20 * 60          # idle this long -> dozing
BUSY_HINT = 25                # hud token counter moved this recently -> busy
RES_EVERY = 6                 # seconds between CPU/RAM samples
HIST, HIST_SESSION = 480, 16  # samples kept: machine CPU (48 min), CPU of one session


@dataclass
class Session:
    name: str
    pid: int
    sid: str
    state: str                 # busy | idle | waiting
    why: str = ""              # waiting: "approval" (permission prompt) | "question" (asked you)
    since: float = 0.0         # waiting since / idle since (epoch)
    context: int = 0
    cwd: str = ""
    turn_end: float = 0.0
    last_ask: str = ""         # activity fields; may be absent
    last_reply: str = ""
    doing: str = ""
    doing_ts: float = 0.0
    todo: str = ""
    todo_done: int = 0
    todo_total: int = 0
    cpu: float = 0.0           # % of one core, Claude process + its children
    rss: int = 0               # bytes, same tree
    cpu_hist: tuple = ()       # its last cpu samples, oldest first (one per RES_EVERY s)
    host: str = ""             # set: it runs on that other machine
    url: str = ""              # its Remote Control page
    # not annotated on purpose: no dataclass field, so asdict() keeps it from an older checkout elsewhere
    clients = 0                # terminals attached to its tmux session (mac.py, tui.py)
    command = False            # its turn is over, but a background command of it runs on (mac.py)
    pin = ""                   # the name its pin has, when that is not the one shown (mac.py)


@dataclass
class Item:
    id: str
    kind: str                  # slack | gmail | session
    who: str
    what: str
    since: str = ""
    link: str = ""
    session_pid: int = 0       # kind == session; read by an older mac.py on the other end
    session = None             # the one of this row, for a click; not annotated, like Session.clients


@dataclass
class Office:
    sessions: list = field(default_factory=list)
    items: list = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    status_age: float = 0.0    # seconds since status.json was last written
    now: float = 0.0
    sys_cpu: float = 0.0       # whole machine, %
    cpu_hist: tuple = ()       # its last samples, oldest first (one per RES_EVERY s, since this app started)
    mem_used: int = 0
    mem_total: int = 0
    self_cpu: float = 0.0      # this app
    self_rss: int = 0
    bot_unread: bool = False # coordinator row: a note for the bot is waiting (status only, no text)
    pins: list = field(default_factory=list)       # places given to sessions, set by the window (pins.py)
    pending_ok: bool = True    # pending.json was read and parsed (False: missing / half-written)


def _json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def _alive(pid):
    return pid > 0 and os.path.exists(f"/proc/{pid}")


CLK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


def _short(v, n=200):
    return " ".join(str(v).split())[:n] if v else ""


def _tree(pid):
    """pid + all descendants, via /proc/<p>/task/<t>/children (no full /proc scan)."""
    out, todo = [], [pid]
    while todo and len(out) < 500:
        p = todo.pop()
        out.append(p)
        try:
            tasks = os.listdir(f"/proc/{p}/task")
        except OSError:
            continue
        for t in tasks:
            try:
                with open(f"/proc/{p}/task/{t}/children") as f:
                    todo.extend(int(c) for c in f.read().split())
            except (OSError, ValueError):
                continue
    return out


def _meminfo():
    m = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                if k in ("MemTotal", "MemAvailable"):
                    m[k] = int(v.split()[0]) * 1024
    except (OSError, ValueError):
        pass
    total = m.get("MemTotal", 0)
    return total, total - m.get("MemAvailable", total)


def hud_file(cwd, sid):
    transcript = os.path.expanduser(f"~/.claude/projects/{re.sub(r'[^A-Za-z0-9]', '-', cwd)}/{sid}.jsonl")
    return os.path.join(HUD, hashlib.sha256(transcript.encode()).hexdigest() + ".json")


def remote_sessions(now, fresh=60):
    """Sessions other machines reported less than `fresh` seconds ago."""
    known, out = set(Session.__dataclass_fields__), []
    for path in sorted(glob.glob(os.path.join(REMOTE, "*.json"))):
        d = _json(path)
        if not isinstance(d, dict) or now - float(d.get("updated") or 0) > fresh:
            continue
        for r in d.get("sessions") or []:
            s = Session(**{k: v for k, v in r.items() if k in known})
            s.cpu_hist = tuple(s.cpu_hist)
            out.append(s)
    return out


def waiting(sessions):
    """The inbox rows of those that wait on you."""
    rows = []
    for s in sessions:
        if s.state == "waiting":
            rows.append(Item(id=f"session-{s.sid or s.pid}", kind="session", who=s.name,
                             what="needs approval" if s.why == "approval" else "asked you a question",
                             since=str(s.since), session_pid=s.pid))
            rows[-1].session = s
    return rows


def pending():
    """The rows of pending.json, and whether it could be read."""
    pj = _json(PENDING)
    try:
        rows = [Item(id=str(it.get("id", "")), kind=str(it.get("kind", "")), who=str(it.get("who", "")), what=str(it.get("what", "")),
                     since=str(it.get("since", "")), link=str(it.get("link") or "")) for it in (pj or {}).get("items") or []]
    except (TypeError, AttributeError):             # not what README describes
        return [], False
    return rows, isinstance(pj, dict)


class Reader:
    """Keeps a little memory between polls (hud token counters, first-seen-waiting)."""

    def __init__(self):
        self._tokens = {}       # sid -> (usage signature, when it last changed)
        self._wait_seen = {}    # sid -> first poll that saw it waiting without a timestamp
        self._ticks = {}        # pid -> (cpu ticks of its tree, monotonic time)
        self._sys = None        # (busy, total) jiffies
        self._res_at = 0.0      # CPU/RAM sampled every RES_EVERY s, reused in between
        self._res = {}
        self._hist = collections.deque(maxlen=HIST)     # machine CPU, one value per sample
        self._phist = {}        # pid -> deque of that session's CPU

    def read(self, now=None):
        now = now or time.time()
        st = _json(STATUS) or {}
        off = Office(now=now, usage=st.get("usage") or {},
                     status_age=now - float(st.get("updated") or 0))
        snap_t = float(st.get("updated") or 0)
        for s in st.get("sessions") or []:
            if str(s.get("name", "")).upper() == COORDINATOR:
                off.bot_unread = bool(s.get("bot_unread"))
            try:
                pid = int(s.get("pid") or 0)
            except ValueError:
                pid = 0
            if s.get("host") or not _alive(pid):         # host: read live from remote/ below
                continue
            off.sessions.append(self._session(s, pid, snap_t, now))
        off.sessions.sort(key=lambda x: (x.name.upper() != COORDINATOR, x.name.lower()))   # coordinator first
        mono = time.monotonic()
        if mono - self._res_at >= RES_EVERY or any(s.pid not in self._res for s in off.sessions):
            self._res_at = mono
            self._res = {s.pid: self._usage(s.pid, mono) for s in off.sessions}
            self._res["self"] = self._usage(os.getpid(), mono, tree=False)
            self._res["sys"] = (self._sys_cpu(), _meminfo())
            self._hist.append(self._res["sys"][0])
            self._phist = {s.pid: self._phist.get(s.pid) or collections.deque(maxlen=HIST_SESSION)
                           for s in off.sessions}
            for s in off.sessions:
                self._phist[s.pid].append(self._res[s.pid][0])
        for s in off.sessions:
            s.cpu, s.rss = self._res.get(s.pid, (0.0, 0))
            s.cpu_hist = tuple(self._phist.get(s.pid, ()))
        off.cpu_hist = tuple(self._hist)
        off.self_cpu, off.self_rss = self._res["self"]
        off.sys_cpu, (off.mem_total, off.mem_used) = self._res["sys"]

        off.sessions += remote_sessions(now)
        off.items = waiting(off.sessions)           # these first: mac.py counts on it
        more, off.pending_ok = pending()
        off.items += more
        return off

    def _session(self, s, pid, snap_t, now):
        sid = s.get("sid", "")
        name = s.get("name") or sid[:8]
        bell = os.path.join(TABS, f"{pid}.bell")
        turn_end = max(_mtime(os.path.join(TABS, f"{pid}.notified")), float(s.get("end_ts") or 0))
        human = float(s.get("human_ts") or 0)

        # context % : hud snapshot is seconds-fresh; status.json is up to a minute old
        context = int(s.get("context") or 0) if str(s.get("context", "")).isdigit() else 0
        hud = _json(hud_file(s.get("cwd", ""), sid)) or {}
        if hud and now - hud.get("saved_at", 0) / 1000 < 300:
            context = int(hud.get("used_percentage") or context)
            sig = json.dumps(hud.get("current_usage"), sort_keys=True)
            prev = self._tokens.get(sid)
            if prev is None:
                self._tokens[sid] = (sig, 0.0)
            elif prev[0] != sig:
                self._tokens[sid] = (sig, now)
        moved = self._tokens.get(sid, ("", 0.0))[1]

        state, why, since = s.get("status") or "idle", "", 0.0
        if os.path.exists(bell) or state == "waiting":
            state, why = "waiting", "approval"
            since = _mtime(bell) or self._wait_seen.setdefault(sid, now)
        elif s.get("asks_you"):
            state, why, since = "waiting", "question", turn_end or now
        else:
            self._wait_seen.pop(sid, None)
            if state == "busy" and turn_end > max(snap_t, human):
                state = "idle"                       # turn ended after the last snapshot
            elif state == "idle" and moved > turn_end and now - moved < BUSY_HINT:
                state = "busy"                       # new tokens since the last turn end
            if state == "idle":
                since = max(turn_end, human)
        def num(k):
            try:
                return float(s.get(k) or 0)
            except (TypeError, ValueError):
                return 0.0
        return Session(name=name, pid=pid, sid=sid, state=state, why=why, since=since,
                       context=max(0, min(100, context)), cwd=s.get("cwd", ""), turn_end=turn_end,
                       last_ask=_short(s.get("last_ask")), last_reply=_short(s.get("last_reply")),
                       doing=_short(s.get("doing")) if state != "idle" else "", doing_ts=num("doing_ts"),
                       todo=_short(s.get("todo")), todo_done=int(num("todo_done")),
                       todo_total=int(num("todo_total")))

    def _usage(self, pid, mono, tree=True):
        pids = _tree(pid) if tree else [pid]
        ticks = rss = 0
        for p in pids:
            try:
                with open(f"/proc/{p}/stat") as f:
                    fields = f.read().rsplit(")", 1)[1].split()
                ticks += int(fields[11]) + int(fields[12])          # utime + stime
                rss += int(fields[21]) * PAGE                        # rss pages
            except (OSError, IndexError, ValueError):
                continue
        prev = self._ticks.get(pid)
        self._ticks[pid] = (ticks, mono)
        if not prev or mono <= prev[1]:
            return 0.0, rss
        return max(0.0, (ticks - prev[0]) / CLK / (mono - prev[1]) * 100), rss

    def _sys_cpu(self):
        try:
            with open("/proc/stat") as f:
                v = [int(x) for x in f.readline().split()[1:]]
        except (OSError, ValueError):
            return 0.0
        idle, total = v[3] + v[4], sum(v[:8])
        prev, self._sys = self._sys, (total - idle, total)
        if not prev or total <= prev[1]:
            return 0.0
        return (total - idle - prev[0]) / (total - prev[1]) * 100


def dozing(s, now):
    return s.state == "idle" and s.since and now - s.since > DOZE_AFTER
