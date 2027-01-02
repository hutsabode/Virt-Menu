"""The mouse goes from monitor to monitor as they stand on the desk, also when some of them are plugged into the graphics cards of VMs.

The grid in share.py knows only that a VM is somewhere to the right. The page "Arrange" knows more: which of the VM's monitors stands where, beside which of
this computer's. So virtual-virtman's window writes that down in a file, and share_agent.py, which can run without the window, reads it. Where such a monitor stands, the
pointer crosses straight onto it at the same height, and back, as if all of them were on this computer. Everything that is not on the desk stays with the grid.

    kept in the file: {"on": whether the person wants this, "own": [[x, y, width, height]] of this computer's monitors,
                       "monitors": [{"vm": uuid, "at": [x, y, width, height] on the desk, "in": [x, y] on the VM's own desktop, "of": [width, height] of that desktop}],
                       "away": [uuid] of the VMs whose monitors all belong to this computer's desktop now}. The mouse has nothing to do in those: their own pointer is under the cover}

This file only thinks. It has no GTK, and nothing in it waits."""
import json
from collections import namedtuple

from . import share

TOUCH = 8                                       # pixels between two monitors that still count as standing side by side

# vm: whose monitor it is, share.HERE for this computer's. at: (x, y, width, height) on the desk. inside: (x, y) on the VM's desktop, whose whole size is `of`.
Spot = namedtuple("Spot", "vm at inside of", defaults=((0, 0), (1, 1)))


def path():
    return share.config_path().rpartition("/")[0] + "/share-desk.json"


def _numbers(value, count, least=-(1 << 17)):
    """A tuple of so many whole numbers, or an error for the caller. Files can have anything in them."""
    out = tuple(value)
    if len(out) != count or not all(type(n) is int and least <= n < 1 << 17 for n in out):
        raise ValueError("not a place")
    return out


def _area(value):
    x, y, w, h = _numbers(value, 4)
    if w < 1 or h < 1:
        raise ValueError("not an area")
    return x, y, w, h


def load(data=None):
    """(this computer's monitors, the VMs' monitors) as Spots, or two empty lists when there is nothing or the person has turned it off."""
    data = share.read(path()) if data is None else data
    try:
        if not data["on"]:
            return [], []
        return ([Spot(share.HERE, _area(a)) for a in data["own"]],
                [Spot(str(m["vm"]), _area(m["at"]), _numbers(m["in"], 2, 0), _numbers(m["of"], 2, 1)) for m in data["monitors"]])
    except (KeyError, TypeError, ValueError):
        return [], []


def away(data=None):
    """The uuids of the VMs whose monitors all show this computer's desktop now, so that no way leads there, also not through the grid."""
    said = (share.read(path()) if data is None else data).get("away")
    return {u for u in said if isinstance(u, str)} if isinstance(said, list) else set()


def described(on, own, monitors, gone=()):
    """gone: see away(). The contents of the file. monitors: [(uuid, area on the desk, (x, y) on the VM's desktop, (width, height) of that desktop)]."""
    return json.dumps({"on": bool(on), "own": [list(a) for a in own],
                       "monitors": [{"vm": u, "at": list(at), "in": list(inside), "of": list(of)} for u, at, inside, of in monitors],
                       **({"away": sorted(gone)} if gone else {})}) + "\n"


def write(text):
    share.write(path(), text)


