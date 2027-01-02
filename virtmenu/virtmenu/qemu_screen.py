"""The virtual screen of a VM, taken straight from QEMU, which draws it: from the moment the VM gets power, with the BIOS, the boot menu, an installer and every error.

Nothing in the VM takes part, so it needs neither our helper nor RDP, and it works while SPICE and VNC are turned off. There are two ways to QEMU:

    the line    QEMU's own D-Bus display. QEMU tells of every change at once, takes keys and the mouse, and can ask the VM for another size. The VM's definition needs one line
                for it, see qemu_line.py, and the VM has to start with it. Nothing listens on the network: libvirt hands the connection over
    pictures    What libvirt's screenshots give, fetched again and again. That works with every VM that has an emulated screen, at once and also on another computer, but it is
                slower. QEMU halts the VM's devices while it packs a picture, so this way never takes more than a third of the time

A Feed is one VM's screen. QEMU gives the line to one program only and drops the one before, so everything in virtual-virtman that shows this VM shares one Feed: the main window, the
monitors that got the VM in Arrange, and the monitors at other VMs' cards. A Feed has a thread of its own, so none of them waits for another one."""
import collections
import ctypes
import json
import os
import queue
import socket
import struct
import threading
import time
import zlib

import cairo
import gi
import libvirt

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib  # noqa: E402

from . import wire  # noqa: E402
from .card_vnc import LINUX  # noqa: E402
from .debug import log  # noqa: E402
from .miniatures import decoded  # noqa: E402

try:                                            # takes keys and the mouse to a VM without the line. It belongs to python3-libvirt
    import libvirt_qemu
except ImportError:
    libvirt_qemu = None

QNUM = {linux: number for number, linux in LINUX.items()}  # QEMU counts keys as an old PC keyboard sends them, like VNC does
LEFT, MIDDLE, RIGHT, UP, DOWN, SIDE, EXTRA, WHEEL_LEFT, WHEEL_RIGHT = range(9)      # QEMU's numbers of the buttons. A turn of the wheel is a button, too
QMP_BUTTONS = "left", "middle", "right", "wheel-up", "wheel-down", "side", "extra", "wheel-left", "wheel-right"     # the same in QEMU's other language
WHOLE = 0x7fff                                  # QMP gives places as a part of this, whatever size the screen has
BIGGEST = 16384                                 # pixels in one direction. More is nonsense
FASTEST, REST, STILL = 0.04, 2, 0.25            # pictures: seconds between two at least, the pause as a multiple of what one took, and the longest pause while nothing changes
WAKE = 1.0                                      # seconds after a key or a click in which no longer pause is made, because an answer is expected

PATIENCE = 5                                    # seconds that QEMU gets for each answer, and for the first picture. It answers at once unless something is wrong
DOZE = 10                                       # seconds without anybody who looks, until QEMU sends no more pictures. See Feed._doze()
HOPELESS = 20                                   # seconds without any picture, over the line and as single ones, until a display says that nothing comes
FIRST_CALL = 0x7fffffff                         # the number of the message that register() writes. GLib counts its own from 1

ROOT = "/org/qemu/Display1"
CONSOLE, KEYBOARD, MOUSE = (f"org.qemu.Display1.{n}" for n in ("Console", "Keyboard", "Mouse"))
LISTENS = "org.qemu.Display1.Listener"
# What QEMU calls in this program. Interfaces names further ways to hand pictures over, of which none is offered, so QEMU sends the pixels themselves
LISTENER = """<node><interface name="org.qemu.Display1.Listener">
<method name="Scanout"><arg type="u"/><arg type="u"/><arg type="u"/><arg type="u"/><arg type="ay"/></method>
<method name="Update"><arg type="i"/><arg type="i"/><arg type="i"/><arg type="i"/><arg type="u"/><arg type="u"/><arg type="ay"/></method>
<method name="Disable"/>
<method name="MouseSet"><arg type="i"/><arg type="i"/><arg type="i"/></method>
<method name="CursorDefine"><arg type="i"/><arg type="i"/><arg type="i"/><arg type="i"/><arg type="ay"/></method>
<property name="Interfaces" type="as" access="read"/>
</interface></node>"""


# ----------------------------------------------------------------- pixels

