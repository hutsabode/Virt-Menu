"""What a VM's monitor shows of a window while it is being dragged there. The person chooses on the page Move Programs:

    LIVE     the window with its contents, as they change. That is the most to send
    STILL    the window as it looked when the drag began. The helper moves the picture that it has, see blit.py, and only what comes into sight beside the window is sent
    FRAME    only a frame moves. The window stays where it was, and appears at its new place when it is let go

Nothing here changes how GNOME draws the window on this computer's own monitors. It is all done to the picture on its way to the VM.

One Drag belongs to one loan and is only used in its thread. Every rectangle here is (x, y, width, height) in the pixels of the VM's monitor. "have" is the picture that the VM has, see
lend.Loan._send(). Whatever is held back stays different from it, so when the drag is over, the usual comparison finds and sends it. A mistake here can't leave anything wrong for good."""
import numpy as np

from . import blit

LIVE, STILL, FRAME = "", "still", "frame"
WAYS = ((LIVE, "Live", "The window moves with its contents, and they go on changing. The most to send"),
        (STILL, "Frozen", "The window moves with the contents that it had when the drag began. They change again when you let go"),
        (FRAME, "Frame only", "Only a frame moves, and the window appears there when you let go. The least to send"))
RESTS = 0.4                                     # seconds without a move after which a drag counts as over, for GNOME with an extension that can't tell yet
PAINT, PAUSE = 0.003, 0.04                      # seconds that GNOME takes at least from saying where a window is until its picture is here, and after which every picture shows it there
TRAIL = 0.06                                    # seconds after which no picture and no message shows a window at an earlier place any more
EDGE, LINE = 6, 2                               # width of the frame in pixels, and of the bright line in its middle
DARK, BRIGHT = 0x00202020, 0x00ffffff           # both together can be seen on any background


def shown(rect, w, h):
    """The part of it that lies on the monitor, or None."""
    x, y = max(rect[0], 0), max(rect[1], 0)
    xx, yy = min(rect[0] + rect[2], w), min(rect[1] + rect[3], h)
    return (x, y, xx - x, yy - y) if xx > x and yy > y else None


