"""Which tmux pane a session runs in, and from where the tmux of this process is looked at."""
import collections
import os
import re
import shutil
import subprocess

OURS = "agent-office"           # the TERM of a tui.py's own client (pane.py): no terminal, whichever office looks
TMUX = shutil.which("tmux", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")


def tmux_panes():
    """tty -> ((socket, pane, session), [is it iTerm2's own tmux mode, for each terminal attached]), from the server
    that a plain tmux talks to; run inside another one, from that too."""
    if not TMUX:
        return {}
    plain = {k: v for k, v in os.environ.items() if k != "TMUX"}
    return {**_panes(plain), **(_panes(os.environ) if len(plain) < len(os.environ) else {})}


def _panes(env):
    shown, found = collections.defaultdict(list), {}
    try:                    # -u: else a tmux without a locale garbles the socket's path; no stdin: it would want to know TERM
        out = subprocess.run([TMUX, "-u", "list-clients", "-F", "client #{session_id} #{client_control_mode} #{client_termname}", ";",
                              "list-panes", "-a", "-F",  # a dead pane's tty may belong to another terminal by now
                              "pane #{session_id} #{?pane_dead,,#{pane_tty}} #{pane_id} #{socket_path}"],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=2, env=env).stdout
        for line in out.splitlines():
            kind, sess, rest = line.split(" ", 2)
            if kind == "client":
                mode, term = rest.split(" ", 1)
                if term != OURS:
                    shown[sess].append(mode == "1")
            else:
                tty, pane, sock = rest.split(" ", 2)
                found.setdefault(tty, ((sock, pane, sess), set()))[1].add(sess)    # grouped sessions share their panes
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return {tty: (at, [c for sess in ids for c in shown[sess]]) for tty, (at, ids) in found.items()}


def tty_of(pid):
    """The terminal of a process on Linux."""
    for fd in (0, 1, 2):
        try:
            tty = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if tty.startswith("/dev/pts/"):
            return tty
    return None


def client(what, env=os.environ):
    """A format of the terminal that shows the tmux of env, of several the one used last."""
    form = "#{client_activity} #{client_termname} #{%s}" % what
    out = subprocess.run([TMUX, "-u", "display-message", "-p", form, ";", "list-clients", "-t", env.get("TMUX_PANE", ""), "-F", form],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=2, env=env).stdout
    last, *rows = [line.split(" ", 2) for line in out.splitlines()]
    if last[1] == OURS:         # tmux knows the last one exactly, of the others it tells only the second: that must do,
        rows = [r for r in rows if r[1] != OURS]                                            # or it is a ValueError
        last, = [r for r in rows if r[0] == max(r[0] for r in rows)]
    return last[2]


def over_ssh():
    """Whether the terminal in front of the user is another machine's; None: tmux does not tell. Inside tmux our
    own SSH_CONNECTION is only as fresh as the pane: whoever is attached now has the right one."""
    env = os.environ
    try:
        for _ in range(4):                      # tmux in tmux
            if not env.get("TMUX"):
                return bool(env.get("SSH_CONNECTION"))
            env = _environ(client("client_pid", env))
            if "TERM" not in env:               # every client has it: another user's, that ps does not show us
                break
    except (OSError, TypeError, ValueError, subprocess.SubprocessError):
        pass
    return None


def _environ(pid):
    if os.path.isdir("/proc/self"):
        with open(f"/proc/{pid}/environ", encoding="utf-8", errors="replace") as f:
            return dict(v.split("=", 1) for v in f.read().split("\0") if "=" in v)
    out = subprocess.run(["/bin/ps", "-Eww", "-o", "command=", "-p", str(pid)], capture_output=True, text=True, timeout=2).stdout
    return dict(re.findall(r" (\w+)=(.*?)(?= \w+=|$)", out.rstrip("\n")))
