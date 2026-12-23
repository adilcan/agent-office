#!/usr/bin/python3 -I
"""Bring a Claude session's Ptyxis tab to the front.

  focus.py <claude pid> <session name> <state> [activation token]

Runs as a separate process so a
slow accessibility bus never freezes the office window:
  1. raise Ptyxis: org.freedesktop.Application.Activate with the office window's
     xdg-activation token (Wayland only moves focus with one);
  2. find the session's 'page tab' over AT-SPI: by its title (= session name) when exactly
     one tab carries it, else by a unique token briefly written into the session's own
     terminal title (OSC 0 to its pts -- display only, never input);
  3. Ptyxis has no select-tab API, but its window exposes the GTK action 'page.next':
     step through the tabs until the window title is ours.
Hard limit 10 s. Log: $XDG_RUNTIME_DIR/agent-office/focus.log
"""
import os
import re
import signal
import subprocess
import sys
import time

PID, NAME, STATE = int(sys.argv[1]), sys.argv[2], sys.argv[3]
ACT_TOKEN = sys.argv[4] if len(sys.argv) > 4 else ""
TOKEN = f"⌁{PID}"
RUN = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), "agent-office")


def log(msg):
    try:
        os.makedirs(RUN, exist_ok=True)
        with open(os.path.join(RUN, "focus.log"), "a") as f:
            f.write(f"{time.strftime('%F %T')} {PID} {NAME!r} {msg}\n")
    except OSError:
        pass


def clean(t):
    t = (t or "").replace(TOKEN, "")
    if " — " in t:
        t = t.rsplit(" — ", 1)[0]
    return re.sub(r"^[^\w(\[]+", "", t).strip()


def tty_of(pid):
    for fd in (0, 1, 2):
        try:
            t = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if t.startswith("/dev/pts/"):
            return t
    return None


def write_title(tty, text):
    try:
        fd = os.open(tty, os.O_WRONLY | os.O_NOCTTY)
        os.write(fd, f"\033]0;{text}\007".encode())
        os.close(fd)
    except OSError:
        pass


def activate():
    pd = f"{{'activation-token': <'{ACT_TOKEN}'>, 'desktop-startup-id': <'{ACT_TOKEN}'>}}" if ACT_TOKEN else "{}"
    subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Ptyxis", "--object-path",
                    "/org/gnome/Ptyxis", "--method", "org.freedesktop.Application.Activate", pd],
                   capture_output=True, timeout=3)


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


def ptyxis_frames(Atspi):
    """Ptyxis' windows. Matched by pid (answered by the bus daemon) so a hung app's
    accessibility never blocks us; get_name() only on the Ptyxis app itself."""
    pids = set(subprocess.run(["pgrep", "-x", "ptyxis"], capture_output=True, text=True).stdout.split())
    desk = Atspi.get_desktop(0)
    for i in range(desk.get_child_count()):
        app = desk.get_child_at_index(i)
        try:
            if app is None or str(app.get_process_id()) not in pids:
                continue
        except Exception:
            continue
        app.set_cache_mask(Atspi.Cache.NONE)      # no main loop here: never trust the cache
        return [app.get_child_at_index(j) for j in range(app.get_child_count())]
    return []


def tabs(o, depth=0, out=None):
    out = [] if out is None else out
    if o is None or depth > 25:
        return out
    role = o.get_role_name()
    if role == "page tab":
        out.append(o)
        return out
    if role == "terminal":                        # never walk into the terminal's text
        return out
    for j in range(o.get_child_count()):
        tabs(o.get_child_at_index(j), depth + 1, out)
    return out


def find(Atspi, tty):
    """(frame, tab, wrote_token). tab None = single-tab window (frame title is ours)."""
    frames = ptyxis_frames(Atspi)
    by_name = [(fr, tb) for fr in frames for tb in tabs(fr) if clean(tb.get_name()) == NAME]
    if len(by_name) == 1:
        return by_name[0][0], by_name[0][1], False
    single = [fr for fr in frames if not tabs(fr) and clean(fr.get_name()) == NAME]
    if len(single) == 1 and not by_name:
        return single[0], None, False
    if not tty:
        return None, None, False
    deadline = time.time() + 2.0                  # a busy Claude rewrites its title every tick:
    while time.time() < deadline:                 # keep re-writing the token while we look
        write_title(tty, f"✳ {NAME} {TOKEN}")
        for fr in ptyxis_frames(Atspi):
            for tb in tabs(fr):
                if TOKEN in (tb.get_name() or ""):
                    return fr, tb, True
            if TOKEN in (fr.get_name() or ""):
                return fr, None, True
        time.sleep(0.05)
    return None, None, True


def main():
    signal.alarm(10)
    activate()
    Atspi = PtyxisA11y()
    tty = tty_of(PID)
    frame, tab, wrote = find(Atspi, tty)
    try:
        if frame is None:
            log("tab not found")
            return
        if tab is None:
            log("single-tab window: raised")
            return
        target = clean(tab.get_name())
        act = frame.get_action_iface()
        idx = next(i for i in range(act.get_n_actions()) if Atspi.Action.get_action_name(act, i) == "page.next")
        n = len(tabs(frame))
        steps = 0
        for _ in range(n):
            now = frame.get_name() or ""
            if TOKEN in now or clean(now) == target:
                break
            act.do_action(idx)
            steps += 1
            deadline = time.time() + 0.5
            while time.time() < deadline and clean(frame.get_name()) == clean(now):
                time.sleep(0.02)
        log(f"steps={steps}/{n} end={clean(frame.get_name())!r} token={'yes' if wrote else 'no'}")
    except Exception as e:
        log(f"error {e!r}")
    finally:
        if wrote and tty and STATE != "busy":     # busy: Claude rewrites its own title anyway
            write_title(tty, f"{'🔔' if STATE == 'waiting' else '✳'} {NAME}")


if __name__ == "__main__":
    main()
