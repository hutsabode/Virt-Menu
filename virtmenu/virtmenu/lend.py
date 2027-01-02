"""A running VM lends one of its own monitors: it shows another VM's screen there, or virtual-virtman, while it keeps running underneath.

A monitor that is plugged into a VM's passed-through graphics card can only be drawn on by that VM. So virtual-virtman, which is in charge, sends the picture into
the VM, and a part of the helper there (helper/show.c) covers the monitor with it. The mouse and the keys that arrive on that monitor come back here and go on
to the VM that is shown. Nothing inside the lending VM is closed or moved, so giving the monitor back only takes the cover away.

    Lender      answers the VMs' helpers on the private network
    Guest       one VM whose helper is there, and its monitors
    Loan        one monitor that is lent: a thread that sends what is new
    FromHelper  a picture that comes from another VM's helper, the shortest way there is
    FromVnc     a picture that comes from any VNC server: QEMU's for a simulated screen, or the hidden screen of a second virtual-virtman
    FromFeed    a picture that comes straight from QEMU, for a VM without a card of its own. It needs no helper and no server, see qemu_screen.py
    FromMesh    a picture that comes from a MeshCentral computer, see lend_mesh.py

A VM is not trusted. It can only call from its own address, which libvirt fixes, everything it says is checked, and its keys only go where a loan leads.
"""
import collections
import ctypes
import queue
import re
import socket
import struct
import sys
import threading
import time

import numpy as np

from . import blit, flow, haste, pieces, qemu_screen, wire
from . import drag as drag_module
from .card_vnc import BUTTONS, LINUX, ROWS, STEPS, Source, same
from .debug import log
from .picture_memory import ADAPTER, BUTTON, CURSOR_PIXELS, KEY, MOVE_TO, WHEEL
from .scancodes import SCANCODES
from .screen_numbers import marks_in, renumbered, steady

PORT = 47800                                    # helper/show.h: 47800 + a VM's number belongs to its picture, and no VM has the number 0
HELLO = b"VMSHOW1\0"
TAKE, ROWS_ARE, NOW, POINTER, GIVE, BEAT, ICON, PACKED, PARTS, PLAY, MOVE, DRESS, DRIVES = 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 19, 20     # to the VM
MONITORS, SHOWN, INPUT, LEFT, CLOCK, ICON_IS, COVERS, ASKED, DRIVES_ARE = 1, 2, 3, 4, 5, 6, 7, 8, 9             # from the VM
CAN_ICON, CAN_UNPACK, CAN_HIDE, CAN_CUT, CAN_MOVE, CAN_PIECES, CAN_CARD, CAN_JPEG, CAN_RFX, CAN_HOLD, CAN_TURN, CAN_WINDOWS, CAN_DRESS, CAN_NAMES, CAN_DRIVES = 1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192, 16384       # what a helper can do besides, see helper/show.h
BY_CARD = 1 << 31                               # in TAKE: the VM's graphics card shall draw. In SHOWN: it did
MOST = 8                                        # monitors of one VM
PLACE = struct.Struct("<4iI108s")
SILENT = 5                                      # seconds without a sign that a picture was shown, after which the VM counts as hanging

try:                                            # makes the pictures smaller on their way
    lz4 = ctypes.CDLL("liblz4.so.1").LZ4_compress_default
    lz4.argtypes, lz4.restype = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int), ctypes.c_int
except (OSError, AttributeError):
    lz4 = None                                  # then they go as they are

Monitor = collections.namedtuple("Monitor", "x y width height main name edid model driver", defaults=("", "", ""))


def marks_of(monitors):
    """What tells one monitor of a VM from another: not its place, its size or how often it turns, because those change while it stays the same one."""
    return [(m.name, m.model, m.edid) for m in monitors]


def turns_of(m):
    """How many turns a second this Monitor of a VM makes. 0: an older helper, or Linux, doesn't say. Its driver is told as "32.0.15 NVIDIA, 60 Hz"."""
    said = re.search(r"(\d+) Hz", m.driver)
    return int(said[1]) if said else 0



def monitor_of(x, y, w, h, main, text):
    """One monitor out of the helper's message. text: its name, ended by a zero, and then what place_marks() in helper/show.h adds: "E=" and "M=", each ended by
    a zero as well. From helper 2.20 on, Windows also says which graphics driver there is, "D=". An older helper sends only the name, and then edid and model stay "". What comes from a VM is never trusted to be readable."""
    name, *marks = (part.decode("utf-8", "replace") for part in text.split(b"\0"))
    clean = lambda t: "".join(c for c in t if c.isprintable()).strip()
    found = {m[0]: clean(m[2:]) for m in marks if m[:2] in ("E=", "M=", "D=")}
    edid = found.get("E", "").lower()
    return Monitor(x, y, w, h, bool(main), clean(name), edid if len(edid) == 16 and set(edid) <= set("0123456789abcdef") else "", found.get("M", ""), found.get("D", ""))


