"""The sessions of a Mac, for its window (mac.py) and the terminal app (tui.py): found on the machine itself,
plus those of a Linux machine when AGENT_OFFICE_HOST names one. How: see mac.py. No GTK in here.
Import it before anything else of the office: it moves XDG_RUNTIME_DIR."""
import atexit
import collections
import dataclasses
import glob
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import zlib

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.expanduser("~/Library/Caches/agent-office")
os.makedirs(CACHE, mode=0o700, exist_ok=True)
os.environ["XDG_RUNTIME_DIR"] = os.path.dirname(CACHE)      # snapshots hold session texts: not in /tmp

from . import model  # noqa: E402

HOST = os.environ.get("AGENT_OFFICE_HOST", "")
REMOTE_DIR = os.environ.get("AGENT_OFFICE_REMOTE_DIR", "~/agent-office")
EVERY = 2
GONE_AFTER = 45               # no data this long: its sessions leave the office instead of freezing in it
WEB, APP = "https://claude.ai/code/", "claude://code/"       # + the session's Remote Control id
LABEL = "mac"

DESKTOP = os.path.expanduser("~/Library/Application Support/Claude/claude-code-sessions/*/*/local_*.json")

REMOTE = """
import dataclasses, glob, json, os, sys, threading, time
sys.path.insert(0, os.path.expanduser(sys.argv[1]))
from office.model import Reader, STATE
def take():
    path = os.path.join(STATE, "remote", os.path.basename(sys.argv[2]) + ".json")
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    for line in sys.stdin:
        json.loads(line)
        with open(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(line)
        os.replace(path + ".tmp", path)
threading.Thread(target=take, daemon=True).start()
r = Reader()
while True:
    d = dataclasses.asdict(r.read())
    away = {s["pid"] for s in d["sessions"] if s["host"]}
    d["sessions"] = [s for s in d["sessions"] if not s["host"]]
    d["items"] = [i for i in d["items"] if i["session_pid"] not in away]
    d["cpu_hist"] = [round(x, 1) for x in d["cpu_hist"]]
    ids = {}
    for p in glob.glob(os.path.expanduser("~/.claude/sessions/*.json")):
        try:
            with open(p) as f:
                s = json.load(f)
            ids[s["sessionId"]] = s.get("bridgeSessionId") or ""
        except (OSError, ValueError, KeyError):
            pass
    d["bridge"] = ids
    print(json.dumps(d), flush=True)
    time.sleep(2)
"""

TMUX = shutil.which("tmux", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")


def load_watch():
    path = os.path.join(HERE, "supervisor", "bin", "claude-watch")
    sys.dont_write_bytecode = True
    loader = importlib.machinery.SourceFileLoader("claude_watch", path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("claude_watch", loader))
    loader.exec_module(mod)
    return mod


def tmux_panes():
    """tty -> ((socket, pane), [is it iTerm2's own tmux mode, for each terminal attached]), from tmux."""
    if not TMUX:
        return {}
    shown, found = collections.defaultdict(list), {}
    try:                                         # -u: else a tmux without a locale garbles the socket's path
        out = subprocess.run([TMUX, "-u", "list-clients", "-F", "client #{session_id} #{client_control_mode}", ";",
                              "list-panes", "-a", "-F",  # a dead pane's tty may belong to another terminal by now
                              "pane #{session_id} #{?pane_dead,,#{pane_tty}} #{pane_id} #{socket_path}"],
                             capture_output=True, text=True, timeout=2).stdout
        for line in out.splitlines():
            kind, sess, rest = line.split(" ", 2)
            if kind == "client":
                shown[sess].append(rest == "1")
            else:
                tty, pane, sock = rest.split(" ", 2)
                found.setdefault(tty, ((sock, pane), set()))[1].add(sess)    # grouped sessions share their panes
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return {tty: (at, [c for sess in ids for c in shown[sess]]) for tty, (at, ids) in found.items()}


class Remote(threading.Thread):
    """Keeps the ssh stream open; self.last = (received at, dict). local: whose sessions to report, or None."""

    def __init__(self, local):
        super().__init__(daemon=True)
        self.last, self.error, self.proc = None, "", None
        self.local, self.sent, self.sent_at = local, None, 0.0
        atexit.register(self.stop)

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def push(self):
        """This Mac's sessions, when something changed and every 20 s as a sign of life."""
        if not self.local:
            return
        rows = [dict(dataclasses.asdict(s), host=LABEL, url=s.web, human_ts=s.human, cpu=round(s.cpu), cpu_hist=[],
                     rss=s.rss >> 24 << 24) for s in self.local.rows]
        if rows != self.sent or time.time() - self.sent_at > 20:
            self.proc.stdin.write(json.dumps({"updated": time.time(), "sessions": rows}) + "\n")
            self.proc.stdin.flush()
            self.sent, self.sent_at = rows, time.time()

    def run(self):
        cmd = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10",
               "-o", "ServerAliveCountMax=2", "-o", "Compression=yes", HOST,
               f"python3 -u -c {shlex.quote(REMOTE)} {shlex.quote(REMOTE_DIR)} {LABEL}"]
        pause = 3
        while True:
            err = ""
            try:
                with open(os.path.join(CACHE, "ssh.log"), "w+") as log:
                    self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                                 stderr=log, text=True)
                    for line in self.proc.stdout:
                        try:
                            self.last = (time.time(), json.loads(line))
                        except ValueError:
                            continue
                        self.error, pause = "", 3
                        self.push()
                    self.proc.wait()
                    log.seek(0)
                    err = (log.read().strip().splitlines() or [""])[-1]
            except OSError as e:
                err = str(e)
            self.error = err[:120] or "connection closed"
            print(f"{HOST}: {self.error}; again in {pause}s", flush=True)
            time.sleep(pause)
            pause = min(60, pause * 2)


