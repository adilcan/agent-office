#!/usr/bin/env python3
"""Agent Office on macOS: the sessions on this Mac, plus those of a Linux machine when one is named.

The status writer and the coordinator (supervisor/) stay on the Linux machine. This only looks:
  remote   one ssh connection runs that machine's own office.model.Reader and streams what it
           reads, a JSON line every 2 s. The same connection carries this Mac's sessions the other
           way, into <state>/remote/mac.json there: that office draws them, claude-watch tells
           the coordinator about them. Nothing else is written there.
  local    ~/.claude/sessions/*.json, the Claude app's own session list (it ends the process of
           an idle session; those stay here, resting, until archived in the app), the claude-hud context cache, `ps`, and the tail of the
           transcripts (parsed by supervisor/bin/claude-watch's own functions).

Click:  remote session -> the same session in the Claude app;  local -> its iTerm2 tab,
        or the Claude app when it runs there. In tmux, with Ghostty installed: a new Ghostty
        window attached to it, unless iTerm2 shows it through its own tmux mode (tmux -CC).
Env:    AGENT_OFFICE_HOST (ssh host with key login; unset: this Mac only), AGENT_OFFICE_REMOTE_DIR
        (the checkout over there, default "~/agent-office"). macos/install.sh sets both.
        AGENT_OFFICE_BOT: the name under the cloud, 8 letters at most (default "your bot");
        AGENT_OFFICE_BOT_APP: the app a click on it opens (default "ChatGPT").
Needs:  brew install gtk4 pygobject3 py3cairo font-dejavu
"""
import atexit
import collections
import ctypes
import ctypes.util
import dataclasses
import fcntl
import glob
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.expanduser("~/Library/Caches/agent-office")
os.makedirs(CACHE, mode=0o700, exist_ok=True)
os.environ["XDG_RUNTIME_DIR"] = os.path.dirname(CACHE)      # snapshots hold session texts: not in /tmp
sys.path.insert(0, HERE)

import app  # noqa: E402
from office import model  # noqa: E402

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

ITERM = """
on run argv
  tell application id "com.googlecode.iterm2"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if tty of s is (item 1 of argv) then
            select w
            select t
            select s
            activate
            return "ok"
          end if
        end repeat
      end repeat
    end repeat
  end tell
  return "missing"
end run
"""

# Typed into the window's own shell: a window opened with a command waits for a key after it ends.
# No "activate": Ghostty comes to the front by itself once the window is there; before that, its last
# window would come up, wherever that is.
GHOSTTY = """
on run argv
  tell application id "com.mitchellh.ghostty" to new window with configuration {initial input:item 1 of argv}
end run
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
    """Keeps the ssh stream open; self.last = (received at, dict)."""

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
    """Both sources as one Office. With a remote machine, usage and CPU/RAM in the header are its own."""

    def __init__(self):
        self.local = Local()
        self.remote = Remote(self.local) if HOST else None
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


def dock_icon(path):
    """The process is Homebrew's Python, so the Dock would show Python's icon."""
    objc = ctypes.CDLL(ctypes.util.find_library("objc"))
    objc.objc_getClass.restype = objc.sel_registerName.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = objc.sel_registerName.argtypes = [ctypes.c_char_p]

    def send(obj, sel, *args):
        f = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                             *[type(a) for a in args])(("objc_msgSend", objc))
        return f(obj, objc.sel_registerName(sel), *args)
    s = send(objc.objc_getClass(b"NSString"), b"stringWithUTF8String:", ctypes.c_char_p(path.encode()))
    img = send(send(objc.objc_getClass(b"NSImage"), b"alloc"), b"initWithContentsOfFile:", ctypes.c_void_p(s))
    if img:
        send(send(objc.objc_getClass(b"NSApplication"), b"sharedApplication"), b"setApplicationIconImage:",
             ctypes.c_void_p(img))


COMPACT = f"Compact works in the office on {HOST} only." if HOST else "Compact needs the coordinator (supervisor/)."


class NoCompact:
    """Compact needs the coordinator's machine; here the button only says so."""

    def __init__(self, win):
        self.st, self.win = {}, win

    def click(self, s):
        self.win.say(COMPACT)

    def poll(self):
        return False