class Times:
    """How long each step takes while a monitor is lent, for the Debug report.

    This computer and the VMs each have a clock of their own, and those differ. So every step is one that begins and ends on the same clock: a way
    from here to a VM is timed there and back. Only the newest times are kept, so this costs next to nothing."""
    STEPS = {"copy": "The shown VM's helper copies its picture (VM's clock)",
             "fetch": "From that helper to virtual-virtman, and its answer (VM's clock)",
             "send": "virtual-virtman finds what changed and sends it (this computer's clock)",
             "small": "From virtual-virtman having a picture until it is drawn, and the answer, when less than half of it changed (this computer's clock)",
             "large": "From virtual-virtman having a picture until it is drawn, and the answer, when half of it or more changed (this computer's clock)",
             "draw": "Drawing alone, in the VM that has the monitor (VM's clock)",
             "press": "From a key or button pressed at that monitor until the picture changed there (VM's clock)"}
    recent = collections.deque(maxlen=12)       # the newest ones of all monitors, for the report

    def __init__(self, title):
        self.title, self.began, self.steps, self.size = title, time.strftime("%F %T"), {k: [0, collections.deque(maxlen=600)] for k in self.STEPS}, None
        self.by_card = False                    # whether the VM's graphics card draws, or its processor
        self.screen = ""                        # what the VM calls the monitor, with its graphics card, and the driver of that card
        self.newest = [0, ""]                   # how many different pictures the shown screen had, and when the last one came. A still screen and one that hangs look the same without it
        self.bytes = [0, 0]                     # of all pictures, and what went to the VM for them
        self.flow = flow.Flow()                 # how many came through, see flow.py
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
        if self.screen:
            out.append(f"  On: {self.screen}")
            if "basic display" in self.screen.lower():
                out.append("  Windows has only its own basic driver for this graphics card there, so the VM's processor does all the drawing. The driver of the card's maker, AMD or NVIDIA, makes that much faster.")
        out.append("  Drawn by the VM's " + ("graphics card" if self.by_card else "processor"))
        for key, name in self.STEPS.items():
            count, times = self.steps[key][0], sorted(1000 * t for t in list(self.steps[key][1]))
            if times:
                out.append(f"  {name}: middle {times[len(times) // 2]:.1f} ms, 95 of 100 within {times[int((len(times) - 1) * 0.95)]:.1f}, longest {times[-1]:.1f} ({count} times)")
        if self.bytes[0]:
            out.append("  Sent to that VM: {1:.1f} MB for {0:.1f} MB of pictures".format(*(n / 1e6 for n in self.bytes)))
        if fluent := self.flow.text():
            out.append(fluent)
        return "\n".join(out)

    @classmethod
    def report(cls):
        return "\n".join(t.text() for t in list(cls.recent)) + "\nWhat the graphics card and the monitor themselves need afterwards is not in these times." if cls.recent else "No monitor was taken from a VM since the program started."


