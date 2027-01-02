"""Which parts of a picture go to a VM's monitor, and in which form.

Until 1.106 every changed row went over in the full width of the monitor. Behind the simulated Intel card that Windows VMs often have on the private network, a film then came to 9 of its 24
pictures a second. Two things make it much less:

    Only the window       A film in a window changes the columns of that window. Nothing beside them has to go.
    Colours of films      Films are stored with the brightness of every pixel, but with one colour for each four pixels. A picture in that form has 1.5 bytes for each pixel instead of 4.
                          Eyes hardly see the difference while things move. In still text one can see it.

So a part goes in the colours of films (FILM) only while it changes again and again and can't be packed. As soon as it rests, the exact pixels follow (settle()). A paused film and every
ordinary program therefore look exactly as on this computer.

Since helper 2.20 a film goes as JPEG pictures instead, which is how MeshCentral sends a screen, or in the format of Remote Desktop (RFX). The person can choose, see
Loan._small() in lend.py. JPEG is a sixth of FILM. The rest stays the same: the exact pixels follow as soon as the part rests.

The helper needs CAN_PIECES for this, see helper/show.h. One Pieces belongs to one loan and is only used in its thread."""
import ctypes
import time

import numpy as np

from . import jpeg, rfx
from .debug import log

RECT, RECT_PACKED, FILM, JPEG, RFX = 12, 13, 14, 15, 16             # helper/show.h
GAP = 16                                        # rows without a change between two that changed, up to which both go in one piece
LARGE = 256 << 10                               # bytes of a piece below which it is never treated as a film: it is quick enough as it is
STEADY, PAUSE = 3, 0.4                          # so many large changes, each at most so many seconds after the last one, are taken for a film
EVEN = 12                                       # after so many, about half a second of a film, they are shown evenly, see lend.Loan._stamp(). Scrolling is mostly over by then
REST = 0.2                                      # seconds without a change after which the exact pixels follow
TRY, SMALLER = 64 << 10, 0.6                    # bytes that are packed as a trial. A part that packs to less than this share is no film
NEVER = 0x01010101                              # a pixel that no picture has, so whatever has it here counts as changed

try:                                            # makes the colours of films. A few tenths of a millisecond for a large window
    to_film = ctypes.CDLL("libyuv.so.0").ARGBToJ420         # "ARGB" is blue, green, red and a fourth byte in memory. J: brightness from 0 to 255, as on a computer
    to_film.argtypes = [ctypes.c_void_p, ctypes.c_int] * 4 + [ctypes.c_int, ctypes.c_int]
    to_film.restype = ctypes.c_int
except (OSError, AttributeError):
    to_film = None                              # then films go exactly, which is more to send


def runs(rows):
    """[(first, the one after the last)] of the rows that are set. Those with a small gap between them go together, because each piece costs a message."""
    at = np.flatnonzero(rows)
    if not len(at):
        return []
    cuts = np.flatnonzero(np.diff(at) > GAP)
    return list(zip(at[np.r_[0, cuts + 1]].tolist(), (at[np.r_[cuts, len(at) - 1]] + 1).tolist()))


def areas(parts, w, h):
    """[(x, y, the column after the last, the row after the last)] in which something is to be seen. parts: [(x, y, width, height)], None for the whole picture. Many windows on top of each
    other would be looked at again and again, so then their common frame is looked at once."""
    if parts is None:
        return [(0, 0, w, h)]
    out = [a for x, y, pw, ph in parts if (a := (max(x, 0), max(y, 0), min(x + pw, w), min(y + ph, h)))[0] < a[2] and a[1] < a[3]]
    if sum((c - a) * (d - b) for a, b, c, d in out) > w * h:
        out = [(min(a[0] for a in out), min(a[1] for a in out), max(a[2] for a in out), max(a[3] for a in out))]
    return out


