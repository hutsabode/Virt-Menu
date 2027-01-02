"""The picture of a VM without shared memory: received over a network that ends inside this computer.

helper/link.c in the VM is the other end. What arrives is laid out like the shared memory, so that the rest of
the program does not need to know the difference. The VM's address is fixed by libvirt, and other VMs cannot
reach this network's VMs. Everything received is checked, because a VM is not trusted.
"""
import ctypes
import errno
import mmap
import os
import queue
import socket
import struct
import threading
import time

from . import wire
from .debug import log
from .picture_memory import (ADAPTER, CURSOR, CURSOR_PIXELS, GUEST, HEADS, IN_HEAD, IN_TAIL, LOG, LOG_SIZE, MAGIC, READING, Memory)

PORT = 47800
SIZE = 128 << 20
HELLO, HEAD = b"VMLINK1\0", b"VMHEAD"            # the first monitor, and a further one with its number after this
STATE, ROWS, SHOW, POINTER, TEXT = 1, 2, 3, 4, 5
BEAT, INPUT, SHOWN = 1, 2, 3


def holder(port, proc="/proc"):
    """(number of the process, how it was started) that waits for connections at this port of this computer, or None when that can't be found out, as with a program of another account."""
    inodes = set()
    try:
        with open(f"{proc}/net/tcp") as f:
            for one in f.read().splitlines()[1:]:
                part = one.split()
                if part[3] == "0A" and int(part[1].rpartition(":")[2], 16) == port:         # 0A: it listens
                    inodes.add(f"socket:[{part[9]}]")
    except (OSError, IndexError, ValueError):
        return None
    for pid in filter(str.isdigit, os.listdir(proc)) if inodes else ():
        try:
            if any(os.readlink(f"{proc}/{pid}/fd/{n}") in inodes for n in os.listdir(f"{proc}/{pid}/fd")):
                with open(f"{proc}/{pid}/cmdline", "rb") as f:
                    return int(pid), f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        except OSError:                         # it has ended meanwhile, or belongs to somebody else
            continue
    return None


_open, _opening = {}, threading.Lock()          # (number, address): the connection that is open for this VM


def shared(number, host="10.213.77.1"):
    """The connection to this VM. The helper calls one port, so Direct Access and VNC use it together. Each of them ends its own part with
    close(itself), and the last one closes the door."""
    with _opening:
        m = _open.get((number, host))
        if m is None:
            m = _open[number, host] = LinkMemory(number, host)
        else:
            m.users += 1
        return m


