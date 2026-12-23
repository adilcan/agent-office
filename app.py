#!/usr/bin/python3
"""Agent Office -- every Claude session as an animated critter (what it is doing / why it is
idle, context, CPU/RAM) plus an inbox of what waits on you. GTK4 on Wayland; the looks
are in office/themes/, their shared drawing in office/render.py. A normal window: resize,
maximize, tile with Super+Left/Right -- the content rescales to fill it.

Mouse:  card / OPEN -> its Ptyxis tab;  inbox row -> its link / its session
        COMPACT (idle only): click, then CONFIRM? -> the coordinator session saves the session's notes;
        when it shows PASTE /compact, click -> tab to front with /compact on the clipboard
        right-click -> window menu (Always on Top, ...)
        X (or Alt+F4) does not quit: the window steps aside like a minimized one, the office keeps
        running and its dock icon brings it back as it was. Quit is in the palette menu.
Keys:   Ctrl+H hide/show the activity texts (screen sharing)
        Ctrl+T next look (Ctrl+Shift+T previous); also the palette button in the title bar,
        which chooses the characters too: Claudes or the original critters.
        The looks live in office/themes/; the choices are kept in settings.json.
"""
import json
import os
import signal
import sys
import time
import traceback

import gi

# Software renderer: the content is already a cairo surface, and skipping GL saves ~70 MB
# RSS (164 -> 93 MB) at no CPU cost for this kind of window.
os.environ.setdefault("GSK_RENDERER", "cairo")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
import cairo  # noqa: E402
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from office import pins, render, themes  # noqa: E402
from office import demo  # noqa: E402
from office.model import REQUESTS, Reader  # noqa: E402

APP_ID = "io.github.adilcan.AgentOffice"
DEMO = "--demo" in sys.argv[1:] or bool(os.environ.get("AGENT_OFFICE_DEMO"))   # made-up office, reads nothing
CONF = os.environ.get("AGENT_OFFICE_CONF") or os.path.expanduser("~/.config/agent-office/settings.json")
POLL_MS, FRAME_MS = 2000, 200
MAJOR_S = 8.0                   # how long the bot's "WE MAJOR" banner shows
MAJOR_EVERY_S = 5 * 60          # it shows this often, on the clock (:00, :05, ...), read or not -- and when the inbox empties
ARM_S, WAIT_S, ERROR_S, READY_S = 5, 15 * 60, 90, 60 * 60
TOAST_S = 15
DRAG_PX = 8                     # the pointer moved this far with the button down: a drag, not a click
HOLDS = ("session", "pin", "compact", "compact-off")     # hit areas that belong to a session


# The title bar, 26 px instead of the theme's 47: small buttons, no minimum height. The last two
# rules keep the theme's trick of a close button that reaches the window's edge.
CSS = """
headerbar.slim { min-height: 0; padding: 0 4px; }
headerbar.slim .title { font-size: 0.9em; }
headerbar.slim button { min-height: 0; min-width: 0; padding: 2px 5px; margin: 2px 0; }
headerbar.slim menubutton { margin: 0; }
headerbar.slim windowcontrols > button { min-height: 0; min-width: 0; padding: 0; margin: 0; }
headerbar.slim windowcontrols > button > image { min-height: 16px; min-width: 16px; padding: 2px; margin: 0 2px; }
headerbar.slim windowcontrols.end { margin-right: -4px; }
headerbar.slim windowcontrols.end > button:last-child { padding-right: 4px; }
"""


def desktop_app(name):
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository import GioUnix
        return GioUnix.DesktopAppInfo.new(name)
    except (ValueError, ImportError, AttributeError):
        return Gio.DesktopAppInfo.new(name)


def load_conf():
    try:
        with open(CONF) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_conf(conf):
    os.makedirs(os.path.dirname(CONF), exist_ok=True)
    tmp = CONF + ".tmp"
    with open(tmp, "w") as f:
        json.dump(conf, f)
    os.replace(tmp, CONF)


def write_json(path, data):
    d, base = os.path.split(path)
    tmp = os.path.join(d, f".{base}.tmp")          # the coordinator only looks at *.json
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


