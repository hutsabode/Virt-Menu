"""The screen of a MeshCentral computer inside the window: draws its picture, and sends it keys and the mouse.

mesh.Screen does the talking, in a thread of its own. The pictures are small JPEG tiles, which that thread also decodes and puts together, so that a
busy screen does not hold up the window. The window's thread only draws the result.

Keys: a letter goes over as the character itself, so it comes out right even when the two computers have different keyboard layouts. Shortcuts and
keys without a character go over as key numbers of Windows, which is what every agent understands, also those on Linux and Mac. Some games look only
at key numbers, so the server's page has a choice to send everything that way."""
import threading

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import mesh, screen_text  # noqa: E402
from .debug import log  # noqa: E402
from .displays import ACTUAL, FIT, HoldKeys, Pane  # noqa: E402
from .miniatures import decoded  # noqa: E402
from .ui import monitors, point_with  # noqa: E402
from .wall import middles, nearest_spot  # noqa: E402
from .screen_numbers import found, kept, read  # noqa: E402
from .which_screen import shrunk  # noqa: E402

# GTK's name of a key -> (its number in Windows, whether Windows calls it "extended": the keys that keyboards got later, beside the number pad).
NAMED = {"BackSpace": (8, 0), "Tab": (9, 0), "ISO_Left_Tab": (9, 0), "Return": (13, 0), "KP_Enter": (13, 1), "Escape": (27, 0), "space": (32, 0),
         "Page_Up": (33, 1), "Page_Down": (34, 1), "End": (35, 1), "Home": (36, 1), "Left": (37, 1), "Up": (38, 1), "Right": (39, 1), "Down": (40, 1),
         "Print": (44, 1), "Sys_Req": (44, 1), "Insert": (45, 1), "Delete": (46, 1), "Menu": (93, 1), "Pause": (19, 0),
         "KP_Page_Up": (33, 0), "KP_Page_Down": (34, 0), "KP_End": (35, 0), "KP_Home": (36, 0), "KP_Left": (37, 0), "KP_Up": (38, 0), "KP_Right": (39, 0),
         "KP_Down": (40, 0), "KP_Insert": (45, 0), "KP_Delete": (46, 0), "KP_Begin": (12, 0),
         **{f"F{n}": (111 + n, 0) for n in range(1, 25)}}
MODIFIERS = {"Shift_L": (16, 0), "Shift_R": (16, 0), "Control_L": (17, 0), "Control_R": (17, 1), "Alt_L": (18, 0), "Meta_L": (18, 0), "Alt_R": (18, 1),
             "Super_L": (91, 1), "Super_R": (92, 1)}
# The rest goes by its place on the keyboard: the kernel's number of the key -> Windows' number of what a US keyboard has there.
PLACES = {**{2 + i: ord(c) for i, c in enumerate("1234567890")}, 12: 189, 13: 187, 26: 219, 27: 221, 39: 186, 40: 222, 41: 192, 43: 220, 51: 188, 52: 190, 53: 191, 86: 226,
          **{16 + i: ord(c) for i, c in enumerate("QWERTYUIOP")}, **{30 + i: ord(c) for i, c in enumerate("ASDFGHJKL")}, **{44 + i: ord(c) for i, c in enumerate("ZXCVBNM")},
          **{71 + i: 103 + i for i in range(3)}, **{75 + i: 100 + i for i in range(3)}, **{79 + i: 97 + i for i in range(3)}, 82: 96, 83: 110, 55: 106, 74: 109, 78: 107, 98: 111}
X_KEYCODES = 8                                  # what X adds to the kernel's number
SHORTCUT = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.SUPER_MASK | Gdk.ModifierType.MOD4_MASK
# What the agent's numbers for the pointer mean, as in MeshCentral's own page.
CURSORS = ("default", "progress", "crosshair", "pointer", "help", "text", "no-drop", "move", "nesw-resize", "ns-resize", "nwse-resize", "w-resize", "alias", "wait", "none",
           "not-allowed", "col-resize", "row-resize", "copy", "zoom-in", "zoom-out")


def windows_key(name, code):
    """(number, extended) of a key for Windows, or None. name: GTK's name of what it types now. code: X's number of the key itself."""
    if name in NAMED:
        return NAMED[name]
    if len(name) == 1 and name.isascii() and name.isalpha():
        return ord(name.upper()), 0             # by its letter, so that Ctrl+Z is Ctrl+Z on a keyboard that has Z elsewhere, too
    place = PLACES.get(code - X_KEYCODES)
    return (place, int(code - X_KEYCODES == 98)) if place else None