XRGB, ARGB, BGR24, RGB16 = 0x20020888, 0x20028888, 0x18020888, 0x10020565          # pixman's numbers for the ways to store a pixel


def plain(data, w, h, stride, kind):
    """The same pixels as blue, green, red and an unused byte, without gaps between the lines, which is what cairo and the VMs' helpers take.

    QEMU nearly always has them like this. Old systems with fewer colours are the exception."""
    if len(data) < stride * (h - 1) + w * (kind >> 24) // 8 or w < 1 or h < 1:
        raise ValueError("QEMU sent less than a picture")
    if kind in (XRGB, ARGB):
        return data[:w * h * 4] if stride == w * 4 else b"".join(data[y * stride:y * stride + w * 4] for y in range(h))
    if kind == BGR24:
        out = bytearray(w * h * 4)
        for y in range(h):
            line = data[y * stride:y * stride + w * 3]
            for part in range(3):
                out[y * w * 4 + part:(y + 1) * w * 4:4] = line[part::3]
        return bytes(out)
    if kind == RGB16:
        step = cairo.Format.RGB16_565.stride_for_width(w)
        old = bytearray(b"".join(data[y * stride:y * stride + w * 2].ljust(step, b"\0") for y in range(h)))
        out = bytearray(w * h * 4)
        cr = cairo.Context(cairo.ImageSurface.create_for_data(out, cairo.Format.RGB24, w, h))
        cr.set_source_surface(cairo.ImageSurface.create_for_data(old, cairo.Format.RGB16_565, w, h, step))
        cr.paint()
        cr.get_target().flush()
        return bytes(out)
    raise ValueError(f"unknown colours {kind:#x}")


def of_file(data):
    """(width, height, pixels as plain() gives them) out of the bytes of an image file. This runs without the window's thread."""
    pix = decoded(data)
    w, h = pix.get_width(), pix.get_height()
    out = bytearray(w * h * 4)
    surface = cairo.ImageSurface.create_for_data(out, cairo.Format.RGB24, w, h)
    cr = cairo.Context(surface)
    Gdk.cairo_set_source_pixbuf(cr, pix, 0, 0)
    cr.paint()
    surface.flush()
    return w, h, bytes(out)


def arrow():
    """A pointer for where none is known, as Feed.shape has it after its number: the pictures that libvirt gives often leave out the VM's own."""
    out = bytearray(16 * 24 * 4)
    surface = cairo.ImageSurface.create_for_data(out, cairo.Format.ARGB32, 16, 24)
    cr = cairo.Context(surface)
    for i, (x, y) in enumerate(((1, 1), (1, 17), (5, 13.5), (8, 20), (10.5, 19), (7.8, 12.5), (13, 12.5))):
        (cr.line_to if i else cr.move_to)(x, y)
    cr.close_path()
    cr.fill_preserve()
    cr.set_source_rgb(1, 1, 1)
    cr.set_line_width(1)
    cr.stroke()
    surface.flush()
    return bytes(out), 1, 1, 16, 24


# ------------------------------------------------------------------ the feed

class Ended(Exception):
    """The start of the VM that a feed belongs to is over. Its text is for the person."""


