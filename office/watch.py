#!/usr/bin/python3 -I
"""supervisor/bin/claude-watch on a Mac. Its rules stand as they are: which events there are, after how long, each
one once. Replaced is only what it has from Linux: how it finds the sessions, and how it wakes the Supervisor.

  claude-watch status        who works, who is idle, who waits for the user and for what
  claude-watch new           starts a session for every file new/NAME.md: the folder in the first line, then the task
  claude-watch later         wakes the Supervisor in 10 minutes, for a push it held back
  claude-watch inbox         the Slack messages and mails that wait for the user, and how the check for them is set
  claude-watch done ID...    takes them off that list
  claude-watch cost          what the check used, today and in 7 days
  claude-watch reopen        opens the sessions again that ran before a restart of the Mac or of tmux
  claude-watch saved REQ     the session of a compact request has saved its notes;  failed REQ WHY: it has not
  claude-watch wait, guard, statusline   Claude Code calls them for the Supervisor's session, nothing to call by hand
  claude-watch human, events, scan   as on Linux

The office takes from here what it needs to find the sessions of a Mac."""
import contextlib
import fcntl
import functools
import glob
import importlib.machinery
import importlib.util
import json
import os
import plistlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.dont_write_bytecode = True
if HERE not in sys.path:                # run as a script
    sys.path.insert(0, HERE)

from office.tmux import TMUX, tmux_panes  # noqa: E402


def load(name):
    """A script of supervisor/bin as a module, with its files where the office looks for them."""
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), os.path.join(HERE, "supervisor", "bin", name))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    usual, state = mod.STATE, os.environ.get("AGENT_OFFICE_STATE")
    for k, v in list(vars(mod).items()):
        if state and isinstance(v, str) and v.startswith(usual):
            setattr(mod, k, state + v[len(usual):])
    return mod


W = load("claude-watch")
W.PINNED = W.MEMORY_IDX = ""            # no tabs to restore here, and no notes that all sessions share
W.PLAYER = ["/usr/bin/afplay"]

EVERY = 20                              # seconds between two scans, as the timer on Linux has it
ARRIVES_S = 60                          # what woke the Supervisor is in its transcript by then, or never got there
STARTS_S = 10                           # a new session is there by then, or asks something first
PUSH_S = 600                            # between two push notifications
MOST = 8000                             # characters for one wake: Claude Code cuts a hook's output at 10,000
QUIET = os.path.join(W.HOME, ".config", "claude-supervisor", "quiet.json")
LATER = os.path.join(W.STATE, "later.json")
HANDED = os.path.join(W.STATE, "handed.json")           # the events of the last wake, until they have arrived
SEEN = W.SEEN
# All that the Supervisor can use, see guard(): of the tools, of its shell, and of the MCP servers those that do not run on this Mac
TOOLS = ("Bash", "Read", "Grep", "Glob", "Write", "Edit", "ListAgents", "SendMessage", "PushNotification", "ToolSearch",
         "AskUserQuestion", "WebFetch", "WebSearch")
ORDER = re.compile(r"""\./claude-watch( +(status|new|later|inbox|done|cost|reopen|saved|failed|human|events)"""
                   r"""( +([\w@+:,./-]|"[^"$`\\\n]*"|'[^'\n]*')+)*)?\s*""")
CONNECTORS = "mcp__claude_ai_"
UNSEEN = ("draftId", "draft_id", "htmlBody", "replyAll", "includeSignature", "attachments", "file_ids")     # see guard()
WHERE, PANES = {}, {}                   # pid -> where it runs, and its place in tmux, from the last look
WINDOWS = ("five_hour", "seven_day")    # of the plan
AUTO = 400_000                          # where Claude Code compacts by itself, on a model with a window of a million
W.OPEN = os.path.join(W.STATE, "sessions.json")          # for office/reopen.py
OTHERS = ("USAGE", "PENDING", "REQS", "INBOX", "CHECKS", "OPEN")       # in W: what a look can do without
LAST = [""]                             # the file that was read last
FULL = {}                               # transcript -> (its state, how full the context is)