class Local(threading.Thread):
    """The sessions of this Mac; self.rows = list of model.Session."""

    def __init__(self):
        super().__init__(daemon=True)
        self.rows, self.watch = [], load_watch()
        self.sys_cpu, self.mem, self.cpu_hist, self._all = 0.0, (0, 0), collections.deque(maxlen=model.HIST), None
        self._seen, self._cpu, self._hist, self._use, self._use_at, self._tty = {}, {}, {}, {}, 0.0, {}

    def run(self):
        while True:
            try:
                self.rows = self.scan()
            except Exception as e:  # one odd file must not end the thread
                print(f"local scan: {e!r}", flush=True)
            time.sleep(EVERY)

    def usage(self, pids):
        """pid -> (cpu %, rss) of each session's process tree, from one `ps`."""
        out = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,rss=,time=,tty="], capture_output=True, text=True,
                             env={"LC_ALL": "C"}, timeout=10).stdout
        kids, proc, self._tty = collections.defaultdict(list), {}, {}
        for line in out.splitlines():
            p, pp, rss, t, tty = line.split()
            sec = 0.0
            for part in re.split("[:-]", t):
                sec = sec * 60 + float(part)
            proc[int(p)] = (int(rss) * 1024, sec)
            kids[int(pp)].append(int(p))
            self._tty[int(p)] = f"/dev/{tty}"
        mono, res = time.monotonic(), {}
        self.machine({p: t for p, (_, t) in proc.items()}, mono)
        for pid in pids:
            todo, rss, now = [pid], 0, {}
            while todo:
                p = todo.pop()
                if p in proc:
                    rss += proc[p][0]
                    now[p] = proc[p][1]
                    todo += kids[p]
            old = self._cpu.get(pid)
            cpu = 0.0
            if old and mono > old[1]:
                cpu = sum(max(0.0, v - old[0].get(p, 0.0)) for p, v in now.items()) / (mono - old[1]) * 100
            self._cpu[pid] = (now, mono)
            self._hist.setdefault(pid, collections.deque(maxlen=model.HIST_SESSION)).append(cpu)
            res[pid] = (cpu, rss)
        for d in (self._cpu, self._hist):
            for pid in set(d) - set(pids):
                del d[pid]
        return res

    def machine(self, secs, mono):
        """CPU and memory of the whole Mac, for the header when there is no remote machine."""
        if HOST:
            return
        old, self._all = self._all, (secs, mono)
        if old:
            used = sum(max(0.0, t - old[0].get(p, 0.0)) for p, t in secs.items())
            self.sys_cpu = min(100.0, used / (mono - old[1]) / (os.cpu_count() or 1) * 100)
            self.cpu_hist.append(self.sys_cpu)
        out = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=10).stdout
        free = sum(int(n) for n in re.findall(r"Pages (?:free|inactive|speculative):\s+(\d+)", out)) * model.PAGE
        total = os.sysconf("SC_PHYS_PAGES") * model.PAGE
        self.mem = (total, total - free)

    def texts(self, path, status):
        """Turn times and activity fields; the transcript is parsed again only after it changed."""
        key = (os.stat(path).st_mtime_ns, status)
        if self._seen.get(path, (None,))[0] != key:
            W = self.watch
            ents = W.tail_entries(path, 1_000_000)
            human, last_human, end, text = W.last_turn(ents)
            asks = bool(status == "idle" and end and last_human and human < end and W.asks_user(text))
            self._seen[path] = (key, (human, end, asks, W.activity(ents, status, end, text, asks)))
        return self._seen[path][1]

    def parked(self, live):
        """Sessions of the Claude app that have no process right now; archived ones are left out."""
        rows = []
        for p in glob.glob(DESKTOP):
            r = model._json(p)
            if not r or r.get("isArchived") or {r.get("sessionId"), r.get("cliSessionId")} & live:
                continue
            sid = r.get("cliSessionId") or r["sessionId"]
            path = self.watch.transcript(sid)
            human, end, asks, act = self.texts(path, "idle") if path else (0.0, 0.0, False, {})
            asks = asks and time.time() - end < 86400        # an old question is not waiting any more
            last = max(human, end) or float(r.get("lastActivityAt") or 0) / 1000
            s = model.Session(name=f"{LABEL} · " + (r.get("title") or sid[:8]), pid=-zlib.crc32(sid.encode()), sid=sid,
                              state="waiting" if asks else "idle", why="question" if asks else "",
                              since=end if asks else last, context=int(self.watch.context_pct(path)[0] or 0),
                              cwd=r.get("cwd", ""), turn_end=end, **act)
            ids = r.get("bridgeSessionIds") or []
            s.human, s.app, s.web = human, r["sessionId"], WEB + ids[-1] if ids else ""
            rows.append(s)
        return rows

    def scan(self):
        regs = []
        for p in glob.glob(os.path.expanduser("~/.claude/sessions/*.json")):
            r = model._json(p)
            if not r or r.get("kind") != "interactive":
                continue
            try:
                os.kill(int(r["pid"]), 0)
            except (OSError, KeyError, ValueError):
                continue
            regs.append(r)
        pids = [r["pid"] for r in regs]
        if time.monotonic() - self._use_at >= model.RES_EVERY or set(pids) - set(self._use):
            self._use_at, self._use = time.monotonic(), self.usage(pids)
        panes = tmux_panes()
        rows = []
        for r in regs:
            status = {"shell": "busy"}.get(r.get("status"), r.get("status") or "idle")
            path = self.watch.transcript(r["sessionId"])
            human, end, asks, act = self.texts(path, status) if path else (0.0, 0.0, False, {})
            changed = float(r.get("statusUpdatedAt") or 0) / 1000
            state, why, since = status, "", 0.0
            if status == "waiting":
                why, since = "approval", changed
            elif asks:
                state, why, since = "waiting", "question", end
            elif status == "idle":
                since = max(human, end) or changed
            cpu, rss = self._use.get(r["pid"], (0.0, 0))
            s = model.Session(name=f"{LABEL} · " + (r.get("name") or r["sessionId"][:8]), pid=r["pid"],
                              sid=r["sessionId"], state=state, why=why, since=since,
                              context=int(self.watch.context_pct(path)[0] or 0), cwd=r.get("cwd", ""),
                              turn_end=end, cpu=cpu, rss=rss, cpu_hist=tuple(self._hist.get(r["pid"], ())), **act)
            s.human, s.web = human, WEB + r["bridgeSessionId"] if r.get("bridgeSessionId") else ""
            s.app = (r.get("hostSessionId") or "") if r.get("entrypoint") == "claude-desktop" else ""
            s.tmux, shown = panes.get(self._tty.get(r["pid"]), ((), []))
            s.clients, s.iterm = len(shown), any(shown)
            rows.append(s)
        rows += self.parked({r.get("hostSessionId") for r in regs} | {r["sessionId"] for r in regs})
        return sorted(rows, key=lambda s: s.name.lower())