class LinkMemory(Memory):
    """The first monitor, which also takes keys and the mouse. When the window wants all of them, each further one has a connection of its
    own and stands in "heads"."""

    def __init__(self, number, host="10.213.77.1", first=True):
        """number: the last part of the VM's address, which also makes its port. host: this computer's address on the private network.
        first: this one is the first monitor and answers the door. The others of the same VM are made without, and get their connections from
        it."""
        self.size = SIZE
        self.map = mmap.mmap(-1, SIZE)
        self.base = ctypes.addressof(ctypes.c_char.from_buffer(self.map))
        self.view = memoryview(self.map)
        self.host, self.number, self.beat, self.beat_at = host, number, 0, 0.0
        self.sock, self.users, self.wants = None, 1, set()
        self.closed, self.out, self.shape = False, queue.Queue(1000), (0, 0)
        self.slots_now = self.newest = self.count = 0
        self.building = None
        self.taken = ""                         # why the VM can't reach this window, while another program has its place
        self.every, self.heads, self.turn = False, {}, threading.Lock()
        if first:
            threading.Thread(target=self._serve, daemon=True, name="picture link").start()

    # -- used by the window, like Memory ----------------------------------

    def tick(self):
        now = time.monotonic()
        if self.sock and now - self.beat_at > 0.2:
            self.beat_at = now
            self._say(BEAT)

    def send(self, kind, a=0, b=0, c=0):
        if self.sock:
            self.put(IN_HEAD, self.u32(IN_HEAD) + 1)
            self._say(INPUT, struct.pack("<Iiii", kind, a, b, c))

    def want_all(self, on, who=None):
        """Whether the further monitors may connect. Those that did are closed when nobody wants them any more. who: which view says it."""
        (self.wants.add if on else self.wants.discard)(who)
        self.every = bool(self.wants)
        if not self.every:
            heads, self.heads = self.heads, {}
            for h in heads.values():
                h.close()

    def close(self, who=None):
        """End it from the window's side, once nobody uses it any more. who: which view leaves. The sockets are shut down before they are closed, because only that wakes a thread that waits in one of
        them."""
        with _opening:
            self.users -= 1
            last = self.users <= 0
            if last and _open.get((self.number, self.host)) is self:
                del _open[self.number, self.host]
        self.want_all(False, who)
        if not last:
            return
        self.closed = True
        self.wants.clear()
        self.want_all(False)
        for s in (self.sock, getattr(self, "door", None)):
            if s:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                s.close()
        self.out.put(None) if not self.out.full() else None

    # -- the connection ----------------------------------------------------

    def _say(self, kind, data=b""):
        try:
            self.out.put_nowait(struct.pack("<4I", kind, 0, 0, len(data)) + data)
        except queue.Full:
            pass                                # the VM hangs; it will not miss old mouse moves

    def _serve(self):
        """Wait for the VM, again and again, in a thread of its own. The VM calls, not this computer, because only the VM knows when its helper is
        ready.

        The address may not exist yet: the private network starts with the first VM. The reason is then written to the log once, not every
        second."""
        said = ""
        while not self.closed:
            try:
                with socket.create_server((self.host, PORT + self.number), backlog=HEADS) as self.door:
                    self.taken = ""
                    log.info("Picture link: waiting for the VM on %s port %d", self.host, PORT + self.number)
                    while not self.closed:
                        s, peer = self.door.accept()
                        if self.host.startswith("10.213.") and peer[0] != f"{self.host.rpartition('.')[0]}.{self.number}":
                            log.warning("Picture link: refused a connection from another address")
                            s.close()
                            continue
                        threading.Thread(target=self._meet, args=(s,), daemon=True, name="picture link in").start()
            except OSError as e:
                if not self.closed and str(e) != said:
                    said = str(e)
                    log.warning("Picture link: %s", e)
                    if e.errno == errno.EADDRINUSE:
                        self.taken = self._who()
                time.sleep(1)

    def _who(self):
        """What to tell the person when the place where the VM calls is taken. The VM's helper can send its picture to one program only, so a second virtual-virtman never got any, and said
        that the helper isn't there."""
        found = holder(PORT + self.number)
        log.warning("Picture link: port %d belongs to %s", PORT + self.number, "process %d: %s" % found if found else "a program that can't be found out")
        if found and ("virtmenu" in found[1] or "virtual-virtman" in found[1]):      # started by its old name or by its new one
            return (f"Another virtual-virtman is open on this computer (process {found[0]}), and this VM's picture goes to that one. Only one can have it. "
                    "Close the other one, and the picture comes here by itself.")
        what = f"Another program on this computer (process {found[0]}: {found[1][:80]})" if found else "Another program on this computer"
        return f"{what} has the place where this VM's picture arrives, port {PORT + self.number}. Close it, and the picture comes here by itself."

    def _meet(self, s):
        """Which monitor is this?"""
        try:
            s.settimeout(5)
            hello = bytes(self._read(s, 8))
            s.settimeout(None)
        except OSError:
            s.close()
            return
        number = hello[6] - 48 if hello[:6] == HEAD else 0 if hello == HELLO else -1
        if not 0 <= number < HEADS or self.closed or number and not self.every:
            log.info("Picture link: a connection was not wanted")
            s.close()
            return
        to = self if not number else self.heads.setdefault(number, LinkMemory(self.number, self.host, first=False))
        old = to.sock
        if old:                                 # the helper started again
            try:
                old.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        with to.turn:
            to._talk(s, number)
        if number and not self.every:           # it came while the others were closed
            self.heads.pop(number, None)

    def _talk(self, s, number=0):
        """Take what one monitor sends until the connection ends, whoever ends it. Everything that was waiting to be sent belongs to the connection
        before and is dropped, or old clicks would arrive in the VM."""
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        while not self.out.empty():
            self.out.get_nowait()
        self.shape, self.slots_now = (0, 0), 0
        try:
            log.info("Picture link: the VM is connected, monitor %d", number + 1)
            self.map[0:8] = MAGIC
            self.sock = s
            threading.Thread(target=self._write, args=(s,), daemon=True, name="picture link out").start()
            while not self.closed:
                kind, a, b, size = struct.unpack("<4I", self._read(s, 16))
                self._take(s, kind, a, b, size)
        except (OSError, ValueError, struct.error) as e:
            if not self.closed:
                log.info("Picture link: closed: %s", e)
        finally:
            self.sock = None
            self.out.put(None)
            self.put(GUEST + 16, 0)             # what is shown stays, but nothing new comes
            s.close()

    def _write(self, s):
        """Send what the window puts into the queue. It has a thread of its own, so that a slow VM never makes the window wait."""
        try:
            while (data := self.out.get()) is not None:
                s.sendall(data)
        except OSError:
            pass

    @staticmethod
    def _into(s, view):
        """Read straight into the picture's memory."""
        wire.fill(s, view, OSError("the other end closed"))

    def _read(self, s, n):
        return wire.read(s, n, OSError("the other end closed"))

    def _take(self, s, kind, a, b, size):
        """One message from the VM, written to the places where the shared memory would have it.

        The VM could be under someone else's control, so every size and position is checked before anything is written. A message that does not
        fit ends the connection.

        The picture has up to three places. New rows go to one that is neither the newest nor the one that the window reads now, so that nobody
        ever sees half a picture. Only changed rows are sent, so that place starts as a copy of the newest picture."""
        w, h = self.shape
        if kind == STATE and size == 192:
            d = self._read(s, size)
            beat, session, w, h, _slots, _seq, _latest, method, fault, took = struct.unpack_from("<10I", d)
            if not (w <= 16384 and h <= 16384):
                raise ValueError("impossible size")
            if (w, h) != self.shape:
                self.shape, self.building = (w, h), None
                room = (SIZE - self.frame(w, h, 0)) // self.slot(w, h) if w and h else 0
                self.slots_now, self.count = min(room, 3) if room >= 2 else 0, 0
                self.put(GUEST + 16, 0)
            struct.pack_into("<3I", self.map, GUEST + 4, session, w, h)
            struct.pack_into("<3I", self.map, GUEST + 28, method, fault, took)
            self.map[GUEST + 40:GUEST + 64] = bytes(d[40:64])      # the monitors, where this one is, what the helper can do
            self.map[ADAPTER:ADAPTER + 128] = bytes(d[64:])
            # No places means no picture yet. The window then goes on waiting, although it already knows the size.
            self.put(GUEST + 16, self.slots_now if self.count else 0)
            self.put(GUEST, beat)
        elif kind == ROWS and self.slots_now and a < h and 0 < b <= h - a and size == b * w * 4:
            if self.building is None:
                reading = self.u32(READING) - 1
                self.building = next(i for i in range(self.slots_now) if (i != self.newest or not self.count) and
                                     (i != reading or self.slots_now < 3))
                if self.count:
                    ctypes.memmove(self.base + self.frame(w, h, self.building), self.base + self.frame(w, h, self.newest), w * h * 4)
            at = self.frame(w, h, self.building) + a * w * 4
            self._into(s, self.view[at:at + size])
        elif kind == SHOW and size == 0:
            if self.building is not None:
                self.newest, self.building = self.building, None
                self.count += 1
                self.put(GUEST + 24, self.newest)
                self.put(GUEST + 20, self.count)
                self.put(GUEST + 16, self.slots_now)
            self._say(SHOWN)
        elif kind == POINTER and 32 <= size <= 32 + 128 * 128 * 4:
            d = self._read(s, size)
            seq, visible, x, y, hx, hy, cw, ch = struct.unpack_from("<2I2i4I", d)
            if size > 32 and size == 32 + cw * ch * 4 and cw <= 128 and ch <= 128:
                # An odd number says that the shape is just being written, so that the window does not draw half of it.
                self.put(CURSOR, seq | 1)
                self.map[CURSOR_PIXELS:CURSOR_PIXELS + size - 32] = bytes(d[32:])
                struct.pack_into("<4I", self.map, CURSOR + 16, hx, hy, cw, ch)
                self.put(CURSOR, seq & ~1)
            else:
                struct.pack_into("<2I", self.map, CURSOR + 16, hx, hy)
            struct.pack_into("<I2i", self.map, CURSOR + 4, visible, x, y)
        elif kind == TEXT and 0 < size <= LOG_SIZE:
            total = self.u32(LOG)
            for c in self._read(s, size):
                self.map[LOG + 4 + total % LOG_SIZE] = c
                total += 1
            self.put(LOG, total)
        else:
            raise ValueError(f"unexpected message {kind} of {size} bytes")
        self.put(IN_TAIL, self.u32(IN_HEAD))

