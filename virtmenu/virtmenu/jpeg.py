"""Makes JPEG pictures of films for the VMs' monitors, the way MeshCentral sends a screen.

A full HD picture of a film has 8 MB, 3 MB in the colours of films, and about half a megabyte as a JPEG picture. Each picture is cut into strips, so that several processors can work at the
same time here, and in the VM as well. libjpeg-turbo does the work with the processor's vector instructions. Without that library, films go as before (pieces.FILM)."""
import ctypes
import struct
import threading
from concurrent.futures import ThreadPoolExecutor

from . import haste

QUALITY = 80                                    # percent. MeshCentral's own page uses 50, which shows blocks in dark scenes
STRIPS = 4                                      # more gain nothing here, and each costs the VM a thread. The helper takes up to 8 (STRIPES in helper/show.h)
LEAST = 64                                      # rows that a strip has at least
BGRX, HALF, FAST = 3, 2, 2048                   # numbers of libjpeg-turbo: the order of the colours, one colour for 2x2 pixels, and the quick way to calculate

# What the person can choose on Move Programs: (what is kept in the settings, how it is called there)
WAYS = (("", "By itself: exact, and films as with MeshCentral when that is too slow"), ("mesh", "MeshCentral's way: films always as JPEG pictures"), ("rdp", "RDP's way: films in the format of Remote Desktop, without a sign-in"),
        ("vnc", "VNC's way: always every pixel exactly"))

SHORT = {"": "By itself", "mesh": "JPEG", "rdp": "RDP", "vnc": "VNC"}           # the same on buttons


def way_note(way, helpers, here=None, rdp=None):
    """What to say below that list. helpers: for each VM that is connected, whether its helper knows this way. here, rdp: whether this computer has the libraries for the two forms."""
    from . import rfx
    here, rdp = turbo is not None if here is None else here, rfx.there if rdp is None else rdp
    if way == "vnc":
        return "Films stay sharp, but one full HD picture has up to 8 MB. Through a slow network card, films skip."
    out = {"mesh": "Small to send, but films are a little less sharp while they move, and this computer and the VM's processors work more. As soon as the picture rests, it is exact again.",
           "rdp": "A little sharper than MeshCentral's way, but nearly twice as much to send, and by far the most work for the processors: about five times as much for this computer. The pictures go "
                  "straight to the VM over the private network, without a sign-in and without encryption. As soon as the picture rests, it is exact again."}.get(way, "")
    if way == "rdp" and not rdp:
        out += " The library of FreeRDP 3 is missing on this computer, so films go in an older way until it is installed."
    if way != "rdp" and not here:
        out += " The package libturbojpeg0 is missing on this computer, so films go in the older way until it is installed."
    if not all(helpers):
        out += " At least one VM has an older helper, and films go there in the older way until it is updated."
    return out.strip()


try:
    turbo = ctypes.CDLL("libturbojpeg.so.0")
    turbo.tjInitCompress.restype = ctypes.c_void_p
    turbo.tjBufSize.restype, turbo.tjBufSize.argtypes = ctypes.c_ulong, [ctypes.c_int] * 3
    turbo.tjCompress2.argtypes = [ctypes.c_void_p] * 2 + [ctypes.c_int] * 4 + [ctypes.c_void_p] * 2 + [ctypes.c_int] * 3
    turbo.tjDestroy.argtypes = [ctypes.c_void_p]
    NO_REALLOC = 1024                           # it has to stay in the memory that it gets
except (OSError, AttributeError):
    turbo = None

_pool, _starting = None, threading.Lock()


def pool():
    """The threads that make the strips. All monitors share them. They start with the first film."""
    global _pool
    with _starting:
        if _pool is None:
            _pool = ThreadPoolExecutor(STRIPS, "jpeg", haste.hurry, ("packing films",))
        return _pool


class Maker:
    """For one monitor, used by one thread at a time."""

    def __init__(self):
        self.tools, self.room, self.w = [turbo.tjInitCompress() for _ in range(STRIPS)], [], 0
        if not all(self.tools):
            raise OSError("libjpeg-turbo does not start")

    def __del__(self):
        for tool in getattr(self, "tools", []):
            if tool:
                turbo.tjDestroy(tool)

    def make(self, address, line, w, h):
        """The data of a JPEG message (helper/show.h) for a part of a picture, or None when that failed. address: its first pixel. line: bytes between two rows."""
        rows = max(LEAST, -(-h // STRIPS))
        rows = -(-rows // 16) * 16              # JPEG works on squares of 16x16 pixels, so only the last strip may end within one
        jobs = [(n, top, min(rows, h - top)) for n, top in enumerate(range(0, h, rows))]
        most = turbo.tjBufSize(w, rows, HALF)
        if len(self.room) < len(jobs) or len(self.room[0]) < most:
            self.room = [ctypes.create_string_buffer(most) for _ in range(STRIPS)]

        def strip(job):
            n, top, high = job
            at, size = ctypes.c_void_p(ctypes.addressof(self.room[n])), ctypes.c_ulong(len(self.room[n]))
            bad = turbo.tjCompress2(self.tools[n], address + top * line, w, line, high, BGRX, ctypes.addressof(at), ctypes.addressof(size), HALF, QUALITY, FAST | NO_REALLOC)
            return None if bad else memoryview(self.room[n])[:size.value]
        done = list(pool().map(strip, jobs)) if len(jobs) > 1 else [strip(jobs[0])]
        if None in done:
            return None
        return b"".join([struct.pack(f"<{len(done) + 1}I", rows, *map(len, done)), *done])
