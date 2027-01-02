"""The display that shows a VM's screen straight from QEMU, with mouse and keys. See qemu_screen.py for where the picture comes from.

The mouse goes in and out freely when the VM has a tablet, which every VM made by virtual-virtman has. Before the VM's system uses that, and in VMs without one, the VM's mouse only hears how
far it was moved. Then a click into the picture holds the mouse there, and Ctrl+Alt lets it go, as in SPICE and VNC."""
import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import qemu_screen as qemu  # noqa: E402
from .displays import ACTUAL, GUEST, Beside, HoldKeys  # noqa: E402

CODES = {"Control_L": 29, "Alt_L": 56, "Delete": 111, "BackSpace": 14, "Print": 99, "F11": 87, "F12": 88, **{f"F{n}": 58 + n for n in range(1, 11)}}    # what displays.KEYS sends, as Linux's numbers
BUTTONS = {1: qemu.LEFT, 2: qemu.MIDDLE, 3: qemu.RIGHT, 8: qemu.SIDE, 9: qemu.EXTRA}         # GTK's numbers
WHEEL = {Gdk.ScrollDirection.UP: qemu.UP, Gdk.ScrollDirection.DOWN: qemu.DOWN, Gdk.ScrollDirection.LEFT: qemu.WHEEL_LEFT, Gdk.ScrollDirection.RIGHT: qemu.WHEEL_RIGHT}
CTRL, ALT = (29, 97), (56, 100)
X_OFFSET = 8                                    # GTK's hardware numbers of keys are Linux's plus this
SETTLE = 300                                    # milliseconds that the window has to keep its size before the VM is asked for the same one


