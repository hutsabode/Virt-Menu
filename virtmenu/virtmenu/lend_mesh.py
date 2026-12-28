"""A MeshCentral computer as a picture for a monitor that a VM lends, see lend.py. It stands beside FromHelper and FromVnc there and has the same methods.

mesh.Screen talks with the other computer, in a thread of its own, and that thread also paints the small JPEG tiles into one picture here. The loan's thread looks at
that picture and sends the VM what is new. The keys go over by their place on the keyboard, as key numbers of Windows, because the VM says which key was pressed and not
which letter it makes. So letters follow the other computer's keyboard layout."""
import ctypes
import threading

import cairo
import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib  # noqa: E402

from . import mesh  # noqa: E402
from .debug import log  # noqa: E402
from .mesh_pane import CURSORS, PLACES  # noqa: E402
from .miniatures import decoded  # noqa: E402
from .picture_memory import BUTTON, KEY, MOVE_TO, WHEEL  # noqa: E402

# The kernel's number of a key -> (Windows' number, whether Windows calls it "extended"), for those that make no character. The others are in PLACES
OTHERS = {1: (27, 0), 14: (8, 0), 15: (9, 0), 28: (13, 0), 57: (32, 0), 96: (13, 1), 99: (44, 1), 119: (19, 0), 58: (20, 0), 69: (144, 0), 70: (145, 0), 127: (93, 1),
          29: (17, 0), 97: (17, 1), 42: (16, 0), 54: (16, 0), 56: (18, 0), 100: (18, 1), 125: (91, 1), 126: (92, 1),
          102: (36, 1), 103: (38, 1), 104: (33, 1), 105: (37, 1), 106: (39, 1), 107: (35, 1), 108: (40, 1), 109: (34, 1), 110: (45, 1), 111: (46, 1),
          **{59 + n: (112 + n, 0) for n in range(10)}, 87: (122, 0), 88: (123, 0)}
ARROW = ((0, 0), (0, 16), (4, 12.5), (6.5, 18.5), (9, 17.5), (6.5, 11.5), (11.5, 11.5))
WAIT = 0.05                                     # seconds between two rounds of tiles. Each one is a small part, and the VM is told of them together


def arrow():
    """The pointer, as the helper draws it: (blue, green, red, solid for each pixel, width, height). The other computer only says which kind of pointer it has, not how that looks."""
    w, h = 14, 20
    s = cairo.ImageSurface(cairo.Format.ARGB32, w, h)
    cr = cairo.Context(s)
    cr.set_antialias(cairo.Antialias.NONE)      # every pixel is solid or empty, so its colours are the same with and without multiplying
    cr.translate(1, 1)
    for x, y in ARROW:
        cr.line_to(x, y)
    cr.close_path()
    cr.set_source_rgb(0, 0, 0)
    cr.fill_preserve()
    cr.set_source_rgb(1, 1, 1)
    cr.set_line_width(1)
    cr.stroke()
    s.flush()
    return bytes(s.get_data()), w, h