class Feed:
    """The screen of one running VM, for everybody in this program who shows it."""

    failed = None                               # why the line can't be used any more

    def __init__(self, name, dom, index=None):
        """name: for the log. dom: a function that gives libvirt's object of the VM, in whatever thread asks. index: the number of the line among the VM's graphics, or None for pictures."""
        self.vm_name, self.dom, self.index = name, dom, index
        self.size, self.count, self.pixels, self.lock = (0, 0), 0, None, threading.Lock()   # count: how often the picture changed. 0: there is none yet
        self.shape, self.at, self.seen = (0, b"", 0, 0, 0, 0), (0, 0), True      # the VM's own pointer: (number, pixels, its middle, its size), where it is, whether it shows
        self.spot = 0, 0, 0, False              # what the VM itself said last about its pointer: (how often it did, x, y, whether it is on this screen), see aim.py
        self.absolute = True                    # whether the VM's mouse takes places. If not, it only hears how far the mouse went, as from a real one
        self.smooth = False                     # whether the line is there
        self.over, self.why = False, ""         # it has ended, and why
        self.watchers = {}                      # {function: whether somebody looks at it now}, see watch()
        self.closed, self.poke, self.woken = False, threading.Event(), 0.0
        self.jobs, self.console, self.context, self.loop = queue.Queue(), None, None, None
        self.dozing, self.packed, self.wish = False, None, None     # dozing: the line is closed, because nobody looks. packed: the last picture meanwhile. wish: the size to ask for with the next line
        self.thread = threading.Thread(target=self._run, daemon=True, name=f"QEMU screen {name}")
        self.thread.start()

    # -- for those who show it

    def watch(self, fn, looks=True):
        """fn(area) is called in the feed's thread after each change. area: (x, y, width, height), or None for everything, also when the size changed or the feed ended.
        looks: whether the picture is to be seen now. While nobody looks, no pictures are fetched."""
        self.watchers = {**self.watchers, fn: looks}
        if looks:
            self.unpack()                       # before it is drawn, or the page would be empty for a moment
        self.poke.set()
        self._mind()

    def leave(self, fn):
        self.watchers = {f: x for f, x in self.watchers.items() if f != fn}
        self._mind()

    def _tell(self, area=None):
        for fn in self.watchers:
            fn(area)

    # -- the mouse and the keys. All of these may be called from any thread

    def move(self, x, y):
        """The mouse is at this pixel of the VM's screen."""
        w, h = self.size
        if w < 1 or h < 1:
            return
        before, self.at = self.at, (max(0, min(int(x), w - 1)), max(0, min(int(y), h - 1)))
        if self.absolute:
            self._send(MOUSE, "SetAbsPosition", "(uu)", self.at, [
                {"type": "abs", "data": {"axis": axis, "value": n * WHOLE // max(1, size - 1)}} for axis, n, size in zip("xy", self.at, self.size, strict=True)])
        elif self.at != before:
            self.shift(self.at[0] - before[0], self.at[1] - before[1])

    def shift(self, dx, dy):
        """The mouse went this far, for a VM whose mouse only knows that."""
        self._send(MOUSE, "RelMotion", "(ii)", (int(dx), int(dy)), [{"type": "rel", "data": {"axis": axis, "value": int(n)}} for axis, n in (("x", dx), ("y", dy))])

    def button(self, number, down):
        """number: LEFT and so on."""
        self._send(MOUSE, "Press" if down else "Release", "(u)", (number,), [{"type": "btn", "data": {"button": QMP_BUTTONS[number], "down": bool(down)}}])

    def click(self, number):
        """For the wheel: one step."""
        self.button(number, True)
        self.button(number, False)

    def key(self, code, down):
        """code: Linux's number of the key. One that a PC keyboard never had is left out."""
        number = QNUM.get(code)
        if number is not None:
            self._send(KEYBOARD, "Press" if down else "Release", "(u)", (number,), [{"type": "key", "data": {"key": {"type": "number", "data": number}, "down": bool(down)}}])

    def resize(self, w, h):
        """Ask the VM for a screen of this size. Its system decides, and needs a driver for its emulated chip that can do this. Only the line can ask."""
        if self.dozing:                         # a window that shows the VM again asks for its size before the new line is there
            self.wish = w, h
        elif self.smooth and 0 < w <= BIGGEST and 0 < h <= BIGGEST:
            self._send(CONSOLE, "SetUIInfo", "(qqiiuu)", (round(w * 0.2646), round(h * 0.2646), 0, 0, w, h), None)      # the first two: millimetres, at 96 dots per inch

    def _send(self, interface, method, types, values, events):
        """On the line, or as QEMU's own command for a VM without it. Neither waits for an answer."""
        self.woken = time.monotonic()
        console = self.console
        if console:
            try:
                console.call(None, f"{ROOT}/Console_0", interface, method, GLib.Variant(types, values), None, Gio.DBusCallFlags.NONE, -1, None, None)
            except GLib.Error:                  # it has just ended, which the feed's own thread notices
                pass
        elif events and not self.over:
            self.jobs.put(events)
            self.poke.set()

    # -- the thread

    def _run(self):
        try:
            if self.index is not None:
                try:
                    self._by_line()
                    while self.dozing and not self.closed:
                        self._doze()
                        if not self.closed:
                            self._by_line()
                except (OSError, ValueError, GLib.Error, libvirt.libvirtError) as e:
                    log.warning("QEMU's own line to the screen of %s can't be used, so single pictures have to do: %s", self.vm_name, getattr(e, "message", None) or e)
                self.console, self.smooth, self.dozing = None, False, False
            if not self.closed:
                self._by_pictures()
        except libvirt.libvirtError as e:
            log.info("The screen of %s from QEMU ended: %s", self.vm_name, e)
            self.why = "The VM is off, or its virtual screen is gone." if not self._runs() else f"QEMU gives no picture of this VM's screen: {e.get_error_message()}"
        except Ended as e:
            log.info("The screen of %s from QEMU ended: %s", self.vm_name, e)
            self.why = str(e)
        except Exception as e:                  # whatever it was, the display has to say something
            log.exception("The screen of %s from QEMU", self.vm_name)
            self.why = f"QEMU's picture of this VM's screen can't be shown: {e}"
        self.over = True
        self.jobs.put(None)
        self._tell()

    def _runs(self):
        try:
            return bool(self.dom().isActive())
        except libvirt.libvirtError:
            return False

    def _mind(self):
        """Somebody began to look, or stopped. Once nobody has looked for a while, the line is closed, see _doze(). In whatever thread that happens."""
        context = self.context
        if context and not any(self.watchers.values()):
            wait = GLib.timeout_source_new(round(DOZE * 1000))
            began = self.idle = object()        # only the newest wait counts. Anybody who looks meanwhile makes the older ones void

            def enough(*_):
                if self.idle is began and not any(self.watchers.values()) and self.loop and not self.closed and self.count:
                    self.dozing = True
                    self.loop.quit()
                return False
            wait.set_callback(enough)
            wait.attach(context)
        else:
            self.idle = None

    idle = None

    def _doze(self):
        """Wait until somebody looks again, without a line to QEMU.

        QEMU sends every change of the screen, whether somebody sees it or not. For a VM whose screen was opened once and is hidden now, that was up to 30 MB of memory and a good part of
        a processor core, until the VM went off. Without the line it sends nothing. The last picture stays, packed, so that it is there at once when the VM is shown again. A new line
        brings the present one about 0.2 seconds later. Sound and clipboard have a line of their own, which goes on, see displays.Beside."""
        start = self.dom().ID()                 # libvirt gives a VM a new number at each start
        log.info("The screen of %s: nobody looks, so QEMU sends nothing until somebody does", self.vm_name)
        with self.lock:
            self.packed, self.pixels = zlib.compress(self.pixels, 1), None
        while not self.closed and not any(self.watchers.values()):
            if self.dom().ID() != start:        # who shows the VM is told now, as with a line, and not only when somebody looks
                raise Ended("The VM is off, or was started again.")
            self.poke.clear()
            if not any(self.watchers.values()):         # watch() may have come just before clear()
                self.poke.wait(3)

    def unpack(self):
        """Have the last picture back, when it was put away."""
        with self.lock:
            if self.packed is not None:
                w, h = self.size
                self.pixels, self.packed = (ctypes.c_char * (w * h * 4)).from_buffer(bytearray(zlib.decompress(self.packed))), None

    def _by_line(self):
        """Show what QEMU tells, until the connection ends. It does when the VM goes off, and when another program takes the line."""
        self.context = GLib.MainContext.new()   # so that all answers and calls come to this thread, and never to the window's
        self.context.push_thread_default()
        self.loop = GLib.MainLoop.new(self.context, False)
        console = pictures = None
        undo = []                               # takes back everything that is hung on the two connections, see the end
        try:
            log.info("The screen of %s: asking QEMU for its own line", self.vm_name)
            mine, theirs = socket.socketpair()
            with mine, theirs, socket.socket(fileno=self.dom().openGraphicsFD(self.index, libvirt.VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH)) as line:
                sign_in(line)
                register(line, theirs)          # QEMU gets a copy of that end
                sign_in(mine)
                console = Gio.DBusConnection.new_sync(_stream(line.detach()), None, Gio.DBusConnectionFlags.NONE, None, None)
                pictures = Gio.DBusConnection.new_sync(_stream(mine.detach()), None, Gio.DBusConnectionFlags.DELAY_MESSAGE_PROCESSING, None, None)
            for c in (console, pictures):
                undo.append(lambda c=c, n=c.connect("closed", lambda *_: self.loop and self.loop.quit()): c.disconnect(n))
            # The object only says which interfaces there are. What QEMU calls is taken by _arrived() before it gets to the object, see there
            there = pictures.register_object(f"{ROOT}/Listener", Gio.DBusNodeInfo.new_for_xml(LISTENER).interfaces[0], None, lambda *_: GLib.Variant("as", []), None)
            undo.append(lambda: pictures.unregister_object(there))
            taker = pictures.add_filter(self._arrived)
            undo.append(lambda: pictures.remove_filter(taker))
            news = console.signal_subscribe(None, "org.freedesktop.DBus.Properties", "PropertiesChanged", f"{ROOT}/Console_0", None, Gio.DBusSignalFlags.NONE,
                                            lambda *_: (self._ask_mouse(console), self._ask_size(console)))
            undo.append(lambda: console.signal_unsubscribe(news))
            self._ask_mouse(console)
            self.smooth, self.console, self.failed, self.dozing = True, console, None, False
            pictures.start_message_processing()
            if self.wish:
                (w, h), self.wish = self.wish, None
                self.resize(w, h)
            self._mind()                        # whoever opened it may have gone on already
            log.info("The screen of %s comes straight from QEMU", self.vm_name)
            late = GLib.timeout_source_new(PATIENCE * 1000)
            late.set_callback(lambda *_: self._no_picture() and False)
            late.attach(self.context)
            if not self.closed:                 # close() may have looked for the loop before it was there
                self.loop.run()
            if self.failed:
                raise self.failed
        finally:
            self.console = None
            for c in (pictures, console):
                if c and not c.is_closed():
                    c.close_sync(None)
            # GLib keeps what was registered with it, and that in turn keeps this feed with its whole picture, although nobody shows it any more. So each of them is taken back.
            for fn in undo:
                fn()
            context, self.context, self.loop = self.context, None, None
            while context.iteration(False):     # answers that were still on their way hold on to the feed, too. They find it closed
                pass
            context.pop_thread_default()

    def _no_picture(self):
        """QEMU sends the whole picture right after it was asked. If none has come by now, single pictures are better than an empty page."""
        if not self.count:
            self.failed = TimeoutError("it is there, but brings no picture")
            self.loop.quit()

    def _ask_mouse(self, console):
        """Whether the VM's mouse takes places now. That changes when its system starts to use the tablet."""
        def got(c, result):
            try:
                self.absolute = c.call_finish(result).unpack()[0]
            except GLib.Error:                  # it ends just now
                pass
        console.call(None, f"{ROOT}/Console_0", "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (MOUSE, "IsAbsolute")), None, Gio.DBusCallFlags.NONE, 5000, None, got)

    def _ask_size(self, console):
        """How large the VM's screen is now. QEMU sends a whole picture only once all of it was drawn anew. When the BIOS goes from one text screen to another, it draws line by line,
        and then only the pieces come, with no word of the new size."""
        def got(c, result):
            try:
                about = c.call_finish(result).unpack()[0]
                self.fit(about["Width"], about["Height"])
            except (GLib.Error, KeyError, ValueError):      # it ends just now, or tells no size. The next whole picture brings one
                pass
        console.call(None, f"{ROOT}/Console_0", "org.freedesktop.DBus.Properties", "GetAll", GLib.Variant("(s)", (CONSOLE,)), None, Gio.DBusCallFlags.NONE, 5000, None, got)

    def _arrived(self, connection, message, incoming):
        """Every message on the line for the pictures comes through here first, in a thread of GLib. Returns the message to let it go on, or None when it is taken.

        GLib's usual way hands each call to the registered object, together with a Gio.DBusMethodInvocation to answer it with. Python's side of GLib never frees that one (seen with
        PyGObject 3.48 and 3.56), and it holds the message with all its pixels. Every picture that QEMU had ever sent stayed in memory, about 0.1 GB with each change to another VM.
        A message that is taken here never becomes such an object. The work itself is done in the feed's own thread, one message after the other, as they came."""
        context = self.context
        if not incoming or message.get_message_type() != Gio.DBusMessageType.METHOD_CALL or message.get_interface() != LISTENS or not context:
            return message
        source = GLib.idle_source_new()
        source.set_priority(GLib.PRIORITY_DEFAULT)
        source.set_callback(lambda *_: self._called(connection, message))
        source.attach(context)
        return None

    def _called(self, connection, message):
        """QEMU has something new. The pixels are taken out as bytes, because unpacking them into a list of numbers would take seconds. Returns False, so that it is done once."""
        if self.closed:
            return False
        method, values = message.get_member(), message.get_body()
        try:
            n = values.n_children() if values else 0
            has = method in ("Scanout", "Update", "CursorDefine")
            data = values.get_child_value(n - 1).get_data_as_bytes().get_data() if has else None
            numbers = [values.get_child_value(i).unpack() for i in range(n - has)]
            if method == "Scanout":
                w, h, stride, kind = numbers
                self.whole(w, h, plain(data, w, h, stride, kind))
            elif method == "Update":
                x, y, w, h, stride, kind = numbers
                self.piece(x, y, w, h, plain(data, w, h, stride, kind))
            elif method == "Disable":           # the VM turned its screen off
                w, h = self.size
                self.whole(w or 640, h or 480, bytes((w or 640) * (h or 480) * 4))
            elif method == "MouseSet":
                x, y, on = numbers
                self.seen = bool(on)
                self.spot = self.spot[0] + 1, x, y, self.seen
                if not self.absolute and on:    # otherwise the hand is ahead of what comes back from the VM
                    self.at = x, y
            elif method == "CursorDefine":
                w, h, hx, hy = numbers
                if 0 < w <= 256 and 0 < h <= 256 and len(data) >= w * h * 4:
                    self.shape = self.shape[0] + 2, data[:w * h * 4], hx, hy, w, h
                    self._tell((0, 0, 0, 0))    # nothing of the picture changed, but the pointer did
        except (ValueError, GLib.Error) as e:   # this QEMU does something unknown. The pictures of libvirt still work then
            self.failed = e
            if self.loop:
                self.loop.quit()
        if not message.get_flags() & Gio.DBusMessageFlags.NO_REPLY_EXPECTED:
            try:
                connection.send_message(Gio.DBusMessage.new_method_reply(message), Gio.DBusSendMessageFlags.NONE)
            except GLib.Error:                  # the line has just ended, which the feed notices by itself
                pass
        return False

    def whole(self, w, h, data):
        """A new picture in a size that may be new."""
        if not (0 < w <= BIGGEST and 0 < h <= BIGGEST):
            raise ValueError("impossible size")
        with self.lock:
            if (w, h) != self.size or self.pixels is None:
                self.pixels, self.size = (ctypes.c_char * (w * h * 4))(), (w, h)    # a new place, because somebody may still draw from the old one
            ctypes.memmove(self.pixels, data, w * h * 4)
            self.count += 1
        self._tell()

    def fit(self, w, h):
        """The screen has this size now, but its new picture only comes in pieces. What is there stays, because some of those pieces may have come before the size did."""
        wide, high = self.size
        if (w, h) == self.size or self.pixels is None:
            return
        if not (0 < w <= BIGGEST and 0 < h <= BIGGEST):
            raise ValueError("impossible size")
        new, row = (ctypes.c_char * (w * h * 4))(), min(w, wide) * 4
        old, to = memoryview(self.pixels).cast("B"), memoryview(new).cast("B")
        for y in range(min(h, high)):
            to[y * w * 4:y * w * 4 + row] = old[y * wide * 4:y * wide * 4 + row]
        with self.lock:
            self.pixels, self.size = new, (w, h)
            self.count += 1
        self._tell()

    def piece(self, x, y, w, h, data):
        """A part of the picture is new. One that lies outside means that the screen became larger, see _ask_size(), whose answer may still be on its way."""
        if x < 0 or y < 0 or self.pixels is None:
            raise ValueError("a piece outside the picture")
        self.fit(max(self.size[0], x + w), max(self.size[1], y + h))
        wide = self.size[0]
        with self.lock:
            view = memoryview(self.pixels).cast("B")
            if w == wide:
                view[y * wide * 4:(y + h) * wide * 4] = data
            else:
                for row in range(h):
                    at = ((y + row) * wide + x) * 4
                    view[at:at + w * 4] = data[row * w * 4:(row + 1) * w * 4]
            self.count += 1
        self._tell((x, y, w, h))

    def _by_pictures(self):
        """Fetch one picture after the other."""
        threading.Thread(target=self._commands, daemon=True, name=f"QEMU keys {self.vm_name}").start()
        self.shape, self.seen, last, pause = (self.shape[0] + 2, *arrow()), True, None, FASTEST
        log.info("The screen of %s comes from QEMU as single pictures", self.vm_name)
        start = self.dom().ID()                 # libvirt gives a VM a new number at each start
        while not self.closed:
            self.poke.clear()
            began = time.monotonic()
            # Also while nobody looks: a VM that went off and on again meanwhile may have the line now. This feed would never
            # learn of it and go on with pictures, so it ends, and whoever shows the VM next takes a new one.
            if self.dom().ID() != start:
                raise Ended("The VM is off, or was started again.")
            if last is None or any(self.watchers.values()):
                data = self._picture()
                took = time.monotonic() - began
                if data != last:                # the same bytes are the same picture, and unpacking it would be for nothing
                    last, pause = data, FASTEST
                    self.whole(*of_file(data))
                else:
                    pause = FASTEST if began - self.woken < WAKE else min(pause * 1.5, STILL)
                least = max(FASTEST, took * REST)       # the VM gets this much in any case. A key or a click only ends the rest of the pause
                time.sleep(least)
                if pause > least:
                    self.poke.wait(pause - least)
            else:
                self.poke.wait(3)               # watch() ends this at once when somebody looks again

    def _picture(self):
        """What libvirt gets from QEMU: the bytes of an image file."""
        d = self.dom()
        s, out = d.connect().newStream(), []
        try:
            d.screenshot(s, 0)
            while data := s.recv(262144):
                out.append(data)
            s.finish()
        except libvirt.libvirtError:
            try:
                s.abort()
            except libvirt.libvirtError:
                pass
            raise
        return b"".join(out)

    def _commands(self):
        """The mouse and keys of a VM without the line, in a thread of their own, because each command waits for QEMU. Of several moves that wait, only the last one counts."""
        looked, said = 0.0, False
        waiting = collections.deque()
        while not self.closed and not self.over:
            waiting.append(self.jobs.get())
            while not self.jobs.empty():
                waiting.append(self.jobs.get())
            while waiting:
                events = waiting.popleft()
                if events is None or self.closed:
                    return
                if events[0]["type"] == "abs" and waiting and waiting[0] and waiting[0][0]["type"] == "abs":
                    continue
                try:
                    if not libvirt_qemu:
                        raise libvirt.libvirtError("python3-libvirt lacks its part for QEMU")
                    d = self.dom()
                    if time.monotonic() - looked > 1:       # the VM's system may have begun to use the tablet
                        looked = time.monotonic()
                        mice = json.loads(libvirt_qemu.qemuMonitorCommand(d, '{"execute": "query-mice"}', 0)).get("return", [])
                        self.absolute = next((m["absolute"] for m in mice if m.get("current")), True)
                    libvirt_qemu.qemuMonitorCommand(d, json.dumps({"execute": "input-send-event", "arguments": {"events": events}}), 0)
                except (libvirt.libvirtError, ValueError) as e:
                    if not said:                # once, not for each key
                        log.warning("Mouse and keys don't reach %s through QEMU: %s", self.vm_name, e)
                    said = True

    def give_up(self):
        """Whoever shows it waited in vain. The feed's own thread may be stuck in a call that never returns, so this doesn't rely on it. The next one who wants this VM gets a new feed."""
        if self.over or self.count:
            return
        self.why = "QEMU has not answered. SPICE or VNC may still show this VM."
        log.warning("The screen of %s: no picture from QEMU after %s s, %s", self.vm_name, HOPELESS, "over its own line" if self.smooth else "and no answer at all")
        self.over = True
        self.close()
        self._tell()

    def close(self):
        """Nobody shows it any more."""
        self.closed = True
        self.poke.set()
        self.jobs.put(None)
        context = self.context                  # the feed's thread may just be putting it away
        if context:
            source = GLib.idle_source_new()     # in the feed's thread, and also when its loop is only about to begin
            source.set_callback(lambda *_: self.loop and self.loop.quit() and False)
            source.attach(context)


def sign_in(line):
    """The words with which a D-Bus connection begins, said to QEMU. line: a socket, which is ready for messages afterwards.

    GLib could say them, but it always names the user that this program runs as. QEMU compares the name with the user who made the socket. For its own line that is libvirt, which runs as
    root and hands the finished socket to whoever may manage the VM. So GLib's way only works for root, and an ordinary user is refused, or waits forever. Here the socket itself is asked
    who made it, and every answer has to come in time."""
    line.settimeout(PATIENCE)
    maker = struct.unpack("3i", line.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]      # process, user, group

    def answer():
        """One line. Read byte by byte, because what follows the last one belongs to the messages."""
        got = b""
        while not got.endswith(b"\r\n"):
            byte = line.recv(1)
            if not byte or len(got) > 1000:
                raise ConnectionError("QEMU ended the connection while it was being made")
            got += byte
        return got.strip().decode("ascii", "replace")
    line.sendall(b"\0")
    for user in dict.fromkeys((maker, os.getuid())):
        line.sendall(b"AUTH EXTERNAL " + str(user).encode().hex().encode() + b"\r\n")
        said = answer()
        if said.startswith("OK"):
            break
    else:
        raise ConnectionError(f"QEMU refuses the connection: {said}")
    line.sendall(b"NEGOTIATE_UNIX_FD\r\n")
    if answer() != "AGREE_UNIX_FD":
        raise ConnectionError("QEMU takes no sockets over this connection")
    line.sendall(b"BEGIN\r\n")


def register(line, end):
    """Tell QEMU to send the pictures to this socket. GLib sends sockets only over a connection that it signed in itself, so this one message is written here."""
    call = Gio.DBusMessage.new_method_call(None, f"{ROOT}/Console_0", CONSOLE, "RegisterListener")
    call.set_body(GLib.Variant("(h)", (0,)))
    fds = Gio.UnixFDList.new()
    fds.append(end.fileno())                    # a copy, only so that the message says how many come along. send_fds() is what sends it
    call.set_unix_fd_list(fds)
    call.set_serial(FIRST_CALL)
    socket.send_fds(line, [call.to_blob(Gio.DBusCapabilityFlags.UNIX_FD_PASSING)], [end.fileno()])

    def read(n):
        return wire.read(line, n, ConnectionError("QEMU ended the connection when it was asked for pictures"))
    while True:                                 # signals may come before the answer
        head = read(16)
        message = Gio.DBusMessage.new_from_blob(head + read(Gio.DBusMessage.bytes_needed(head) - 16), Gio.DBusCapabilityFlags.NONE)
        if message.get_reply_serial() == FIRST_CALL:
            if message.get_message_type() == Gio.DBusMessageType.ERROR:
                raise ConnectionError(f"QEMU gives no pictures: {message.get_error_name()}")
            return


def _stream(fd):
    """What D-Bus needs around a connection that is open already. It closes it, too."""
    return Gio.Socket.new_from_fd(fd).connection_factory_create_connection()


class Feeds:
    """All feeds of this program, by VM. Everybody who shows a VM takes its feed and gives it back, and the last one ends it."""

    def __init__(self):
        self.lock, self.there = threading.Lock(), {}        # {VM: [feed, how many have it]}. Loans take and give back in threads of their own

    def take(self, key, make):
        """make: opens the feed when there is none yet, or when the one that is there has ended. That one still belongs to those who have it."""
        with self.lock:
            entry = self.there.get(key)
            if not entry or entry[0].over or entry[0].closed:
                entry = self.there[key] = [make(), 0]
            entry[1] += 1
            return entry[0]

    def give_back(self, key, feed):
        with self.lock:
            entry = self.there.get(key)
            if not entry or entry[0] is not feed:
                return                          # an ended one, whose place another one has by now
            entry[1] -= 1
            if entry[1]:
                return
            del self.there[key]
        feed.close()
