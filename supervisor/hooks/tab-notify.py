#!/usr/bin/python3 -I
"""Claude Code hooks -> Ptyxis tab marker + desktop notification.

Tab title markers (overlaid on Claude's own "◐ working" / "✳ idle" titles):
  🔔  waiting for you: permission prompt, AskUserQuestion, plan approval
  ✅  turn finished, your move
  ⚠️  turn ended with an API error
Claude only rewrites the title when its own state changes, so markers stick until
the next prompt (Claude writes ◐) or until the tool you approved runs (we write ◐).

Ported from GNOME Terminal to Ptyxis on 2026-12-16 (Ubuntu 26.04, Wayland). Ptyxis has
no SearchProvider and no per-tab env var, and xprop can't see Wayland windows, so:
  * the session key is Claude's own pid (the settings.json guards use $PPID for it);
  * the tab is found over AT-SPI (accessibility bus): we briefly put a unique token
    in our tab title, look for the Ptyxis tab/window whose name carries it, then keep
    that accessible object to read the live title;
  * "already looking at this tab" = that Ptyxis window is active and its title (the
    selected tab's title) carries our token;
  * "Show" raises Ptyxis with the notification's activation token (Wayland needs one
    to move focus), then selects our tab: Ptyxis has no select-tab API, but its window
    exposes 'page.next' over AT-SPI, so we step through tabs until ours is selected
    (2026-12-17). Raising picks the last-focused Ptyxis window, so with several windows
    the tab switch happens in its own window, which may stay behind.
  * Ubuntu 26.04's AppArmor profile for notify-send blocks the click signal; fixed by
    /etc/apparmor.d/local/notify-send (2026-12-17).
Outside Ptyxis (tmux / claude-rc) the tab can't be found: plain notification, no button.

Events: Notification, PreToolUse(AskUserQuestion|ExitPlanMode), Stop, StopFailure,
PostToolUse/PostToolUseFailure/PermissionDenied (only while some session has a 🔔 flag).
Never blocks Claude: slow work happens in a detached child.
"""
import html
import json
import os
import re
import signal
import subprocess
import sys
import time

WORKING, IDLE = "◐", "✳"
BELL, DONE, FAIL = "🔔", "✅", "⚠️"
SHELLS = {"sh", "dash", "bash", "zsh", "fish", "timeout", "env"}


def claude_proc():
    """(pid, tty) of the Claude process running this hook: first non-shell ancestor
    with a /dev/pts fd. The settings.json guards see the same pid as $PPID."""
    pid = os.getppid()
    while pid > 1:
        try:
            comm = open(f"/proc/{pid}/comm").read().strip()
            tty = None
            for fd in (0, 1, 2):
                try:
                    t = os.readlink(f"/proc/{pid}/fd/{fd}")
                except OSError:
                    continue
                if t.startswith("/dev/pts/"):
                    tty = t
                    break
            if comm not in SHELLS:
                return pid, tty
            pid = int(open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[1])
        except Exception:
            break
    return os.getppid(), None


CLAUDE_PID, TTY = claude_proc()
KEY = str(CLAUDE_PID)
TOKEN = f"⌁{KEY}"
STATE_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "claude-tabs")
BELL_FLAG = os.path.join(STATE_DIR, KEY + ".bell")       # its content = the tab name we used
NOTIFY_STAMP = os.path.join(STATE_DIR, KEY + ".notified")
WAITER = os.path.join(STATE_DIR, KEY + ".waiter")        # pid waiting on this tab's notification
NID = os.path.join(STATE_DIR, KEY + ".nid")              # that notification's id (for --replace-id)
# While this file exists, a normal finished turn (Stop) gets only the ✅ tab marker and
# no desktop notification (user asked for fewer notifications, 2026-12-16). Delete the
# file to bring the "done" notifications back. Approval (🔔) and error (⚠️) stay.
QUIET_DONE = os.path.expanduser("~/.claude/hooks/tab-notify.quiet-done")


def run(args, timeout=2):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""


