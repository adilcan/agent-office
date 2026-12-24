"""The sessions that ran before a restart of the Mac or of tmux, opened again: what supervisor/bin/claude-tabs does for
the tabs of a Linux terminal, in tmux.

The watcher keeps the list. A session that is gone was closed by the user when what it ran in is still there, its tmux
server or, outside tmux, this run of the Mac: it leaves the list. When that is gone too, nobody closed it: it stays
until it is open again, whatever else is opened meanwhile."""
import os
import re
import subprocess
import time

from .tmux import TMUX
from .watch import W, again, alone, booted, claude_path, sessions, strict, tmux_name

CLOSED_S = 60                           # missing for so long: closed, not just started again
KEEP_S = 30 * 86400                     # Claude Code deletes a conversation then
STARTS_S = 15                           # after the one before: what is not there by then asks something first


def known():
    parts = {"sid", "name", "cwd", "tmux", "server", "boot", "seen"}
    return strict(W.OPEN, [], lambda d: isinstance(d, list) and all(isinstance(e, dict) and e.keys() >= parts for e in d))


@again
def record(panes):
    """After a scan; panes: pid -> its place in tmux. The Supervisor is not in the list, its `start` is for that, nor what the Claude app keeps itself."""
    rows = {r["sid"]: r for r in W.load(W.STATUS, {}).get("sessions", [])
            if not r.get("host") and r["where"] != "Claude app" and (r["name"] or "").lower() != W.SUPERVISOR}
    servers, kept, now = {}, [], time.time()
    for sock in {p[0] for p in panes.values() if p}:
        out = subprocess.run([TMUX, "-u", "-S", sock, "list-panes", "-a", "-F", "#{pane_id} #{pid} #{session_name}"],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5).stdout
        servers[sock] = {pane: (int(pid), name) for pane, pid, name in (line.split(" ", 2) for line in out.splitlines())}
    for e in known() + [{"sid": sid} for sid in rows]:
        r = rows.pop(e["sid"], None)
        if r:
            sock, pane = (panes.get(r["pid"]) or ("", ""))[:2]
            place = servers.get(sock, {}).get(pane)
            if not place and e.get("server") and (sock or stands(e)):   # tmux did not answer, it may be ending just now
                place = e["server"], e["tmux"]
            server, tmux = place or (0, "")
            e = {"sid": e["sid"], "name": r["name"], "cwd": r["cwd"], "tmux": tmux, "server": server, "boot": booted()[0], "seen": now}
        elif len(e) == 1 or now - e["seen"] > (CLOSED_S if stands(e) else KEEP_S):
            continue
        kept.append(e)
    W.save(W.OPEN, kept)


def stands(e):
    """Whether what it ran in is still there."""
    if e["boot"] != booted()[0]:
        return False
    try:
        os.kill(e["server"], 0)         # 0, outside tmux: ourselves
    except OSError:
        return False
    return True


def lost():
    return [e for e in known() if not stands(e)]


def running():
    """The ids of the sessions that run, or ask something before they do."""
    out = subprocess.run(["/bin/ps", "-axo", "command="], capture_output=True, text=True, timeout=10).stdout
    return {r["sessionId"] for r in sessions()} | set(re.findall(r" --resume[ =]([0-9a-f-]{36})", out))


def reopen():
    with alone("reopen.lock"):
        there, opened = running(), {}
        todo = [e for e in lost() if e["sid"] not in there]
        for e in todo:
            why = launch(e)
            if why:
                print(f"{e['name']}: not opened, {why}")
            else:
                opened[e["sid"]] = e
        last = time.monotonic()
        while opened:
            time.sleep(1)
            up, there = {r["sessionId"] for r in sessions()}, running()
            late = time.monotonic() - last > STARTS_S
            for sid, e in list(opened.items()):
                if sid in up:
                    last = time.monotonic()
                    print(f"{e['name']}: open in {e['cwd']}, tmux session {e['tmux']}")
                elif sid not in there:
                    print(f"{e['name']}: ended at once")
                elif late:
                    print(f"{e['name']}: asks something first, that is the user's to answer in the tmux session {e['tmux']}")
                else:
                    continue
                del opened[sid]
        if not todo:
            print("Nothing to open: every session from before the last restart runs.")


def launch(e):
    """In its tmux session, or in a new one of that name. Says what was in the way."""
    if not os.path.isdir(e["cwd"]):
        return f"its folder is not there: {e['cwd']}. Once it is, reopen again"
    if not W.transcript(e["sid"]):
        return "its conversation is not there any more"
    e["tmux"] = e["tmux"] or tmux_name(e["name"])
    is_there = subprocess.run([TMUX, "-u", "has-session", "-t", f"={e['tmux']}"], stdin=subprocess.DEVNULL, capture_output=True).returncode == 0
    r = subprocess.run([TMUX, "-u", *(["new-window", "-t", f"={e['tmux']}:"] if is_there else ["new-session", "-s", e["tmux"]]), "-d",
                        "-c", e["cwd"].replace("#", "##") + "/", claude_path(), "--resume", e["sid"]],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
    return f"tmux says: {r.stderr.strip()}" if r.returncode else ""
