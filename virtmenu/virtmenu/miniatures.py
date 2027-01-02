"""Small pictures of what is on the VMs' screens now, for the page that arranges screens.

There are two ways to such a picture. The helper in a VM with a graphics card of its own sends all of its screens, see lend.FromHelper. For every other VM, QEMU gives what is on the
virtual screen. Both can take a while or get stuck, so each VM has a thread of its own: one that hangs keeps neither the page nor the pictures of the others waiting.

Nothing runs while nobody looks. The page asks again and again, and a thread whose VM wasn't asked for during some seconds ends by itself.

MeshCentral computers get a picture only when their screen is open in virtual-virtman anyway. A connection of its own could show a message to whoever sits there, just for a small picture."""
import threading
import time

import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib  # noqa: E402

from .debug import log  # noqa: E402

WIDE, HIGH = 480, 300                           # pixels of a small picture at most: enough for a monitor on the drawing, also on a dense display
EACH, FAR = 2, 8                                # seconds between two pictures of a screen, and of one on another computer, where each has to come over the network
BEAT = 0.2                                      # seconds between two signs to the helper that somebody looks
FORGET = 4                                      # seconds without being asked, after which a thread ends
SILENT = 3                                      # seconds that a helper has for its first picture. After that, QEMU's virtual screen shows meanwhile


def shrink(surface, w, h):
    """The same picture, small. In one with its proportions kept."""
    k = min(WIDE / w, HIGH / h, 1)
    out = cairo.ImageSurface(cairo.Format.RGB24, max(1, round(w * k)), max(1, round(h * k)))
    cr = cairo.Context(out)
    cr.scale(k, k)
    cr.set_source_surface(surface)
    cr.get_source().set_filter(cairo.Filter.GOOD)               # the quick filters leave out lines, and small text would look broken
    cr.paint()
    out.flush()
    return out


def decoded(data):
    """The picture in the bytes of an image file, whatever kind that is. Raises GLib.Error when it is none."""
    loader = GdkPixbuf.PixbufLoader()
    try:
        loader.write(data)
    finally:
        loader.close()                          # also after an error, because it complains when it is dropped while open
    return loader.get_pixbuf()


def of_file(data):
    """A small picture out of the bytes of an image file, or None when it is none. QEMU says itself which kind it writes."""
    try:
        return of_pixbuf(decoded(data))
    except GLib.Error:
        return None


def of_pixbuf(pix):
    """This runs in the watchers' threads, so nothing here may touch the display. Gdk.cairo_surface_create_from_pixbuf() does, and crashes without one."""
    if not pix:
        return None
    k = min(WIDE / pix.get_width(), HIGH / pix.get_height(), 1)
    small = pix.scale_simple(max(1, round(pix.get_width() * k)), max(1, round(pix.get_height() * k)), GdkPixbuf.InterpType.BILINEAR) if k < 1 else pix
    out = cairo.ImageSurface(cairo.Format.RGB24, small.get_width(), small.get_height())
    cr = cairo.Context(out)
    Gdk.cairo_set_source_pixbuf(cr, small, 0, 0)
    cr.paint()
    out.flush()
    return out


