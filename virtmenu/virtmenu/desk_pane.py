"""This computer's own screen in virtual-virtman's window, like the screen of a VM. When its turn comes in Next VM, the window so stays where it is.

It is a picture to look at. Clicks and keys in it do nothing, because the real screen is right there, and a click in the picture would have to move the same mouse away from it.

A monitor that virtual-virtman is on contains this window, and in it itself again and again. So with several monitors it begins with one that the window is not on. The person can choose any of them, or all,
with the arrow beside Full screen, also the one with the endless mirror."""
import threading

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import distro  # noqa: E402
from .desk_cast import Cast, missing  # noqa: E402
from .displays import ACTUAL, FIT, Pane  # noqa: E402
from .mesh_pane import other_monitor  # noqa: E402
from .ui import monitors  # noqa: E402
from .screen_numbers import found, kept, read  # noqa: E402
from .which_screen import shrunk  # noqa: E402

REST = 10000                                    # milliseconds out of sight until the desktop's sharing ends. Its sign in the panel says that somebody looks, which is not so then
LOOK = 1000                                     # milliseconds between two looks at where the window is. There is no signal for that which also covers full screen


class DeskPane(Pane):
    """The picture of one monitor of this computer, or of all."""
    can_send_keys = False
    modes = (FIT, ACTUAL)
    on_monitors = staticmethod(lambda: None)    # ScreenView puts its own here

    def __init__(self, on_end, mode, word="", keep=lambda _word: None, cast=Cast):
        """word: the desktop's word for a permission that it gave before. keep: called with the next one. cast: what gets the pictures, for the tests."""
        super().__init__(on_end, mode)
        self.places, self.pictures, self.lock, self.alone, self.chosen, self.keep = {}, {}, threading.Lock(), None, False, keep
        self.kept = None                        # what the person chose, also an earlier time, see screen_numbers.py
        self.note.set_text("The desktop asks which monitors virtual-virtman may show. Choose all of them. It asks only once.")
        self.area = Gtk.DrawingArea(can_focus=True)
        self.area.connect("draw", self._draw)
        self.area.connect("map", lambda _a: self._rest())
        self.area.connect("unmap", lambda _a: self._rest())
        self.word, self.make, self.resting = word, cast, None
        self.waits = False                      # whether a new picture waits to be drawn
        self.cast = None
        if lack := missing() if cast is Cast else []:
            GLib.idle_add(self.end, f"This needs {', '.join(distro.package(x) for x in lack)}. Put it in with: {distro.how_to_install(*lack)}")
            return
        self._open()
        GLib.timeout_add(LOOK, self._step_aside)

    def _open(self):
        self.cast = self.make(self._heard, self.word).start()

    # -- what comes

    def _heard(self, what, got):
        if what == "picture":                   # in GStreamer's thread. It is only put down here, and the window draws it when it gets to it
            n, w, h, row, data = got
            with self.lock:
                fresh = n not in self.pictures or self.pictures[n].get_width() != w or self.pictures[n].get_height() != h
                self.pictures[n] = cairo.ImageSurface.create_for_data(bytearray(data), cairo.Format.RGB24, w, h, row)
            if not self.waits:
                self.waits = True
                GLib.idle_add(self._new, fresh)
        elif self.ended:
            return
        elif what == "ready":
            self.places = got
            if not got:
                self.end("No monitor was chosen.")
                return
            if choice := read(self.kept):       # by the place of the monitor. The one that is gone leaves the choice to this program again
                number = None if choice[0] is None else found(*choice, {n: tuple(p) for n, p in got.items()})
                self.chosen = choice[0] is None or number is not None
                self.alone = number if self.chosen else self.alone
            if self.alone not in got and not (self.chosen and self.alone is None):       # not after a rest, when it goes on as it was
                self.alone = next(iter(got))
            self.show_widget(self.area)
            self._step_aside()
            self._rest()
            self.on_monitors()
        elif what == "word":
            self.word = got
            self.keep(got)
        elif what == "over":
            self.end(got)

    def _new(self, fresh):
        self.waits = False
        if fresh:
            self.reshape()
        self.area.queue_draw()
        return False

    def _wanted(self):
        return [n for n in self.places if self.alone in (None, n)]

    def _rest(self):
        """Pictures come only of what shows, and only while it can be seen. Out of sight for longer, the sharing ends, and with it the desktop's sign that the screen is seen. It begins again
        by itself, and the desktop doesn't ask, because of the word."""
        if self.ended:
            return
        seen = self.area.get_mapped()
        if self.resting:
            GLib.source_remove(self.resting)
            self.resting = None
        if seen and self.cast is None:
            self._open()
        elif self.cast and self.places:
            self.cast.show(self._wanted() if seen else [])
            if not seen:
                self.resting = GLib.timeout_add(REST, self._sleep)

    def _sleep(self):
        self.resting = None
        if self.cast:
            self.cast.close()
            self.cast = None
        return False

    def _step_aside(self):
        """Go on to a monitor that the window is not on, unless the person has chosen one."""
        if self.ended:
            return False
        window = self.area.get_toplevel().get_window() if self.area.get_mapped() else None
        if window and len(self.places) > 1 and not self.chosen:
            ours = [(g.x, g.y, g.width, g.height) for g in (m.get_geometry() for m in monitors(window.get_display()))]
            now = window.get_display().get_monitor_at_window(window).get_geometry()
            other = other_monitor(self.places, ours, ours.index((now.x, now.y, now.width, now.height)))
            if other is not None and other != self.alone:
                self._change(other)
                self.on_monitors()
        return True

    def _change(self, number):
        self.alone = number
        self._rest()
        self.reshape()
        self.area.queue_draw()

    # -- what shows

    def _parts(self):
        """[(number, x, y, width, height)] of what shows, counted from its own upper left corner, and the size of the whole."""
        parts = [(n, *self.places[n]) for n in self._wanted()]
        if len(parts) == 1:                     # the real size of its picture, which is another one than its place on an enlarged desktop
            n, _x, _y, w, h = parts[0]
            p = self.pictures.get(n)
            return [(n, 0, 0, *((p.get_width(), p.get_height()) if p else (w, h)))]
        left, top = min((x for _n, x, _y, _w, _h in parts), default=0), min((y for _n, _x, y, _w, _h in parts), default=0)
        return [(n, x - left, y - top, w, h) for n, x, y, w, h in parts]

    def source_size(self):
        with self.lock:
            parts = self._parts()
        return (max(x + w for _n, x, _y, w, _h in parts), max(y + h for _n, _x, y, _w, h in parts)) if parts else None

    def _draw(self, _w, cr):
        size, a = self.source_size(), self.area.get_allocation()
        if not size or min(size) < 1:
            return True
        by = 1 / self.get_scale_factor() if self.mode == ACTUAL else min(a.width / size[0], a.height / size[1])
        cr.translate((a.width - size[0] * by) / 2, (a.height - size[1] * by) / 2)
        cr.scale(by, by)
        with self.lock:
            for n, x, y, w, h in self._parts():
                p = self.pictures.get(n)
                if p:
                    cr.save()
                    cr.translate(x, y)
                    cr.scale(w / p.get_width(), h / p.get_height())
                    cr.set_source_surface(p, 0, 0)
                    cr.get_source().set_filter(cairo.Filter.GOOD)       # thin lines in text vanish without it
                    cr.paint()
                    cr.restore()
        return True

    def names(self):
        """[(number or None, name)] of the screens to choose from, see ScreenView.screens()."""
        return [*([(None, "All screens")] if len(self.places) > 1 else []), *((n, f"Screen {n + 1}") for n in self.places)]

    def recall(self, said):
        """Show what the person chose the last time, as soon as the desktop has told its monitors."""
        self.kept = said if read(said) else None

    def to_keep(self):
        """The choice for the settings."""
        return self.kept

    def small(self, number, width):
        """A small picture of this monitor, see PicturePane.small(). Only what shows now has one, because nothing else is sent."""
        with self.lock:
            p = self.pictures.get(number)
            return shrunk(p, p.get_width(), p.get_height(), width) if p else None

    def show_only(self, number):
        """What the person chose. From then on nothing is chosen for them."""
        self.chosen, self.kept = True, kept(number, self.places.get(number))
        self._change(number)

    def screenshot(self):
        with self.lock:
            p = self.pictures.get(self.alone if self.alone is not None else next(iter(self.places), None))
            return Gdk.pixbuf_get_from_surface(p, 0, 0, p.get_width(), p.get_height()) if p else None

    def grab(self):
        self.area.grab_focus()

    def close(self):
        super().close()
        self.ended = True
        if self.resting:
            GLib.source_remove(self.resting)
            self.resting = None
        if self.cast:
            self.cast.close()
