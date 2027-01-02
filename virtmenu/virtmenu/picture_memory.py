"""The memory that a VM shares with this program for its picture. helper/picture.h describes it."""
import ctypes
import mmap
import os
import re
import struct
import threading

MAGIC, HOST_MAGIC = b"VMPIC01\0", b"VMHOST1\0"
GUEST, ADAPTER, HOST, IN_TAIL, CURSOR = 64, 128, 256, 320, 384
CURSOR_PIXELS, INPUT, INPUTS, LOG, LOG_SIZE, FRAMES = 0x1000, 0x11000, 512, 0x14000, 0x8000, 0x20000
HOST_BEAT, READING, IN_HEAD = HOST + 8, HOST + 12, HOST + 16
SPLIT, HEADS, CAN_ALL, CAN_MAIN, CAN_ONLY, CAN_PLACE = 512, 8, 1, 2, 4, 8
MOVE_TO, MOVE_BY, BUTTON, WHEEL, KEY, MONITOR, MAIN, ONLY, PLACE = 1, 2, 3, 4, 5, 6, 8, 9, 10
AS_IT_IS, CARD_ONLY, BOTH, CARD_ONLY_NOW, SAME = 0, 1, 2, 3, 4       # what to say with ONLY: which screens the VM's desktop shall use, see ONLY_ in helper/picture.h

# The names of graphics cards that are only simulated
VIRTUAL = re.compile(r"qxl|virtio|bochs|cirrus|vbox|vmwgfx|vmware|simpledrm|efidrm|vesadrm|hyperv|hyper-v|vkms|evdi|red hat|"
                     r"microsoft basic|remote display|parsec|virtual", re.I)

GONE = ("This VM is running, but the memory for its picture is gone from this computer. Signing out of the desktop here can delete it. "
        "Shut the VM down fully and start it again. A restart inside the VM isn't enough, because the memory is only made when the VM starts from off.")
PATIENCE = 6                                    # seconds that a helper has to come over the private network, before GONE counts as the reason

_sending = threading.Lock()                     # two views of one VM may both write to its ring