class Packing:
    """Whether the pictures for one monitor go faster packed or as they are. It finds that out by trying, because nobody can tell beforehand.

    Packing a whole full HD picture takes some milliseconds. Behind the simulated Intel card that many Windows VMs have on the private network it saves ten times as many. With
    a VirtIO card the way is so quick that the packing itself is what takes long, above all with films, which hardly become smaller. So now and then a few pictures go the other
    way, and the quicker one stays. Only large pictures count, since the time of a small one says little.

    Pictures begin packed, as they always did. A trial that brought nothing makes the next one wait twice as long, so a slow card is hardly ever bothered with it."""
    FEW, TRIAL = 5, 3                           # how many times have to be known before a trial, and how many the trial itself takes
    GAIN = 0.9                                  # the other way has to be at least this much quicker, or the two would take turns for nothing
    SOON, LATE = 2, 300                         # seconds until the next trial: at first, and at most

    def __init__(self):
        self.on = True                          # how pictures go now
        self.times = collections.deque(maxlen=9)            # the newest ones of this way, in seconds for each row
        self.rival = None                       # during a trial: the middle time of the way that was used before
        self.skip, self.next, self.pause = 0, 0, self.SOON

    def _turn(self):
        self.on = not self.on
        self.times.clear()
        self.skip = 1                           # the first one waits behind a picture that still went the other way

    def heard(self, packed, each, now):
        """A large picture was drawn. packed: how it went. each: how long it took, for each of its rows."""
        if packed != self.on:
            return
        if self.skip:
            self.skip -= 1
            return
        self.times.append(each)
        middle = sorted(self.times)[len(self.times) // 2]
        if self.rival is None:
            if len(self.times) >= self.FEW and now >= self.next:
                self.rival = middle
                self._turn()
        elif len(self.times) >= self.TRIAL or each > 2 * self.rival:        # twice as slow already: no need to see more of it
            if middle < self.GAIN * self.rival:
                self.pause = self.SOON
            else:
                self.pause = min(self.LATE, 2 * self.pause)
                self._turn()
            self.rival, self.next = None, now + self.pause


# ---- where a picture can come from. All of them have the same methods, and one thread uses each ----

class FromHelper:
    """A screen of a VM as its helper sends it. The connection is shared with Direct Access, so both can show it at the same time."""

    def __init__(self, path, size, end, screen=None, numbers=None):
        """path, size, end: see card_vnc.Source. screen: its number from 0. None: the VM's main one, whichever that is. numbers: told in this thread
        which monitor has which number, see LendPages.screens_numbered()."""
        self.source, self.screen, self.memory, self.index = Source(path, size, end), screen, None, 0
        self.known, self.met, self.looked, self.numbers = {}, None, 0.0, numbers or (lambda _marks: None)

    def _same_monitor(self, now):
        """Go on with the same monitor when the VM numbers them anew. Once a second is enough, and the names count when they were the same twice: see picture.SETTLED."""
        if now - self.looked < 1:
            return
        self.looked, before, self.met = now, self.met, marks_in(self.source.screens())
        if self.met != before or not steady(self.met, self.source.main.monitors()[0]) or all(self.known.get(n) == mark for n, mark in self.met.items()):
            return
        moves, self.known = renumbered(self.known, self.met)
        self.screen = moves.get(self.screen, self.screen)
        self.numbers(dict(self.met))

    def state(self, now):
        """(number of the picture, width, height, address of its pixels), or None while there is none."""
        self.source.follow(now)
        self._same_monitor(now)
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
                raise OSError("The helper in the VM doesn't say where its screens stand, so virtual-virtman can't tell them apart.")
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
BACK = 2                                        # seconds for which a VM's monitor may be away, or be another one, before its loan ends, see Guest.look_again()
EVERY = 0.4                                     # seconds between two signs of life. helper/show.h gives every monitor back after 2.5 seconds without one
PROGRAMS = 18                                   # to the VM: every program there gets a window of its own
PROGRAM = struct.Struct("<I4iI80s")            # one of them: id, place, flags, title
MOST_PROGRAMS = 48
FRONT = 17                                      # to the VM as well: which window is in front, see helper/show.h
MOST_PARTS = 64                                 # helper/show.h takes no more in one message
TRAIL = 0.15                                    # seconds after which no picture shows a program at an earlier place any more
ALONE = 0.05                                    # seconds that new parts wait for the picture that belongs to them
FLUENT = 0.025                                  # seconds. Two pictures are under way at once, so a film at 60 pictures a second is fluent up to a little more than this
TURN = 8                                        # seconds that a loan waits for the one before it on the same monitor


F11 = 87                                        # Linux' number of that key


def spans(parts):
    """[(first row, the row after the last)] in which something is to be seen, from the top down and without overlaps, or None for all rows. parts: as Loan._parts() gives them."""
    if not parts or not parts[0]:
        return None
    out = []
    for _x, y, _w, h, _round in sorted(struct.iter_unpack("<4iI", parts[2]), key=lambda p: p[1]):
        if out and y <= out[-1][1]:
            out[-1][1] = max(out[-1][1], y + h)
        else:
            out.append([y, y + h])
    return [tuple(s) for s in out]

# Seconds between two looks for something new. A monitor that stays a part of the desktop without a program shows nothing new for hours. Looking 500 times a second there took a tenth of a processor
# thread for each monitor, so after CALM seconds without anything it is less often. A new picture ends the wait at once. Only the first move of the mouse can come LOOK_CALM later
LOOK, CALM, LOOK_CALM = 0.002, 1, 0.012


class Loan:
    """One monitor that shows something else."""
    followed = False                            # whether another loan takes over the monitor. Then it isn't given back in between, or the VM's own desktop would flash up
    into = ""                                   # the address of the VM that is shown, when it is one with a helper on this computer
    turns = False                               # whether what is shown comes back to where it began, see Lender.goes_round()
    f11 = None                                  # called when F11 is pressed at that monitor, where it ends full screen like everywhere else. None: the shown screen gets the key
    shows = ""                                  # which of the three ways it goes for Move Programs, in words for the reports
    only_picture = False                        # whether the mouse and keys on this monitor are left alone, see LendPages.lend_now()

    def __init__(self, guest, monitor, source, ended, title="", before=None):
        """before: the loan that had this monitor until now, and may still be ending. title: what is shown where, for the report. source: a function that makes the picture's source. It can take seconds, so it runs in this loan's thread. ended(why): called once, from that thread.
        why is "" when the monitor was given back on purpose, here or in the VM."""
        self.guest, self.monitor, self.ended = guest, monitor, ended
        self.on, self.why, self.source, self.flying = True, "", None, 0
        # Which monitor of the VM it is, all that the VM had then, and since when that one isn't under its number any more, see Guest.look_again()
        self.among = marks_of(guest.monitors)
        self.mark, self.away = self.among[monitor] if monitor < len(self.among) else None, 0.0
        self.pictures, self.times = 0, Times(title or f"Monitor {monitor + 1} of the VM at {guest.address}")
        if monitor < len(guest.monitors):
            m = guest.monitors[monitor]
            self.times.screen = ", ".join(filter(None, (m.name, m.driver and f"driver {m.driver}")))
        self.held, self.taken = set(), set()    # the keys that are down there now, and those of them that the shown VM doesn't know of
        self.sent_at, self.over = collections.deque(), threading.Event()        # sent_at: (when, how many rows, whether that is half of the picture or more, whether packed, whether it was large and exact)
        self.packing = Packing()
        self.exact_times = collections.deque(maxlen=5)          # how long the newest large pictures took that went with their exact pixels, see _slow()
        threading.Thread(target=self._run, args=(source, before), daemon=True, name="lend").start()

    # moved: called with the new number when the monitor gets another one in the VM, from any thread. None: whoever began this loan can't go along, and it ends then
    # goes: that number, until the loan's own thread has told the helper
    moved = goes = None

    def _renumber(self):
        """Go on under the new number. The caller sends everything anew after that, because the helper keeps it by number."""
        old, self.monitor, self.goes = self.monitor, self.goes, None
        if not self.guest.loans.get(old):       # otherwise that loan takes it over in a moment, or has already
            self.guest.say(GIVE, old)
        self.sent_at.clear()                    # their answers come for the old number, and nobody hears them there
        self.flying = 0

    by_hand = False                             # whether the person gave exactly this monitor back

    def give_back(self):
        self.by_hand = True
        self.stop()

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

    def shown(self, n, drawing, waited=0):
        """The VM reports that the oldest pictures under way are on the monitor now. drawing: how many microseconds that part took. waited: how many the picture was held back there to be shown
        evenly. That is no slowness, so it doesn't count as such, or a fast connection would seem slow and films lose their exact pixels."""
        self.times.by_card, n = bool(n & BY_CARD), n & ~BY_CARD
        now = time.monotonic() - min(waited, 1000000) / 1e6
        self.times.flow.appeared(time.monotonic())
        for _ in range(min(n, len(self.sent_at))):
            at, rows, large, packed, exact = self.sent_at.popleft()
            took = max(now - at, drawing / 1e6)         # of several pictures only the first one has waited so long. The others came later
            self.times.add("large" if large else "small", took)
            self.times.flow.shown(took)
            if exact:
                self.exact_times.append(took)
            if large and packed is not None:
                self.packing.heard(packed, took / rows, now)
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
            haste.hurry("sending pictures to VMs")
            self._send()
        except Exception as e:                  # whatever happened, the monitor goes back to its VM
            log.info("Lending: monitor %d of VM %s ends: %s", self.monitor + 1, self.guest.address, e, exc_info=not isinstance(e, OSError))
            self.why = self.why or str(e)
        self.on = False
        if self.goes is not None:
            self._renumber()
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

    busy_at = 0.0                               # when there was last something to do, by time.monotonic()

    def play(self, kind, a, b):
        """The mouse and the keys of this computer, for the VM's own desktop: what is beside the programs that this loan shows there. a, b: as desk_more.Extra gets them from GNOME."""
        c, self.busy_at = 0, time.monotonic()
        if kind == KEY:                         # Windows wants the PC scan code, Linux its own number
            kind, (a, c) = KEY | a << 16, SCANCODES.get(a, (a, 0))
        if self.on and self.guest.can & CAN_CUT:
            try:
                self.guest.say(PLAY, self.monitor, 0, 0, struct.pack("<Iiii", kind, a, b, c))
            except OSError:
                pass                            # the VM has gone, which the other thread notices

    def _parts(self):
        """What the VM's helper shall cover, as the arguments of PARTS: (0, whose pointer, b"") for the whole monitor, or (1, whose pointer, all parts). None: this helper doesn't know that.
        whose pointer: 1 when this computer's own mouse can be on it as well as the VM's. The helper then shows the one that moved last."""
        if not self.guest.can & CAN_CUT:
            return None
        parts = self.source.parts() if hasattr(self.source, "parts") else None
        both = int(hasattr(self.source, "played"))
        if self.dragging == drag_module.FRAME:
            parts = self.drag.outline(parts)
        return (0, both, b"") if parts is None else (1, both, b"".join(struct.pack("<4iI", *p) for p in parts[:MOST_PARTS]))

    def _programs(self, fronts, them=None):
        """Which programs get a window of their own in the VM, as the arguments of PROGRAMS, or None when the VM's helper can't do that or the person doesn't want it."""
        if not self.guest.can & CAN_WINDOWS or not hasattr(self.source, "programs"):
            return None
        them = self.source.programs() if them is None else them
        if them is None:
            return None
        return fronts, 1, b"".join(PROGRAM.pack(n, *at, flags, title.encode()[:79].decode("utf-8", "ignore").encode()) for n, at, flags, title in them[-MOST_PROGRAMS:])

    def _dress(self):
        """Say to which program each window belongs and how its icon looks, once for each window, so that the VM's taskbar has a button for each program. See app_icons.py."""
        lender, them = self.guest.lender, self.source.programs()
        if not self.guest.can & CAN_DRESS or not lender or not them:
            return
        for number, dress in lender.dress(them).items():
            if self.guest.dressed.get(number) != dress.number:          # the VM's other monitors use the same list, because a window can go from one to the other
                self.guest.dressed[number] = dress.number
                name = dress.name if self.guest.can & CAN_NAMES else dress.key      # a Linux desktop shows it to people
                self.guest.say(DRESS, 0, number, len(dress.pictures), name.encode()[:63].decode("utf-8", "ignore").encode().ljust(64, b"\0") + b"".join(struct.pack("<I", size) + data for size, data in dress.pictures))

    drag = None                                 # the drag.Drag for the monitor's present size
    dragging = drag_module.LIVE                 # how the window that is being dragged now is treated. LIVE also when there is none
    owed = False                                # whether exact pixels have to follow a film, see pieces.Pieces.settle()
    asked, went = -9, -9                        # when _may_go() last looked for a circle, and when the last picture went out

    def _send(self):
        """Send what is new, for as long as the loan lasts. At most two pictures are under way: more would only wait in line and arrive late."""
        size, seen, pointer, copy, picked, by_card = None, None, None, None, (), 0
        since = time.monotonic()
        asked, fronts = None, [0]               # which programs the VM knows, and how often one of them was chosen here
        turned = False                          # whether the VM knows that the window that was clicked last is in front
        told, news = None, 0.0                  # which parts the VM knows, and since when there are others
        if hasattr(self.source, "played"):
            self.source.played = self.play
        if hasattr(self.source, "to_front"):
            def to_front():
                if asked:                       # with a window for each program, the next message says it
                    fronts[0] += 1
                elif turned:
                    self.guest.say(FRONT, self.monitor, 1, 1)
            self.source.to_front = to_front
        self.packed = b""
        while self.on:
            now, idle = time.monotonic(), True
            if self.goes is not None:           # as at the beginning. Only the source goes on: for Move Programs it is the monitor of this computer's desktop, with all windows on it
                self._renumber()
                size = seen = pointer = asked = told = None
                turned, news = False, 0.0
            state = self.source.state(now)
            if state:
                self.times.flow.made(state[0])
            if state and self.source.screens()[1:] != picked:       # another screen counts its pictures from anew
                picked, seen = self.source.screens()[1:], None
            if state and state[1:3] != size:
                size = self.times.size = w, h = state[1:3]
                copy, seen = (ctypes.c_char * (w * h * 4))(), None
                self.have = np.frombuffer(copy, np.uint32).reshape(h, w)                # the same memory, for pieces.py
                self.pieces = pieces.Pieces(w, h, lambda kind, a, b, data: self.guest.say(kind, self.monitor, a, b, data), self._packed, self._slow, self._small)
                self.drag, self.dragging = drag_module.Drag(w, h), drag_module.LIVE
                whole = None                    # what the log knows, see below
                self.was = []                   # the places of the windows in the picture before
                ctypes.memset(copy, 1, w * h * 4)       # no picture has such pixels, so every row differs until the VM has it
                if parts := self._parts():      # before the window opens, or it would cover the whole monitor for a moment
                    self.guest.say(PARTS, self.monitor, *parts)
                    told = parts
                if asked := self._programs(fronts[0]):
                    self.guest.say(PROGRAMS, self.monitor, *asked)
                by_card = self._by_card()
                self.guest.say(TAKE, self.monitor, w | by_card, h)
                pointer = None
            if size and by_card != self._by_card():      # the person has changed the choice. The same size again changes nothing else
                by_card = self._by_card()
                self.guest.say(TAKE, self.monitor, size[0] | by_card, size[1])
            if self.follows and not size and now - since > EMPTY:   # the last picture of the one before is still there, and nothing would tell that it stands still
                self.follows = None
                self.guest.say(GIVE, self.monitor)
                turned, asked = False, None     # the helper forgets it with the picture
            if size:
                self._follow(now)
            if size and self.guest.can & CAN_TURN and hasattr(self.source, "turns_front") and turned != self.source.turns_front():
                turned = not turned
                self.guest.say(FRONT, self.monitor, 0, int(turned))
            parts = self._parts() if size else None
            programs = self._programs(fronts[0]) if size else None
            if programs:
                self._dress()
            if size and hasattr(self.source, "parts") and (state_now := (not parts or not parts[0], programs is not None)) != whole:
                whole = state_now               # for the Debug report: which of the three ways this monitor goes, since when
                self.shows = "this computer's whole desktop there" if whole[0] else "a window for each program" if whole[1] else "the programs as one picture"
                log.info("Lending: monitor %d of %s shows %s", self.monitor + 1, self.guest.address, self.shows)
            news = 0.0 if (parts == told or programs) and programs == asked else news or now
            # Parts also go without a new picture: a window can come to where the same colours have been, or its picture was here before the word of its place
            late = news and now - news > ALONE
            rests = bool(size) and self.pieces.settle(self.have, now)      # a film stands still: its exact pixels follow, also without a new picture
            self.owed = self.owed or rests
            if state and (state[0] != seen or late or self.owed) and self.flying < (3 if self.held_back else 2) and self._may_go(now):
                old_one, seen, idle = state[0] == seen, state[0], False
                self.times.newest = [self.times.newest[0] + 1, time.strftime("%T")]
                # None: there is nothing to choose, because this computer can't pack or the helper can't unpack
                packed = self.packing.on if lz4 and self.guest.can & CAN_UNPACK else None
                if programs:                    # the list, the parts and the picture have to say the same
                    moved, them = self._in_picture(state, copy, late and old_one, now)
                    programs = self._programs(fronts[0], them)
                    if parts[0]:
                        there = [(shown, f & 1) for _i, at, f, _t in them if not f & 4 and (shown := drag_module.shown(at, w, h))]
                        parts = 1, parts[1], b"".join(struct.pack("<4iI", *at, r) for at, r in there[-MOST_PARTS:])
                else:
                    self.shown_list = None
                    moved = self._keep(state, copy) if self.dragging == drag_module.STILL else False if self.dragging else self._move(state, copy, parts) if self.guest.can & CAN_MOVE else False
                self.owed, went = False, self.times.bytes[1]
                if self.guest.can & CAN_PIECES:
                    rows, packed = self._pieces(state, parts, packed, now)
                else:
                    rows = self._rows(state, copy, packed, spans(parts))
                if not (rows or late or moved):
                    self.times.flow.same()
                else:
                    done = time.monotonic()
                    self.times.flow.sent(self.times.bytes[1] - went, self.pieces.as_film)
                    for step, seconds in {"send": done - now, **self.source.times()}.items():
                        self.times.add(step, seconds)
                    self.sent_at.append((now, rows, rows * 2 >= h, packed, self.pieces.whole >= pieces.LARGE and not self.pieces.as_film))
                    self.flying = len(self.sent_at)
                    if news:                    # together with the picture that belongs to them
                        if programs != asked:
                            self.guest.say(PROGRAMS, self.monitor, *programs or (0, 0, b""))
                            asked = programs
                        self.guest.say(PARTS, self.monitor, *parts)
                        told, news = parts, 0.0
                    self.guest.say(NOW, self.monitor, self._stamp(now, moved))
            if size:
                c, pixels = self.source.pointer()
                if not c[0] & 1 and c != pointer:
                    shape = pixels() if pointer is None or c[0] != pointer[0] else b""
                    if len(shape) not in (0, c[6] * c[7] * 4):
                        shape = b""
                    self.guest.say(POINTER, self.monitor, 0, 0, struct.pack("<2I2i4I", *c) + shape)
                    pointer, idle = c, False
            try:                                # the thread that hears the VM can take the last one out at any moment, also right after flying was read
                oldest = self.sent_at[0][0]
            except IndexError:
                oldest = now
            if now - oldest > SILENT:
                raise OSError("The VM does not show the pictures any more. It may hang.")
            if not idle:
                self.busy_at = now
            else:                               # a picture that comes wakes this up at once, where the source can do that
                self.source.rest(LOOK if now - self.busy_at < CALM else LOOK_CALM) if hasattr(self.source, "rest") else time.sleep(LOOK)

    def _follow(self, now):
        """Whether a window is dragged now, and what is to be seen of it."""
        way = self.guest.lender.drag() if self.guest.lender and self.guest.can & CAN_MOVE and self.guest.can & CAN_PIECES else drag_module.LIVE
        d, before, went = self.drag, self.dragging, self.drag.on
        parts = self.source.parts() if hasattr(self.source, "parts") else None
        over = d.follow(getattr(self.source, "dragged", None), [p[:4] for p in parts or ()], now)
        if went and d.on:                       # a choice made in the middle of a drag counts from the next one on
            return
        if self.guest.can & CAN_WINDOWS and hasattr(self.source, "programs") and self.source.programs() is not None:
            way = drag_module.LIVE              # Windows keeps what is in the window, and only what changes in it is sent. See _in_picture()
        self.dragging = way if d.on else drag_module.LIVE
        if over and before:
            self.owed, d.held = True, []        # what was held back goes now, also when no new picture comes
            self.was = []                       # and nothing is moved by guessing on the way there

    def _keep(self, state, copy):
        """Have the VM move the dragged window as it was, whatever it looks like by now. Returns whether it moved."""
        m = self.drag.move(getattr(self.source, "made_at", 0) or 0)
        if m:
            self.guest.say(MOVE, self.monitor, 0, 0, blit.packed(m))
            blit.apply(m, ctypes.addressof(copy), state[1] * 4)
            self.pieces.moved(m)
        return bool(m)

    left = ()                                   # the places that a moved window has just left, as rectangles
    there = None                                # and where it is now, as (x, y, width, height), until the picture has been sent
    lists, shown_list = (), None                # what GNOME said about the programs' places in the last moments: [(when, programs)], and the list that belongs to the picture that the VM has

    def _in_picture(self, state, copy, late, now):
        """With a window for each program: (whether one was moved, the list of programs that belongs to this picture). GNOME says where a window is a moment before the picture shows it there. So about
        half of the pictures of a drag had the window at its last place, and nearly all of it was sent again, twice. Here some rows of the picture tell which of the last places it is."""
        newest = self.source.programs() or []
        if not self.lists or self.lists[-1][1] != newest:
            self.lists = [*(one for one in self.lists if now - one[0] < TRAIL), (now, newest)]
        _n, w, h, base = state
        was, best = self.shown_list, (0, None, newest)
        self.shown_list = newest
        if was is None or late:                 # nothing new came to be seen for a while, so what GNOME said last is right
            return False, newest
        have, new = memoryview(copy).cast("B"), memoryview((ctypes.c_char * (w * h * 4)).from_address(base)).cast("B")
        for _when, one in (*reversed(self.lists), (0, was)):
            m = blit.went(was, one, w, h)
            if m is False:
                return False, newest
            if m is None:                       # it stands where it was. That only says something when a later list has it elsewhere
                if one is newest or blit.went(was, newest, w, h) is None:
                    return False, newest
                m = blit.went(newest, was, w, h)
                m = m and m._replace(x=m.to_x, y=m.to_y)
            if m:
                same, of = blit.alike(m, have, new, w, h)
                if same > best[0]:
                    best = same, m if 2 * same > of else None, one
        _same, m, self.shown_list = best
        if not m or (m.x, m.y) == (m.to_x, m.to_y):
            return False, self.shown_list
        m = m._replace(fill=int.from_bytes(new[(m.y * w + m.x) * 4:(m.y * w + m.x) * 4 + 4], "little") & 0xff000000)      # see _move()
        self.guest.say(MOVE, self.monitor, 0, 0, blit.packed(m))
        blit.apply(m, ctypes.addressof(copy), w * 4)
        self.pieces.moved(m)
        # What it leaves is a strip at one side and one above or below. Looked at together with everything else there, both would go as one piece that reaches over nearly the whole window
        self.left = [(x, y, xx - x, yy - y) for x, y, xx, yy in pieces.without((m.x, m.y, m.x + m.w, m.y + m.h), [(m.to_x, m.to_y, m.w, m.h)])]
        self.there = m.to_x, m.to_y, m.w, m.h
        return True, self.shown_list

    def _move(self, state, copy, parts):
        """Have the VM move a window that is being dragged, see blit.py. Returns whether there was one."""
        now = [p[:4] for p in struct.iter_unpack("<4iI", parts[2])] if parts and parts[0] else []
        was, self.was = self.was, now
        m = blit.dragged(was, now) if was else None
        if not m:
            return False
        _n, w, h, base = state
        have, new = memoryview(copy).cast("B"), memoryview((ctypes.c_char * (w * h * 4)).from_address(base)).cast("B")
        if not blit.fits(m, have, new, w, h):
            return False
        # Black has a fourth byte that no monitor shows, but it counts when rows are compared
        m = m._replace(fill=int.from_bytes(new[(m.y * w + m.x) * 4:(m.y * w + m.x) * 4 + 4], "little") & 0xff000000)
        self.guest.say(MOVE, self.monitor, 0, 0, blit.packed(m))
        blit.apply(m, ctypes.addressof(copy), w * 4)
        self.pieces.moved(m)
        return True

    held_back = False                           # whether the last picture went with a time

    def _stamp(self, now, moved):
        """For NOW: when this picture was made, in microseconds of 32 bits, or 0 for "show it at once". Pictures of a film are made at even distances, but they take unevenly long to the VM.
        With this time the helper can show them as evenly as they were made. It waits a little for that, so it is only for films: a window that follows the mouse must not be late. A third picture
        may be under way then, or one that waits its turn there would keep a film of 60 pictures a second from being sent."""
        self.held_back = not moved and bool(self.guest.can & CAN_HOLD) and self.pieces.steady >= pieces.EVEN
        return (int((getattr(self.source, "made_at", 0) or now) * 1e6) & 0xffffffff or 1) if self.held_back else 0

    def _by_card(self):
        """The mark for TAKE when the VM's graphics card shall draw, or 0."""
        return BY_CARD if self.guest.can & CAN_CARD and self.guest.lender and self.guest.lender.by_card() else 0

    def _way(self):
        """How the person wants pictures to go, see Lender.way."""
        return self.guest.lender.way() if self.guest.lender else ""

    def _small(self):
        """The form in which films go: "jpeg" as with MeshCentral, "rfx" as with Remote Desktop, or "". By itself JPEG, and only when exact pictures take too long: those are sharper,
        and with a fast network card they are on the screen sooner and need less of the processors."""
        way, can = self._way(), self.guest.can
        if way == "rdp" and can & CAN_RFX:
            return "rfx"
        return "jpeg" if can & CAN_JPEG and (way == "mesh" or way == "" and self._late()) else ""

    def _slow(self):
        """Whether a film goes in the colours of films. That is for helpers before 2.20, and for computers without libjpeg-turbo."""
        return self._way() != "vnc" and self._late()

    def _late(self):
        """Whether large pictures take so long to this VM that a film would skip. Otherwise it goes exactly, because undoing the colours of films costs the VM time, too."""
        times = sorted(self.exact_times)
        return bool(times) and times[len(times) // 2] > FLUENT

    def _packed(self, at, size, trial=False):
        """The packed form of these bytes, or None when packing is off or doesn't make them a quarter smaller. trial: pack them in any case, to see what they are like."""
        if not lz4 or not self.guest.can & CAN_UNPACK or not (trial or self.packing.on):
            return None
        if len(self.packed) < size * 3 // 4:
            self.packed = (ctypes.c_char * (size * 3 // 4))()
        small = lz4(at, self.packed, size, size * 3 // 4)       # 0: it doesn't fit
        return memoryview(self.packed).cast("B")[:small] if small > 0 else None

    def _pieces(self, state, parts, packed, now):
        """What _rows() does, for a helper that takes parts of rows and films, see pieces.py. Returns (how many rows, whether they went packed, or None when that says nothing)."""
        _n, w, h, base = state
        new = np.ctypeslib.as_array(ctypes.cast(base, ctypes.POINTER(ctypes.c_uint32)), (h, w))
        p = self.pieces
        d, frame = self.drag, self.dragging == drag_module.FRAME
        if frame:
            d.cover()
        held, drawn = d.held if self.dragging else (), bool(d.drawn)
        p.sent = p.whole = 0
        d.wipe(lambda picture, rects: p.put(picture, self.have, rects, now))         # the frame of the picture before, also after the last one
        sent, whole = p.sent, p.whole
        rows = 0
        for strip in self.left:
            rows += p.send(new, self.have, [strip], now, held)
            sent, whole = sent + p.sent, whole + p.whole
        where = [q[:4] for q in struct.iter_unpack("<4iI", parts[2])] if parts and parts[0] else None
        if self.there:
            # Its shadow moved along over the windows beneath, all around it. One piece around that would be as large as the window, so what is on each side of it is looked at by itself
            beside = [r for x, y, pw, ph in where or [(0, 0, w, h)] for r in pieces.without((x, y, x + pw, y + ph), [self.there])]
            where = [*((x, y, xx - x, yy - y) for x, y, xx, yy in beside), self.there]
        self.left, self.there = (), None
        rows += p.send(new, self.have, where, now, held)
        if frame:
            d.draw(self.have, lambda picture, rects: p.put(picture, self.have, rects, now))
        p.sent, p.whole = p.sent + sent, p.whole + whole
        rows += drawn or frame                  # nothing else may have changed, but this has to be shown, too
        self.times.bytes[0] += p.whole
        self.times.bytes[1] += p.sent
        return rows, None if p.as_film else packed

    def _rows(self, state, copy, packed, where=None):
        """Send the rows that differ from what the VM has, and return how many those were. Neighbouring ones go together. packed: whether to pack them. where: see spans(). What lies outside of
        them is neither compared nor sent. copy still has what the VM has there, so it is found when a window comes to it."""
        _n, w, h, base = state
        line, mine, sent = w * 4, ctypes.addressof(copy), 0
        view = memoryview(copy).cast("B")
        for y, end in [(0, h)] if where is None else where:
            end = min(end, h)
            while y < end:
                first = y
                while y < end:
                    n = min(ROWS, end - y)
                    if not same(mine + y * line, base + y * line, n * line):
                        break
                    y += n
                if y > first:
                    ctypes.memmove(mine + first * line, base + first * line, (y - first) * line)
                    self._pixels(first, y - first, view[first * line:y * line], mine + first * line, packed)
                    sent += y - first
                y += min(ROWS, max(0, end - y))
        return sent

    def _pixels(self, first, rows, pixels, at, packed):
        """Send neighbouring rows. packed: whether to pack them, see Packing. Even then they go as they are, unless that makes them at least a quarter smaller. at: the address of
        pixels.

        The simulated Intel card that most Windows VMs have on the private network took 100 ms and more for one whole picture. Packing takes a few."""
        n, small = len(pixels), 0
        if packed:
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
        self.dressed = {}                       # {GNOME's number of a window: number of the app_icons.Dress that the VM has for it}
        self.can, self.icons = 0, queue.Queue()
        self.looking = threading.Lock()         # see look_again()
        self.drives, self.drives_wish, self.drives_told = None, 0, None      # what its helper said about the files there, the number of our last wish, and what it was, see far_drives.py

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

    def look_again(self):
        """Keep each loan with its own monitor. Called when the VM has told others, and with each sign of life.

        Until 1.124.2.10, every change ended all loans of the VM. When the screen of a VM is opened, its helper takes the simulated monitor off the VM's desktop, or the VM's monitors change places. So each
        look at a VM took its real monitors off this computer's desktop and put them back up to eight seconds later. GNOME arranged all its monitors anew both times, and every window there jumped.
        Now a loan goes along when its monitor gets another number. It ends only when that one is gone. While Windows arranges its monitors, they can be away for a moment, so that has to last for BACK.
        Where the monitor stands needs no word to the helper: it covers whatever has the number, and looks for itself where that is."""
        with self.looking:                      # two threads come here
            marks, now, goes = marks_of(self.monitors), time.monotonic(), {}
            for n, loan in list(self.loans.items()):
                if not loan.mark:               # it began before the VM had told of this monitor
                    loan.mark, loan.among = (marks[n], marks) if n < len(marks) else (None, [])
                    continue
                many = marks.count(loan.mark), loan.among.count(loan.mark)
                # Two monitors without any marks look the same. When one of them goes, nobody can say which one is left
                if marks[n:n + 1] == [loan.mark] and many[0] == many[1]:
                    loan.among, loan.away = marks, 0.0
                elif loan.moved and many == (1, 1):
                    goes[n] = marks.index(loan.mark), loan
                elif not loan.away:
                    loan.away = now
                elif now - loan.away > BACK:
                    loan.stop("The VM has other monitors now.")
            for n, (to, loan) in list(goes.items()):
                other = self.loans.get(to)
                if other and to not in goes:    # its own monitor is gone. Its last word would take ours off as well, so it has to end first. The next sign of life comes soon
                    other.stop("The VM has other monitors now.")
                    del goes[n]
            for n in goes:
                del self.loans[n]
            for to, loan in goes.values():
                self.loans[to], loan.among, loan.away, loan.goes = loan, marks, 0.0, to
                log.info("Lending: the monitor at %s that had number %d is number %d now. It goes on showing the same", self.address, loan.monitor + 1, to + 1)
                loan.moved(to)

    def run(self):
        """Take what the VM says, until the connection ends."""
        haste.hurry("hearing what VMs have shown")      # the next picture waits for this word
        while True:
            kind, a, b, size = struct.unpack("<4I", self._read(16))
            kind, monitor = kind & 255, kind >> 8
            loan = self.loans.get(monitor)
            if kind == MONITORS and a <= MOST and size == a * PLACE.size:
                self.can = b
                data, before = self._read(size), marks_of(self.monitors)
                self.monitors = [monitor_of(*one) for one in PLACE.iter_unpack(data)]
                if before and marks_of(self.monitors) != before:
                    self.look_again()
                log.info("Lending monitors: the VM at %s has %s", self.address, "; ".join(f"{m.width} x {m.height} at {m.x}, {m.y}, {m.name}, {m.model or 'no model'} {m.edid or 'no marks'}, driver {m.driver or 'not told'}" for m in self.monitors) or "none")
                self.changed()
            elif kind == SHOWN and size in (0, 12):
                waited, late, turns = struct.unpack("<3I", self._read(12)) if size else (0, 0, 0)
                if loan:
                    loan.shown(a, b, waited)
                    if size:
                        loan.times.flow.held(a & ~BY_CARD, late, turns)
            elif kind == ICON_IS and not size:
                self.icons.put(a == 1)
            elif kind == COVERS and size <= MOST_PARTS * 16 and not size % 16:
                places = list(struct.iter_unpack("<4i", self._read(size))) if size else []
                if loan and hasattr(loan.source, "covered"):
                    loan.source.covered(a == 1, places)
            elif kind == ASKED and size in (0, 16):
                place = struct.unpack("<4i", self._read(16)) if size else None
                if loan and hasattr(loan.source, "asked"):
                    loan.source.asked(a, b, place)
            elif kind == DRIVES_ARE and not size:
                self.drives = a, b
                self.changed()
            elif kind == CLOCK and not size:
                if loan:
                    loan.times.add("press", a / 1e6)
            elif kind == INPUT and size == 16:
                event = struct.unpack("<Iiii", self._read(16))
                if loan and event[0] & 0xffff in (MOVE_TO, BUTTON, WHEEL, KEY):
                    loan.input(*event)
            elif kind == LEFT and not size:
                if loan:
                    loan.give_back()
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
        # Python lets its threads take turns every 5 ms. Sending one picture needs many turns, so while the window was busy, a film fell from 22 to 16 pictures a second
        sys.setswitchinterval(0.0005)
        self.way = lambda: ""                   # how pictures go to the VMs' monitors: "" as it seems best, "mesh" films as JPEG pictures, "rdp" films as RemoteFX, "vnc" always exactly. Set in the same way as the next one
        self.drag = lambda: drag_module.LIVE           # what is seen of a window that is dragged, see drag.py. Set in the same way
        self.dress = lambda _them: {}           # which program each window belongs to, see app_icons.Icons.of(). Set in the same way
        self.by_card = lambda: False            # whether the VMs' graphics cards shall draw what is shown on their monitors. The window sets it, because it is a setting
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
            if s.family == socket.AF_INET:      # a MeshCentral computer comes through far.Carry, and that is no network socket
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
                g.look_again()
                if g.turn.acquire(blocking=False):      # a picture that is being sent just now is a sign of life, too
                    g.turn.release()
                    g.say(BEAT, 0)
            time.sleep(EVERY)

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