def edges(rect, wide, w, h):
    """The four sides of a frame just inside of rect, as far as they lie on the monitor. They don't overlap."""
    x, y, a, b = rect
    wide = min(wide, a // 2, b // 2)
    sides = (x, y, a, wide), (x, y + b - wide, a, wide), (x, y + wide, wide, b - 2 * wide), (x + a - wide, y + wide, wide, b - 2 * wide)
    return [s for one in sides if one[2] > 0 and one[3] > 0 and (s := shown(one, w, h))]


def alike(a, b):
    """The same rectangle, apart from what rounding does on an enlarged desktop."""
    return all(abs(p - q) <= 2 for p, q in zip(a, b))


class Drag:
    def __init__(self, w, h):
        self.w, self.h, self.on = w, h, False
        self.rect = None                        # where the window is now, with what lies beyond the monitor's edge
        self.began = None                       # (where it was when the drag began, when that was)
        self.asks = 0.0                         # since when it is there, by time.monotonic(). A picture from before shows it elsewhere
        self.first = None                       # where it was to be seen on this monitor when the drag began, or None when it came from another one
        self.kept = None                        # for STILL: the part of the VM's picture that shows the window as it was, and the place of the window that belongs to it
        self.trail = []                         # for FRAME: [(where the window was, until when)], the last few moments
        self.drawn = []                         # for FRAME: [(a side of the frame, what the VM had there)]
        self.was, self.seen = [], 0.0           # for guessing: the windows as they were, and when the last one moved
        self.mix = None                         # a picture of which only the sides of the frame are ever filled in

    def follow(self, told, windows, now):
        """Look where the window is. told: (rect, since when, (where the drag began, when)) from GNOME, () when none is dragged, None when GNOME can't tell. windows: all of them on this monitor. Returns whether a drag has
        just ended, after which everything that was held back has to go."""
        before, self.was = self.was, windows
        if told is None:                        # then a window of the same size at another place counts as dragged, until it rests
            m = blit.dragged(before, windows) if before and before != windows else None
            if m:
                self.seen, told = now, ((m.to_x, m.to_y, m.w, m.h), now, self.began if self.on else ((m.x, m.y, m.w, m.h), now))
            elif self.on and self.rect in windows and now - self.seen < RESTS:
                return False
        if told and (not self.on or told[2] == self.began):       # another beginning: one drag ended and the next one began since the last look
            if not self.on:
                self._begin(told[2])
            self.trail = [t for t in self.trail if now - t[1] < TRAIL]
            if self.rect != tuple(told[0]):
                self.trail.append((self.rect, now))
            self.rect, self.asks = tuple(told[0]), told[1]
            return False
        over, self.on = self.on, False
        return over

    def _begin(self, began):
        self.on, self.began, rect = True, began, began[0]
        self.first, self.unsure = shown(rect, self.w, self.h), False
        self.rect, self.trail = tuple(rect), []
        self.kept = (self.first, tuple(rect)) if self.first else None

    # -- STILL

    def move(self, made):
        """The blit.Move that brings the kept picture to where the window is now, or None when it is there already. Afterwards, hold() says which part must not be sent. made: when the picture
        was made that goes out now."""
        now, kept, m = shown(self.rect, self.w, self.h), self.kept, None
        self.kept = None
        if kept and kept[1][2:] == self.rect[2:]:           # a window that also changed its size, as a maximized one does when it is pulled off the edge, is sent once more
            (x, y, a, b), at = kept
            dx, dy = self.rect[0] - at[0], self.rect[1] - at[1]
            to = shown((x + dx, y + dy, a, b), self.w, self.h)
            if to:
                self.kept = to, self.rect
                if dx or dy:
                    m = blit.Move(to[0] - dx, to[1] - dy, to[2], to[3], *to[:2], 0, 0)     # what it leaves behind is found by comparing
        self.held = [self.kept[0]] if self.kept else []
        # What came into sight at the monitor's edge goes with this picture, and is kept from then on. But only when the picture shows the window at this place already. That can't be known for
        # sure while the hand is moving: a slow graphics card gives a picture so late that the window has gone on. So once the window pauses, all of it is sent anew, a single time
        whole = self.kept and self.kept[0] == now
        if now and self.unsure and made > self.asks + PAUSE:
            self.held, self.kept, self.unsure = [], (now, self.rect), False
        elif now and not whole and made > self.asks + PAINT:
            self.kept, self.unsure = (now, self.rect), True
        return m

    unsure = False                              # whether something was kept that may come from a picture with the window at another place
    held = ()                                   # parts that must not be sent now

    # -- FRAME

    def outline(self, parts):
        """What is to be seen instead of these parts, for PARTS of lend.py: the window at its old place, and the frame. parts: [(x, y, w, h, corners)], or None for the whole monitor."""
        if parts is None:
            return None
        # GNOME says where the dragged window is and where all windows are in two messages. Between them the list still has it at its last place, and it flashed up there for one picture
        places, out = [p for r in (self.rect, *(r for r, _at in self.trail)) if (p := shown(r, self.w, self.h))], list(parts)
        for i in range(len(out) - 1, -1, -1):   # the topmost one of that place
            if any(alike(out[i][:4], p) for p in places):
                del out[i]
                break
        return out + ([(*self.first, 1)] if self.first else []) + [(*side, 0) for side in edges(self.rect, EDGE, self.w, self.h)]

    def cover(self):
        """Hold back the window at its old place, and what it hides at the new one. A picture can still show it a step behind, which left narrow strips of it beside the frame, so the places of
        the last few moments wait as well."""
        self.held = [r for r in (self.first, *(shown(r, self.w, self.h) for r in (self.rect, *(r for r, _at in self.trail)))) if r]

    def wipe(self, put):
        """Give the VM back what the frame was drawn over. put(picture, rects): send these parts of it."""
        if self.drawn:
            for (x, y, w, h), under in self.drawn:
                self.mix[y:y + h, x:x + w] = under
            put(self.mix, [side for side, _under in self.drawn])
            self.drawn = []

    def draw(self, have, put):
        """Draw the frame at the window's place, over what the VM has by now."""
        if self.mix is None:
            self.mix = np.zeros((self.h, self.w), np.uint32)
        self.drawn = [((x, y, w, h), have[y:y + h, x:x + w].copy()) for x, y, w, h in edges(self.rect, EDGE, self.w, self.h)]
        for (x, y, w, h), _under in self.drawn:
            self.mix[y:y + h, x:x + w] = DARK
        x, y, w, h = self.rect
        inner = (x + LINE, y + LINE, w - 2 * LINE, h - 2 * LINE)
        for x, y, w, h in edges(inner, LINE, self.w, self.h) if min(inner[2:]) > 2 * LINE else ():
            self.mix[y:y + h, x:x + w] = BRIGHT
        put(self.mix, [side for side, _under in self.drawn])