class FromMesh:
    """The screen of a computer through MeshCentral."""

    def __init__(self, server, node, quality=60, pause=50, say=lambda text: None, display=mesh.FIRST):
        """server: the mesh.Server. node: the computer's number there. quality, pause: see mesh.Screen. say: called with what the other computer has to say, for example that somebody
        there has to agree first. It comes from another thread. display: the monitor to show, see mesh.Screen. A monitor shows one, because several in
        one picture are too small to read."""
        self.say, self.lock = say, threading.Lock()
        self.count, self.size, self.pixels, self.surface, self.why = 0, (0, 0), None, None, None
        self.looked, self.shown = 0.0, 0        # when the loan was given a new picture last, and which one
        self.at, self.keys, self.buttons, self.visible = (0, 0), set(), set(), True
        self.shape = arrow()
        self.link = mesh.Screen(server, node, self._heard, quality, pause, display)
        self.link.start()

    # -- what comes, in the thread of the connection

    def _heard(self, what, got=None):
        if what == "size":
            self._resize(*got)
        elif what == "tile":
            self._tile(*got)
        elif what == "copy":
            self._copy(*got)
        elif what == "cursor":
            self.visible = not (got < len(CURSORS) and CURSORS[got] == "none")
        elif what == "say" and got:
            self.say(got)
        elif what in ("end", "lost"):
            self.why = got or "The connection to this computer ended."

    def _resize(self, w, h):
        if not (0 < w <= 16384 and 0 < h <= 16384) or (w, h) == self.size:
            return
        with self.lock:
            # Memory of our own, because the loan compares and sends it by its address
            self.pixels = (ctypes.c_char * (w * h * 4))()
            self.surface = cairo.ImageSurface.create_for_data(memoryview(self.pixels).cast("B"), cairo.Format.RGB24, w, h, w * 4)
            self.size, self.count = (w, h), 0

    def _tile(self, x, y, jpeg):
        try:
            pix = decoded(jpeg)
        except GLib.Error as e:                 # the next one in its place repairs it
            log.debug("MeshCentral: a tile that is no picture: %s", e.message)
            return
        with self.lock:
            if self.surface and pix:
                cr = cairo.Context(self.surface)
                Gdk.cairo_set_source_pixbuf(cr, pix, x, y)
                cr.paint()
                self._done()

    def _copy(self, from_x, from_y, x, y, w, h):
        """A part of the picture moved. It goes over a second surface, because it can overlap itself."""
        with self.lock:
            if not self.surface or not (0 < w <= self.size[0] and 0 < h <= self.size[1]):
                return
            part = cairo.ImageSurface(cairo.Format.RGB24, w, h)
            cr = cairo.Context(part)
            cr.set_source_surface(self.surface, -from_x, -from_y)
            cr.paint()
            cr = cairo.Context(self.surface)
            cr.set_source_surface(part, x, y)
            cr.rectangle(x, y, w, h)
            cr.fill()
            self._done()

    def _done(self):
        self.surface.flush()
        self.count += 1

    # -- what the loan asks, in its own thread

    def state(self, now):
        """See FromHelper.state(). Many tiles come together, so a new number is given only every few hundredths of a second."""
        if self.why is not None:
            raise OSError(self.why)
        with self.lock:
            if not self.count:
                return None
            if self.count != self.shown and now - self.looked >= WAIT or self.shown > self.count:
                self.shown, self.looked = self.count, now
            if not self.shown:
                return None
            self.reading = self.pixels          # a new size replaces it. Until the next call this one must stay
            return self.shown, *self.size, ctypes.addressof(self.pixels)

    def pointer(self):
        data, w, h = self.shape
        return (2, self.visible, *self.at, 1, 1, w, h), lambda: data

    def times(self):
        return {}                               # the other computer does not tell

    def screens(self):
        return 0, None

    def send(self, kind, a, b, c):
        """The helper's kind of input, as MeshCentral has it."""
        what, code = kind & 0xffff, kind >> 16
        if what == MOVE_TO:
            self.at = max(0, min(a, self.size[0] - 1)), max(0, min(b, self.size[1] - 1))
            self.link.mouse(*self.at)
        elif what == BUTTON and a in (1, 2, 3):
            (self.buttons.add if b else self.buttons.discard)(a)
            self.link.mouse(*self.at, a, bool(b))
        elif what == WHEEL and a:               # MeshCentral has no wheel that goes sideways
            self.link.mouse(*self.at, wheel=max(-1200, min(a, 1200)))
        elif what == KEY and code:
            found = OTHERS.get(code) or (PLACES[code], int(code == 98)) if code in OTHERS or code in PLACES else None
            if found:
                (self.keys.add if b else self.keys.discard)(found)
                self.link.key(found[0], bool(b), bool(found[1]))

    def close(self):
        """Nothing may stay pressed there. Whatever is let go now on the monitor doesn't come here any more."""
        for number, extended in self.keys:
            self.link.key(number, False, bool(extended))
        for n in self.buttons:
            self.link.mouse(*self.at, n, False)
        self.keys, self.buttons = set(), set()
        self.link.close()
