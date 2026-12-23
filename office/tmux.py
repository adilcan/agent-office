"""Which tmux pane a session runs in."""
import collections
import os
import shutil
import subprocess

TMUX = shutil.which("tmux", path=os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin")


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