# ---------------------------------------------------------------- whatever stands in a file, the rest goes on
def again(f):
    """For what reads files of OTHERS. When it breaks off, it is done once more as if none of them were there, and the user is told."""
    @functools.wraps(f)
    def g(*a, **k):
        try:
            return f(*a, **k)
        except Exception as e:
            file, why = str(getattr(e, "filename", None) or LAST[0]), repr(e)
        was = {n: getattr(W, n) for n in OTHERS}
        with tempfile.TemporaryDirectory() as empty:
            vars(W).update({n: os.path.join(empty, n) for n in OTHERS})
            try:
                result = f(*a, **k)
            finally:
                vars(W).update(was)
        if file.startswith(tuple(was.values())):
            not_right(file, why)
        return result
    return g


def not_right(file, why, entry=""):
    event("not_right", f"not_right:{file}:{entry}", file=file, why=why[:900])


def kept(path, use, default):
    """What `use` makes of a file that the user keeps, else the default, and they are told."""
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return use(json.load(f))
    except Exception as e:
        not_right(path, repr(e), repr(e))
    return default


def due_ones(rows):
    """Of the scheduled checks those that can come due: each is tried for every hour of a day, and the user is told of the others."""
    good = []
    for c in rows:
        try:
            c["session"].lower()
            if not any([W.check_slot(c, time.struct_time((2026, 1, 1, h, 0, 0, 3, 1, 0))) for h in range(24)]):
                raise ValueError("never comes due")
            good.append(c)
        except Exception as e:
            entry = json.dumps(c, ensure_ascii=False)
            not_right(W.CHECKS, f'{entry[:150]}: {e!r}; hours are like "8-22" or [9, 14]', entry)
    return good


class Unreadable(ValueError):
    pass


def strict(path, default, fits):
    """For a file that is changed and written back and that nothing makes anew: it is empty only when there is none."""
    LAST[0] = path
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if fits(d):
            return d
        why = "it has another form"
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        why = e
    raise Unreadable(f"{path} cannot be read, so nothing in it is changed: {why}")


def read(path, default, plain=W.load):
    LAST[0] = path
    if path == W.PENDING:
        return strict(path, default, lambda d: isinstance(d, dict) and isinstance(d.get("items", []), list) and
                      all(isinstance(i, dict) for i in d.get("items", [])))
    return kept(path, due_ones, default) if path == W.CHECKS else plain(path, default)


