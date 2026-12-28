"""A running VM lends one of its own monitors: it shows another VM's screen there, or Virt Menu, while it keeps running underneath.

A monitor that is plugged into a VM's passed-through graphics card can only be drawn on by that VM. So Virt Menu, which is in charge, sends the picture into
the VM, and a part of the helper there (helper/show.c) covers the monitor with it. The mouse and the keys that arrive on that monitor come back here and go on
to the VM that is shown. Nothing inside the lending VM is closed or moved, so giving the monitor back only takes the cover away.

    Lender      answers the VMs' helpers on the private network
    Guest       one VM whose helper is there, and its monitors
    Loan        one monitor that is lent: a thread that sends what is new
    FromHelper  a picture that comes from another VM's helper, the shortest way there is
    FromVnc     a picture that comes from any VNC server: QEMU's for a simulated screen, or the hidden screen of a second Virt Menu
    FromFeed    a picture that comes straight from QEMU, for a VM without a card of its own. It needs no helper and no server, see qemu_screen.py
    FromMesh    a picture that comes from a MeshCentral computer, see lend_mesh.py

A VM is not trusted. It can only call from its own address, which libvirt fixes, everything it says is checked, and its keys only go where a loan leads.
"""
import collections
import ctypes
import queue
import socket
import struct
import threading
import time

from . import qemu_screen, wire
from .card_vnc import BUTTONS, LINUX, ROWS, STEPS, Source, same
from .debug import log
from .picture_memory import ADAPTER, BUTTON, CURSOR_PIXELS, KEY, MOVE_TO, WHEEL
from .scancodes import SCANCODES

PORT = 47800                                    # helper/show.h: 47800 + a VM's number belongs to its picture, and no VM has the number 0
HELLO = b"VMSHOW1\0"
TAKE, ROWS_ARE, NOW, POINTER, GIVE, BEAT, ICON, PACKED = 1, 2, 3, 4, 5, 6, 7, 8     # to the VM
MONITORS, SHOWN, INPUT, LEFT, CLOCK, ICON_IS = 1, 2, 3, 4, 5, 6             # from the VM
CAN_ICON, CAN_UNPACK, CAN_HIDE = 1, 2, 4           # what a helper can do besides, see helper/show.h
MOST = 8                                        # monitors of one VM
PLACE = struct.Struct("<4iI108s")
SILENT = 5                                      # seconds without a sign that a picture was shown, after which the VM counts as hanging

try:                                            # makes the pictures smaller on their way
    lz4 = ctypes.CDLL("liblz4.so.1").LZ4_compress_default
    lz4.argtypes, lz4.restype = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int), ctypes.c_int
except (OSError, AttributeError):
    lz4 = None                                  # then they go as they are

Monitor = collections.namedtuple("Monitor", "x y width height main name edid model", defaults=("", ""))


def monitor_of(x, y, w, h, main, text):
    """One monitor out of the helper's message. text: its name, ended by a zero, and then what place_marks() in helper/show.h adds: "E=" and "M=", each ended by
    a zero as well. An older helper sends only the name, and then edid and model stay "". What comes from a VM is never trusted to be readable."""
    name, *marks = (part.decode("utf-8", "replace") for part in text.split(b"\0"))
    clean = lambda t: "".join(c for c in t if c.isprintable()).strip()
    found = {m[0]: clean(m[2:]) for m in marks if m[:2] in ("E=", "M=")}
    edid = found.get("E", "").lower()
    return Monitor(x, y, w, h, bool(main), clean(name), edid if len(edid) == 16 and set(edid) <= set("0123456789abcdef") else "", found.get("M", ""))


