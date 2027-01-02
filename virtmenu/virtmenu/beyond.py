"""The way of the mouse from a VM in full screen onto the monitors that are plugged into the VM's own graphics card, and back.

Full screen shows one screen of the VM on a monitor of this computer. The VM's other screens can be real monitors that stand beside it. For the VM all of
them are one desktop, only this computer's pointer ends at the edge of its own monitor. So at an edge behind which the VM has another screen, virtual-virtman
holds this computer's pointer where nobody sees it, and moves only the VM's pointer: it adds up how far the hand moves, and tells the helper the
screen and the place on it. The helper can do that for every screen of the VM, so it needs nothing new. When the way leads back onto the screen that is shown
here, this computer's pointer appears again at that place.

A person whose other screens stand nowhere can choose instead that this monitor shows the next screen, with the mouse on it. It begins the same way, and the
pointer appears again as soon as the picture has changed.

This file has the geometry. glass.py holds the pointer and sends the places."""
from .arrange import desktop

TOUCH = 1.5                                     # pixels between two screens that still count as touching: places come rounded
STAY, CARD, SHOW = "", "card", "show"           # what happens at an edge, the person's choice for each VM: nothing, or one of these two ways
INSIDE = 3                                      # pixels from the edge where the pointer comes back, so that the next small movement does not lead out again


class Beyond:
    """The VM's desktop as the pointer sees it: the screen that is shown here, and those that only the VM's card shows."""

    def __init__(self, shown, others):
        """shown, others: monitors with index and shape(), see Head in glass.py. Whoever makes this has left out the simulated ones, on which a pointer could
        not be seen. A screen whose place is not known, or that shows the same as another, does not take part."""
        self.shown, self.at = shown, None       # at: (number of the screen in self.heads, x, y on the desktop) while the pointer is out there
        kept, seen = [], set()
        for h in [shown, *others]:
            shape = h.shape()
            if shape and shape[2] and (shape[2] not in seen):
                kept.append((h, shape))
                seen.add(shape[2])
            elif h is shown:                    # without its own place nothing can be beside it
                break
        self.rects = desktop([s for _h, s in kept])
        self.heads = [h for h, _s in kept] if self.rects else []
        self.shapes = [s for _h, s in kept]

    def same(self, other):
        """Whether this is the same arrangement, so that a pointer that is out there can stay where it is."""
        return other is not None and self.heads == other.heads and self.shapes == other.shapes

    def find(self, x, y, now):
        """(screen, x, y) for a pointer that wants to go to this place from the screen `now`. Where no screen is, it stops at the edge of the one that it is on."""
        def held(i):
            left, top, w, h = self.rects[i]
            return i, min(max(x, left), left + w - 1), min(max(y, top), top + h - 1)
        for i in [now, *(i for i in range(len(self.rects)) if i != now)]:
            left, top, w, h = self.rects[i]
            much = 0 if i == now else TOUCH
            if left - much <= x < left + w + much and top - much <= y < top + h + much:
                return held(i)
        return held(now)

    def leave(self, across, down, side):
        """The pointer touches an edge of the shown screen. across, down: where, from 0 to 1. side: (-1, 0) for the left one, and so on. True when it goes on there."""
        if len(self.rects) < 2:
            return False
        left, top, w, h = self.rects[0]
        x, y = (left + across * w if not side[0] else left - 2 if side[0] < 0 else left + w + 2), (top + down * h if not side[1] else top - 2 if side[1] < 0 else top + h + 2)
        to = self.find(x, y, 0)
        if to[0] == 0:
            return False
        self.at = to
        return True

    def crosses_back(self, dx, dy):
        """Whether this movement would lead back onto the shown screen."""
        now, x, y = self.at
        return self.find(x + dx, y + dy, now)[0] == 0

    def move(self, dx, dy):
        """The hand moved this far, in pixels of the desktop. Returns (across, down) of the shown screen when the pointer is back on it, and None while it is out there."""
        now, x, y = self.at
        self.at = self.find(x + dx, y + dy, now)
        if self.at[0]:
            return None
        left, top, w, h = self.rects[0]
        _i, x, y = self.at
        self.at = None
        return min(max((x - left), INSIDE), w - 1 - INSIDE) / w, min(max((y - top), INSIDE), h - 1 - INSIDE) / h

    def share(self):
        """(monitor, across, down) of the pointer out there, from 0 to 1 and a little inside, for the moment when that monitor's picture shows here."""
        i, x, y = self.at
        left, top, w, h = self.rects[i]
        return self.heads[i], min(max(x - left, INSIDE), w - 1 - INSIDE) / w, min(max(y - top, INSIDE), h - 1 - INSIDE) / h

    def place(self):
        """(monitor, x, y in its own pixels) of the pointer out there, for the helper."""
        i, x, y = self.at
        left, top, w, h = self.rects[i]
        gw, gh, _place = self.shapes[i]
        return self.heads[i], min(int((x - left) * gw / w), gw - 1), min(int((y - top) * gh / h), gh - 1)
