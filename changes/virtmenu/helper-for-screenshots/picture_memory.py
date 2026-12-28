"""The memory that a VM shares with this program for its picture. helper/picture.h describes it."""
import ctypes
import mmap
import os
import struct

MAGIC, HOST_MAGIC = b"VMPIC01\0", b"VMHOST1\0"
GUEST, ADAPTER, HOST, IN_TAIL, CURSOR = 64, 128, 256, 320, 384
CURSOR_PIXELS, INPUT, INPUTS, LOG, LOG_SIZE, FRAMES = 0x1000, 0x11000, 512, 0x14000, 0x8000, 0x20000
HOST_BEAT, READING, IN_HEAD = HOST + 8, HOST + 12, HOST + 16
MOVE_TO, MOVE_BY, BUTTON, WHEEL, KEY = 1, 2, 3, 4, 5


class Memory:
    """The shared memory. Everything the VM wrote is checked before use, because a VM is not trusted."""

    def __init__(self, path, size=0, look_only=False):
        fd = os.open(path, (os.O_RDONLY if look_only else os.O_RDWR) | os.O_CLOEXEC)
        try:
            self.size = os.fstat(fd).st_size or size
            self.map = mmap.mmap(fd, self.size, access=mmap.ACCESS_READ if look_only else mmap.ACCESS_WRITE)
        finally:
            os.close(fd)
        if self.size <= FRAMES:
            raise ValueError("The shared memory is too small.")
        if look_only:
            return
        self.base = ctypes.addressof(ctypes.c_char.from_buffer(self.map))
        self.beat = self.u32(HOST_BEAT)
        self.map[HOST:HOST + 8] = HOST_MAGIC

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

    def method(self):
        return {0: "none yet", 1: "graphics card", 2: "plain"}.get(self.u32(GUEST + 28), "?")

    def copy_us(self):
        return self.u32(GUEST + 36)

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
        head = self.u32(IN_HEAD)
        if (head - self.u32(IN_TAIL)) & 0xffffffff >= INPUTS:
            return                              # the VM is not listening
        struct.pack_into("<Iiii", self.map, INPUT + head % INPUTS * 16, kind, a, b, c)
        self.put(IN_HEAD, head + 1)