def _side_of(a, b):
    """At which side of a the area b stands, and from where to where they touch: (side, from, to), or None."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    top, bottom, left, right = max(ay, by), min(ay + ah, by + bh), max(ax, bx), min(ax + aw, bx + bw)
    if bottom > top:
        if abs(bx - ax - aw) <= TOUCH:
            return "right", top, bottom
        if abs(bx + bw - ax) <= TOUCH:
            return "left", top, bottom
    if right > left:
        if abs(by - ay - ah) <= TOUCH:
            return "bottom", left, right
        if abs(by + bh - ay) <= TOUCH:
            return "top", left, right
    return None


class Desk:
    """All monitors that stand on it. here: what is there now, as set of uuids: a VM that is off or hangs is no place to go."""

    def __init__(self, own=(), others=()):
        self.own, self.others = list(own), list(others)

    def fits(self, zones):
        """Whether this is still how this computer's monitors stand. zones: [(width, height, x, y)] as the desktop has them. Otherwise the pointer would come out in the wrong place."""
        return bool(self.others) and {(w, h, x, y) for w, h, x, y in zones} == {(s.at[2], s.at[3], s.at[0], s.at[1]) for s in self.own}

    def vms(self):
        return {s.vm for s in self.others}

    def ways_out(self, here, but=()):
        """[(side, (x1, y1, x2, y2))]: the pieces of this computer's edges where a VM's monitor stands, in the form of share.edge(). The whole length of an edge
        counts, as between this computer's own monitors. Where one stands above, the bar of full screen comes when the pointer rests at the edge, see Drop in screens.py.
        but: places of monitors that are reached in another way now, see full_screen.keep()."""
        out = []
        for mine in self.own:
            x, y, w, h = mine.at
            for s in self.others:
                touch = _side_of(mine.at, s.at) if s.vm in here and s.at not in but else None
                if not touch or any(o is not mine and (t := _side_of(mine.at, o.at)) and t[0] == touch[0] and t[1] < touch[2] and t[2] > touch[1] for o in self.own):
                    continue                    # one of this computer's own monitors stands there, and no edge of the desktop is
                side, a, b = touch
                line = {"left": x, "right": x + w, "top": y, "bottom": y + h}[side]
                out += [(side, (line, a, line, b - 1) if side in ("left", "right") else (a, line, b - 1, line))] if b - a > 1 else []
        return out

    def beside(self, side, x, y, here):
        """The VM's monitor that the pointer reaches when it goes out at this place of an edge: (Spot, x, y) on the desk, or None."""
        right, down = share.SIDES[side]
        x, y = x + right * (TOUCH + 2), y + down * (TOUCH + 2)
        return next(((s, *held(s, x, y)) for s in self.others if s.vm in here and _within(s, x, y, TOUCH)), None)

    def enter(self, vm, side, along):
        """A Pointer on this VM's monitors for a mouse that comes from a computer of the grid at that side, or by a hotkey (side is None) into the middle of its first one.
        None when none of its monitors stands on the desk."""
        mine = [s for s in self.others if s.vm == vm]
        if not mine:
            return None
        far = {"left": lambda s: s.at[0], "right": lambda s: -s.at[0] - s.at[2], "top": lambda s: s.at[1], "bottom": lambda s: -s.at[1] - s.at[3]}.get(side, lambda s: 0)
        s = min(mine, key=far)                  # the outermost one at that side, because the mouse comes from beyond it
        left, top, w, h = s.at
        x, y = {"left": (left, top + along * h), "right": (left + w - 1, top + along * h), "top": (left + along * w, top), "bottom": (left + along * w, top + h - 1)}.get(side, (left + w / 2, top + h / 2))
        return Pointer(s, *held(s, x, y))

    def home(self, x, y):
        """The place on this computer's monitors that is nearest to this one, a little inside."""
        return min((inner(s, x, y) for s in self.own), key=lambda p: (p[0] - x) ** 2 + (p[1] - y) ** 2, default=(x, y))

    def find(self, x, y, now, here):
        """(Spot, x, y) for a pointer that wants to go to this place from the monitor `now`. Where nothing stands, it stops at the edge of the one that it is on."""
        if _within(now, x, y, 0):
            return now, x, y
        for s in [*self.own, *(s for s in self.others if s.vm in here)]:
            if s is not now and _within(s, x, y, TOUCH):
                return (s, *held(s, x, y))
        return (now, *held(now, x, y))


def _within(s, x, y, much):
    left, top, w, h = s.at
    return left - much <= x < left + w + much and top - much <= y < top + h + much


def held(s, x, y):
    """The nearest place on this monitor."""
    left, top, w, h = s.at
    return min(max(x, left), left + w - 1), min(max(y, top), top + h - 1)


def inner(s, x, y, much=3):
    """The same a few pixels inside, where this computer's pointer can come back without standing on the edge that it left through."""
    left, top, w, h = s.at
    return min(max(x, left + much), left + w - 1 - much), min(max(y, top + much), top + h - 1 - much)


class Pointer:
    """The pointer on a VM's monitor on the desk. It can do what share.Pointer can, so the rest of share_agent.py need not know the difference."""

    def __init__(self, spot, x, y):
        self.spot, self.at = spot, (x, y)

    @property
    def size(self):
        return self.spot.at[2:]

    def move(self, dx, dy):
        """Within this monitor only, while something is dragged or the mouse is locked in. Returns the sides that it was pushed against, as share.Pointer.move() does."""
        left, top, w, h = self.spot.at
        x, y = self.at[0] + dx, self.at[1] + dy
        push = {"left": left - x, "right": x - (left + w - 1), "top": top - y, "bottom": y - (top + h - 1)}
        self.at = held(self.spot, x, y)
        return [(side, self.along(side)) for side in sorted(push, key=push.get, reverse=True) if push[side] > 0]

    def from_edge(self, side):
        left, top, w, h = self.spot.at
        return {"left": self.at[0] - left, "right": left + w - 1 - self.at[0], "top": self.at[1] - top, "bottom": top + h - 1 - self.at[1]}[side]

    def along(self, side):
        left, top, w, h = self.spot.at
        return (self.at[1] - top) / h if side in ("left", "right") else (self.at[0] - left) / w

    def place(self):
        """For the VM: 0 to 65535 across all of its screens, in the middle of a pixel."""
        _vm, (left, top, _w, _h), (ix, iy), (w, h) = self.spot
        return tuple(min(max(int((int(at - start + inside) + 0.5) * 65536 / whole), 0), 65535) for at, start, inside, whole in ((self.at[0], left, ix, w), (self.at[1], top, iy, h)))