def other_monitor(theirs, ours, at):
    """The monitor to show of this very computer, so that its picture does not contain itself: one that the window is not on. None when it can't be told.

    theirs: {number: (x, y, width, height)} as the agent says. ours: the same as a list, as the desktop says. at: which of ours the window is on.
    The two may count in different units, because the desktop can enlarge everything. So what is compared is where the middle of each monitor is in the whole."""
    if len(theirs) != len(ours) or len(ours) < 2:
        return None                             # one monitor, or a computer that only has the same name
    numbers, spots, mine = list(theirs), middles(list(theirs.values())), middles(ours)
    pairs = [nearest_spot(spots, at_) for at_ in mine]
    if len(set(pairs)) < len(pairs):
        return None                             # two of ours would be the same one of theirs, for example when the agent doesn't know the places
    return next(n for i, n in enumerate(numbers) if i != pairs[at])


class Keys:
    """Turns presses into what the other computer should get. It has no GTK widget in it, so that it can be tested by itself.

    Shift, Ctrl, Alt and Super are not sent when they go down but when something needs them: a key without a character, or a click. A character is
    sent as it is, and a Shift that is held down there could change it a second time. One that was tapped alone is sent when it comes up, because the
    Super key opens the start menu that way."""

    def __init__(self, key, text, by_number=False):
        """key: a function(number, down, extended). text: a function(characters). by_number: send characters as keys, too."""
        self.key, self.text, self.by_number = key, text, by_number
        self.mods, self.sent, self.held, self.alone = {}, set(), {}, None

    def press(self, name, code, letters, shortcut):
        """letters: what the key types, "" for nothing. shortcut: whether Ctrl, Alt or Super is down."""
        if name in MODIFIERS:
            self.mods[code], self.alone = MODIFIERS[name], code
            return
        self.alone = None
        found = windows_key(name, code)
        if letters and name not in NAMED and not (self.by_number and found) and not shortcut:
            self.let_go()
            self.text(letters)
        elif found:
            self.hold()
            self.held[code] = found
            self.key(found[0], True, bool(found[1]))

    def release(self, name, code):
        if code in self.held:
            number, extended = self.held.pop(code)
            self.key(number, False, bool(extended))
        elif code in self.mods:
            number, extended = self.mods.pop(code)
            if self.alone == code:
                self.key(number, True, bool(extended))
                self.key(number, False, bool(extended))
            elif (number, extended) in self.sent:
                self.sent.discard((number, extended))
                self.key(number, False, bool(extended))
            self.alone = None

    def hold(self):
        """Have the modifiers that are down here also down there."""
        self.alone = None
        for m in self.mods.values():
            if m not in self.sent:
                self.sent.add(m)
                self.key(m[0], True, bool(m[1]))

    def let_go(self):
        """Have none of them down there."""
        for m in self.sent:
            self.key(m[0], False, bool(m[1]))
        self.sent = set()

    def all_up(self):
        """The keyboard goes elsewhere. Whatever comes up now is not seen here any more, and must not stay down there."""
        for number, extended in self.held.values():
            self.key(number, False, bool(extended))
        self.let_go()
        self.held, self.mods, self.alone = {}, {}, None


