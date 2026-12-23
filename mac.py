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
import ctypes
import ctypes.util
import fcntl
import os
import shlex
import signal
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from office.macos import APP, CACHE, HOST, TMUX, Reader  # noqa: E402  first: it moves XDG_RUNTIME_DIR
import app  # noqa: E402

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