class Window(app.OfficeWindow):
    def __init__(self, a):
        super().__init__(a)
        self.compact = NoCompact(self)
        self.attached = ("", 0.0)                   # the last session a click attached to, and when
        self.ghostty = subprocess.run(["/usr/bin/open", "-Rb", "com.mitchellh.ghostty"],
                                      capture_output=True).returncode == 0
        app.GLib.unix_signal_add(app.GLib.PRIORITY_DEFAULT, signal.SIGUSR2, self.show_again)
        try:
            dock_icon(os.path.join(HERE, "icon.png"))
        except (OSError, AttributeError) as e:
            print(f"dock icon: {e}", flush=True)

    def show_again(self):
        """A second launch (Dock, Spotlight) brings the window back, also after X put it aside."""
        self.unminimize()
        self.present()
        print("shown again", flush=True)
        return True

    def poll(self):
        super().poll()
        if self.reader.down():
            self.say(f"{HOST}: {self.reader.remote.error}")
        return True

    def on_drag_begin(self, gesture, x, y):
        """Control + click is a right click on a Mac; GTK reports it as a left one."""
        if gesture.get_current_event_state() & app.Gdk.ModifierType.CONTROL_MASK:
            self.drop_drag()
            self.on_right_press(gesture, 1, x, y)
        else:
            super().on_drag_begin(gesture, x, y)

    def open(self, *argv):
        subprocess.Popen(["/usr/bin/open", *argv])

    def focus(self, pid, name, state):
        s = next((s for s in self.off.sessions if s.pid == pid and s.name == name), None)
        if s is None:
            return
        if s.host:
            if s.url:
                self.open(s.url)
            else:
                self.say(f"{name}: Remote Control is off in this session.")
        elif s.app:
            self.open(f"{APP}continue?session={s.app}")
        elif self.attaches(s):
            now, (sid, at) = time.monotonic(), self.attached
            if s.sid != sid or now - at > 1:     # a double click is one window
                self.attached = (s.sid, now)
                threading.Thread(target=self.attach, args=(s,), daemon=True).start()
        else:
            threading.Thread(target=self.iterm, args=(s,), daemon=True).start()

    def attaches(self, s):
        """Whether a click opens a new terminal on its tmux session."""
        return self.ghostty and s.tmux and not s.iterm

    def attach(self, s):
        sock, pane = s.tmux                      # the server too: the new window's shell may know another one
        cmd = f" exec {shlex.join([TMUX, '-S', sock, 'attach-session', '-t', pane])}\n"
        try:
            r = subprocess.run(["/usr/bin/osascript", "-e", GHOSTTY, cmd], capture_output=True, text=True, timeout=60)
            msg = r.stderr.strip()[-120:] if r.returncode else ""
        except (OSError, subprocess.SubprocessError) as e:
            msg = str(e)[:120]
        if msg:
            app.GLib.idle_add(lambda: self.say(f"{s.name}: {msg}") and False)

    def iterm(self, s):
        try:
            tty = subprocess.run(["/bin/ps", "-o", "tty=", "-p", str(s.pid)], capture_output=True, text=True).stdout.strip()
            r = subprocess.run(["/usr/bin/osascript", "-e", ITERM, f"/dev/{tty}"], capture_output=True, text=True, timeout=60)
            msg = "" if r.stdout.strip() == "ok" else r.stderr.strip()[-120:] or "no iTerm2 tab found"
        except (OSError, subprocess.SubprocessError) as e:
            msg = str(e)[:120]
        if msg:
            app.GLib.idle_add(lambda: self.say(f"{s.name}: {msg}") and False)

    def open_bot(self):
        name = app.render.BOT_APP
        if subprocess.run(["/usr/bin/open", "-a", name], capture_output=True).returncode == 0:
            return
        if name == "ChatGPT":                                   # not installed: its web page
            self.open("https://chatgpt.com/")
        else:
            self.say(f"{name}: no such app")

    def on_tooltip(self, area, x, y, keyboard, tip):
        kind, s = self.hit(x, y)
        if kind == "session":
            lines = [f"{s.name}  ·  {s.host or 'this Mac'}  ·  {f'pid {s.pid}' if s.pid > 0 else 'resting in the Claude app'}"]
            if not self.private:
                lines += [f"{k}: {v}" for k, v in (("doing", s.doing), ("last reply", s.last_reply),
                                                   ("you asked", s.last_ask)) if v]
            if s.clients:
                lines.append(f"tmux: attached in {s.clients} terminal{'s' if s.clients > 1 else ''}")
            lines.append("click: open it in the Claude app" if s.host else
                         "click: open it in the Claude app" if s.app else
                         "click: attach in a new Ghostty window" if self.attaches(s) else
                         "click: bring its iTerm2 tab to front")
            if not app.render.is_coord(s):
                lines[-1] += "  ·  drag: move and pin it"
            tip.set_text("\n".join(lines))
        elif kind in ("compact", "compact-off"):
            tip.set_text(COMPACT)
        else:
            return super().on_tooltip(area, x, y, keyboard, tip)
        return True


if __name__ == "__main__":
    lock = open(os.path.join(CACHE, "lock"), "a+")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:                              # already running: ask it to show its window
        lock.seek(0)
        os.kill(int(lock.read()), signal.SIGUSR2)
        sys.exit(0)
    lock.truncate(0)
    lock.write(str(os.getpid()))
    lock.flush()
    if not app.DEMO:
        app.Reader, app.OfficeWindow = Reader, Window
    sys.exit(app.App().run(sys.argv[:1]))