class MeshPane(Pane):
    """A screen that comes through MeshCentral."""
    lost = False                                # it ended because the other computer fell silent, see MeshPages.mesh_again()
    modes = (FIT, ACTUAL)                       # the agent has no way to give the other computer another resolution

    def __init__(self, on_end, mode, server, node, mac=False, quality=60, pause=50, by_number=False, here=False, display=None):
        """server: the mesh.Server. node: the computer's number there. here: whether it is probably this very computer, see other_monitor(). quality, pause: see mesh.Screen. by_number: see Keys. display: the monitor to show, see mesh.Screen."""
        here = here and display is None          # nothing is chosen for somebody who has chosen
        super().__init__(on_end, mode)
        self.server, self.node, self.mac = server, node, mac
        self.picture, self.size, self.lock = None, None, threading.Lock()       # the picture is painted in one thread and drawn in another
        self.dirty = None                       # what has to be drawn again: x, y, right, bottom. None while nothing waits
        self.displays, self.alone, self.on_monitors = [], None, lambda: None
        self.places, self.avoid, self.said, self.why, self.told = {}, here, "", "", False      # avoid: choose the monitor for the person, until they choose one
        # kept: what the person chose, also an earlier time, see screen_numbers.py. fixed: the arrangement says which monitor, so nothing else counts. tried: see _recalled()
        self.kept, self.fixed, self.tried = None, display is not None, None
        self.line = Gtk.Label(wrap=True, no_show_all=True, margin=4)
        self.pack_start(self.line, False, False, 0)
        self.reorder_child(self.line, 0)
        a = self.area = Gtk.DrawingArea(can_focus=True)
        E = Gdk.EventMask
        a.add_events(E.BUTTON_PRESS_MASK | E.BUTTON_RELEASE_MASK | E.POINTER_MOTION_MASK | E.SCROLL_MASK | E.KEY_PRESS_MASK | E.KEY_RELEASE_MASK)
        for name, fn in (("draw", self._draw), ("button-press-event", self._pressed), ("button-release-event", self._released), ("motion-notify-event", self._moved),
                         ("scroll-event", self._scrolled), ("key-press-event", self._key), ("key-release-event", self._key_up), ("focus-in-event", self._focus), ("focus-out-event", self._focus)):
            a.connect(name, fn)
        self.im, self.typed = Gtk.IMContextSimple(), []             # puts dead keys together, such as ´ and e
        self.im.connect("commit", lambda _im, s: self.typed.append(s))
        self.keys = HoldKeys(a)
        self.link = mesh.Screen(server, node, self._heard, quality, pause, display)
        self.typing = Keys(self.link.key, self.link.text, by_number)
        self.link.start()
        if here:
            GLib.timeout_add(1000, self._step_aside)

    def carrier(self, take, say):
        """See Pane.carrier()."""
        return screen_text.Mesh(self, take, say)

    # -- what comes, in the thread of the connection -----------------------

    def _heard(self, what, got=None):
        """The picture is painted right here. Everything else is for the window's thread."""
        if what == "size":
            self._new_size(got)
        elif what == "tile":
            self._tile(*got)
        elif what == "copy":
            self._copy(*got)
        else:
            GLib.idle_add(self._news, what, got)

    def _new_size(self, size):
        with self.lock:
            if min(size) < 1 or size == self.size:
                return
            self.picture, self.size, self.dirty = cairo.ImageSurface(cairo.Format.RGB24, *size), size, None
        GLib.idle_add(self._sized)

    def _tile(self, x, y, jpeg):
        """One part of the picture."""
        try:
            pix = decoded(jpeg)
        except GLib.Error as e:                 # one broken tile is repaired by the next one in its place
            log.debug("MeshCentral: a tile that is no picture: %s", e.message)
            return
        with self.lock:
            if self.picture and pix:
                cr = cairo.Context(self.picture)
                Gdk.cairo_set_source_pixbuf(cr, pix, x, y)
                cr.paint()
                self._mark(x, y, pix.get_width(), pix.get_height())

    def _copy(self, from_x, from_y, x, y, w, h):
        """A part of the picture moved, for example because somebody scrolled. It is copied over a second surface, since it can overlap itself."""
        with self.lock:
            if not self.picture or min(w, h) < 1:
                return
            part = cairo.ImageSurface(cairo.Format.RGB24, w, h)
            cr = cairo.Context(part)
            cr.set_source_surface(self.picture, -from_x, -from_y)
            cr.paint()
            cr = cairo.Context(self.picture)
            cr.set_source_surface(part, x, y)
            cr.rectangle(x, y, w, h)
            cr.fill()
            self._mark(x, y, w, h)

    def _mark(self, x, y, w, h):
        """This part is new. Many tiles come together, so the window is asked only once for all that came until it gets to it."""
        d = self.dirty
        self.dirty = (min(d[0], x), min(d[1], y), max(d[2], x + w), max(d[3], y + h)) if d else (x, y, x + w, y + h)
        if not d:
            GLib.idle_add(self._show_new)

    # -- the same, in the window's thread ----------------------------------

    def _news(self, what, got):
        if self.ended:
            return False
        if what in ("end", "lost"):
            self.lost = what == "lost"
            self.end(got)
        elif what == "say":
            # For example that the person at the other computer has to agree first.
            self.said = got
            self._write()
        elif what == "cursor":
            name = CURSORS[got] if got < len(CURSORS) else CURSORS[0]
            point_with(self.area, name)
        elif what == "displays":
            every, now = got
            self.displays, self.alone = [d for d in every if d != mesh.ALL], None if now == mesh.ALL else now
            self._recalled()
            self._step_aside()
            self.on_monitors()
        elif what == "places":
            self.places = got
            self._recalled()
        return False

    def _write(self):
        """The line above the picture: what the other computer said, or else what this program did by itself."""
        text = self.said or self.why
        self.line.set_text(text)
        self.line.set_visible(bool(text))

    def _step_aside(self):
        """This computer's own screen contains this window, and in it the screen again, without end. So show a monitor that the window is not on, and go on
        doing so when the window moves or full screen opens on another one. Every second is enough, and there is no signal that covers both."""
        if not self.avoid or self.ended:
            return False
        window = self.area.get_toplevel().get_window() if self.area.get_mapped() else None
        if window and self.displays:
            d = window.get_display()
            every = monitors(d)
            ours = [(g.x, g.y, g.width, g.height) for g in (m.get_geometry() for m in every)]
            now = d.get_monitor_at_window(window).get_geometry()
            other = other_monitor({n: p for n, p in self.places.items() if n in self.displays}, ours, ours.index((now.x, now.y, now.width, now.height)))
            if other is not None and other != self.alone:
                self.alone = other
                self.link.show(other)
                self.on_monitors()
                if not self.told:               # said once. The line goes away again, because in full screen it takes room from the picture
                    self.told, self.why = True, ("This is the computer you are at, so you see its other monitor. The one that virtual-virtman is on would show itself again and again. "
                                                 "Beside “Full screen” you can choose any of them, or all.")
                    self._write()
                    GLib.timeout_add_seconds(15, self._said_enough)
        return True

    def _said_enough(self):
        if not self.ended:
            self.why = ""
            self._write()
        return False

    def _sized(self):
        """The first picture is about to come, or the other computer changed its resolution."""
        if self.ended:
            return False
        if not self.scroll:
            self.show_widget(self.area)
            self.grab()
        self.set_mode(self.mode)
        self.area.queue_draw()
        return False

    def _show_new(self):
        with self.lock:
            d, self.dirty = self.dirty, None
        if d and not self.ended:
            left, top, by = self._at()
            self.area.queue_draw_area(int(left + d[0] * by) - 1, int(top + d[1] * by) - 1, int((d[2] - d[0]) * by) + 3, int((d[3] - d[1]) * by) + 3)
        return False

    def _at(self):
        """(left, top, scale): where the picture is in the area, and how large one of its pixels is there."""
        a, (w, h) = self.area.get_allocation(), self.size or (1, 1)
        by = 1 / self.get_scale_factor() if self.mode == ACTUAL else min(a.width / w, a.height / h)
        return (a.width - w * by) / 2, (a.height - h * by) / 2, by

    def _draw(self, _w, cr):
        with self.lock:
            if self.picture:
                left, top, by = self._at()
                cr.translate(left, top)
                cr.scale(by, by)
                cr.set_source_surface(self.picture, 0, 0)
                # Shrinking by a lot needs the better filter, or thin lines in text vanish. At its own size nothing is to be smoothed.
                cr.get_source().set_filter(cairo.Filter.NEAREST if abs(by * self.get_scale_factor() - 1) < .001 else cairo.Filter.GOOD)
                cr.paint()
        return True

    # -- what goes ---------------------------------------------------------

    def _place(self, e):
        """The pixel of the other screen under the pointer. Outside of it, the nearest one, so that a drag over the edge goes on along it."""
        (left, top, by), (w, h) = self._at(), self.size or (1, 1)
        return min(max(int((e.x - left) / by), 0), w - 1), min(max(int((e.y - top) / by), 0), h - 1)

    def _pressed(self, _w, e):
        """GTK reports a double click as an event of its own, after the second press. Only a Mac has to be told about it."""
        if e.button not in (1, 2, 3):
            return False
        self.area.grab_focus()
        if e.type == Gdk.EventType.BUTTON_PRESS:
            self.typing.hold()                  # Ctrl and Shift change what a click does
            self.link.mouse(*self._place(e), e.button, True)
        elif e.type == Gdk.EventType._2BUTTON_PRESS and self.mac:
            self.link.mouse(*self._place(e), double=True)
        return True

    def _released(self, _w, e):
        if e.button in (1, 2, 3):
            self.link.mouse(*self._place(e), e.button, False)
        return True

    def _moved(self, _w, e):
        self.link.mouse(*self._place(e))
        return False                            # HoldKeys wants to see it, too

    def _scrolled(self, _w, e):
        way = {Gdk.ScrollDirection.UP: 120, Gdk.ScrollDirection.DOWN: -120}.get(e.direction)
        if way:
            self.typing.hold()                  # Ctrl with the wheel makes things larger
            self.link.mouse(*self._place(e), wheel=way)
        return True

    def _key(self, _w, e):
        """A key went down. The window has looked at it first, for its own keys."""
        name = Gdk.keyval_name(e.keyval) or ""
        if name in ("Caps_Lock", "Num_Lock", "Scroll_Lock", "ISO_Level3_Shift"):
            return True                         # their effect is in the characters already
        shortcut = bool(e.state & SHORTCUT)
        self.typed.clear()
        half = bool(self.im.get_preedit_string()[0])        # a dead key waits for its letter, and that can also be the space bar
        if not shortcut and (half or name not in NAMED) and name not in MODIFIERS:
            if self.im.filter_keypress(e) and not self.typed:
                return True                     # a dead key, whose letter comes next
        letters = "".join(self.typed)
        if half and letters:
            self.typing.let_go()
            self.link.text(letters)
        else:
            self.typing.press(name, e.hardware_keycode, letters, shortcut)
        return True

    def _key_up(self, _w, e):
        self.typing.release(Gdk.keyval_name(e.keyval) or "", e.hardware_keycode)
        return True

    def _focus(self, _w, e):
        if e.in_:
            self.im.focus_in()
        else:
            self.im.reset()
            self.typing.all_up()
        return False

    # -- what the buttons around the display use ----------------------------

    def source_size(self):
        return self.size

    def set_mode(self, mode):
        super().set_mode(mode)
        by = self.get_scale_factor()
        self.area.set_size_request(*((self.size[0] // by, self.size[1] // by) if mode == ACTUAL and self.size else (-1, -1)))
        self.area.queue_draw()

    def send(self, names):
        """Keys that Ubuntu would keep for itself. Windows takes Ctrl+Alt+Delete only from a service, so that has a message of its own."""
        if names[-1] == "Delete" and len(names) == 3:
            self.link.ctrl_alt_del()
            return
        keys = [MODIFIERS.get(n) or NAMED[n] for n in names]
        for down, order in ((True, keys), (False, keys[::-1])):
            for number, extended in order:
                self.link.key(number, down, bool(extended))

    def type(self, text):
        """Type a text, letter by letter. The end of a line is the Enter key, which not every program understands as a character."""
        self.typing.all_up()
        for n, line in enumerate(text.replace("\r\n", "\n").split("\n")):
            for down in (True, False) if n else ():
                self.link.key(NAMED["Return"][0], down)
            self.link.text(line)

    def names(self):
        """[(number or None, name)] of the screens to choose from, None for all in one picture. The same as for a VM, see ScreenView.screens()."""
        return [(None, "All screens"), *((d, f"Screen {n}") for n, d in enumerate(self.displays, 1))]

    def recall(self, said):
        """Show what the person chose the last time, as soon as the other computer has told its monitors."""
        if read(said) and not self.fixed:
            self.kept, self.avoid = said, False

    def to_keep(self):
        """The choice for the settings. Without one, the other computer decides."""
        return self.kept

    def _recalled(self):
        """Go to the chosen monitor. Its place tells which one it is, and its number when no monitor is at that place, for example after a change of size. Each state is tried only
        once: a computer that answers with another monitor would otherwise be asked for ever."""
        choice, state = read(self.kept), (list(self.displays), dict(self.places))
        if not choice or not self.displays or state == self.tried:
            return
        self.tried, (number, mark) = state, choice
        if number is not None:
            at = found(number, mark, {n: tuple(p) for n, p in self.places.items() if n in self.displays})
            number = at if at is not None else number if number in self.displays else self.alone
        if number != self.alone:
            self.alone = number
            self.link.show(mesh.ALL if number is None else number)
            self.on_monitors()

    def small(self, number, width):
        """A small picture of this monitor, see PicturePane.small(). Only what shows now has one, because nothing else is sent."""
        with self.lock:
            return shrunk(self.picture, *self.size, width) if self.picture and number == self.alone else None

    def show_only(self, number):
        """What the person chose. From then on nothing is chosen for them."""
        self.avoid, self.alone = False, number
        self.kept = kept(number, self.places.get(number))
        if self.why:
            self._said_enough()
        self.link.show(mesh.ALL if number is None else number)

    def screenshot(self):
        with self.lock:
            return Gdk.pixbuf_get_from_surface(self.picture, 0, 0, *self.size) if self.picture else None

    def grab(self):
        self.area.grab_focus()

    def redraw(self):
        self.link.refresh()

    def close(self):
        super().close()
        self.typing.all_up()
        self.keys.release()
        self.link.close()