class Memory:
    """The shared memory. Everything the VM wrote is checked before use, because a VM is not trusted."""

    gone = False                                # whether this only stands in for a file that is not there, see or_stand_in()

    def __init__(self, path, size=0, look_only=False, part=None):
        """part: (where it starts, how long it is) of one monitor's part, see split()."""
        fd = os.open(path, (os.O_RDONLY if look_only else os.O_RDWR) | os.O_CLOEXEC)
        try:
            at, self.size = part or (0, os.fstat(fd).st_size or size)
            self.map = mmap.mmap(fd, self.size, access=mmap.ACCESS_READ if look_only else mmap.ACCESS_WRITE, offset=at)
        finally:
            os.close(fd)
        if self.size <= FRAMES:
            raise ValueError("The shared memory is too small.")
        if look_only:
            return
        self.base = ctypes.addressof(ctypes.c_char.from_buffer(self.map))
        self.beat = self.u32(HOST_BEAT)
        self.map[HOST:HOST + 8] = HOST_MAGIC

    def close(self):
        """Give the memory back now, not when Python gets to it. Nothing may use it any more."""
        self.base = 0
        try:
            self.map.close()
        except BufferError:
            pass                                # still being read somewhere: it goes when that ends

    def u32(self, at):
        return struct.unpack_from("@I", self.map, at)[0]

    def put(self, at, value):
        ctypes.c_uint32.from_address(self.base + at).value = value & 0xffffffff

    def tick(self):
        self.beat += 1
        self.put(HOST_BEAT, self.beat)

    def state(self):
        """(beat, width, height, slots, seq, latest, fault), or None while no helper has been here."""
        if self.map[:8] != MAGIC:
            return None
        beat, _session, w, h, slots, seq, latest, _method, fault = struct.unpack_from("<9I", self.map, GUEST)
        if not (0 < w <= 16384 and 0 < h <= 16384 and 2 <= slots <= 3 and latest < slots and
                FRAMES + slots * self.slot(w, h) <= self.size):
            slots = 0
        return beat, w, h, slots, seq, latest, fault

    def adapter(self):
        return self.map[ADAPTER:ADAPTER + 128].split(b"\0")[0].decode("utf-8", "replace")

    def monitor_name(self):
        """What the monitor calls itself, "" when it does not say that, None from a helper before 2.6.1. See pic_names() in helper/picture.h."""
        rest = self.map[ADAPTER:ADAPTER + 128].split(b"\0")[1:2]
        text = rest[0].decode("utf-8", "replace") if rest else ""
        return "".join(c for c in text[2:] if c.isprintable()).strip() if text.startswith("M=") else None

    def method(self):
        return {0: "none yet", 1: "graphics card", 2: "plain"}.get(self.u32(GUEST + 28), "?")

    def copy_us(self):
        return self.u32(GUEST + 36)

    def monitors(self):
        """(how many monitors the VM has to choose from, which one this is). Older helpers say (0, 0)."""
        count, shown = struct.unpack_from("<2I", self.map, GUEST + 40)
        return (count, shown) if shown < count <= 16 else (0, 0)

    def place(self):
        """(x, y, width and height of the whole desktop): where this monitor stands, in its own pixels. None: not known."""
        x, y, w, h = struct.unpack_from("<4H", self.map, GUEST + 48)
        s = self.state()
        return (x, y, w, h) if s and w and h and x + s[1] <= w + 1 and y + s[2] <= h + 1 else None

    def can_all(self):
        """Can this helper send all monitors at once?"""
        return bool(self.u32(GUEST + 56) & CAN_ALL)

    def main(self):
        """The number of the desktop's main monitor, from 1. 0: not known."""
        n = self.u32(GUEST + 60)
        return n if n <= self.monitors()[0] else 0

    def can_main(self):
        """Can this helper make another monitor the main one?"""
        return bool(self.u32(GUEST + 56) & CAN_MAIN)

    def can_only(self):
        """Can this helper take the virtual screen off the VM's desktop, and bring it back?"""
        return bool(self.u32(GUEST + 56) & CAN_ONLY)

    def can_place(self):
        """Can this helper arrange the VM's desktop like the monitors that show it?"""
        return bool(self.u32(GUEST + 56) & CAN_PLACE)

    def place_like(self, where):
        """Have the VM's desktop arranged like this. where: [(screen, (x, y, width, height) or None)], see like_here.wanted(). Each number has 16 bits,
        and the places can be below zero. The last message, for "screen" -1, says that this was all."""
        for screen, area in where:
            x, y, w, h = (int(v) for v in area or (0, 0, 0, 0))
            self.send(PLACE, screen, *struct.unpack("<2i", struct.pack("<2h2H", x, y, w, h)))
        self.send(PLACE, -1)

    def split(self):
        """(number of this division, [(start, length)] of each monitor's part). None while the VM is changing it."""
        seq, n = struct.unpack_from("<2I", self.map, SPLIT)
        parts = [(4096 * at, 4096 * long) for at, long in (struct.unpack_from("<2I", self.map, SPLIT + 8 + 8 * i) for i in range(min(n, HEADS)))]
        if seq & 1 or self.u32(SPLIT) != seq:
            return None
        end = 0
        for at, long in parts:
            if at != end or long <= FRAMES or at + long > self.size:
                return seq, []
            end = at + long
        return seq, parts

    def logged(self):
        """How many bytes the helper has reported since it started."""
        return self.u32(LOG)

    def log_is_whole(self):
        """Whether the last line has arrived up to its end. Over the network, a long one can come in two pieces."""
        total = self.u32(LOG)
        return not total or self.map[LOG + 4 + (total - 1) % LOG_SIZE] in (10, b"\n")

    def log(self):
        """What the helper in the VM reported."""
        total, ring = self.u32(LOG), self.map[LOG + 4:LOG + 4 + LOG_SIZE]
        at = total % LOG_SIZE
        raw = ring[:at] if total <= LOG_SIZE else ring[at:] + ring[:at]
        text = raw.decode("utf-8", "replace").replace("\0", "")
        return "".join(c for c in text if c == "\n" or c.isprintable()).strip()

    @staticmethod
    def slot(w, h):
        return (w * h * 4 + 4095) & ~4095

    def frame(self, w, h, index):
        return FRAMES + index * self.slot(w, h)

    def cursor(self):
        """(seq, visible, x, y, hot x, hot y, width, height)"""
        seq, visible, x, y, hx, hy, w, h = struct.unpack_from("<2I2i4I", self.map, CURSOR)
        if not (0 < w <= 128 and 0 < h <= 128):
            w = h = 0
        return seq, bool(visible), x, y, min(hx, max(w - 1, 0)), min(hy, max(h - 1, 0)), w, h

    def send(self, kind, a=0, b=0, c=0):
        """Put a key press or a movement of the mouse into the ring that the helper in the VM reads. The entry is written first and the counter
        after it, so that the helper never sees an entry that is only half there. When the ring is full, the VM does not read, and old clicks
        would only do harm later."""
        with _sending:
            head = self.u32(IN_HEAD)
            if (head - self.u32(IN_TAIL)) & 0xffffffff >= INPUTS:
                return                          # the VM is not listening
            struct.pack_into("<Iiii", self.map, INPUT + head % INPUTS * 16, kind, a, b, c)
            self.put(IN_HEAD, head + 1)


def or_stand_in(path, size, linked):
    """The memory of a running VM. When its file is gone and the VM can also send over the private network (linked), an empty one that nobody else sees.

    Most helpers send over that network: Windows 11 and Secure Boot don't let them use the shared memory at all. For those the file only had to exist, and a
    missing one used to keep back a picture that was already on its way. It also kept SPICE black, because the helper is told through the same view to
    repeat the card's picture there. Where the helper does write into the lost memory, nothing comes, and the views say GONE after PATIENCE seconds."""
    try:
        return Memory(path, size)
    except FileNotFoundError:
        if not linked:
            raise
    fd = os.memfd_create("virtmenu-stand-in", os.MFD_CLOEXEC)
    try:
        os.ftruncate(fd, size)                  # takes no room until somebody writes, and nobody does
        m = Memory(f"/proc/self/fd/{fd}", size)
    finally:
        os.close(fd)
    m.gone = True
    return m