class QemuPane(Beside):
    """One view of a Feed. Several can show the same VM at once."""

    def __init__(self, on_end, mode, take, give_back, sound=None):
        """take: gets the feed, and give_back(feed) returns it. sound: opens the connection for the sound over SPICE, or None."""
        super().__init__(on_end, mode)
        self.get_sound, self.give_back = sound, give_back
        self.held, self.pressed, self.wheel = set(), set(), [0.0, 0.0]     # the keys and buttons that the VM believes to be down, and parts of a step of the wheel
        self.locked, self.back = False, None    # whether the mouse is held here, and the place on the monitor that it is put back to after each move
        self.due, self.dirty = False, []      # whether the window's thread is about to look, and which parts are new. None among them: everything
        self.drawn_shape, self.asked, self.timer = None, None, 0
        a = self.area = Gtk.DrawingArea(can_focus=True)
        a.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK |
                     Gdk.EventMask.KEY_PRESS_MASK | Gdk.EventMask.KEY_RELEASE_MASK | Gdk.EventMask.FOCUS_CHANGE_MASK)
        self.keys = HoldKeys(a)
        for name, fn in (("draw", self._draw), ("button-press-event", self._button), ("button-release-event", self._button), ("motion-notify-event", self._motion), ("scroll-event", self._scroll),
                         ("key-press-event", self._key), ("key-release-event", self._key), ("focus-out-event", self._left), ("size-allocate", self._sized)):
            a.connect(name, fn)
        for name, looks in (("map", True), ("unmap", False)):
            a.connect(name, lambda _a, looks=looks: self._looks(looks))
        self.set_can_focus(True)                # until there is a picture that can have the keyboard
        self.feed = take()
        self.talk(True)
        self.feed.watch(self._news)             # it counts as seen until the first picture is there, because the area is only shown then
        self._news(None)                        # another view may have it already
        self.patience = GLib.timeout_add_seconds(qemu.HOPELESS, self._hopeless)      # an empty page without a word is the worst answer

    def aim_with(self, aim):
        """This display asks it itself, because it only counts while the VM takes places, see _aimed()."""
        self.aim = aim

    def _aimed(self, way, e):
        """Whether aim.py took this movement or click, because the VM has more screens than this one. way: "motion", "button" or "scroll"."""
        return bool(self.aim and self.feed.absolute and not self.locked and getattr(self.aim, way)(self.area, e))

    # -- the picture

    def _looks(self, on):
        if not self.ended:
            self.feed.watch(self._news, on)
        if not on:
            self._let_go()

    def _news(self, area):
        """In the feed's thread. Many changes in a row become one drawing."""
        self.dirty.append(area)
        if not self.due:
            self.due = True
            GLib.idle_add(self._look)

    def _hopeless(self):
        self.patience = 0
        if not self.ended:
            self.feed.give_up()                 # does nothing when there is a picture
        return False

    def _look(self):
        """In the window's thread: draw what is new."""
        self.due = False
        parts, self.dirty = self.dirty, []
        if self.ended:
            return False
        if self.feed.over:
            self.end(self.feed.why)
            return False
        if not self.feed.count:
            return False
        if not self.area.get_parent():
            focused = self.is_focus()           # grab() came before the picture did
            self.show_widget(self.area)
            if focused:
                self.area.grab_focus()
            self.set_can_focus(False)
        if None in parts:
            self._measure()
            self.reshape()
            self.area.queue_draw()
        else:
            x0, y0, k = self._place()
            for x, y, w, h in parts:
                # one more pixel on each side, because a scaled picture mixes neighbours
                self.area.queue_draw_area(int(x0 + x * k) - 2, int(y0 + y * k) - 2, int(w * k) + 5, int(h * k) + 5) if w and h else None
        if self.feed.shape[0] != self.drawn_shape:
            self._dress_pointer()
        return False

    def _place(self):
        """(left, top, scale): where the picture is in the area, in GTK's units. As large as fits and in the middle, or in its real size."""
        a, (w, h) = self.area.get_allocation(), self.feed.size
        if self.mode == ACTUAL:
            k = 1 / self.get_scale_factor()     # one pixel of the VM is one of the monitor
        else:
            k = min(a.width / max(w, 1), a.height / max(h, 1))
        return (a.width - w * k) / 2, (a.height - h * k) / 2, k

    def _draw(self, _area, cr):
        with self.feed.lock:
            pixels, (w, h) = self.feed.pixels, self.feed.size
        if pixels is None:
            return False
        surface = cairo.ImageSurface.create_for_data(pixels, cairo.Format.RGB24, w, h)
        x, y, k = self._place()
        cr.translate(x, y)
        cr.scale(k, k)
        cr.set_source_surface(surface)
        # Sharp in its real size. Made much smaller, the quick way would leave out lines of small text
        real = k * self.get_scale_factor()
        cr.get_source().set_filter(cairo.Filter.NEAREST if abs(real - 1) < 0.001 else cairo.Filter.GOOD if real < 0.6 else cairo.Filter.BILINEAR)
        cr.paint()
        if self.locked and self.feed.shape[1] and self.feed.seen:       # the computer's own pointer is hidden then
            _n, data, hx, hy, sw, sh = self.feed.shape
            cr.set_source_surface(cairo.ImageSurface.create_for_data(bytearray(data), cairo.Format.ARGB32, sw, sh), self.feed.at[0] - hx, self.feed.at[1] - hy)
            cr.paint()
        surface.finish()                        # the pixels are the feed's, which may replace them any time
        return False

    def _dress_pointer(self):
        """This computer's pointer looks like the VM's, when the VM's screen has one of its own. Otherwise the VM draws it into the picture, or nothing is known of it."""
        self.drawn_shape, data, hx, hy, w, h = self.feed.shape
        gdk = self.area.get_window()
        if not gdk:
            self.drawn_shape = None
            return
        pointer = None
        if self.locked:
            pointer = Gdk.Cursor.new_from_name(gdk.get_display(), "none")
            self.area.queue_draw()
        elif self.feed.smooth and data and any(data[3::4]):
            pix = Gdk.pixbuf_get_from_surface(cairo.ImageSurface.create_for_data(bytearray(data), cairo.Format.ARGB32, w, h), 0, 0, w, h)
            pointer = Gdk.Cursor.new_from_pixbuf(gdk.get_display(), pix, min(hx, w - 1), min(hy, h - 1))
        gdk.set_cursor(pointer)

    def source_size(self):
        return self.feed.size if self.feed.count else None

    def _measure(self):
        """In its real size the area is as large as the picture, and scrolls."""
        if self.mode == ACTUAL and self.feed.count:
            s = self.get_scale_factor()
            self.area.set_size_request(round(self.feed.size[0] / s), round(self.feed.size[1] / s))
        else:
            self.area.set_size_request(-1, -1)

    def set_mode(self, mode):
        super().set_mode(mode)
        self._measure()
        self.asked = None
        self._sized()
        self.area.queue_draw()

    def _sized(self, *_):
        """When the VM shall follow the window, it is asked once the window has settled. Each size on the way would make the VM's desktop flicker."""
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.mode == GUEST and self.scroll:
            self.timer = GLib.timeout_add(SETTLE, self._ask_size)

    def _ask_size(self):
        self.timer = 0
        a, s = self.area.get_allocation(), self.get_scale_factor()
        want = a.width * s // 8 * 8, a.height * s       # many drivers only take widths that eight divides
        if self.mode == GUEST and min(want) >= 200 and want != self.asked and not self.ended:
            self.asked = want
            self.feed.resize(*want)
        return False

    def screenshot(self):
        self.feed.unpack()                      # a hidden screen has its last picture put away
        with self.feed.lock:
            pixels, (w, h) = self.feed.pixels, self.feed.size
            if pixels is None:
                return None
            surface = cairo.ImageSurface.create_for_data(bytearray(bytes(pixels)), cairo.Format.RGB24, w, h)
        return Gdk.pixbuf_get_from_surface(surface, 0, 0, w, h)

    # -- the mouse

    def _spot(self, e):
        """The pixel of the VM's screen under the mouse."""
        x, y, k = self._place()
        return (e.x - x) / k, (e.y - y) / k

    def _button(self, _w, e):
        if self._aimed("button", e):
            return True
        if e.type not in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):        # a double click comes a third time, as one of its own
            return True
        down, number = e.type == Gdk.EventType.BUTTON_PRESS, BUTTONS.get(e.button)
        if down:
            self.area.grab_focus()
            if not self.feed.absolute and not self.locked:
                self._hold(e)                   # that click only takes the mouse, as in SPICE and VNC
                return True
        if number is not None and (down or number in self.pressed):
            if not self.locked:
                self.feed.move(*self._spot(e))
            (self.pressed.add if down else self.pressed.discard)(number)
            self.feed.button(number, down)
        return True

    def _motion(self, _w, e):
        if self._aimed("motion", e):
            return False                        # HoldKeys looks at it, too
        if self.locked:
            if self.feed.absolute:              # the VM's system has come up and takes places now, so nothing needs to be held any more
                self._let_go()
                return True
            dx, dy = round(e.x_root - self.back[0]), round(e.y_root - self.back[1])
            if dx or dy:
                self.feed.shift(dx, dy)
                e.device.warp(self.area.get_screen(), *self.back)       # or it would soon stand at the edge of the monitor
        elif self.feed.absolute:
            self.feed.move(*self._spot(e))
        return False                            # HoldKeys looks at it, too

    def _scroll(self, _w, e):
        if self._aimed("scroll", e):
            return True
        if e.direction in WHEEL:
            self.feed.click(WHEEL[e.direction])
            return True
        _ok, dx, dy = e.get_scroll_deltas()     # a touchpad sends parts of a step
        for i, (d, less, more) in enumerate(((dx, qemu.WHEEL_LEFT, qemu.WHEEL_RIGHT), (dy, qemu.UP, qemu.DOWN))):
            self.wheel[i] += d
            while abs(self.wheel[i]) >= 1:
                self.feed.click(more if self.wheel[i] > 0 else less)
                self.wheel[i] -= 1 if self.wheel[i] > 0 else -1
        return True

    def _hold(self, e):
        """Keep the mouse here, for a VM that only hears how far it moved."""
        self.keys.pause = True                  # it holds the keyboard by a grab of its own, and one seat can only have one
        self.keys.release()
        got = e.device.get_seat().grab(self.area.get_window(), Gdk.SeatCapabilities.ALL_POINTING | Gdk.SeatCapabilities.KEYBOARD, True, Gdk.Cursor.new_from_name(self.get_display(), "none"), None, None)
        if got == Gdk.GrabStatus.SUCCESS:
            self._holds(True)
            self.back, self.drawn_shape = (round(e.x_root), round(e.y_root)), None
            self._dress_pointer()
        else:
            self.keys.pause = False

    def lock(self, on):
        """Let the mouse go. Only a click takes it."""
        if not on:
            self._let_go()

    def _let_go(self):
        if self.locked:
            self._holds(False)
            self.drawn_shape = None
            self.get_display().get_default_seat().ungrab()
            self._dress_pointer()
            self.keys.pause = False
            self.keys.look()

    # -- the keys

    def _key(self, _w, e):
        code, down = e.hardware_keycode - X_OFFSET, e.type == Gdk.EventType.KEY_PRESS
        if down or code in self.held:           # the end of a press that began elsewhere is not the VM's business
            (self.held.add if down else self.held.discard)(code)
            self.feed.key(code, down)
        if self.locked and down and self.held & set(CTRL) and self.held & set(ALT) and code in CTRL + ALT:
            self._let_go()
        return True

    def _left(self, *_):
        """The keyboard goes elsewhere. The VM would go on repeating what is held down."""
        for code in self.held:
            self.feed.key(code, False)
        for number in self.pressed:
            self.feed.button(number, False)
        if self.aim:
            self.aim.let_go()
        self.held, self.pressed = set(), set()
        self._let_go()
        return False

    def send(self, names):
        """names: as in displays.KEYS. The keys go down in this order, and up again in the other one."""
        codes = [CODES[n] for n in names if n in CODES]
        for code in codes:
            self.feed.key(code, True)
        for code in reversed(codes):
            self.feed.key(code, False)

    def grab(self):
        (self.area if self.area.get_parent() else self).grab_focus()

    def close(self):
        """Give the feed back. Another view may go on with it."""
        self._left()
        super().close()
        if self.patience:
            GLib.source_remove(self.patience)
            self.patience = 0
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        give, self.give_back = self.give_back, None
        if give:                                # once, although this may be called again
            self.feed.leave(self._news)
            give(self.feed)