class Watcher(threading.Thread):
    """Looks at one VM. shots: {number of the screen from 0: small picture}, where None stands for QEMU's virtual screen."""

    def __init__(self, name, helper, virtual, each, changed):
        """helper: opens a lend.FromHelper, or None. virtual: gets QEMU's picture as the bytes of a file. each: seconds between two of those. changed: called in this thread when there
        is something new."""
        super().__init__(daemon=True, name=f"miniatures {name}")
        self.vm_name, self.helper, self.virtual, self.each, self.changed = name, helper, virtual, each, changed
        self.shots, self.asked, self.seen, self.said = {}, time.monotonic(), {}, None

    def run(self):
        source, began, looked, drawn = None, time.monotonic(), 0.0, 0.0
        try:
            if self.helper:
                try:
                    source = self.helper()
                except (OSError, ValueError, RuntimeError) as e:
                    log.info("Small pictures of %s: %s", self.vm_name, e)
            while (now := time.monotonic()) - self.asked < FORGET:
                if source:
                    source.state(now)           # keeps the helper sending, and finds out which screens there are
                    if now - looked >= EACH:
                        looked = now
                        self.look(source.source, now)
                if now - drawn >= self.each and not (source and (self.seen or now - began < SILENT)):
                    self.draw()
                    drawn = time.monotonic()    # after it, so that a slow computer isn't asked without a pause
                time.sleep(BEAT)
        except Exception:                       # a small picture is not worth a broken page, but the log has to say what went wrong
            log.exception("Small pictures of %s ended", self.vm_name)
        finally:
            if source:
                source.close()

    def look(self, source, now):
        """Take from the helper what is new."""
        here = {}
        for i, m in source.screens().items():
            s = m.state()
            if s and s[3] and s[4] and 0 < s[1] <= 16384 and 0 < s[2] <= 16384:
                here[i] = m, s
        # What a stopped helper left behind is not on the screen any more
        if here and not source.alive(source.main, now):
            here = {}
        for i, (m, s) in here.items():
            if self.seen.get(i) != s[1:]:       # the beat comes first and always changes. The rest only does with the picture
                at = m.frame(s[1], s[2], s[5])
                data = bytearray(m.map[at:at + s[1] * s[2] * 4])
                if len(data) == s[1] * s[2] * 4:
                    self.shots[i] = shrink(cairo.ImageSurface.create_for_data(data, cairo.Format.RGB24, s[1], s[2]), s[1], s[2])
                    self.seen[i] = s[1:]
                    self.changed()
        for i in [i for i in self.shots if i not in here and i is not None]:
            del self.shots[i]
            self.seen.pop(i, None)
            self.changed()
        if here and self.shots.pop(None, None):
            self.changed()

    def draw(self):
        """Take QEMU's virtual screen."""
        try:
            shot = of_file(self.virtual())
        except Exception as e:                  # libvirt's own kind of error, or a connection that is gone: the VM was turned off, or has no virtual screen
            shot = None
            if str(e) != self.said:             # once for each reason, because it is tried again every few seconds
                self.said = str(e)
                log.info("Small picture of %s: %s", self.vm_name, e)
        if shot:
            self.shots[None] = shot
        elif not self.shots.pop(None, None):
            return
        self.changed()


class Miniatures:
    """All of them. want() is called again and again while the page shows, and of() gives what there is."""

    def __init__(self, changed):
        """changed: called in the main thread soon after something new came."""
        self.told, self.waiting, self.watchers = changed, False, {}

    def want(self, key, name, helper, virtual, far=False):
        """Somebody looks at this VM. helper: gives a function that opens its helper's pictures, or None. It is only asked when a thread begins."""
        w = self.watchers.get(key)
        if not w or not w.is_alive():
            shots = w.shots if w else {}        # the old ones show until the first new one
            w = self.watchers[key] = Watcher(name, helper(), virtual, FAR if far else EACH, self.changed)
            w.shots = dict(shots)
            w.start()
        w.asked = time.monotonic()

    def drop(self, key):
        """This VM is off. An old picture would only mislead."""
        w = self.watchers.pop(key, None)
        if w:
            w.asked = 0.0

    def of(self, key, screen, main):
        """The small picture of this screen, or None. main: whether it is the VM's main one, for which QEMU's stands in while the helper says nothing."""
        w = self.watchers.get(key)
        return w and (w.shots.get(screen) or (w.shots.get(None) if main else None))

    def changed(self):
        """In a watcher's thread. Several at once become one new drawing."""
        if not self.waiting:
            self.waiting = True
            GLib.timeout_add(100, self._tell)

    def _tell(self):
        self.waiting = False
        self.told()
        return False
