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
        running and its dock icon brings it back as it was. A second time quits (AGAIN_S); so do
        Ctrl+Q and the palette menu.
Keys:   Ctrl+H hide/show the activity texts (screen sharing)
        Ctrl+Q quit
        Ctrl+T next look (Ctrl+Shift+T previous); also the palette button in the title bar,
        which chooses the characters too: Claudes or the original critters, and the colours of Terminal.
        The looks live in office/themes/; the choices are kept in settings.json.
"""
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
gi.require_version("Graphene", "1.0")
import cairo  # noqa: E402
from gi.repository import Gdk, Gio, GLib, Graphene, Gtk  # noqa: E402

try:                                # GNOME's own look for the title bar and the menus; the office does without, too
    gi.require_version("Adw", "1")
    from gi.repository import Adw
except (ValueError, ImportError):
    Adw = None

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from office import render, themes  # noqa: E402
from office import demo, koi, palettes  # noqa: E402
from office.desk import DEMO, FRAME_MS, HOLDS, POLL_MS, Desk, bot_desktop, claude_link, save_conf  # noqa: E402
from office.model import Reader  # noqa: E402

APP_ID = "io.github.adilcan.AgentOffice"
AGAIN_S, DOUBLE_S = 15, .6            # closing it again so soon after it came back (as long as the hint shows) quits; a double click is one


# The title bar where there is no libadwaita, 26 px instead of the theme's 47: small buttons, no minimum height. The
# last two rules keep the theme's trick of a close button that reaches the window's edge.
SLIM = """
headerbar.slim { min-height: 0; padding: 0 4px; }
headerbar.slim .title { font-size: 0.9em; }
headerbar.slim button { min-height: 0; min-width: 0; padding: 2px 5px; margin: 2px 0; }
headerbar.slim menubutton { margin: 0; }
headerbar.slim windowcontrols > button { min-height: 0; min-width: 0; padding: 0; margin: 0; }
headerbar.slim windowcontrols > button > image { min-height: 16px; min-width: 16px; padding: 2px; margin: 0 2px; }
headerbar.slim windowcontrols.end { margin-right: -4px; }
headerbar.slim windowcontrols.end > button:last-child { padding-right: 4px; }
"""


def bar_css(p):
    """The title bar and the menus in a palette's colours, as a terminal does it; without one they are the desktop's."""
    if not p:
        return ""
    bg, bar, box, line = p["ink"]
    if Adw is None:
        return f"headerbar {{ background: {bar}; color: {p['text']}; }}"
    return (f":root {{ --window-bg-color: {bg}; --window-fg-color: {p['text']}; --headerbar-bg-color: {bar}; "
            f"--headerbar-backdrop-color: {bar}; --headerbar-fg-color: {p['text']}; --headerbar-border-color: {line}; "
            f"--popover-bg-color: {box}; --popover-fg-color: {p['text']}; "
            f"--accent-color: {p['steps'][2]}; --accent-bg-color: {p['steps'][2]}; --accent-fg-color: {bg}; }}")


def desktop_app(name):
    try:
        gi.require_version("GioUnix", "2.0")
        from gi.repository import GioUnix
        return GioUnix.DesktopAppInfo.new(name)
    except (ValueError, ImportError, AttributeError):
        return Gio.DesktopAppInfo.new(name)


class Water(Gtk.Widget):
    """The koi: a layer over the office that has something only in its empty cells. They get frames of their own,
    and only the little rectangle that each is in is drawn again; the office below stays as it is meanwhile."""
    __gtype_name__ = "AgentOfficeWater"

    def __init__(self, win):
        super().__init__(can_target=False, can_focus=False)
        self.win, self.timer = win, 0

    def start(self):
        if not self.timer:
            self.win.swam = time.monotonic()
            self.timer = GLib.timeout_add(int(koi.SWIM_S * 1000), self.tick)

    def tick(self):
        if not self.win.swims():
            self.timer = 0
            self.queue_draw()                           # without them
            return False
        self.win.swim()
        self.queue_draw()
        return True

    def do_snapshot(self, snap):
        for cells, (x, y, cw) in self.win.school():
            rows, cols = [c[0] for c in cells], [c[1] for c in cells]
            box = Graphene.Rect().init(x + min(cols) * cw, y + min(rows) * 2 * cw, (max(cols) - min(cols) + 1) * cw,
                                       (max(rows) - min(rows) + 1) * 2 * cw)
            koi.paint(snap.append_cairo(box), cells, x, y, cw)


class OfficeWindow(Desk, Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Agent Office")
        self.bar = Gtk.CssProvider()                                    # above the user's gtk.css, which is read only once
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.bar, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        self.start(demo.Reader() if DEMO else Reader())
        self.set_default_size(int(self.conf.get("width", 960)), int(self.conf.get("height", 760)))
        self.set_size_request(380, 300)
        self.theme = themes.get(self.conf.get("theme", themes.DEFAULT))

        hb = Gtk.HeaderBar()
        if Adw is None:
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
        casts.append("Koi", "win.koi")
        counts = Gio.Menu()
        for name, label in koi.COUNTS.items():
            counts.append(label, f"win.koi-count::{name}")
        casts.append_submenu("How many koi", counts)
        colors = Gio.Menu()
        for name, label in palettes.CHOICES.items():
            colors.append(label, f"win.colors::{name}")
        looks.append_submenu("Colours of Terminal", colors)
        places = Gio.Menu()
        places.append("Unpin all sessions", "win.unpin-all")
        for name, kind, call in (("unpin-all", None, lambda v: self.unpin_all()),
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
        self.colors_action = Gio.SimpleAction.new_stateful("colors", GLib.VariantType.new("s"),
                                                           GLib.Variant("s", self.colors))
        self.colors_action.connect("activate", lambda a, v: self.set_colors(v.get_string()))
        self.add_action(self.colors_action)
        self.koi_action = Gio.SimpleAction.new_stateful("koi", None, GLib.Variant("b", self.koi))
        self.koi_action.connect("activate", lambda *_: self.set_koi(not self.koi))
        self.add_action(self.koi_action)
        self.count_action = Gio.SimpleAction.new_stateful("koi-count", GLib.VariantType.new("s"),
                                                          GLib.Variant("s", str(self.koi_count or "auto")))
        self.count_action.connect("activate", lambda a, v: self.set_koi_count(v.get_string()))
        self.add_action(self.count_action)
        hb.pack_end(Gtk.MenuButton(icon_name="preferences-desktop-appearance-symbolic", menu_model=menu, has_frame=False,
                                   tooltip_text="Look and characters of the office (Ctrl+T: next look) · Quit (Ctrl+Q)"))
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
        self.water, self.wet, self.box = Water(self), None, None       # wet: the static layer that the koi know
        over = Gtk.Overlay(child=self.area)
        over.add_overlay(self.water)
        self.set_child(over)
        self.asked, self.again = 0.0, 0.0       # when it was last asked to close; until when once more means quit
        self.connect("close-request", self.on_close)
        self.connect("notify::is-active", self.on_back)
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
    def frame(self):
        self.tick()
        if self.get_mapped() and not self.is_suspended():
            self.area.queue_draw()
            if self.swims():
                self.water.start()
        return True

    def on_draw(self, area, cr, w, h):
        self.paint(cr, w, h, self.get_scale_factor())
        self.box = None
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
            self.L, self.cache, self.cache_key, self.drawn = L, surf, key, self.off
        self.renew_hits()

    # ------------------------------------------------------------ the koi
    def swims(self):
        return self.koi and hasattr(self.theme, "water") and self.get_mapped() and not self.is_suspended()

    def school(self):
        """[(cells of a koi, (x, y, width of a cell))] in the window's pixels; those that are out of sight left out."""
        L = self.L
        if not (self.koi and self.cache and hasattr(self.theme, "water") and hasattr(L, "cw")):
            return []
        try:
            if self.wet is not self.cache:
                self.pond.water(*self.theme.water(self.cache, L))
                self.wet = self.cache
            x, y, cw, major = round(L.ox * L.g), round(L.oy * L.g), L.cw, self.major()

            def free(r, c):
                if major and r < L.head:                # the banner is over the title
                    return False
                if not self.box:
                    return True
                bx, by, bw, bh = self.box               # the name of what is dragged
                return not (bx - cw < x + c * cw < bx + bw and by - 2 * cw < y + r * 2 * cw < by + bh)
            return [(cells, (x, y, cw)) for cells in self.pond.cells(free) if cells]
        except Exception:                               # the office does not depend on its fish
            traceback.print_exc()
            sys.stderr.flush()
            self.koi = False
            return []

    def set_colors(self, name):
        super().set_colors(name)
        self.colors_action.set_state(GLib.Variant("s", self.colors))

    def wear(self):
        super().wear()
        self.bar.load_from_string(bar_css(self.palette))

    def set_koi_count(self, name):
        super().set_koi_count(name)
        self.count_action.set_state(GLib.Variant("s", str(self.koi_count or "auto")))

    def set_koi(self, on):
        super().set_koi(on)
        self.koi_action.set_state(GLib.Variant("b", on))

    def snapshot(self):
        """SIGUSR1: write the current frame to $XDG_RUNTIME_DIR/agent-office/snapshot.png."""
        w, h = self.area.get_width(), self.area.get_height()
        if w <= 0:
            return True
        print(f"snapshot: {w}x{h} mapped={self.get_mapped()} suspended={self.is_suspended()}", flush=True)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surf)
        self.paint(cr, w, h, self.get_scale_factor())                    # fresh even while hidden
        for cells, place in self.school():
            koi.paint(cr, cells, *place)
        d = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "agent-office")
        os.makedirs(d, exist_ok=True)
        surf.write_to_png(os.path.join(d, "snapshot.png"))
        return True

    def set_private(self, on):
        super().set_private(on)
        if self.eye.get_active() != on:
            self.eye.set_active(on)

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
        super().set_cast(name, save)
        self.cast_action.set_state(GLib.Variant("s", render.CAST))

    def next_theme(self, step=1):
        names = list(themes.all_themes())
        self.set_theme(names[(names.index(self.theme.NAME) + step) % len(names)])
        self.say(f"Look: {self.theme.LABEL}  (Ctrl+T for the next one)")

    # ------------------------------------------------------------ input
    def on_right_press(self, gesture, n, x, y):
        """A session's own menu; elsewhere the window's (always on top, ...)."""
        kind, obj = self.hit(x, y)
        if kind not in HOLDS or render.is_coord(obj):
            self.get_surface().show_window_menu(gesture.get_current_event())
            return
        menu = Gio.Menu()
        for label, at in self.pin_menu(obj):
            menu.append(label, f"win.pin::{at}" if at else "win.unpin")
        self.menu_sid = obj.sid
        self.popover.set_menu_model(menu)
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = int(x), int(y), 1, 1
        self.popover.set_pointing_to(spot)
        self.popover.popup()

    def on_drag_begin(self, gesture, x, y):
        self.press_at(x, y)

    def on_drag_update(self, gesture, dx, dy):
        self.drag_by(dx, dy)

    def on_drag_end(self, gesture, dx, dy):
        self.release(dx, dy)

    def inside(self, x, y):
        return 0 <= x < self.area.get_width() and 0 <= y < self.area.get_height()

    def redraw(self):
        self.area.queue_draw()

    def cursor(self, name):
        self.area.set_cursor_from_name(name)

    def draw_drag(self, cr, w, h):
        """The line where the dragged session would go, and its name at the pointer."""
        s, x, y = self.drag
        at, slot, bar = self.target(s, x, y)
        mark, back, ink = getattr(self.theme, "drag", tuple)() or (render.AMBER, "#101010", "#eeeeee")
        cr.set_source_rgba(*render.rgb(mark))
        if bar:
            cr.set_line_width(3)
            cr.move_to(*bar[:2])
            cr.line_to(*bar[2:])
            cr.stroke()
        label = self.drag_label(s, at, slot)
        tw, th = render.measure(cr, label, 10, True)
        bx, by = max(4, min(x + 14, w - tw - 24)), max(4, min(y + 16, h - th - 16))
        self.box = bx, by, tw + 20, th + 12
        render.rrect(cr, bx, by, tw + 20, th + 12, 5)
        cr.set_source_rgba(*render.rgb(back, 0.95))
        cr.fill_preserve()
        cr.set_source_rgba(*render.rgb(mark))
        cr.set_line_width(1)
        cr.stroke()
        render.text(cr, label, bx + 10, by + 6, 10, ink, True)

    # ------------------------------------------------------------ clicks and keys
    def on_motion(self, ctl, x, y):
        self.point(x, y)

    def on_key(self, ctl, keyval, code, state):
        if keyval == Gdk.KEY_Escape and self.drag:
            self.drop_drag()
            return True
        if state & Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_q, Gdk.KEY_Q):
            self.get_application().leave()
            return True
        if state & Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_h, Gdk.KEY_H):
            self.set_private(not self.private)
            return True
        if state & Gdk.ModifierType.CONTROL_MASK and keyval in (Gdk.KEY_t, Gdk.KEY_T):
            self.next_theme(-1 if state & Gdk.ModifierType.SHIFT_MASK else 1)
            return True
        return False

    def on_tooltip(self, area, x, y, keyboard, tip):
        text = self.tip(*self.hit(x, y))
        if text:
            tip.set_text(text)
        return bool(text)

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
        """X, Alt+F4, "Close" in the window menu, "Quit" in the dock's (they all look the same from
        here): never the end of the office by accident. The window steps aside like a minimized one --
        the office keeps running, the dock shows it as running, and a click there brings the window
        back as it was (place, size, always on top). Asked again while it is aside, or within
        AGAIN_S after it came back, it was no accident: quit. A double click counts once."""
        now, last = time.monotonic(), self.asked
        self.asked = now
        if now < self.again and now - last > DOUBLE_S:
            self.get_application().leave()
            return True
        self.save_size()
        print("close requested: minimized, still running (once more quits, or Ctrl+Q)", flush=True)
        self.again = float("inf")
        self.minimize()
        return True

    def on_back(self, *_):
        if self.is_active() and self.again == float("inf"):
            self.again = time.monotonic() + AGAIN_S
            self.say("Still running · close it again, or Ctrl+Q, to quit")

    # ------------------------------------------------------------ actions
    def activation_token(self, info=None):
        try:
            ctx = self.get_display().get_app_launch_context()
            info = info or desktop_app("org.gnome.Ptyxis.desktop")
            return ctx.get_startup_notify_id(info, []) or ""
        except Exception:
            return ""

    def spawn(self, argv):
        try:
            Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE).wait_async(None, None, None)
        except GLib.Error as e:
            self.say(f"focus failed: {e.message}")

    def open_link(self, url):
        Gtk.UriLauncher.new(url).launch(self, None, None, None)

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
        mine, info = claude_link(url), desktop_app("com.anthropic.Claude.desktop")
        if info and mine:
            try:
                self.launch_app(info, mine)
                return
            except GLib.Error as e:
                print(f"claude app: {e.message}", flush=True)
        self.open_link(url)

    def open_bot(self):
        """the bot lives in the ChatGPT app (or AGENT_OFFICE_BOT_APP): launching it again raises the running window
        (our launch context carries the Wayland activation token)."""
        now = time.monotonic()
        if now - getattr(self, "_bot_at", 0) < 2:          # one launch per click, never a burst
            return
        self._bot_at = now
        name = bot_desktop()
        info = desktop_app(name)
        if info is None:
            self.say(f"{render.BOT_APP} app not found ({name})")
            return
        try:
            self.launch_app(info)
        except GLib.Error as e:
            self.say(f"{render.BOT_APP}: {e.message}")

    def copy(self, text):
        self.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(text))


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID + (".Demo" if DEMO else ""), flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.win = None

    def do_startup(self):
        Gtk.Application.do_startup(self)
        if Adw is not None:
            Adw.init()
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        else:
            Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
            css = Gtk.CssProvider()
            css.load_from_string(SLIM)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                      Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for name, call in (("theme", lambda w, v: w.set_theme(v)),     # gapplication action <id> theme "'name'"
                           ("cast", lambda w, v: w.set_cast(v)),        # ... cast "'critters'"
                           ("colors", lambda w, v: w.set_colors(v)),    # ... colors "'koi'"
                           ("koi-count", lambda w, v: w.set_koi_count(v))):     # ... koi-count "'4'", "'auto'"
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