class Times:
    """How long each step takes while a monitor is lent, for the Debug report.

    This computer and the VMs each have a clock of their own, and those differ. So every step is one that begins and ends on the same clock: a way
    from here to a VM is timed there and back. Only the newest times are kept, so this costs next to nothing."""
    STEPS = {"copy": "The shown VM's helper copies its picture (VM's clock)",
             "fetch": "From that helper to Virt Menu, and its answer (VM's clock)",
             "send": "Virt Menu finds what changed and sends it (this computer's clock)",
             "small": "From Virt Menu having a picture until it is drawn, and the answer, when less than half of it changed (this computer's clock)",
             "large": "From Virt Menu having a picture until it is drawn, and the answer, when half of it or more changed (this computer's clock)",
             "draw": "Drawing alone, in the VM that has the monitor (VM's clock)",
             "press": "From a key or button pressed at that monitor until the picture changed there (VM's clock)"}
    recent = collections.deque(maxlen=12)       # the newest ones of all monitors, for the report

    def __init__(self, title):
        self.title, self.began, self.steps, self.size = title, time.strftime("%F %T"), {k: [0, collections.deque(maxlen=600)] for k in self.STEPS}, None
        self.newest = [0, ""]                   # how many different pictures the shown screen had, and when the last one came. A still screen and one that hangs look the same without it
        self.bytes = [0, 0]                     # of all pictures, and what went to the VM for them
        self.recent.append(self)

    def add(self, step, seconds):
        s = self.steps[step]
        s[0] += 1
        s[1].append(seconds)

    def text(self):
        """Middle, slow and slowest of each step, in milliseconds."""
        out = [f"{self.title}, since {self.began}, " + ("{} x {}".format(*self.size) if self.size else "no picture yet")]
        if self.newest[0]:
            out.append("  New pictures of the shown screen: {}, the last at {}".format(*self.newest))
        for key, name in self.STEPS.items():
            count, times = self.steps[key][0], sorted(1000 * t for t in list(self.steps[key][1]))
            if times:
                out.append(f"  {name}: middle {times[len(times) // 2]:.1f} ms, 95 of 100 within {times[int((len(times) - 1) * 0.95)]:.1f}, longest {times[-1]:.1f} ({count} times)")
        if self.bytes[0]:
            out.append("  Sent to that VM: {1:.1f} MB for {0:.1f} MB of pictures".format(*(n / 1e6 for n in self.bytes)))
        return "\n".join(out)

    @classmethod
    def report(cls):
        return "\n".join(t.text() for t in list(cls.recent)) + "\nWhat the graphics card and the monitor themselves need afterwards is not in these times." if cls.recent else "No monitor was taken from a VM since the program started."


# ---- where a picture can come from. All of them have the same methods, and one thread uses each ----

class FromHelper:
    """A screen of a VM as its helper sends it. The connection is shared with Direct Access, so both can show it at the same time."""

    def __init__(self, path, size, end, screen=None):
        """path, size, end: see card_vnc.Source. screen: its number from 0. None: the VM's main one, whichever that is."""
        self.source, self.screen, self.memory, self.index = Source(path, size, end), screen, None, 0

    def state(self, now):
        """(number of the picture, width, height, address of its pixels), or None while there is none."""
        self.source.follow(now)
        found = self.source.picture() if self.screen is None else (self.screen, self.source.screens().get(self.screen))
        s = found and found[1] and found[1].state()
        if not s or not s[3] or not s[4]:
            return None
        self.index, m = found
        self.memory = m
        return s[4], s[1], s[2], m.base + m.frame(s[1], s[2], s[5])

    def pointer(self):
        """((number of the shape, visible, x, y, the shape's middle x and y, width, height), a function that gets its pixels). An odd number: just being written."""
        m = self.memory
        c = m.cursor()
        return c, lambda: m.map[CURSOR_PIXELS:CURSOR_PIXELS + c[6] * c[7] * 4]

    def times(self):
        """What the helper itself measured last: {step: seconds}. The way through shared memory has no answer to time."""
        m, out = self.memory, {"copy": self.memory.copy_us() / 1e6}
        rest = m.map[ADAPTER:ADAPTER + 128].split(b"\0")[2:3]
        if rest and rest[0][:2] == b"T=" and rest[0][2:].isdigit() and int(rest[0][2:]):
            out["fetch"] = int(rest[0][2:]) / 1e6
        return out

    def send(self, kind, a, b, c):
        if kind & 0xffff == MOVE_TO:
            c = self.index + 1                  # positions count on the screen that is shown
        self.source.main.send(kind, a, b, c)

    def screens(self):
        """(how many there are, which one is shown: None for the main one)."""
        return self.source.main.monitors()[0], self.screen

    def close(self):
        self.source.close()


ALREADY = "It shows that screen by itself."      # why such a loan ends. It is no trouble, and trying again would change nothing


class AlreadyThere(OSError):
    """The monitor shows that screen by itself."""


def same_place(place, monitors, number):
    """Whether a screen of a VM is the one that this monitor of the VM shows by itself. None: it can't be said.

    place: card_vnc's (x, y, width and height of the whole desktop) of the screen, monitors: all monitors of the VM as its helper lists them. Two parts of the helper count them
    in different orders, so only the place tells. The two can also differ in scale, which is taken out by the size of the whole desktop."""
    if not place or number >= len(monitors):
        return None
    left, top = min(m.x for m in monitors), min(m.y for m in monitors)
    wide, high = max(m.x + m.width for m in monitors) - left, max(m.y + m.height for m in monitors) - top
    x, y, w, h = place
    if abs(wide * h - high * w) > 0.02 * wide * h:      # not the same desktop, such as while the monitors are being arranged anew
        return None
    m = monitors[number]
    return abs(x * wide / w - (m.x - left)) <= NEAR and abs(y * high / h - (m.y - top)) <= NEAR


NEAR = 24                                       # pixels by which the two may differ, because the places are rounded on their way
PATIENCE = 6                                    # seconds until it has to be known where the screen stands