def without(piece, holes):
    """The parts of a piece (x, y, the column after the last, the row after the last) that lie in none of the holes, as pieces. holes: [(x, y, width, height)]."""
    out = [piece]
    for hx, hy, w, h in holes:
        rest = []
        for x, y, xx, yy in out:
            a, b, c, d = max(x, hx), max(y, hy), min(xx, hx + w), min(yy, hy + h)
            if a >= c or b >= d:                # it doesn't touch this one
                rest.append((x, y, xx, yy))
            else:
                rest += [p for p in ((x, y, xx, b), (x, d, xx, yy), (x, b, a, d), (c, b, xx, d)) if p[0] < p[2] and p[1] < p[3]]
        out = rest
    return out


class Pieces:
    def __init__(self, w, h, say, pack, films=lambda: True, small=lambda: ""):
        """say(kind, a, b, data): send one message. pack(address, bytes): the packed data, or None when that isn't worth it. films: whether the colours of films are worth it now.
        small: "jpeg" or "rfx" when films shall go in one of these forms, otherwise ""."""
        self.w, self.h, self.say, self.pack, self.films, self.small = w, h, say, pack, films, small
        self.makers = {}                        # what makes such pictures, from the first film on: {"jpeg" or "rfx": it, or None when it can't}
        self.rough_at = np.zeros(h)             # for each row, when the VM last got something there in the colours of films. 0: what it has is exact
        self.rough_from, self.rough_to = np.zeros(h, np.int32), np.zeros(h, np.int32)       # and between which columns
        self.exact = np.zeros(h, bool)          # rows that rest now and are owed their exact pixels, whatever goes on around them
        self.steady, self.last = 0, 0.0         # how many large changes came shortly after each other, and when the last one was
        self.room = None                        # memory for a picture in the colours of films
        self.sent, self.whole, self.as_film = 0, 0, False      # of the last send(): bytes sent, bytes of the pixels that they stand for, and whether a part went as a film

    def moved(self, m):
        """A part of the picture has gone to another place without being sent, see blit.py. What was rough there is rough here now."""
        rows = self.rough_at[m.y:m.y + m.h].copy()
        hit = np.flatnonzero(rows)
        if len(hit):
            self._rough(m.to_y + int(hit[0]), m.to_y + int(hit[-1]) + 1, m.to_x, m.to_x + m.w, float(rows.max()))

    def _rough(self, top, end, left, right, now):
        old = self.rough_at[top:end] > 0
        self.rough_from[top:end] = np.where(old, np.minimum(self.rough_from[top:end], left), left)
        self.rough_to[top:end] = np.where(old, np.maximum(self.rough_to[top:end], right), right)
        self.rough_at[top:end] = now

    def settle(self, have, now):
        """Whether parts that went as a film rest now, so that the exact pixels have to follow. They then count as changed. have: what the VM has, as an array of pixels."""
        rest = (self.rough_at > 0) & (now - self.rough_at > REST)
        if not rest.any():
            return False
        at = np.flatnonzero(rest)
        have[at[0]:at[-1] + 1][rest[at[0]:at[-1] + 1], self.rough_from[at].min():self.rough_to[at].max()] = NEVER
        self.rough_at[at] = 0
        self.exact[at] = True
        return True

    def put(self, picture, have, rects, now):
        """Send exactly these parts of a picture, whatever the VM has there. It counts as a part of the last send()."""
        for x, y, w, h in rects:
            self._piece(picture, have, x, y, x + w, y + h, False, now)

    def send(self, new, have, parts, now=None, held=()):
        """Send what differs from what the VM has. new, have: arrays of pixels. parts: see areas(). held: [(x, y, width, height)] in which nothing goes now, although it differs, see drag.py.
        Returns how many rows that were, counted once for each piece."""
        now = time.monotonic() if now is None else now
        self.sent = self.whole = rows = 0
        self.as_film, todo = False, []
        for left, top, right, end in areas(parts, self.w, self.h):
            differs = new[top:end, left:right] != have[top:end, left:right]
            for x, y, w, h in held:
                differs[max(y - top, 0):max(y + h - top, 0), max(x - left, 0):max(x + w - left, 0)] = False
            changed, owed = differs.any(axis=1), self.exact[top:end]
            for a, b, exact in [(*r, False) for r in runs(changed & ~owed)] + [(*r, True) for r in runs(changed & owed)]:
                at = np.flatnonzero(differs[a:b].any(axis=0))
                x, xx = left + int(at[0]), left + int(at[-1]) + 1
                if xx - x > (right - left) * 3 // 4:            # nearly all of it: then with the rest, which is simpler
                    x, xx = left, right
                todo += [(*p, exact) for p in without((x, top + a, xx, top + b), held)]      # a piece can reach across what is held back
        large = sum((c - a) * (d - b) * 4 for a, b, c, d, exact in todo if not exact) >= LARGE
        if large:
            self.steady = self.steady + 1 if now - self.last < PAUSE else 1
            self.last = now
        film = large and self.steady > STEADY and (self._maker(self.small()) or to_film is not None and self.films())
        for x, y, xx, end, exact in todo:
            self._piece(new, have, x, y, xx, end, film if not exact else False, now)
            rows += end - y
        self.exact[:] = False
        return rows

    def _maker(self, form):
        """(the kind of message, what makes it) for this form of films, or None."""
        if form and form not in self.makers:
            try:
                kind, there, make = {"jpeg": (JPEG, jpeg.turbo, jpeg.Maker), "rfx": (RFX, rfx.there, rfx.Maker)}[form]
                self.makers[form] = (kind, make()) if there else None
            except OSError as e:
                log.warning("Films can't go as %s: %s", form, e)
                self.makers[form] = None
        return self.makers.get(form)

    def _piece(self, new, have, x, y, xx, end, film, now):
        film = film if (xx - x) * (end - y) * 4 >= LARGE // 4 and film and self._is_film(new, x, y, xx, end) else False
        if isinstance(film, tuple):
            kind, maker = film
            data = maker.make(new.ctypes.data + (y * self.w + x) * 4, self.w * 4, xx - x, end - y)
            if data and len(data) < (xx - x) * (end - y) * 4:       # as good as always. Otherwise it goes exactly, below
                self._go(kind, x, y, xx - x, end - y, data)
                self._rough(y, end, x, xx, now)
                self.as_film = True
                have[y:end, x:xx] = new[y:end, x:xx]                # settle() makes up for the difference
                return
            film = False
        if film:
            w, h = xx - x, end - y              # the squares of 2x2 pixels are counted from the piece's own corner, so nothing from beside the window gets mixed in
            half, size = (w + 1) // 2, w * h + 2 * ((w + 1) // 2) * ((h + 1) // 2)
            if self.room is None or len(self.room) < size:
                self.room = np.empty(size, np.uint8)
            base = self.room.ctypes.data
            u, v = base + w * h, base + w * h + half * ((h + 1) // 2)
            if to_film(new.ctypes.data + (y * self.w + x) * 4, self.w * 4, base, w, u, half, v, half, w, h) == 0:
                self._go(FILM, x, y, w, h, memoryview(self.room)[:size])
                self._rough(y, end, x, xx, now)
                self.as_film = True
                have[y:end, x:xx] = new[y:end, x:xx]            # not quite what the VM has. settle() makes up for it
                return
        w, h = xx - x, end - y
        exact = np.ascontiguousarray(new[y:end, x:xx])          # the picture itself when it is as wide as that, otherwise a copy without what is beside it
        small = self.pack(exact.ctypes.data, exact.nbytes)
        self._go(RECT_PACKED if small else RECT, x, y, w, h, small or memoryview(exact).cast("B"))
        have[y:end, x:xx] = new[y:end, x:xx]

    def _is_film(self, new, x, y, xx, end):
        """Whether the middle of a piece can't be packed. Text that is scrolled can, and it stays sharp."""
        rows = max(1, min(end - y, TRY // 4 // (xx - x)))
        first = y + (end - y - rows) // 2
        bit = np.ascontiguousarray(new[first:first + rows, x:xx])
        small = self.pack(bit.ctypes.data, bit.nbytes, True)
        return not small or len(small) > SMALLER * bit.nbytes

    def _go(self, kind, x, y, w, h, data):
        self.say(kind, x | y << 16, w | h << 16, data)
        self.sent += len(data)
        self.whole += w * h * 4