class Reader:
    """Both sources as one Office. With a remote machine, usage and CPU/RAM in the header are its own.
    report: tell that machine about this Mac's sessions; one of us has to, not two."""

    def __init__(self, report=True):
        self.local = Local()
        self.remote = Remote(self.local if report else None) if HOST else None
        if HOST:
            self.remote.start()
        self.local.start()

    def down(self):
        if not HOST:
            return False
        last = self.remote.last
        return bool(self.remote.error) and (not last or time.time() - last[0] > 10)

    def read(self, now=None):
        now = now or time.time()
        off = model.Office(now=now, pending_ok=not HOST)
        if not HOST:
            off.usage = model._json(os.path.join(model.STATE, "usage.json")) or {}   # claude-hud can write it
            off.sys_cpu, off.cpu_hist = self.local.sys_cpu, tuple(self.local.cpu_hist)
            off.mem_total, off.mem_used = self.local.mem
        elif self.remote.last:
            at, d = self.remote.last
            d, bridge = dict(d), d.get("bridge") or {}
            d.pop("bridge", None)
            rows, items = d.pop("sessions"), d.pop("items")
            known = set(model.Office.__dataclass_fields__)
            off = model.Office(**{k: v for k, v in d.items() if k in known})
            off.now, off.status_age = now, off.status_age + now - at
            off.cpu_hist = tuple(off.cpu_hist)
            if now - at < GONE_AFTER:
                for r in rows:
                    s = model.Session(**r)
                    s.host, s.app = HOST, ""
                    s.url = APP + bridge[s.sid] if bridge.get(s.sid) else ""
                    off.sessions.append(s)
                off.items = [model.Item(**i) for i in items]
            else:
                off.pending_ok = False
        for s in self.local.rows:
            off.sessions.append(s)
            if s.state == "waiting":
                off.items.append(model.Item(id=f"session-mac-{s.pid}", kind="session", who=s.name,
                                            what="needs approval" if s.why == "approval" else "asked you a question",
                                            since=str(s.since), session_pid=s.pid))
        return off