def clean_title(t):
    """Strip Claude's status glyph / our markers, our token and Ptyxis' ' — command' suffix."""
    t = (t or "").replace(TOKEN, "")
    if " — " in t:
        t = t.rsplit(" — ", 1)[0]
    return re.sub(r"^[^\w(\[]+", "", t).strip()


def write_title(text):
    if not TTY or not text:
        return
    try:
        fd = os.open(TTY, os.O_WRONLY | os.O_NOCTTY)
        os.write(fd, f"\033]0;{text}\007".encode())
        os.close(fd)
    except OSError:
        pass


def set_title(marker, base):
    if base:
        write_title(f"{marker} {base}")


def show_log(msg):
    """One line per "Show" click, in the runtime dir (gone at reboot)."""
    try:
        with open(os.path.join(STATE_DIR, "show.log"), "a") as f:
            f.write(f"{time.strftime('%T')} {KEY} {msg}\n")
    except OSError:
        pass


class PtyxisA11y:
    """The few Atspi calls used here, over plain D-Bus and for Ptyxis only.
    libatspi's desktop walk opens a private connection to EVERY app; gnome-shell never frees its end
    (one pidfd + one polled D-Bus connection each), so after a week of clicks and notifications it can
    sit at 100% CPU polling thousands of dead ones. Measured: 5 walks = 15 leaks, this = 0."""
    ACC, ACT = "org.a11y.atspi.Accessible", "org.a11y.atspi.Action"
    ROLES = {37: "page tab", 60: "terminal"}

    class Cache:
        NONE = 0

    class StateType:
        ACTIVE = 1

    class Action:
        @staticmethod
        def get_action_name(act, i):
            return act.call(PtyxisA11y.ACT, "GetName", ("(i)", (i,)))

    class Node:
        def __init__(self, root, dest, path):
            self.root, self.dest, self.path = root, dest, path

        def call(self, iface, method, args=None):
            return self.root.call(self.dest, self.path, iface, method, args)

        def prop(self, iface, name):
            return self.call("org.freedesktop.DBus.Properties", "Get", ("(ss)", (iface, name)))

        def children(self):
            return [type(self)(self.root, d, p) for d, p in self.call(PtyxisA11y.ACC, "GetChildren")]

        def get_child_count(self):
            return len(self.children())

        def get_child_at_index(self, i):
            kids = self.children()
            return kids[i] if i < len(kids) else None

        def get_name(self):
            return self.prop(PtyxisA11y.ACC, "Name")

        def get_role_name(self):
            role = self.call(PtyxisA11y.ACC, "GetRole")
            return PtyxisA11y.ROLES.get(role, str(role))

        def get_parent(self):
            return self.prop(PtyxisA11y.ACC, "Parent")

        def get_process_id(self):
            return self.root.pid(self.dest)

        def get_state_set(self):
            bits = self.call(PtyxisA11y.ACC, "GetState")
            return type("States", (), {"contains": staticmethod(lambda s: bool(bits[s // 32] >> (s % 32) & 1))})

        def get_action_iface(self):
            return self

        def get_n_actions(self):
            return self.prop(PtyxisA11y.ACT, "NActions")

        def do_action(self, i):
            return self.call(PtyxisA11y.ACT, "DoAction", ("(i)", (i,)))

        def set_cache_mask(self, _mask):
            pass

    def __init__(self):
        from gi.repository import Gio, GLib
        self.GLib = GLib
        addr = Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress", None, None, 0, 2000, None).unpack()[0]
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(
            addr, flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION, None, None)

    def call(self, dest, path, iface, method, args=None):
        r = self.bus.call_sync(dest, path, iface, method, self.GLib.Variant(*args) if args else None,
                               None, 0, 1000, None).unpack()
        return r[0] if r else None

    def pid(self, dest):
        return self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                         "GetConnectionUnixProcessID", ("(s)", (dest,)))

    def set_timeout(self, *_):
        pass

    def get_desktop(self, _i):
        """An object whose children are the Ptyxis processes only; other apps are never contacted."""
        apps = []
        for dest, path in self.call("org.a11y.atspi.Registry", "/org/a11y/atspi/accessible/root",
                                    self.ACC, "GetChildren"):
            try:
                if open(f"/proc/{self.pid(dest)}/comm").read().strip() == "ptyxis":
                    apps.append(self.Node(self, dest, path))
            except (OSError, self.GLib.Error):
                continue
        return type("Desktop", (), {"get_child_count": staticmethod(lambda: len(apps)),
                                    "get_child_at_index": staticmethod(lambda i: apps[i])})


def atspi():
    """Ptyxis' accessibility objects, or None (no gi/AT-SPI)."""
    try:
        return PtyxisA11y()
    except Exception:
        return None


class Tab:
    """Our Ptyxis tab over AT-SPI. frame = its window; tab = the 'page tab' object, or
    None when the window has a single tab (no tab bar: the window title is the tab's)."""

    def __init__(self):
        self.frame = self.tab = None
        self.looking = False

    def title(self):
        try:
            return (self.tab or self.frame).get_name() or ""
        except Exception:
            return ""

    def locate(self, marker, name, timeout=1.5):
        """Put TOKEN in our title, find the window/tab showing it, then write the clean
        marker title. Leaves self.frame None when not in Ptyxis or AT-SPI is unavailable."""
        if not TTY:
            return self
        Atspi = atspi()
        if Atspi is None:
            set_title(marker, name)
            return self
        set_title(marker, f"{name} {TOKEN}")
        try:
            if self._find(Atspi, timeout):
                self.looking = (TOKEN in (self.frame.get_name() or "")
                                and self.frame.get_state_set().contains(Atspi.StateType.ACTIVE))
        except Exception:
            pass
        set_title(marker, name)
        return self

    def show(self, fallback_title, timeout=1.5):
        """After a click on "Show": switch our window to our tab. Ptyxis has no API to
        pick a tab and its 'page tab' objects expose no action/selection over AT-SPI, but
        the window exposes its 'page.next' action: step through the tabs until the window
        title (= the selected tab's) is ours. Our tab = the objects found when notifying;
        if they're gone (tab moved to another window), re-found by TOKEN. Claude's working
        spinner may overwrite the TOKEN title at any moment, so "ours" is also checked by
        comparing the window title with our tab's live title. Single-tab window: no-op."""
        Atspi = atspi()
        if Atspi is None or not TTY:
            return
        cur = self.title()
        raw = (cur.rsplit(" — ", 1)[0] if " — " in cur else cur).replace(TOKEN, "").strip()
        raw = raw or fallback_title
        write_title(f"{raw} {TOKEN}")
        try:
            try:
                alive = self.tab is not None and self.tab.get_parent() is not None
            except Exception:
                alive = False
            if not alive:
                self.frame = self.tab = None
                self._find(Atspi, timeout)
            if self.tab is not None:
                act = self.frame.get_action_iface()
                idx = next(i for i in range(act.get_n_actions())
                           if Atspi.Action.get_action_name(act, i) == "page.next")
                # compare base names: a working tab's spinner glyph (◐/◑) changes every
                # tick, so whole-title equality misses it (went one tab too far, 12-17)
                target = clean_title(self.tab.get_name()) or clean_title(raw)
                ntabs = self._count_tabs(self.frame, 0)  # page tabs sit in per-tab wrappers: count the whole window
                steps, start = 0, self.frame.get_name() or ""
                for _ in range(ntabs):
                    now = self.frame.get_name() or ""
                    if TOKEN in now or clean_title(now) == target:
                        break
                    act.do_action(idx)
                    steps += 1
                    deadline = time.time() + 0.5
                    while time.time() < deadline and clean_title(self.frame.get_name()) == clean_title(now):
                        time.sleep(0.02)
                show_log(f"target={target!r} start={clean_title(start)!r} steps={steps}/{ntabs} "
                         f"end={clean_title(self.frame.get_name())!r}")
        except Exception as e:
            show_log(f"error {e!r}")
        write_title(raw)

    def _find(self, Atspi, timeout):
        """Find the window/tab whose title carries TOKEN; polls until timeout."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            for fr in self._frames(Atspi):
                tab = self._find_tab(fr, 0)
                if tab is not None or TOKEN in (fr.get_name() or ""):
                    self.frame, self.tab = fr, tab
                    return True
            time.sleep(0.05)
        return False

    @staticmethod
    def _frames(Atspi):
        desk = Atspi.get_desktop(0)
        for i in range(desk.get_child_count()):
            app = desk.get_child_at_index(i)
            if app is not None and app.get_name() == "ptyxis":
                app.set_cache_mask(Atspi.Cache.NONE)  # no main loop here: never trust the cache
                return [app.get_child_at_index(j) for j in range(app.get_child_count())]
        return []

    def _count_tabs(self, o, depth):
        if o is None or depth > 25:
            return 0
        n = 1 if o.get_role_name() == "page tab" else 0
        return n + sum(self._count_tabs(o.get_child_at_index(j), depth + 1) for j in range(o.get_child_count()))

    def _find_tab(self, o, depth):
        if o is None or depth > 25:
            return None
        if o.get_role_name() == "page tab" and TOKEN in (o.get_name() or ""):
            return o
        for j in range(o.get_child_count()):
            r = self._find_tab(o.get_child_at_index(j), depth + 1)
            if r is not None:
                return r
        return None


def from_transcript(path, nbytes=1_500_000):
    custom, title, last_text = "", "", ""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - nbytes))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        lines = []
    for line in lines:
        try:
            d = json.loads(line)
        except Exception:
            continue
        t = d.get("type")
        if t == "custom-title" and d.get("customTitle"):
            custom = d["customTitle"]
        elif t == "ai-title" and d.get("aiTitle"):
            title = d["aiTitle"]
        elif t == "assistant":
            for c in (d.get("message") or {}).get("content") or []:
                if isinstance(c, dict) and c.get("type") == "text" and c.get("text", "").strip():
                    last_text = c["text"]
    return custom or title, last_text


def snippet(text, n=180):
    text = re.sub(r"[`*_#>|]", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def rm(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def recently_notified(sec=5):
    try:
        return time.time() - os.path.getmtime(NOTIFY_STAMP) < sec
    except OSError:
        return False


def detach():
    """Fork; parent returns True (and should exit), child continues detached."""
    if os.fork():
        return True
    os.setsid()
    devnull = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(devnull, fd)
    return False


def read(path):
    try:
        return open(path).read().strip()
    except OSError:
        return ""


def read_int(path):
    v = read(path)
    return int(v) if v.isdigit() else 0


def write(path, value):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        with open(path, "w") as f:
            f.write(str(value))
    except OSError:
        pass


def retire_previous_waiter():
    """One pending notification per tab. GNOME never reports a notification left in
    the tray as closed, so each `notify-send --wait` used to live its full timeout
    (90 waiters / 1.7 GB on 12-15). End the previous waiter's process group (python
    + its notify-send) if that pid is still one of ours."""
    pid = read_int(WAITER)
    if not pid or pid == os.getpid():
        return
    try:
        if b"tab-notify.py" not in open(f"/proc/{pid}/cmdline", "rb").read():
            return
        pgid = os.getpgid(pid)
        if pgid != os.getpgid(0):
            os.killpg(pgid, signal.SIGTERM)
    except OSError:
        pass


def notify(head, body, urgency, sound, tab=None):
    """tab: our located Tab (clickable "Show" that raises Ptyxis and selects the tab), or None."""
    # sound via the hint: GNOME Shell plays it with the banner (no double sound with the shell's default)
    args = ["-a", "Claude Code", "-i", "utilities-terminal", "-u", urgency, "-h", f"string:sound-name:{sound}",
            head, html.escape(body, quote=False)]
    if tab is None:
        run(["notify-send"] + args)
        return
    retire_previous_waiter()
    write(WAITER, os.getpid())
    tok_r, tok_w = os.pipe()
    opts = ["--wait", "-p", "-A", "default=Show", "-A", "show=Show",
            f"--activation-token-fd={tok_w}"]
    nid = read_int(NID)
    if nid:
        opts += ["-r", str(nid)]  # replace the tab's previous notification in the tray
    out = ""
    try:
        # stdbuf: the id line must arrive before notify-send exits
        p = subprocess.Popen(["stdbuf", "-oL", "notify-send"] + opts + args, pass_fds=(tok_w,),
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        os.close(tok_w)
        first = p.stdout.readline().strip()
        if first.isdigit():
            write(NID, first)
        out, _ = p.communicate(timeout=6 * 3600)
    except Exception:
        pass
    finally:
        if read_int(WAITER) == os.getpid():
            rm(WAITER)
    token = ""
    try:
        os.set_blocking(tok_r, False)
        token = os.read(tok_r, 4096).decode().strip()
    except OSError:
        pass
    if out.strip() in ("default", "show"):
        pd = f"{{'activation-token': <'{token}'>, 'desktop-startup-id': <'{token}'>}}" if token else "{}"
        run(["gdbus", "call", "--session", "--dest", "org.gnome.Ptyxis", "--object-path",
             "/org/gnome/Ptyxis", "--method", "org.freedesktop.Application.Activate", pd])
        # raise first (works even if the tab switch fails), then pick our tab; 10 s cap
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.alarm(10)
        tab.show(head)
        signal.alarm(0)


def hold_marker(tab, marker, name, seconds=10):
    """After Stop, Claude writes '✳ title' (and maybe a late ai-title rename).
    Keep re-applying our marker over it until the user starts a new turn."""
    if tab.frame is None:
        return
    deadline = time.time() + seconds
    applied = False
    while time.time() < deadline:
        cur = tab.title()
        if not cur:
            return  # tab closed
        if cur.startswith(WORKING):
            if applied:
                return  # user started a new turn
        elif not cur.startswith(marker):
            set_title(marker, clean_title(cur) or name)  # over Claude's ✳ / late rename
            applied = True
        time.sleep(0.15)


def main():
    if os.environ.get("PEER_REF_PROBE"):
        return  # headless ListAgents probe (peer-ref-probe.sh): no tab, no popups
    try:
        data = json.load(sys.stdin)
    except Exception:
        data = {}
    event = data.get("hook_event_name", "")

    # --- approved tool ran / denied: drop the bell, back to working ---
    if event in ("PostToolUse", "PostToolUseFailure", "PermissionDenied"):
        if os.path.exists(BELL_FLAG):
            name = read(BELL_FLAG)
            rm(BELL_FLAG)
            set_title(WORKING, name)
        return

    ntype = data.get("notification_type", "")
    if event == "Notification" and ntype in ("idle_prompt", "auth_success"):
        return
    if event == "Stop" and data.get("stop_hook_active"):
        return

    t_title, last_text = from_transcript(data.get("transcript_path", ""))
    name = t_title or os.path.basename(data.get("cwd", "")) or "Claude"

    if event in ("Notification", "PreToolUse"):
        if event == "PreToolUse":
            tool = data.get("tool_name", "")
            body = "Waiting for plan approval." if tool == "ExitPlanMode" else "It is asking you a question."
        else:
            if recently_notified():
                return  # PreToolUse already notified for this prompt
            body = snippet(data.get("message")) or "Waiting for approval."
        write(BELL_FLAG, name)
        write(NOTIFY_STAMP, "")
        if detach():
            return
        tab = Tab().locate(BELL, name)
        if not tab.looking:
            notify(f"{BELL} {name}", body, "critical", "window-attention", tab if tab.frame is not None else None)
        return

    if event in ("Stop", "StopFailure"):
        rm(BELL_FLAG)
        if detach():
            return
        if event == "Stop":
            marker = DONE
            head, body = f"{DONE} {name}", snippet(data.get("last_assistant_message") or last_text) or "Done, your turn."
            urgency, sound = "normal", "complete"
        else:
            marker = FAIL
            head, body = f"{FAIL} {name}", snippet(data.get("error") or data.get("message")) or "Stopped with an error."
            urgency, sound = "critical", "dialog-warning"
        tab = Tab().locate(marker, name)
        quiet = event == "Stop" and os.path.exists(QUIET_DONE)
        if not tab.looking and not quiet:
            if os.fork() == 0:
                notify(head, body, urgency, sound, tab if tab.frame is not None else None)
                os._exit(0)
        hold_marker(tab, marker, name)


if __name__ == "__main__":
    main()
