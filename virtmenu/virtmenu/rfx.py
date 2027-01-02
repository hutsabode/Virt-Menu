"""Makes pictures of films in the format of Windows' Remote Desktop (RemoteFX) for the VMs' monitors.

The format comes from FreeRDP's library, which virtual-virtman needs for Remote Desktop anyway. Only the pictures are made that way. They go straight over virtual-virtman's own connection to its
helper in the VM: there is no Remote Desktop server, no sign-in and no encryption, and the connection only exists between this computer and its own VMs."""
import ctypes

BGRX32 = 32 << 24 | 4 << 16 | 8 << 8 | 8 << 4 | 8        # FreeRDP's number for blue, green, red and a fourth byte
RLGR3 = 1                                       # the shorter one of the two ways to write the numbers down (RLGR_MODE)


class Part(ctypes.Structure):
    """RFX_RECT"""
    _fields_ = [(n, ctypes.c_uint16) for n in ("x", "y", "w", "h")]


class Stream(ctypes.Structure):
    """The beginning of wStream: where its memory starts, and up to where it is filled. What follows is only for FreeRDP itself."""
    _fields_ = [("start", ctypes.c_void_p), ("now", ctypes.c_void_p)]


try:
    _lib, _winpr = ctypes.CDLL("libfreerdp3.so.3"), ctypes.CDLL("libwinpr3.so.3")
    _lib.rfx_context_new.restype, _lib.rfx_context_new.argtypes = ctypes.c_void_p, [ctypes.c_int]
    _lib.rfx_context_free.argtypes, _lib.rfx_context_free.restype = [ctypes.c_void_p], None
    _lib.rfx_context_set_mode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _lib.rfx_context_set_pixel_format.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _lib.rfx_context_reset.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    _lib.rfx_compose_message.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(Part), ctypes.c_size_t, ctypes.c_void_p] + [ctypes.c_uint32] * 3
    _winpr.Stream_New.restype, _winpr.Stream_New.argtypes = ctypes.POINTER(Stream), [ctypes.c_void_p, ctypes.c_size_t]
    _winpr.Stream_Free.argtypes, _winpr.Stream_Free.restype = [ctypes.c_void_p, ctypes.c_int], None
    there = True
except (OSError, AttributeError):
    there = False


class Maker:
    """For one monitor, used by one thread at a time. The same calls as jpeg.Maker."""

    def __init__(self):
        self.tool, self.size, self.room = None, None, None
        self._start(64, 64)

    def _start(self, w, h):
        """A new beginning for parts of another size. FreeRDP keeps the size of the first ones otherwise."""
        self._end()
        self.tool, self.room, self.size = _lib.rfx_context_new(1), _winpr.Stream_New(None, max(1 << 16, w * h)), (w, h)
        if not self.tool or not self.room or not _lib.rfx_context_set_mode(self.tool, RLGR3) or not _lib.rfx_context_reset(self.tool, w, h):
            raise OSError("FreeRDP's RemoteFX does not start")
        _lib.rfx_context_set_pixel_format(self.tool, BGRX32)

    def _end(self):
        if self.tool:
            _lib.rfx_context_free(self.tool)
        if self.room:
            _winpr.Stream_Free(self.room, 1)
        self.tool = self.room = None

    def __del__(self):
        if there and hasattr(self, "room"):
            self._end()

    def make(self, address, line, w, h):
        """The data of an RFX message (helper/show.h) for a part of a picture, or None when that failed. address: its first pixel. line: bytes between two rows."""
        if (w, h) != self.size:
            self._start(w, h)
        room = self.room.contents
        room.now = room.start                       # from the beginning again. FreeRDP makes it larger when needed
        if not _lib.rfx_compose_message(self.tool, self.room, Part(0, 0, w, h), 1, address, w, h, line):
            return None
        return ctypes.string_at(room.start, room.now - room.start)