def save(path, data, plain=W.save):
    """A transcript can have half an emoji in it, which no file takes."""
    plain(path, json.loads(json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")))


def calm(f, otherwise):
    """For what is read out of the files of one session."""
    @functools.wraps(f)
    def g(*a):
        try:
            return f(*a)
        except Exception:
            return otherwise
    return g


def tail(*a, plain=W.tail_entries):
    """A message of another session has isMeta, like the notes of Claude Code itself, and W.last_turn skips those: its question
    to that session would be one to the user."""
    found = plain(*a)
    for d in filter(calm(lambda d: d["origin"]["kind"] == "peer", False), found):
        d["isMeta"] = False
    return found


W.load, W.save, W.transcript, W.tail_entries = read, save, calm(W.transcript, None), calm(tail, [])
W.last_turn, W.activity = calm(W.last_turn, (0.0, False, 0.0, "")), calm(W.activity, {})
W.remote_rows = lambda *a: []           # other machines report to a Linux office only


# ---------------------------------------------------------------- the sessions
FIELDS = {"pid": int, **dict.fromkeys(("sessionId", "name", "cwd", "status", "waitingFor"), str),
          **dict.fromkeys(("startedAt", "statusUpdatedAt"), lambda ms: when(ms / 1000) and ms)}


def sessions():
    """What Claude Code itself keeps about its running sessions."""
    rows = []
    for p in glob.glob(os.path.join(W.HOME, ".claude", "sessions", "*.json")):
        try:
            r = W.load(p, {})
            r.update({k: f(r[k]) for k, f in FIELDS.items() if r.get(k) is not None})
            if r["kind"] != "interactive" or (r.get("startedAt") or 1e15) / 1000 < booted()[1]:
                continue                # from before a restart: its pid is another program's by now
            os.kill(r["pid"], 0)
            if r["sessionId"]:
                rows.append(r)
        except Exception:               # it has ended, or the file is odd
            continue
    return rows


@functools.lru_cache(None)
def booted():
    """This run of the Mac: its id, and since when (that moves when the clock is set)."""
    out = subprocess.run(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid", "kern.boottime"], capture_output=True, text=True, timeout=10).stdout
    return out.split()[0], int(re.search(r"sec = (\d+)", out)[1])


def agents():
    regs, procs, panes = sessions(), {}, tmux_panes()
    out = subprocess.run(["/bin/ps", "-axo", "pid=,ppid=,tty="], capture_output=True, text=True, timeout=10).stdout
    for line in out.splitlines():
        pid, parent, tty = line.split(None, 2)
        procs[int(pid)] = int(parent), "/dev/" + tty.strip()
    ours, found = {r["pid"] for r in regs}, []
    WHERE.clear()
    PANES.clear()
    for r in regs:
        parent, tty = procs.get(r["pid"], (0, ""))
        while parent > 1 and parent not in ours:
            parent = procs.get(parent, (0, ""))[0]
        if parent > 1:                  # started by another session, not by the user
            continue
        pane = PANES[r["pid"]] = panes.get(tty, (None,))[0]
        WHERE[r["pid"]] = "tmux" if pane else "Claude app" if r.get("entrypoint") == "claude-desktop" else "terminal"
        r["name"] = r.get("name") or r["sessionId"][:8]
        if r.get("status") == "shell":  # its turn is over, a command of it runs on
            r.update(status="idle", waitingFor="a background command")
        elif r.get("status") == "waiting":
            kind = r.get("waitingFor") or "prompt"
            if kind in ("input needed", "dialog open"):         # a question; the others want a permission
                r["patience"] = W.WAIT_MIN
            r["waitingFor"] = ": ".join(filter(None, (kind, pane and dialog(*pane[:2]) or open_call(r["sessionId"]))))
        found.append(r)
    return found


W.agents, W.where = agents, lambda pid: WHERE.get(pid, "other")


def dialog(sock, pane):
    """What a session asks, from its screen: that is where it says it for certain. Its transcript often gets the call that
    wants a permission only after the answer, and never one of a subagent."""
    try:
        lines = subprocess.run([TMUX, "-u", "-S", sock, "capture-pane", "-p", "-t", pane], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=2).stdout.splitlines()
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    first = max((i for i, s in enumerate(lines) if re.match(r"\s*(❯\s*)?1\. ", s)), default=0)     # of its answers
    top = max((i for i, s in enumerate(lines[:first]) if re.match("[─▔]{20}", s)), default=-1)
    said = [s.strip() for s in lines[top + 1:first] if s.strip() and not re.match(r"\s*[─╌]{20}", s)]
    return one_line(" · ".join(said if top >= 0 else said[-1:]))        # the top is not in sight: a long diff, then the question


def open_call(sid):
    """The first tool call without a result."""
    calls = {}
    for d in W.tail_entries(W.transcript(sid) or "", 1_000_000):
        for c in (d.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                calls[c.get("id")] = c
            elif isinstance(c, dict) and c.get("type") == "tool_result":
                calls.pop(c.get("tool_use_id"), None)
        if (d.get("origin") or {}).get("kind") == "human":
            calls.clear()
    if not calls:
        return ""
    c = next(iter(calls.values()))
    arg = c.get("input") or {}
    if isinstance(arg.get("questions"), list):
        return one_line(" · ".join(str(q.get("question")) for q in arg["questions"]))
    label, cmd = W._tool_label(c), arg.get("command")
    return one_line(label if not cmd or label.endswith(cmd) else f"{label} · {cmd}")


open_call = calm(open_call, "")


def one_line(text, limit=300):
    """W._clean for a command: with its * and >, and a long path in it is no secret."""
    text = " ".join(text.split())
    for rx, rep in W._MASKS[:-1] + [(re.compile(r"(?<![\w+/.~-])[A-Za-z0-9+_][A-Za-z0-9+/_\-]{31,}={0,2}"), "•••")]:
        text = rx.sub(rep, text)
    return text if len(text) <= limit else text[:limit - 1] + "…"


# ---------------------------------------------------------------- how full a context is, and the plan
def context_pct(path, hud=W.context_pct):
    """In % of the size at which Claude Code compacts the session, as its own status line has it. From claude-hud where
    that is in use, else from the last answer in the transcript. None: not known, which is better than a wrong warning."""
    pct, at = hud(path)
    try:
        changed = os.stat(path or "")
    except OSError:
        return pct, at
    if pct is None or at < changed.st_mtime - 300:              # else a cache that nobody writes any more
        if FULL.get(path, (None,))[0] != changed.st_mtime_ns:
            FULL[path] = changed.st_mtime_ns, measure(path)
        pct, at = FULL[path][1], changed.st_mtime
    return pct, at


def measure(path):
    with open(path, "rb") as f:
        f.seek(max(0, os.fstat(f.fileno()).st_size - 3_000_000))
        lines = f.read().splitlines()
    for line in reversed(lines):
        if b'"usage"' not in line and b'"compact_boundary"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:                                      # cut off by the seek, or being written
            continue
        m = d.get("message") or {}
        if d.get("isSidechain"):                                # a subagent has a context of its own
            continue
        if d.get("subtype") == "compact_boundary":
            return None
        if d.get("type") == "assistant" and m.get("usage"):
            used = sum(m["usage"].get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            if used:                                            # else a message that Claude Code wrote itself
                size = compacts_at(m.get("model") or "", used)
                return size and min(100, 100 * used // size)
    return None


def compacts_at(model, used):
    """code.claude.com/docs/en/model-config: the window of the model, or less, as the user set it. The models that have a
    million only as [1m] are not told apart in a transcript: unknown."""
    m = re.search(r"claude-(fable|opus|sonnet|haiku)-(\d+)(?:-(\d{1,2})(?!\d))?", model)
    if not m or m[0] in ("claude-opus-4-6", "claude-sonnet-4-6"):
        return None
    conf = W.load(os.path.join(W.HOME, ".claude", "settings.json"), {})
    env = {**(conf.get("env") or {}), **os.environ}
    million = (int(m[2]), int(m[3] or 0)) >= {"fable": (0, 0), "opus": (4, 7), "sonnet": (5, 0), "haiku": (5, 5)}[m[1]]
    window = 1_000_000 if million and env.get("CLAUDE_CODE_DISABLE_1M_CONTEXT") not in ("1", "true") else 200_000
    if conf.get("autoCompactEnabled") is False:
        return window
    own = ((conf.get("modelSettings") or {}).get(m[0]) or {}).get("autoCompactWindow")
    for size in (env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW"), own or conf.get("autoCompactWindow"), AUTO):
        n = re.fullmatch(r"(\d+)([kKmM]?)", str(size or ""))
        if n:
            size = int(n[1]) * {"": 1, "k": 1000, "m": 1_000_000}[n[2].lower()]
            break
    return size if used <= size < window else window            # beyond it: this session has more room than that


W.context_pct = calm(context_pct, (None, 0))


@again
def plan(**said):
    """Keeps what Claude Code says about the plan, {window: (used %, when it starts again)}. A window that is over says
    nothing any more: it leaves the file, before somebody is warned of it."""
    with alone("usage.lock"):
        was = W.load(W.USAGE, {})
        now = {**was, **{w: {"used_percentage": pct, "resets_at": utc(at)} for w, (pct, at) in said.items()}}
        now = {k: v for k, v in now.items() if k not in WINDOWS or W.parse_ts((v or {}).get("resets_at")) > time.time()}
        if said:
            now["updated_at"] = utc(time.time())
        if now != was:
            W.save(W.USAGE, now)


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def statusline():
    """The status line of the Supervisor: Claude Code tells the use of the plan here only. It shows the user's own one."""
    raw = sys.stdin.read()
    limits = json.loads(raw).get("rate_limits") or {}
    said = {w: (limits[w]["used_percentage"], limits[w]["resets_at"]) for w in WINDOWS if limits.get(w)}
    if said:
        plan(**said)
    own = (W.load(os.path.join(W.HOME, ".claude", "settings.json"), {}).get("statusLine") or {}).get("command")
    if own:
        with tempfile.TemporaryFile("w+") as f:
            f.write(raw)
            f.seek(0)
            os.dup2(f.fileno(), 0)
        os.execv("/bin/sh", ["/bin/sh", "-c", own])


# ---------------------------------------------------------------- the sound
def nudge(keys, play=W.nudge):
    """The user's own file decides: without one, nothing plays."""
    if os.path.exists(W.NUDGE_SOUND):
        play(keys)


def screen_locked():
    """Also when another user is in front of the screen, or when it cannot be told."""
    try:
        out = subprocess.run(["/usr/sbin/ioreg", "-n", "Root", "-d1", "-a"], capture_output=True, timeout=5).stdout
        me = [u for u in plistlib.loads(out)["IOConsoleUsers"] if u.get("kCGSSessionUserIDKey") == os.getuid()]
        return not me or not me[0].get("kCGSSessionOnConsoleKey") or bool(me[0].get("CGSSessionScreenIsLocked"))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, plistlib.InvalidFileException):
        return True


W.nudge, W.screen_locked = calm(nudge, None), screen_locked


# ---------------------------------------------------------------- looking
@contextlib.contextmanager
def alone(name):
    os.makedirs(W.STATE, mode=0o700, exist_ok=True)
    with open(os.path.join(W.STATE, name), "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def look(claude=None):
    """Its steps do not stop one another. Returns what went wrong; claude: the Supervisor's process, for the waiter."""
    from office import inbox, reopen
    wrong = []
    for step in (scan, lambda: reopen.record(PANES), held, lambda: claude and inbox.begin(claude)):
        try:
            with alone("scan.lock"):
                step()
        except Exception as e:
            wrong.append(repr(e))
    return wrong


@again
def scan():
    """All or nothing: what counts as told is marked in a copy, and that takes effect when the events are in the log."""
    W.SEEN = SEEN + ".new"
    try:
        # Claude Code knows since when a session waits. Seen from here only, a second prompt right after the
        # first would be the same one, and those from before the start would be new.
        seen = W.load(SEEN, {})
        since = seen.setdefault("first_wait", {})
        since.update({r["sessionId"]: r["statusUpdatedAt"] / 1000 for r in sessions()
                      if r.get("status") == "waiting" and r.get("statusUpdatedAt")})
        W.save(W.SEEN, seen)
        plan()
        W.scan()
        os.replace(W.SEEN, SEEN)
    finally:
        W.SEEN = SEEN


def held():
    due = W.load(LATER, 0)
    if due and due <= time.time():
        event("held", f"held:{due}")
        os.remove(LATER)


def write(events):
    with open(W.EVENTS + ".tmp", "w", errors="replace") as f:
        f.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in events)
    os.replace(W.EVENTS + ".tmp", W.EVENTS)


def append(events):
    """Instead of W._append_and_trim: all of them or none, and none twice, for a scan that broke off after this."""
    old = W.read_events()
    known = {e["key"] for e in old}
    new = [{**e, "delivered": False} for e in events if e["key"] not in known]
    if new:
        write((old + new)[-500:])


W._append_and_trim = append


def event(kind, key, **more):
    with W.Lock():
        append([{"type": kind, **more, "ts": time.time(), "time": when(time.time()), "key": key}])


def when(ts):
    t = time.localtime(ts)
    return time.strftime("%H:%M" if t[:3] == time.localtime()[:3] else "%d %b %H:%M", t) if ts else "?"


def pushes():
    """The time, and what the hour and the user's leave say about push notifications."""
    until, q = kept(QUIET, lambda q: (datetime.fromisoformat(q["until"]).timestamp(), q) if q != {} else (0, q), (0, {}))
    hour = time.localtime().tm_hour
    rule = (f"leave until {q['until']}, push only: {q.get('push_only') or 'what is urgent'}" if until > time.time() else
            "quiet hours, push only what is urgent" if hour >= 23 or hour < 8 else "push allowed")
    return f"{time.strftime('%A %Y-%m-%d %H:%M')}, {rule}"


def status():
    wrong = look()
    print(report())
    if wrong:
        print(f"This may be old, the look at the sessions broke off: {'; '.join(wrong)}")


@again
def report():
    from office import reopen
    since, lines = W.load(W.SEEN, {}).get("first_wait", {}), [pushes()]
    for r in W.load(W.STATUS, {}).get("sessions", []):
        if r["name"].lower() == W.SUPERVISOR:
            continue
        if r["status"] == "waiting":
            what = f"WAITS for the user since {when(since.get(r['sid']))}, {r['waitingFor']}"
        elif r.get("asks_you"):
            what = f"WAITS for the user since {when(r['end_ts'])}, question: {r.get('last_reply')}"
        elif r["status"] == "idle":
            peer = re.match("from (.+?): ", r.get("last_ask") or "")        # see W.activity
            what = (f"idle since {when(max(r['human_ts'], r['end_ts']))}, last reply{f', to session {peer[1]}' if peer else ''}: "
                    f"{r.get('last_reply') or '-'}")
        else:
            what = f"works, {r.get('doing') or r.get('last_ask') or '-'}"
        if r["status"] == "idle" and r.get("waitingFor"):
            what += f" ({r['waitingFor']} still runs)"
        full = "" if r["context"] is None else f"context {r['context']} %; "
        lines.append(f"{r['name']}: {what}  [{full}user wrote {when(r['human_ts'])}; {r['where']}; {r.get('cwd')}]")
    items = len(W.load(W.PENDING, {}).get("items", []))
    if items:
        lines.append(f"Slack and mail: {items} wait for the user, see ./claude-watch inbox")
    gone = [e["name"] for e in reopen.lost()]
    if gone:
        lines.append(f"Ran before the last restart, not now: {', '.join(gone)}. ./claude-watch reopen opens them, when the user wants it")
    return "\n".join(lines)


# ---------------------------------------------------------------- waking the Supervisor
def later():
    """For a push that came too soon after the last one: without this it would wait for the next event, maybe for hours."""
    with alone("scan.lock"):
        due = W.load(LATER, 0) or int(time.time()) + PUSH_S
        W.save(LATER, due)
    print(f"A `held` event wakes you at {when(due)}.")


def wait():
    """Claude Code starts this in the background when the Supervisor's session begins, at every prompt and at the end
    of a turn (asyncRewake). It looks every 20 s, without a model. Exit code 2 wakes the session with what is printed.
    Another one starts with that turn, so there is one at any time, also after Esc or an API error."""
    hook, claude, ended = json.load(sys.stdin), os.getppid(), []
    signal.signal(signal.SIGTERM, lambda *a: ended.append(1))   # only between two scans: an event is written in two steps

    def nap(seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until and not ended:
            time.sleep(min(0.5, seconds))
            if os.getppid() != claude:                          # a session that was killed leaves its hooks behind
                ended.append(1)

    os.makedirs(W.STATE, mode=0o700, exist_ok=True)
    with open(os.path.join(W.STATE, "waiter"), "a+") as f:
        while not ended:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                f.seek(0)
                pid, _, of = f.read().partition(" ")
                if of == str(claude):                           # this session's own, from before: /clear, a new turn
                    with contextlib.suppress(OSError):
                        os.kill(int(pid), signal.SIGTERM)
                nap(0.1 if of == str(claude) else 2)            # another Supervisor's: until that one ends
        if ended:                       # before its turn came: the file is another one's
            return
        f.truncate(0)
        f.write(f"{os.getpid()} {claude}")
        f.flush()
        failed = 0
        while not ended:                # only with its session: nothing that goes wrong in a look ends it
            wrong = look(claude)
            failed = failed + 1 if wrong else 0
            with contextlib.suppress(Exception):
                if failed == 3:
                    event("watch_failed", f"watch_failed:{time.strftime('%F')}:{wrong}", why="; ".join(wrong)[:900])
                if hand_over(hook.get("transcript_path") or "", claude):
                    sys.exit(2)
            nap(EVERY)


def hand_over(transcript, claude):
    """Prints the new events. They count as delivered once the session's transcript has them, not before: a wake can
    get lost with its session, or because Claude Code found that there were too many."""
    now = pushes()
    with W.Lock():
        events, last = W.read_events(), W.load(HANDED, None)
        if last:
            got = arrived(last)
            works = any(r["pid"] == claude and r.get("status") not in ("idle", "shell") for r in sessions())
            if not got and last["claude"] == claude and (got is None and works or time.time() - last["at"] < ARRIVES_S):
                return False
            for e in events:
                e["delivered"] = bool(e.get("delivered") or got and e["key"] in last["keys"])
            write(events)
            os.remove(HANDED)
        lines, keys = [f"claude-watch {time.time():.3f}: {now}"], []
        for e in events:
            line = json.dumps({k: v for k, v in e.items() if k != "delivered"}, ensure_ascii=False)
            if len(line) > MOST - 500:
                line = line[:MOST - 500] + " … cut here, ./claude-watch events has all of it"
            if not e.get("delivered") and (not keys or len(line) + sum(map(len, lines)) < MOST):
                lines.append(line)
                keys.append(e["key"])
        if keys:
            size = os.path.getsize(transcript) if os.path.exists(transcript) else 0
            W.save(HANDED, {"id": lines[0].split(":")[0], "at": time.time(), "claude": claude, "keys": keys,
                            "transcript": transcript, "size": size})
            print("\n".join(lines), flush=True)
    return bool(keys)


def arrived(last):
    """Whether the session has read them; None: not yet, they are in its queue while it works."""
    got = False
    try:
        with open(last["transcript"], encoding="utf-8", errors="replace") as f:
            f.seek(last["size"])
            for line in f:
                if last["id"] in line:
                    if json.loads(line).get("type") in ("user", "attachment"):
                        return True
                    got = None
    except (OSError, ValueError):
        pass
    return got


def guard():
    """A hook before every tool call of the Supervisor. It has no way to type into another session or to give one a
    permission, because it can run nothing but claude-watch and write nothing that something else runs."""
    call = json.load(sys.stdin)
    tool, args, no = call["tool_name"], call.get("tool_input") or {}, ""
    if tool == "Bash":
        if not ORDER.fullmatch(args.get("command") or ""):
            no = ("The Supervisor has no shell, only ./claude-watch with one of its commands and plain or quoted words, alone in the "
                  "call. Look things up with Read, Grep and Glob; what needs a shell is for a session.")
    elif tool in ("Write", "Edit"):
        if not may_write(os.path.join(call.get("cwd") or "", args.get("file_path") or "")):
            no = (f"The Supervisor writes notes.md, new/<name>.md and the three settings in {os.path.dirname(QUIET)} only. "
                  "Other files are for a session.")
    elif not tool.startswith(CONNECTORS):
        if tool not in TOOLS:
            no = "The Supervisor does not use this tool. What needs it is for a session."
    # Claude Code asks the user and shows them what is sent. It cannot show what is not in the call.
    elif any(args.get(k) for k in UNSEEN):
        no = f"The user would not see in the permission prompt what goes out. Leave out {', '.join(k for k in UNSEEN if args.get(k))}."
    elif tool.endswith("__reply") and not args.get("to"):
        no = "Say in `to` (and `cc`) who gets it: the user would not see it in the permission prompt."
    if no:
        print(no, file=sys.stderr)
        sys.exit(2)


def may_write(path):
    folder, name = os.path.split(path)
    folder, here = os.path.realpath(folder), os.path.realpath(home())
    return (folder == here and name == "notes.md" or folder == os.path.join(here, "new") and name.endswith(".md") or
            folder == os.path.realpath(os.path.dirname(QUIET)) and name in ("quiet.json", "checks.json", "inbox.json"))


def home():
    """The Supervisor's folder: where the link is that was called."""
    return os.path.dirname(os.path.abspath(sys.argv[0]))


# ---------------------------------------------------------------- the compact button of the office
def supervisor():
    """Whether one runs that answers the button."""
    try:
        with open(os.path.join(W.STATE, "waiter")) as f:
            pid = int(f.read().split()[1])
    except (OSError, ValueError, IndexError):
        return False
    return any(r["pid"] == pid for r in sessions())


def saved(name):
    """The notes are saved. Said by the Supervisor, but what can be seen from here has to agree with it."""
    r = request(name)
    s = next((s for s in agents() if s["sessionId"] == r["sid"]), None)
    if not s:
        answer(name, ok=False, reason="the session has ended")
    elif s["status"] != "idle" or W.last_turn(W.tail_entries(W.transcript(r["sid"]) or ""))[2] < r["ts"]:
        sys.exit("Not yet: it still works, waits for the user, or has not answered since the request. Wait until it is idle.")
    else:
        answer(name, ok=True)


def request(name):
    path = os.path.join(W.REQS, os.path.basename(name))
    r = W.load(path + ".json", None)
    if not r or any(os.path.exists(path + end) for end in (".saved", ".done", ".expired")):
        sys.exit("No such request, or it is over.")
    return dict(r, path=path)


def answer(name, **what):
    W.save(request(name)["path"] + ".saved", {"ts": time.time(), **what})
    print("The office shows it: " + ("the user pastes /compact there" if what["ok"] else what["reason"]))


# ---------------------------------------------------------------- new sessions
def new():
    """Name, folder and task come in a file: no shell and no tmux reads them, whatever they contain. Each is tried once:
    one that does not start is not an order any more when the next one comes."""
    files = sorted(glob.glob(os.path.join(home(), "new", "*.md")))
    for path in files:
        tried = path[:-3] + ".tried"
        os.replace(path, tried)
        try:
            said = start(tried)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            said = f"not started, {e}"
        print(f"{os.path.basename(path)[:-3]}: {said}")
        if os.path.exists(tried):
            print(f"  It will not start later by itself. To try again write new/{os.path.basename(path)} anew; what it said is in {tried}")
    if not files:
        print("nothing to start: no new/NAME.md")


def order(path):
    with open(path, encoding="utf-8") as f:
        folder, _, task = f.read().partition("\n")
    return os.path.splitext(os.path.basename(path))[0], os.path.expanduser(folder.strip()), task.strip()


def start(path):
    name, folder, task = order(path)
    if not os.path.isdir(folder) or not os.path.isabs(folder):
        return f"not started, its first line is no folder: {folder}"
    if not task:
        return "not started, there is no task below the folder"
    if any((r.get("name") or "").lower() == name.lower() for r in sessions()):
        return "not started, a session of that name runs already"
    tmux = tmux_name(name)
    r = subprocess.run([TMUX, "-u", "new-session", "-d", "-P", "-F", "#{pane_pid}", "-s", tmux,
                        "-c", folder.replace("#", "##") + "/", sys.executable, "-I", os.path.realpath(__file__), "run", path],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    if r.returncode:
        return f"not started, tmux says: {r.stderr.strip()}"
    pid, until = int(r.stdout), time.monotonic() + STARTS_S
    while time.monotonic() < until:
        if any(s["pid"] == pid for s in sessions()):
            return f"started in {folder}"
        try:
            os.kill(pid, 0)
        except OSError:
            return "ended at once"
        time.sleep(0.5)
    return (f"opened in {folder}, but it asks something before it starts, in a new folder whether to trust it. "
            f"That is the user's to answer, in the tmux session {tmux}")


def tmux_name(name):
    return re.sub(r"[^\w-]+", "-", name)


def claude_path():
    return shutil.which("claude", path=os.environ.get("PATH", "") + ":" + os.path.expanduser("~/.local/bin:/opt/homebrew/bin"))


def run(path):
    """In the new pane: becomes Claude Code."""
    name, folder, task = order(path)
    claude = claude_path()
    os.chdir(folder)
    os.remove(path)
    os.execv(claude, [claude, f"--name={name}", "--", task])


def main():
    try:
        command()
    except Unreadable as e:
        sys.exit(str(e))


def command():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    ours = {"status": status, "scan": lambda: sys.exit("; ".join(look()) or None), "wait": wait, "guard": guard, "new": new,
            "later": later, "statusline": statusline}
    if cmd in ours:
        ours[cmd]()
    elif cmd == "run":
        run(sys.argv[2])
    elif cmd == "tools":                # for `start`
        print(",".join(TOOLS))
    elif cmd == "reopen":
        from office import reopen
        reopen.reopen()
    elif cmd in ("saved", "failed") and len(sys.argv) > 2:
        saved(sys.argv[2]) if cmd == "saved" else answer(sys.argv[2], ok=False, reason=" ".join(sys.argv[3:]))
    elif cmd in ("inbox", "done", "cost", "check"):
        from office import inbox
        {"inbox": lambda: print(inbox.report()), "done": lambda: inbox.done(sys.argv[2:]), "cost": inbox.cost,
         "check": lambda: inbox.check(int(sys.argv[2]))}[cmd]()
    elif cmd in ("human", "events"):
        W.main()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    from office import watch            # as the other modules have it: once in this process, with its errors and paths
    watch.main()