class Compact:
    """compact requests, keyed by sid. phase: armed -> wait -> ready|error -> (done)."""

    def __init__(self):
        self.st = {}
        self.restore()

    def restore(self):
        try:
            names = os.listdir(REQUESTS)
        except OSError:
            return
        now = time.time()
        for n in names:
            if not n.endswith(".json") or n.startswith("."):
                continue
            ts = n[:-5]
            if any(os.path.exists(os.path.join(REQUESTS, ts + e)) for e in (".done", ".expired")):
                continue
            try:
                with open(os.path.join(REQUESTS, n)) as f:
                    req = json.load(f)
                if req.get("action") == "compact" and now - float(req["ts"]) < READY_S:
                    self.st[req["sid"]] = {"phase": "wait", "ts": ts, "name": req["session"],
                                           "pid": req["pid"], "t": float(req["ts"])}
            except (OSError, ValueError, KeyError):
                continue

    def click(self, s):
        """Returns 'handoff' when the saved request should be handed to the user now."""
        c = self.st.get(s.sid)
        now = time.time()
        if c is None:
            self.st[s.sid] = {"phase": "armed", "t": now, "name": s.name, "pid": s.pid}
        elif c["phase"] == "armed":
            ts = f"{now:.3f}"
            os.makedirs(REQUESTS, exist_ok=True)
            write_json(os.path.join(REQUESTS, ts + ".json"),
                       {"action": "compact", "session": s.name, "sid": s.sid, "pid": s.pid, "ts": float(ts)})
            c.update(phase="wait", ts=ts, t=now)
        elif c["phase"] == "ready":
            return "handoff"
        elif c["phase"] == "error":
            self.finish(s.sid, ".done")
        return None

    def finish(self, sid, ext):
        c = self.st.pop(sid, None)
        if c and c.get("ts"):
            try:
                write_json(os.path.join(REQUESTS, c["ts"] + ext), {"ts": time.time()})
            except OSError:
                pass

    def poll(self):
        """True when any phase changed."""
        now, changed = time.time(), False
        for sid, c in list(self.st.items()):
            ph = c["phase"]
            if ph == "armed" and now - c["t"] > ARM_S:
                del self.st[sid]
                changed = True
            elif ph == "wait":
                saved = os.path.join(REQUESTS, c["ts"] + ".saved")
                if os.path.exists(saved):
                    try:
                        with open(saved) as f:
                            res = json.load(f)
                    except (OSError, ValueError):
                        continue                    # half-written; next poll
                    if res.get("ok"):
                        c.update(phase="ready", t=now)
                    else:
                        c.update(phase="error", t=now, reason=str(res.get("reason") or "failed"))
                    changed = True
                elif now - c["t"] > WAIT_S:
                    self.finish(sid, ".expired")
                    changed = True
            elif ph == "error" and now - c["t"] > ERROR_S:
                self.finish(sid, ".done")
                changed = True
            elif ph == "ready" and now - c["t"] > READY_S:
                self.finish(sid, ".expired")
                changed = True
        return changed


class OfficeWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Agent Office")
        self.conf = load_conf()
        self.set_default_size(int(self.conf.get("width", 960)), int(self.conf.get("height", 760)))
        self.set_size_request(380, 300)
        self.private = bool(self.conf.get("private", False))
        self.theme = themes.get(self.conf.get("theme", themes.DEFAULT))
        render.set_cast(self.conf.get("cast"))
        self.reader = demo.Reader() if DEMO else Reader()
        self.compact = Compact()
        self.pins = pins.clean(self.conf.get("pins"))
        self.off = self.read()
        self.hits, self.L = [], None
        self.press, self.drag = None, None          # what the button went down on; (session, x, y) while dragged
        self.menu_sid = None
        self.cache, self.cache_key = None, None
        self.hover = None
        self.toast, self.toast_until = "", 0
        self.t0 = time.monotonic()
        self.inbox_prev = len(self.off.items) if self.off.pending_ok else None   # 0 at start: no banner
        self.major_at = -100.0
        self.major_mark = int(time.time() // MAJOR_EVERY_S)     # the mark we are in: the banner comes at the next

        hb = Gtk.HeaderBar()
        hb.add_css_class("slim")
        self.eye = Gtk.ToggleButton(icon_name="view-conceal-symbolic", active=self.private, has_frame=False,
                                    tooltip_text="Hide activity texts (Ctrl+H) — for screen sharing")
        self.eye.connect("toggled", lambda b: self.set_private(b.get_active()))
        hb.pack_end(self.eye)
        menu, looks, casts = Gio.Menu(), Gio.Menu(), Gio.Menu()
        for name, th in themes.all_themes().items():
            looks.append(th.LABEL, f"win.theme::{name}")
        for name, label in render.CASTS.items():
            casts.append(label, f"win.cast::{name}")
        places = Gio.Menu()
        places.append("Unpin all sessions", "win.unpin-all")
        for name, kind, call in (("unpin-all", None, lambda v: self.set_pins([], "All sessions unpinned.")),
                                 ("unpin", None, lambda v: self.unpin(self.menu_sid)),
                                 ("pin", GLib.VariantType.new("s"), lambda v: self.pin_from_menu(v.get_string()))):
            act = Gio.SimpleAction.new(name, kind)
            act.connect("activate", lambda a, v, call=call: call(v))
            self.add_action(act)
        leave = Gio.Menu()
        leave.append("Quit Agent Office", "app.quit")
        menu.append_section("Look", looks)
        menu.append_section("Characters", casts)
        menu.append_section(None, places)
        menu.append_section(None, leave)
        self.theme_action = Gio.SimpleAction.new_stateful("theme", GLib.VariantType.new("s"),
                                                          GLib.Variant("s", self.theme.NAME))
        self.theme_action.connect("activate", lambda a, v: self.set_theme(v.get_string()))
        self.add_action(self.theme_action)
        self.cast_action = Gio.SimpleAction.new_stateful("cast", GLib.VariantType.new("s"),
                                                         GLib.Variant("s", render.CAST))
        self.cast_action.connect("activate", lambda a, v: self.set_cast(v.get_string()))
        self.add_action(self.cast_action)
        hb.pack_end(Gtk.MenuButton(icon_name="preferences-desktop-appearance-symbolic", menu_model=menu, has_frame=False,
                                   tooltip_text="Look and characters of the office (Ctrl+T: next look) · Quit"))
        self.set_titlebar(hb)

        self.area = Gtk.DrawingArea(hexpand=True, vexpand=True)
        self.area.set_draw_func(self.on_draw)
        self.area.set_has_tooltip(True)
        self.area.connect("query-tooltip", self.on_tooltip)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self.on_right_press)
        self.area.add_controller(click)
        drag = Gtk.GestureDrag(button=1)                    # clicks too: a drag that went nowhere
        drag.connect("drag-begin", self.on_drag_begin)
        drag.connect("drag-update", self.on_drag_update)
        drag.connect("drag-end", self.on_drag_end)
        drag.connect("cancel", lambda *_: self.drop_drag())
        self.area.add_controller(drag)
        self.popover = Gtk.PopoverMenu(has_arrow=False, halign=Gtk.Align.START)
        self.popover.set_parent(self.area)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self.on_motion)
        motion.connect("leave", lambda *_: self.set_hover(None))
        self.area.add_controller(motion)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        self.set_child(self.area)
        self.connect("close-request", self.on_close)
        self._size_save = 0
        self.connect("notify::default-width", self.on_resized)
        self.connect("notify::default-height", self.on_resized)
        try:                                                           # SIGUSR1 -> snapshot.png
            gi.require_version("GLibUnix", "2.0")
            from gi.repository import GLibUnix
            GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self.snapshot)
        except (ValueError, ImportError):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, self.snapshot)
        GLib.timeout_add(POLL_MS, self.poll)
        GLib.timeout_add(FRAME_MS, self.frame)

    # ------------------------------------------------------------ data + drawing
    def read(self):
        off = self.reader.read()
        off.pins = self.pins
        return off

    def poll(self):
        self.off = self.read()
        self.compact.poll()
        if self.off.pending_ok:                     # unreadable pending.json never counts as "zero"
            n = len(self.off.items)
            if self.inbox_prev and n == 0:
                self.major_at = time.monotonic()
                print(f"WE MAJOR: inbox {self.inbox_prev} -> 0", flush=True)
            self.inbox_prev = n
        return True

    def major(self):
        """Banner strength 0..1 for MAJOR_S after it was triggered, quick fade in/out."""
        el = time.monotonic() - self.major_at
        if not 0 <= el < MAJOR_S:
            return 0.0
        return max(0.0, min(1.0, el / 0.3, (MAJOR_S - el) / 0.6))

    def frame(self):
        mark = int(time.time() // MAJOR_EVERY_S)    # every 5 min on the clock, whether the inbox was read or not
        if mark != self.major_mark:
            self.major_mark = mark
            self.major_at = time.monotonic()
            print(f"WE MAJOR: {time.strftime('%H:%M:%S')}", flush=True)
        if self.get_mapped() and not self.is_suspended():
            self.area.queue_draw()
        return True

    def static_key(self, w, h, sf):
        o = self.off
        toast = self.toast if time.time() < self.toast_until else ""
        sess = tuple((s.sid, s.name, s.state, s.why, s.context, s.last_ask, s.last_reply, s.doing,
                      s.todo, s.todo_done, int(s.cpu), s.rss >> 22, int((o.now - s.since) // 60) if s.since else 0,
                      int((o.now - s.doing_ts) // 60) if s.doing_ts else 0, render.mode_of(s, o.now), bool(s.clients))
                     for s in o.sessions)
        items = tuple((i.id, i.who, i.what, render.since_label(i.since, o.now)) for i in o.items)
        comp = tuple(sorted((k, v["phase"]) for k, v in self.compact.st.items()))
        usage = json.dumps(o.usage, sort_keys=True)
        return (w, h, sf, sess, items, comp, usage, int(o.sys_cpu), o.mem_used >> 26,
                o.status_age > 180, toast, self.private, json.dumps(o.pins), o.bot_unread, self.theme.NAME, render.CAST)

    def on_draw(self, area, cr, w, h):
        self.paint(cr, w, h, self.get_scale_factor())
        if self.drag and self.L:
            self.draw_drag(cr, w, h)

    def paint(self, cr, w, h, sf):
        """Cached static layer + this frame's animated layer. A look that raises is dropped
        for another one (the default first), so a drawing bug never leaves the window blank."""
        failed = []
        while True:
            try:
                cr.save()
                self.ensure_static(w, h, sf)
                cr.set_source_surface(self.cache, 0, 0)
                cr.paint()
                cr.scale(self.L.g, self.L.g)
                self.theme.draw_dynamic(cr, self.L, self.off, time.monotonic() - self.t0, self.hover, self.major())
                cr.restore()
                return
            except Exception:
                cr.restore()
                traceback.print_exc()
                sys.stderr.flush()
                failed.append(self.theme.NAME)
                label, spare = self.theme.LABEL, themes.other(failed)
                if spare is None:
                    return
                self.set_theme(spare, save=False)
                self.say(f"The {label} look failed — showing {self.theme.LABEL} (see the journal).")

    def ensure_static(self, w, h, sf):
        key = self.static_key(w, h, sf)
        if key != self.cache_key:
            L = self.theme.layout(w, h, self.off, self.private)
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w * sf, h * sf)
            surf.set_device_scale(sf, sf)
            c = cairo.Context(surf)
            c.scale(L.g, L.g)
            toast = self.toast if time.time() < self.toast_until else ""
            hits = self.theme.draw_static(c, L, self.off, self.compact.st, toast, self.private)
            g = L.g
            self.hits = [(k, o, (x * g, y * g, ww * g, hh * g)) for k, o, (x, y, ww, hh) in hits]
            self.L, self.cache, self.cache_key = L, surf, key

    def snapshot(self):
        """SIGUSR1: write the current frame to $XDG_RUNTIME_DIR/agent-office/snapshot.png."""
        w, h = self.area.get_width(), self.area.get_height()
        if w <= 0:
            return True
        print(f"snapshot: {w}x{h} mapped={self.get_mapped()} suspended={self.is_suspended()}", flush=True)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        self.paint(cairo.Context(surf), w, h, self.get_scale_factor())    # fresh even while hidden
        d = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "agent-office")
        os.makedirs(d, exist_ok=True)
        surf.write_to_png(os.path.join(d, "snapshot.png"))
        return True

    def hit(self, x, y):
        if self.drag:                               # nothing else reacts to the pointer meanwhile
            return None, None
        for kind, obj, (hx, hy, hw, hh) in self.hits:
            if hx <= x < hx + hw and hy <= y < hy + hh:
                return kind, obj
        return None, None

    def say(self, msg):
        self.toast, self.toast_until = msg, time.time() + TOAST_S
        self.area.queue_draw()

    def set_private(self, on):
        self.private = on
        if self.eye.get_active() != on:
            self.eye.set_active(on)
        self.conf["private"] = on
        save_conf(self.conf)
        self.area.queue_draw()

    def set_theme(self, name, save=True):
        """Switch the look; an unknown name means the default one."""
        self.theme = themes.get(name)
        self.theme_action.set_state(GLib.Variant("s", self.theme.NAME))
        self.cache_key = None
        if save:
            self.conf["theme"] = self.theme.NAME
            save_conf(self.conf)
        self.area.queue_draw()

    def set_cast(self, name, save=True):
        """Who plays the sessions: the Claudes or the critters; an unknown name means the default."""
        self.cast_action.set_state(GLib.Variant("s", render.set_cast(name)))
        self.cache_key = None
        if save:
            self.conf["cast"] = render.CAST
            save_conf(self.conf)
        self.area.queue_draw()

    def next_theme(self, step=1):
        names = list(themes.all_themes())
        self.set_theme(names[(names.index(self.theme.NAME) + step) % len(names)])
        self.say(f"Look: {self.theme.LABEL}  (Ctrl+T for the next one)")

    def set_hover(self, sid):
        if sid != self.hover:
            self.hover = sid
            self.area.queue_draw()

    # ------------------------------------------------------------ input
    def on_right_press(self, gesture, n, x, y):
        """A session's own menu; elsewhere the window's (always on top, ...)."""
        kind, obj = self.hit(x, y)
        if kind not in HOLDS or render.is_coord(obj):
            self.get_surface().show_window_menu(gesture.get_current_event())
            return
        at, _ = pins.spot(self.off, obj.sid) or (pins.DECK, 0)
        menu = Gio.Menu()
        if obj.sid in pins.owners(self.off):
            menu.append("Unpin", "win.unpin")
        else:
            menu.append("Pin here", f"win.pin::{at}")
        menu.append(*(("Pin in resting", "win.pin::rest") if at == pins.DECK else ("Pin on deck", "win.pin::deck")))
        self.menu_sid = obj.sid
        self.popover.set_menu_model(menu)
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = int(x), int(y), 1, 1
        self.popover.set_pointing_to(spot)
        self.popover.popup()

    def on_drag_begin(self, gesture, x, y):
        self.drop_drag()
        self.press = (x, y, *self.hit(x, y))

    def on_drag_update(self, gesture, dx, dy):
        if not self.press:
            return
        x, y, kind, obj = self.press
        if not self.drag:
            if kind not in HOLDS or max(abs(dx), abs(dy)) <= DRAG_PX:
                return
            if render.is_coord(obj):
                self.press = None
                self.say(f"{obj.name} always sits first on deck.")
                return
            self.set_hover(obj.sid)
            self.area.set_cursor_from_name("grabbing")
        self.drag = (obj, x + dx, y + dy)
        self.area.queue_draw()

    def on_drag_end(self, gesture, dx, dy):
        press, drag = self.press, self.drag
        self.drop_drag()
        if drag:
            s, x, y = drag
            if 0 <= x < self.area.get_width() and 0 <= y < self.area.get_height():      # outside: never mind
                at, slot, _ = self.target(s, x, y)
                self.pin(s, at, slot)
        elif press and max(abs(dx), abs(dy)) <= DRAG_PX:
            self.act(*press[2:])

    def drop_drag(self):
        if self.drag:
            self.area.set_cursor_from_name(None)
            self.set_hover(None)
            self.area.queue_draw()
        self.press = self.drag = None

    def target(self, s, x, y):
        """(part, slot, line to show) for s at the pointer, in window pixels."""
        g = self.L.g
        at, slot, bar = pins.target(self.theme.places(self.L), s.sid, x / g, y / g)
        return at, slot, bar and tuple(v * g for v in bar)

    def draw_drag(self, cr, w, h):
        """The line where the dragged session would go, and its name at the pointer."""
        s, x, y = self.drag
        at, slot, bar = self.target(s, x, y)
        cr.set_source_rgba(*render.rgb(render.AMBER))
        if bar:
            cr.set_line_width(3)
            cr.move_to(*bar[:2])
            cr.line_to(*bar[2:])
            cr.stroke()
        place = slot + 1 + (at == pins.DECK and any(render.is_coord(o) for o in self.off.sessions))
        label = f"{s.name}  →  {'on deck' if at == pins.DECK else 'resting'}, place {place}"
        tw, th = render.measure(cr, label, 10, True)
        bx, by = max(4, min(x + 14, w - tw - 24)), max(4, min(y + 16, h - th - 16))
        render.rrect(cr, bx, by, tw + 20, th + 12, 5)
        cr.set_source_rgba(*render.rgb("#101010", 0.95))
        cr.fill_preserve()
        cr.set_source_rgba(*render.rgb(render.AMBER))
        cr.set_line_width(1)
        cr.stroke()
        render.text(cr, label, bx + 10, by + 6, 10, "#eeeeee", True)

    # ------------------------------------------------------------ pins
    def set_pins(self, new, msg):
        self.pins = self.off.pins = self.conf["pins"] = new
        if not DEMO:                                # the demo's sessions are not worth remembering
            save_conf(self.conf)
        self.say(msg)

    def pin(self, s, at, slot):
        self.set_pins(pins.place(self.off, s, at, slot),
                      f"{s.name} pinned {'on deck' if at == pins.DECK else 'in resting'}. A click on its pin undoes that.")

    def unpin(self, sid):
        s = next((s for s in self.off.sessions if s.sid == sid), None)
        if s:
            self.set_pins(pins.remove(self.off, sid), f"{s.name} unpinned.")

    def pin_from_menu(self, at):
        """Where it is, or at the top of the other part."""
        s = next((s for s in self.off.sessions if s.sid == self.menu_sid), None)
        now = s and pins.spot(self.off, s.sid)
        if now:
            self.pin(s, at, now[1] if now[0] == at else 0)

    # ------------------------------------------------------------ clicks and keys
    def act(self, kind, obj):
        """A click."""
        if kind == "pin":
            self.unpin(obj.sid)
            return
        if DEMO and kind:
            self.say("Demo office: nothing to open here.")
        elif kind == "bot":
            self.open_bot()
        elif kind == "session":
            c = self.compact.st.get(obj.sid)
            if c and c["phase"] == "ready":
                self.handoff(obj)
            else:
                self.focus(obj.pid, obj.name, obj.state)
        elif kind == "compact":
            if self.compact.click(obj) == "handoff":
                self.handoff(obj)
            else:
                c = self.compact.st.get(obj.sid)
                if c and c["phase"] == "armed":
                    self.say(f"Compact {obj.name}? Click CONFIRM? within {ARM_S}s.")
                elif c and c["phase"] == "wait":
                    self.say(f"Asked the coordinator to save {obj.name}'s notes first…")
        elif kind == "compact-off":
            self.say("Compact works on idle sessions only.")
        elif kind == "item":
            if obj.link:
                Gtk.UriLauncher.new(obj.link).launch(self, None, None, None)
            elif obj.session_pid:
                s = next((s for s in self.off.sessions if s.pid == obj.session_pid), None)
                if s:
                    self.focus(s.pid, s.name, s.state)
        self.area.queue_draw()

    def on_motion(self, ctl, x, y):
        if self.drag:
            return
        kind, obj = self.hit(x, y)
        self.area.set_cursor_from_name("pointer" if kind and kind != "compact-off" else None)
        self.set_hover("bot" if kind == "bot" else obj.sid if kind in HOLDS else None)

    def on_key(self, ctl, keyval, code, state):
        if keyval == Gdk.KEY_Escape and self.drag:
            self.drop_drag()
            return True
        if state & Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_h, Gdk.KEY_H):
            self.set_private(not self.private)
            return True
        if state & Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_t, Gdk.KEY_T):
            self.next_theme(-1 if state & Gdk.ModifierType.SHIFT_MASK else 1)
            return True
        return False

    def on_tooltip(self, area, x, y, keyboard, tip):
        kind, obj = self.hit(x, y)
        if kind == "session":
            c = self.compact.st.get(obj.sid)
            extra = ""
            if c:
                extra = {"armed": "\nCompact: click CONFIRM? to go ahead",
                         "wait": "\nCompact: the coordinator is saving its notes",
                         "ready": "\nCompact: notes saved — click to open the tab with /compact on the clipboard",
                         "error": f"\nCompact failed: {c.get('reason', '')}"}[c["phase"]]
            detail = "" if self.private else "\n" + "\n".join(
                x for x in (obj.doing and f"doing: {obj.doing}", obj.last_reply and f"last reply: {obj.last_reply}",
                            obj.last_ask and f"you asked: {obj.last_ask}") if x)
            tip.set_text(f"{obj.name}  ·  pid {obj.pid}{detail}\nclick: "
                         f"{'open it in the Claude app' if obj.host else 'bring its tab to front'}"
                         f"{'' if render.is_coord(obj) else '  ·  drag: move and pin it'}{extra}")
        elif kind == "pin":
            tip.set_text(f"{obj.name} is pinned here. Click: unpin")
        elif kind == "bot":
            tip.set_text(f"{render.BOT_NAME.capitalize()} — a note is waiting for you. Click: open {render.BOT_APP}" if self.off.bot_unread
                         else f"{render.BOT_NAME.capitalize()} — chilling. Click: open {render.BOT_APP}")
        elif kind in ("compact", "compact-off"):
            tip.set_text("Compact: the coordinator first saves this session's open work to memory, then you get\n"
                         "its tab with /compact on the clipboard (Ctrl+Shift+V, Enter). Idle sessions only.")
        elif kind == "item":
            tail = obj.link or ("click: go to the session" if obj.session_pid else "")
            tip.set_text(f"{obj.who}: {obj.what}\n{tail}".strip())
        else:
            return False
        return True

    def on_resized(self, *_):
        """Remember the size (debounced) so a restart opens the window the same size."""
        if self._size_save:
            GLib.source_remove(self._size_save)
        self._size_save = GLib.timeout_add(1500, self._save_size)

    def _save_size(self):
        self._size_save = 0
        self.save_size()
        return False

    def save_size(self):
        if not (self.is_maximized() or self.is_fullscreen()):
            w, h = self.get_default_size()
            self.conf.update(width=w, height=h)
            save_conf(self.conf)

    def on_close(self, *_):
        """X, Alt+F4, "Close" in the window menu or in the dock's: never the end of the office by
        accident. The window steps aside like a minimized one -- the office keeps running, the dock
        shows it as running, and a click there brings the window back as it was (place, size,
        always on top). Quit is in the palette menu."""
        self.save_size()
        print("close requested: minimized, still running (Quit is in the palette menu)", flush=True)
        self.minimize()
        return True

    # ------------------------------------------------------------ actions
    def activation_token(self, info=None):
        try:
            ctx = self.get_display().get_app_launch_context()
            info = info or desktop_app("org.gnome.Ptyxis.desktop")
            return ctx.get_startup_notify_id(info, []) or ""
        except Exception:
            return ""

    def focus(self, pid, name, state):
        s = next((s for s in self.off.sessions if s.host and s.pid == pid and s.name == name), None)
        if s:                                              # on another machine: over Remote Control
            if s.url:
                self.open_remote(s.url)
            else:
                self.say(f"{name}: Remote Control is off in this session.")
            return
        argv = ["/usr/bin/python3", "-I", os.path.join(HERE, "focus.py"), str(pid), name, state,
                self.activation_token()]
        try:
            Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE).wait_async(None, None, None)
        except GLib.Error as e:
            self.say(f"focus failed: {e.message}")

    def launch_app(self, info, *args):
        """Start a desktop app in a systemd scope of its own: as a plain child of this window it would
        live under the window's memory cap and be stopped with it."""
        ctx = self.get_display().get_app_launch_context()
        run = GLib.find_program_in_path("systemd-run")
        if not run:
            info.launch_uris(list(args), ctx)
            return
        argv = [a for a in GLib.shell_parse_argv(info.get_commandline())[1] if not (len(a) == 2 and a[0] == "%")]
        sp = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
        token = self.activation_token(info)
        if token:
            sp.setenv("XDG_ACTIVATION_TOKEN", token, True)
            sp.setenv("DESKTOP_STARTUP_ID", token, True)
        sp.spawnv([run, "--user", "--scope", "--collect", "--quiet", "--", *argv, *args]).wait_async(None, None, None)

    def open_remote(self, url):
        """A session of another machine: in the Claude app, or its web page when the app is missing."""
        web, info = "https://claude.ai/code/", desktop_app("com.anthropic.Claude.desktop")
        if info and url.startswith(web + "session_"):
            try:
                self.launch_app(info, "claude://code/" + url[len(web):])
                return
            except GLib.Error as e:
                print(f"claude app: {e.message}", flush=True)
        Gtk.UriLauncher.new(url).launch(self, None, None, None)

    def open_bot(self):
        """the bot lives in the ChatGPT app (or AGENT_OFFICE_BOT_APP): launching it again raises the running window
        (our launch context carries the Wayland activation token)."""
        now = time.monotonic()
        if now - getattr(self, "_bot_at", 0) < 2:          # one launch per click, never a burst
            return
        self._bot_at = now
        name = render.BOT_APP if render.BOT_APP.endswith(".desktop") else render.BOT_APP.lower() + ".desktop"
        info = desktop_app(name)
        if info is None:
            self.say(f"{render.BOT_APP} app not found ({name})")
            return
        try:
            self.launch_app(info)
        except GLib.Error as e:
            self.say(f"{render.BOT_APP}: {e.message}")

    def handoff(self, s):
        self.get_clipboard().set_content(Gdk.ContentProvider.new_for_value("/compact"))
        self.focus(s.pid, s.name, s.state)
        self.compact.finish(s.sid, ".done")
        self.say(f"{s.name}: /compact copied — Ctrl+Shift+V, then Enter")


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID + (".Demo" if DEMO else ""), flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.win = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for name, call in (("theme", lambda w, v: w.set_theme(v)),     # gapplication action <id> theme "'name'"
                           ("cast", lambda w, v: w.set_cast(v))):       # ... cast "'critters'"
            act = Gio.SimpleAction.new(name, GLib.VariantType.new("s"))
            act.connect("activate", lambda a, v, call=call: self.win and call(self.win, v.get_string()))
            self.add_action(act)
        leave = Gio.SimpleAction.new("quit", None)                     # the palette menu; gapplication action <id> quit
        leave.connect("activate", lambda *_: self.leave())
        self.add_action(leave)

    def do_activate(self):
        if self.win is None:
            self.win = OfficeWindow(self)
        self.win.present()

    def leave(self):
        """The one way out that is meant: closing the window only puts it aside."""
        if self.win is not None:
            self.win.save_size()
        print("quit requested", flush=True)
        self.quit()


if __name__ == "__main__":
    sys.exit(App().run(sys.argv[:1]))