class OwnScreen(FromHelper):
    """A VM's own screen for another monitor of the same VM.

    It must never be the screen of that monitor itself: the helper would send the picture that has just been put there, again and again. So each picture is preceded by a look at where
    both stand, since the person can rearrange the VM's desktop at any time."""

    def __init__(self, path, size, end, screen, monitors, number):
        """monitors: a function that returns the VM's monitors as they are now. number: the one that shows this, from 0."""
        super().__init__(path, size, end, screen)
        self.monitors_now, self.number, self.unknown = monitors, number, None

    def state(self, now):
        found = super().state(now)
        if not found:
            return None
        same = same_place(self.memory.place(), self.monitors_now(), self.number)
        if same:
            raise AlreadyThere(ALREADY)
        if same is None:                        # wait a little, but show nothing that could be a picture of itself
            self.unknown = self.unknown or now
            if now - self.unknown > PATIENCE:
                raise OSError("The helper in the VM doesn't say where its screens stand, so Virt Menu can't tell them apart.")
            return None
        self.unknown = None
        return found


class FromFeed:
    """The virtual screen of a VM, straight from QEMU. The feed is shared with all others who show that VM, see qemu_screen.Feeds."""
    PRESS = {1: qemu_screen.LEFT, 2: qemu_screen.MIDDLE, 3: qemu_screen.RIGHT, 4: qemu_screen.SIDE, 5: qemu_screen.EXTRA}       # the helper's numbers of the buttons

    def __init__(self, take, give_back):
        """take: gets the feed. give_back(feed): returns it."""
        self.feed, self.give_back, self.held = take(), give_back, set()
        self.feed.watch(self._news)

    def _news(self, _area):
        """Nothing to do: the loan looks by itself, many times a second. Being here keeps the pictures coming."""

    def state(self, _now):
        if self.feed.over:
            raise OSError(self.feed.why or "What it showed is off now.")
        with self.feed.lock:
            # The feed replaces the pixels when the size changes. Those that are read now must stay until the next call, or this program would crash
            self.reading, (w, h) = self.feed.pixels, self.feed.size
            return (self.feed.count, w, h, ctypes.addressof(self.reading)) if self.feed.count else None

    def pointer(self):
        number, data, hx, hy, w, h = self.feed.shape
        return (number, bool(data) and self.feed.seen, *self.feed.at, hx, hy, w, h), lambda: data

    def send(self, kind, a, b, c):
        """The helper's kind of input, as QEMU has it."""
        what, code = kind & 0xffff, kind >> 16
        if what == MOVE_TO:
            self.feed.move(a, b)
        elif what == BUTTON and a in self.PRESS:
            self.feed.button(self.PRESS[a], bool(b))
        elif what == WHEEL:
            for turns, less, more in ((a, qemu_screen.DOWN, qemu_screen.UP), (b, qemu_screen.WHEEL_LEFT, qemu_screen.WHEEL_RIGHT)):
                for _ in range(min(abs(turns) // 120, 10)):
                    self.feed.click(more if turns > 0 else less)
        elif what == KEY and code:
            (self.held.add if b else self.held.discard)(code)
            self.feed.key(code, bool(b))

    def screens(self):
        return 0, None

    def times(self):
        return {}                               # QEMU does not tell

    def close(self):
        for code in self.held:                  # the monitor was given back with a key down, which would repeat for ever in the VM
            self.feed.key(code, False)
        self.feed.leave(self._news)
        self.give_back(self.feed)


def resized_straight(take, give_back, size, wait=5):
    """As resized(), but asks QEMU itself. That needs QEMU's own line. Not from the window's thread."""
    source, end = FromFeed(take, give_back), time.monotonic() + wait
    feed = source.feed
    try:
        while not feed.count and not feed.over and time.monotonic() < end:
            time.sleep(0.05)
        feed.resize(*size)
        while feed.size != size and not feed.over and time.monotonic() < end:
            time.sleep(0.05)
        return feed.size
    finally:
        source.close()


class FromVnc:
    """The picture of a VNC server without a password, on this computer. Receives in a thread of its own."""

    def __init__(self, connect, size=None, after=None):
        """connect: returns the connected socket. size: what the screen shall be, if its server can change it. after: called once this is closed."""
        self.want, self.after = size, after
        self.s, self.count, self.size, self.pixels, self.shape, self.at = connect(), 0, (0, 0), None, (0, b"", 0, 0, 0, 0), (0, 0)
        self.held, self.sending, self.extended, self.over, self.fresh = 0, threading.Lock(), False, False, True
        try:
            self.s.settimeout(5)
            self._hello()
            self.s.settimeout(None)
        except BaseException:
            self.close()
            raise
        threading.Thread(target=self._listen, daemon=True, name="lend vnc").start()

    def _read(self, n):
        return wire.read(self.s, n, OSError("the VNC server closed"))

    def _into(self, view):
        wire.fill(self.s, view, OSError("the VNC server closed"))

    def _hello(self):
        self._read(12)
        self.s.sendall(b"RFB 003.008\n")
        ways = self._read(self._read(1)[0])
        if 1 not in ways:
            raise OSError("the VNC server wants a password")
        self.s.sendall(b"\1")
        if self._read(4) != bytes(4):
            raise OSError("the VNC server refused")
        self.s.sendall(b"\1")                   # others may watch as well
        w, h, _format, n = struct.unpack(">HH16sI", self._read(24))
        self._read(min(n, 4096))
        self._resize(w, h)
        # Blue, green, red and an unused byte, as in the VM's memory. Raw pixels, because they never leave this computer on the way here
        self.s.sendall(struct.pack(">B3x4B3H3B3x", 0, 32, 24, 0, 1, 255, 255, 255, 16, 8, 0) + struct.pack(">BxH5i", 2, 5, 0, -308, -223, -258, -314))
        self._ask(False)

    def _resize(self, w, h):
        if not (0 < w <= 16384 and 0 < h <= 16384):
            raise OSError("impossible size")
        self.pixels, self.size = (ctypes.c_char * (w * h * 4))(), (w, h)
        self.view = memoryview(self.pixels).cast("B")

    def _ask(self, more):
        with self.sending:
            self.s.sendall(struct.pack(">BB4H", 3, int(more), 0, 0, *self.size))

    def _listen(self):
        try:
            while True:
                kind = self._read(1)[0]
                if kind == 0:
                    self._update()
                elif kind == 1:                 # colours of a palette, which nobody asked for
                    self._read(struct.unpack(">3xH", self._read(5))[0] * 6)
                elif kind == 3:                 # copied text
                    self._read(struct.unpack(">3xI", self._read(7))[0] & 0xffffff)
                elif kind != 2:
                    raise OSError(f"unknown message {kind}")
        except (OSError, struct.error, ValueError) as e:
            log.info("Lending: VNC ended: %s", e)
            self.over = True

    def _update(self):
        whole = True                            # ask only for what changes from now on
        for _ in range(struct.unpack(">xH", self._read(3))[0]):
            x, y, w, h, kind = struct.unpack(">4Hi", self._read(12))
            if kind == -223:
                self._resize(w, h)
                whole = False
            elif kind == -308:                  # the same from a server that can also change its size, with its list of screens. x: why, y: whether it failed
                self._read(self._read(4)[0] * 16)
                if y == 0 and (w, h) != self.size:
                    self._resize(w, h)
                    whole = False
                if self.want and self.want != self.size:
                    with self.sending:
                        self.s.sendall(struct.pack(">BxHHBxI4HI", 251, *self.want, 1, 0, 0, 0, *self.want, 0))
                self.want = None                # asked once. If it can't, the VM's helper makes the picture fit
            elif kind == -258:
                self.extended = True            # keys by their place on the keyboard, not by their letter
            elif kind == -314:                  # the pointer, its colours already multiplied by how solid they are
                encoding = struct.unpack(">i", self._read(4))[0]
                data = self._read(w * h * 4)
                if encoding == 0 and w <= 128 and h <= 128:
                    self.shape = self.shape[0] + 2, self._plain(data), x, y, w, h
            elif kind == 0:
                line = self.size[0] * 4
                if x + w > self.size[0] or y + h > self.size[1]:
                    raise OSError("a piece outside the picture")
                if w * 4 == line:
                    self._into(self.view[y * line:(y + h) * line])
                else:
                    for row in range(y, y + h):
                        self._into(self.view[row * line + x * 4:row * line + (x + w) * 4])
            else:
                raise OSError(f"unknown encoding {kind}")
        self.count += 1
        self._ask(whole)

    @staticmethod
    def _plain(data):
        """Red, green, blue, solid as VNC has them, to what the helper draws: blue, green, red, solid, and the colours not multiplied."""
        out = bytearray(len(data))
        for i in range(0, len(data), 4):
            r, g, b, a = data[i:i + 4]
            if a:
                out[i:i + 4] = bytes((min(b * 255 // a, 255), min(g * 255 // a, 255), min(r * 255 // a, 255), a))
        return bytes(out)

    def state(self, _now):
        if self.over:
            raise OSError("What it showed is off now, or its screen was closed.")
        # The other thread replaces the pixels when the size changes. Those that are read now must stay until the next call, or this program would crash
        self.reading = pixels = self.pixels
        w, h = self.size
        return (self.count, w, h, ctypes.addressof(pixels)) if self.count and len(pixels) == w * h * 4 else None

    def pointer(self):
        number, data, hx, hy, w, h = self.shape
        return (number, bool(data), *self.at, hx, hy, w, h), lambda: data

    def send(self, kind, a, b, c):
        """The helper's kind of input, as VNC has it."""
        what, code = kind & 0xffff, kind >> 16
        data = b""
        if what == MOVE_TO:
            self.at = max(0, min(a, self.size[0] - 1)), max(0, min(b, self.size[1] - 1))
            data = self._mouse(self.held)
        elif what == BUTTON:
            for bit in (bit for bit, number in BUTTONS.items() if number == a and bit < 8):
                self.held = self.held | 1 << bit if b else self.held & ~(1 << bit)
            data = self._mouse(self.held)
        elif what == WHEEL:
            for bit, (up, right) in STEPS.items():
                turns = a // up if up and a * up > 0 else b // right if right and b * right > 0 else 0
                data += (self._mouse(self.held | 1 << bit) + self._mouse(self.held)) * min(turns, 10)
        elif what == KEY and self.extended and code:
            scan, extended = SCANCODES.get(code, (code, 0))
            data = struct.pack(">BBHII", 255, 0, int(bool(b)), 0, scan | extended << 7)
        if data:
            with self.sending:
                self.s.sendall(data)

    def screens(self):
        return 0, None

    def times(self):
        return {}                               # a VNC server does not tell

    def _mouse(self, buttons):
        return struct.pack(">BB2H", 5, buttons, *self.at)

    def close(self):
        try:
            self.s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.s.close()
        after, self.after = self.after, None
        if after:
            after()


def resized(connect, size, wait=5):
    """Ask a VM over VNC for a screen of this size, and wait whether it does. It goes on to have that size after this is over. Not from the window's thread. Returns the size that it has then."""
    screen, end = FromVnc(connect, size), time.monotonic() + wait
    try:
        while screen.size != size and not screen.over and time.monotonic() < end:
            time.sleep(0.05)
        return screen.size
    finally:
        screen.close()


# ---- the way to the VM that lends ----

EMPTY = 2                                       # seconds without a first picture until the last one of the loan before goes away
ROUND = 3                                       # seconds between two pictures while two VMs that can't leave each other's picture out show each other
ECHO = 0.25                                     # seconds after a click from another monitor in which a VM's own covered monitors send none on
TURN = 8                                        # seconds that a loan waits for the one before it on the same monitor


F11 = 87                                        # Linux' number of that key


class Loan:
    """One monitor that shows something else."""
    followed = False                            # whether another loan takes over the monitor. Then it isn't given back in between, or the VM's own desktop would flash up
    into = ""                                   # the address of the VM that is shown, when it is one with a helper on this computer
    turns = False                               # whether what is shown comes back to where it began, see Lender.goes_round()
    f11 = None                                  # called when F11 is pressed at that monitor, where it ends full screen like everywhere else. None: the shown screen gets the key
    only_picture = False                        # whether the mouse and keys on this monitor are left alone, see LendPages.lend_now()

    def __init__(self, guest, monitor, source, ended, title="", before=None):
        """before: the loan that had this monitor until now, and may still be ending. title: what is shown where, for the report. source: a function that makes the picture's source. It can take seconds, so it runs in this loan's thread. ended(why): called once, from that thread.
        why is "" when the monitor was given back on purpose, here or in the VM."""
        self.guest, self.monitor, self.ended = guest, monitor, ended
        self.on, self.why, self.source, self.flying = True, "", None, 0
        self.pictures, self.times = 0, Times(title or f"Monitor {monitor + 1} of the VM at {guest.address}")
        self.held, self.taken = set(), set()    # the keys that are down there now, and those of them that the shown VM doesn't know of
        self.sent_at, self.over = collections.deque(), threading.Event()
        threading.Thread(target=self._run, args=(source, before), daemon=True, name="lend").start()

    def stop(self, why=""):
        self.why, self.on = self.why or why, False

    def screens(self):
        """(how many screens the shown VM has to choose from, which one is chosen). (0, None) when there is no choice."""
        return self.source.screens() if isinstance(self.source, FromHelper) else (0, None)

    def pick(self, screen):
        """Show another screen of the same VM. None: the main one."""
        if isinstance(self.source, FromHelper):
            self.source.screen = screen

    def stands_on(self, monitors):
        """Which of its own monitors, from 0, the shown VM has this screen on. None: not known."""
        m = isinstance(self.source, FromHelper) and self.source.memory
        place = m and m.place()
        return next((n for n in range(len(monitors)) if same_place(place, monitors, n)), None) if place else None

    def shown(self, n, drawing):
        """The VM reports that the oldest pictures under way are on the monitor now. drawing: how many microseconds that part took."""
        now = time.monotonic()
        for _ in range(min(n, len(self.sent_at))):
            at, large = self.sent_at.popleft()
            self.times.add("large" if large else "small", now - at)
            if not self.pictures:
                log.info("Lending: %s, and the VM has drawn the first picture", self.times.title)     # only this proves it. Everything before can go well while the monitor stays black
            self.pictures += 1
        self.times.add("draw", drawing / 1e6)
        self.flying = len(self.sent_at)

    flips = None                                # asked for each key that goes down there: whether it is one for the next VM. See Rounds.card_key()

    def flipped(self, a, down, c, code):
        """Whether this key goes to the next VM instead of into the shown one. Windows gives Pause the number that PC keyboards give Num Lock, and tells Num Lock from it by the mark for
        an extended key, which is c."""
        code = code or (119 if a == 0x45 and not c & 1 else LINUX.get(a | (c & 1) << 7, 0))
        if not down:
            self.held.discard(code)
            if code in self.taken:              # the shown VM never saw it go down
                self.taken.discard(code)
                return True
            return False
        if code in self.held:                   # it stays down, and repeats itself
            return code in self.taken
        self.held.add(code)
        if self.flips(code, self.held - {code}):
            self.taken.add(code)
            return True
        return False

    def input(self, kind, a, b, c):
        if self.flips and self.on and not self.only_picture and kind & 0xffff == KEY and self.flipped(a, b, c, kind >> 16):
            return
        if self.f11 and self.on and kind & 0xffff == KEY and (kind >> 16 or LINUX.get(a | (c & 1) << 7, 0)) == F11:
            if b:                               # its release is nobody's business either
                self.f11()
            return
        if self.source and self.on and not self.only_picture:
            if self.into and (lender := self.guest.lender):
                # Two VMs show each other. A click for one lands on the window there that shows the other one, which sends it back here, and so on without an end. The helper lets it through
                # to what is beneath, but not in Linux and not before 2.11.0
                now = time.monotonic()
                if now - lender.fed.get(self.guest.address, -1) < ECHO:
                    return
                lender.fed[self.into] = now
            if kind & 0xffff == KEY:            # Windows names keys by their PC scan code, Linux by its own number. A VM of either kind needs both
                code = kind >> 16 or LINUX.get(a | (c & 1) << 7, 0)
                if not code:
                    return
                a, c = SCANCODES.get(code, (code, 0))
                kind = KEY | code << 16
            try:
                self.source.send(kind, a, b, c)
            except OSError:
                pass                            # the picture has just ended, which the other thread notices

    def _run(self, source, before=None):
        # The last word of the one before is GIVE, which takes the window off the monitor. If it came after this one's TAKE, the VM would show its own desktop from then on, while
        # everything here looks as if the monitor were lent. So that one finishes first. Not for ever, because it can hang in a VM that takes nothing any more
        self.follows = before
        if before:
            before.over.wait(TURN)
        try:
            self.source = source()
            self._send()
        except Exception as e:                  # whatever happened, the monitor goes back to its VM
            log.info("Lending: monitor %d of VM %s ends: %s", self.monitor + 1, self.guest.address, e, exc_info=not isinstance(e, OSError))
            self.why = self.why or str(e)
        self.on = False
        log.info("Lending ended. %s", self.times.text())
        if not self.followed:
            self.guest.say(GIVE, self.monitor)  # before the monitor counts as free, or a new loan could begin in between without knowing of this one
        self.guest.loans.pop(self.monitor, None) if self.guest.loans.get(self.monitor) is self else None
        if self.source:
            self.source.close()
        self.over.set()
        self.ended(self.why)

    def _may_go(self, now):
        """Whether a new picture goes out now. Always, unless it goes round: then each one makes the next one, as fast as both can, and the monitors flicker."""
        if now - self.asked > 0.5:
            self.asked, was = now, self.turns
            self.turns = bool(self.guest.lender) and self.guest.lender.goes_round(self)
            if self.turns and not was:
                log.info("Lending: %s. The picture there shows itself again, so only one goes out every %d seconds", self.times.title, ROUND)
        if self.turns and now - self.went < ROUND:
            return False
        self.went = now
        return True

    asked, went = -9, -9                        # when _may_go() last looked for a circle, and when the last picture went out

    def _send(self):
        """Send what is new, for as long as the loan lasts. At most two pictures are under way: more would only wait in line and arrive late."""
        size, seen, pointer, copy, picked = None, None, None, None, ()
        since = time.monotonic()
        self.packed = b""
        while self.on:
            now, idle = time.monotonic(), True
            state = self.source.state(now)
            if state and self.source.screens()[1:] != picked:       # another screen counts its pictures from anew
                picked, seen = self.source.screens()[1:], None
            if state and state[1:3] != size:
                size = self.times.size = w, h = state[1:3]
                copy, seen = (ctypes.c_char * (w * h * 4))(), None
                self.guest.say(TAKE, self.monitor, w, h)
                pointer = None
            if self.follows and not size and now - since > EMPTY:   # the last picture of the one before is still there, and nothing would tell that it stands still
                self.follows = None
                self.guest.say(GIVE, self.monitor)
            if state and state[0] != seen and self.flying < 2 and self._may_go(now):
                seen, idle = state[0], False
                self.times.newest = [self.times.newest[0] + 1, time.strftime("%T")]
                rows = self._rows(state, copy, pointer is None)
                if rows:
                    done = time.monotonic()
                    for step, seconds in {"send": done - now, **self.source.times()}.items():
                        self.times.add(step, seconds)
                    self.sent_at.append((now, rows * 2 >= h))
                    self.flying = len(self.sent_at)
                    self.guest.say(NOW, self.monitor)
            if size:
                c, pixels = self.source.pointer()
                if not c[0] & 1 and c != pointer:
                    shape = pixels() if pointer is None or c[0] != pointer[0] else b""
                    if len(shape) not in (0, c[6] * c[7] * 4):
                        shape = b""
                    self.guest.say(POINTER, self.monitor, 0, 0, struct.pack("<2I2i4I", *c) + shape)
                    pointer, idle = c, False
            if self.flying and now - self.sent_at[0][0] > SILENT:
                raise OSError("The VM does not show the pictures any more. It may hang.")
            if idle:
                time.sleep(0.002)

    def _rows(self, state, copy, every):
        """Send the rows that differ from what the VM has, and return how many those were. Neighbouring ones go together."""
        _n, w, h, base = state
        line, mine, y, sent = w * 4, ctypes.addressof(copy), 0, 0
        view = memoryview(copy).cast("B")
        while y < h:
            first = y
            while y < h:
                n = min(ROWS, h - y)
                if not every and not same(mine + y * line, base + y * line, n * line):
                    break
                y += n
            if y > first:
                ctypes.memmove(mine + first * line, base + first * line, (y - first) * line)
                self._pixels(first, y - first, view[first * line:y * line], mine + first * line)
                sent += y - first
            y += min(ROWS, h - y)
        return sent

    def _pixels(self, first, rows, pixels, at):
        """Send neighbouring rows, packed if that makes them at least a quarter smaller. at: the address of pixels.

        The simulated Intel card that most Windows VMs have on the private network took 100 ms and more for one whole picture. Packing takes a few."""
        n, small = len(pixels), 0
        if lz4 and self.guest.can & CAN_UNPACK:
            if len(self.packed) < n * 3 // 4:
                self.packed = (ctypes.c_char * (n * 3 // 4))()
            small = lz4(at, self.packed, n, n * 3 // 4)         # 0: it doesn't fit
        if small > 0:
            self.guest.say(PACKED, self.monitor, first, rows, memoryview(self.packed).cast("B")[:small])
        else:
            self.guest.say(ROWS_ARE, self.monitor, first, rows, pixels)
        self.times.bytes[0] += n
        self.times.bytes[1] += small or n


class Guest:
    """A VM whose helper can lend monitors."""
    lender = None                               # the Lender that it belongs to

    def __init__(self, s, address, changed):
        self.s, self.address, self.changed, self.monitors, self.loans, self.turn = s, address, changed, [], {}, threading.Lock()
        self.can, self.icons = 0, queue.Queue()

    def say(self, kind, monitor, a=0, b=0, data=b""):
        """Raises OSError when the VM is gone, except in give-backs, which have no use then."""
        try:
            with self.turn:
                self.s.sendall(struct.pack("<4I", kind | monitor << 8, a, b, len(data)))
                if len(data):
                    self.s.sendall(data)
        except OSError:
            if kind not in (GIVE, BEAT):
                raise

    def icon(self, url, start=False):
        """Put the icon that opens this address into the VM, or take it away when url is "". Waits for the answer, so not for the window's own thread. Returns
        whether it worked."""
        while not self.icons.empty():           # an answer that came too late last time
            self.icons.get_nowait()
        self.say(ICON, 0, int(start), 0, url.encode())
        try:
            return self.icons.get(timeout=8)
        except queue.Empty:
            return False

    def lend(self, monitor, source, ended, title=""):
        """Cover this monitor, from 0, with a picture. What it showed for another loan ends."""
        old = self.loans.pop(monitor, None)
        if old:
            old.followed = True
            old.stop()
        loan = self.loans[monitor] = Loan(self, monitor, source, ended, title, old)
        return loan

    def run(self):
        """Take what the VM says, until the connection ends."""
        while True:
            kind, a, b, size = struct.unpack("<4I", self._read(16))
            kind, monitor = kind & 255, kind >> 8
            loan = self.loans.get(monitor)
            if kind == MONITORS and a <= MOST and size == a * PLACE.size:
                self.can = b
                data, before = self._read(size), [m.name for m in self.monitors]
                self.monitors = [monitor_of(*one) for one in PLACE.iter_unpack(data)]
                if before and [m.name for m in self.monitors] != before:
                    # One was plugged in or out, so the same number can mean another monitor now. Another resolution alone changes no names
                    for loan in list(self.loans.values()):
                        loan.stop("The VM has other monitors now.")
                log.info("Lending monitors: the VM at %s has %s", self.address, "; ".join(f"{m.width} x {m.height} at {m.x}, {m.y}, {m.name}, {m.model or 'no model'} {m.edid or 'no marks'}" for m in self.monitors) or "none")
                self.changed()
            elif kind == SHOWN and not size:
                if loan:
                    loan.shown(a, b)
            elif kind == ICON_IS and not size:
                self.icons.put(a == 1)
            elif kind == CLOCK and not size:
                if loan:
                    loan.times.add("press", a / 1e6)
            elif kind == INPUT and size == 16:
                event = struct.unpack("<Iiii", self._read(16))
                if loan and event[0] & 0xffff in (MOVE_TO, BUTTON, WHEEL, KEY):
                    loan.input(*event)
            elif kind == LEFT and not size:
                if loan:
                    loan.stop()
            else:
                raise ValueError(f"unexpected message {kind} of {size} bytes")

    def _read(self, n):
        return wire.read(self.s, n, OSError("the helper closed"))


class Lender:
    """Answers the helpers. They call, because only the VM knows when somebody is signed in and its monitors can be used."""

    def __init__(self, host, changed=lambda: None, port=PORT):
        """host: this computer's address on the private network. changed: called from any thread when a VM comes, goes or has other monitors."""
        self.host, self.port, self.changed, self.guests, self.closed, self.door = host, port, changed, {}, False, None
        self.trouble = ""                       # why no helper can call now
        self.fed = {}                           # {address of a VM: when a monitor of another VM last sent it the mouse or a key}
        threading.Thread(target=self._wait, daemon=True, name="lend door").start()
        threading.Thread(target=self._beats, daemon=True, name="lend beats").start()

    def _wait(self):
        """The address exists once the first VM with the private network runs."""
        said = ""
        while not self.closed:
            try:
                with socket.create_server((self.host, self.port), backlog=8) as self.door:
                    self.trouble = ""
                    while not self.closed:
                        s, peer = self.door.accept()
                        threading.Thread(target=self._meet, args=(s, peer[0]), daemon=True, name="lend in").start()
            except OSError as e:
                self.trouble = str(e)
                if not self.closed and str(e) != said:
                    said = str(e)
                    log.info("Lending monitors: %s", e)
                time.sleep(1)

    def _meet(self, s, address):
        g = Guest(s, address, self.changed)
        g.lender = self
        try:
            s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
            s.settimeout(5)
            if g._read(8) != HELLO:
                raise ValueError("not the helper")
            s.settimeout(None)
            # Only sending gives up: a VM that hangs must not hold a thread of this program for ever
            s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDTIMEO, struct.pack("ll", SILENT, 0))
            old = self.guests.get(address)
            self.guests[address] = g
            if old:
                old.s.shutdown(socket.SHUT_RDWR)
            log.info("Lending monitors: the VM at %s is ready", address)
            g.say(BEAT, 0)
            g.run()
        except (OSError, ValueError, struct.error) as e:
            log.info("Lending monitors: the VM at %s has gone: %s", address, e)
        finally:
            if self.guests.get(address) is g:
                del self.guests[address]
            for loan in list(g.loans.values()):
                loan.stop("The VM's helper has gone.")
            s.close()
            self.changed()

    def goes_round(self, loan):
        """Whether this picture comes back to the monitor that it is on: a VM's screen is copied with all that lies on it, so the picture of a covered monitor is again that of another VM.
        Two VMs that swap their monitors do this, and so can three. A helper that leaves our windows out of its copies ends every circle."""
        seen, one = set(), loan
        while one and (one.guest.address, one.monitor) not in seen:
            seen.add((one.guest.address, one.monitor))
            shown = self.guests.get(one.into)
            if not shown or shown.can & CAN_HIDE:
                return False
            n = one.stands_on(shown.monitors)
            one = None if n is None else shown.loans.get(n)
        return one is loan

    def covered(self, loan):
        """Whether the screen that this loan shows is itself covered with another picture, which its VM can't leave out. The monitor then shows that picture and not the desktop beneath."""
        shown = self.guests.get(loan.into)
        n = loan.stands_on(shown.monitors) if shown and not shown.can & CAN_HIDE else None
        return n is not None and n in shown.loans

    def _beats(self):
        """The VMs hear from here all the time. When that stops, they take their monitors back by themselves."""
        while not self.closed:
            for g in list(self.guests.values()):
                if g.turn.acquire(blocking=False):      # a picture that is being sent just now is a sign of life, too
                    g.turn.release()
                    g.say(BEAT, 0)
            time.sleep(0.4)

    def close(self):
        """Every monitor goes back to its VM."""
        self.closed = True
        for g in list(self.guests.values()):
            for loan in list(g.loans.values()):
                loan.stop()
            try:
                g.s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        if self.door:
            try:
                self.door.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.door.close()
