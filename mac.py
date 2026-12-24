#!/usr/bin/env python3
"""Agent Office on macOS: the sessions on this Mac, plus those of a Linux machine when one is named.

The status writer and the coordinator (supervisor/) stay on the Linux machine; a Mac can have a coordinator of its own
(macos/supervisor). This only looks, and writes the requests of the compact button:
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
import signal
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from office.macos import CACHE, Clicks, Reader  # noqa: E402  first: it moves XDG_RUNTIME_DIR
import app  # noqa: E402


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


class Window(Clicks, app.OfficeWindow):
    def __init__(self, a):
        super().__init__(a)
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

    def on_drag_begin(self, gesture, x, y):
        """Control + click is a right click on a Mac; GTK reports it as a left one."""
        if gesture.get_current_event_state() & app.Gdk.ModifierType.CONTROL_MASK:
            self.drop_drag()
            self.on_right_press(gesture, 1, x, y)
        else:
            super().on_drag_begin(gesture, x, y)

    def say_later(self, msg):
        app.GLib.idle_add(lambda: self.say(msg) and False)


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
