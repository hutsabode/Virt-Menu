"""A window that is dragged isn't sent again. The VM has its picture already, one step away from where it has to be, so the helper there only moves it. The Amiga's blitter did it like this: it
moved parts of the screen's memory around, and nothing was drawn anew.

The helper moves the part inside the picture that it has (MOVE in helper/show.h), and the same is done here to the copy that says what the VM has. Everything else goes on as always: the rows
that still differ are sent. So a wrong guess here can only cost time, and never leaves anything wrong on the monitor.

What it is good for was measured with a window of 1000x700, 60 moves a second. With a photo or a film in it, which can't be packed, behind the simulated Intel card: 23 pictures a second and
47 ms before, 58 and 9 ms now. Ordinary programs pack so well that there it makes no difference, and neither does it with a virtio card, apart from 320 MB a second less on the way.
The same for pages that are scrolled was tried and left out: to find out how far a page went cost more time than it saved."""
import ctypes
import struct
from collections import namedtuple

# x, y, w, h: a part of the picture that the VM has. to_x, to_y: where it goes. fill: the colour of the place that it leaves. leave: whether that place gets it at all
Move = namedtuple("Move", "x y w h to_x to_y fill leave", defaults=(0, 1))
LEAST = 64                                      # pixels in width and height, below which it isn't worth it


def dragged(was, now):
    """The Move for the one window that has the same size as before and another place, or None. was, now: [(x, y, w, h)]. Two of the same size can't be told apart, so they don't count, and with
    two at once one could come to where the other one still has to be taken from."""
    gone, come = [p for p in was if p not in now], [p for p in now if p not in was]
    if len(come) != 1:
        return None
    old = [p for p in gone if p[2:] == come[0][2:]]
    if len(old) != 1 or min(come[0][2:]) < LEAST:
        return None
    return Move(*old[0], *come[0][:2])


def fits(m, have, new, width, height):
    """Whether the window looks at its new place as it did at the old one, by some of its rows. It can have changed while it moved, but then hardly in most of them. have, new: both pictures as
    bytes."""
    if min(m.x, m.y, m.to_x, m.to_y) < 0 or max(m.x, m.to_x) + m.w > width or max(m.y, m.to_y) + m.h > height:
        return False
    rows, line = range(m.h // 18, m.h, max(1, m.h // 9)), width * 4

    def row(view, x, y):
        return view[y * line + x * 4:y * line + (x + m.w) * 4]
    return 2 * sum(row(have, m.x, m.y + r) == row(new, m.to_x, m.to_y + r) for r in rows) > len(rows)


def alike(m, have, new, width, height):
    """How many of some rows of the window look at the new place as they did at the old one, and how many were looked at."""
    rows, line = range(m.h // 18, m.h, max(1, m.h // 9)), width * 4

    def row(view, x, y):
        return view[y * line + x * 4:y * line + (x + m.w) * 4]
    return sum(row(have, m.x, m.y + r) == row(new, m.to_x, m.to_y + r) for r in rows), len(rows)


def went(was, now, width, height):
    """The Move for the one program that is at another place, when each of them is known by its number: [(number, (x, y, w, h), flags, title)]. Part of it can be beyond the monitor's edge, and then
    the Move is for what can be seen before and after. None: none moved. False: more has changed than that."""
    before, found = {n: at for n, at, flags, _t in was if not flags & 4}, None
    after = {n: at for n, at, flags, _t in now if not flags & 4}
    for n, at in after.items():
        old = before.get(n, at)
        if old == at:
            continue
        if found or old[2:] != at[2:]:
            return False
        dx, dy = at[0] - old[0], at[1] - old[1]
        x, y = max(old[0], 0, -dx), max(old[1], 0, -dy)
        xx, yy = min(old[0] + old[2], width, width - dx), min(old[1] + old[3], height, height - dy)
        if min(xx - x, yy - y) < LEAST:
            return False
        found = Move(x, y, xx - x, yy - y, x + dx, y + dy)
    return found


def packed(m):
    """As struct move in helper/show.h."""
    return struct.pack("<6i2I", *m)


def apply(m, base, line):
    """Do here what the helper does. base: the address of the picture that says what the VM has."""
    wide, dy = m.w * 4, m.to_y - m.y
    for r in range(m.h - 1, -1, -1) if dy > 0 else range(m.h):         # so that no row is overwritten before it was moved
        ctypes.memmove(base + (m.to_y + r) * line + m.to_x * 4, base + (m.y + r) * line + m.x * 4, wide)
    if m.leave:                                 # behind a window everything is black, see data/gnome-extension/extension.js
        colour = m.fill.to_bytes(4, "little") * m.w
        for r in range(m.y, m.y + m.h):
            if not m.to_y <= r < m.to_y + m.h or abs(m.to_x - m.x) >= m.w:
                ctypes.memmove(base + r * line + m.x * 4, colour, wide)
            elif m.to_x > m.x:
                ctypes.memmove(base + r * line + m.x * 4, colour, (m.to_x - m.x) * 4)
            elif m.to_x < m.x:
                ctypes.memmove(base + r * line + (m.to_x + m.w) * 4, colour, (m.x - m.to_x) * 4)
