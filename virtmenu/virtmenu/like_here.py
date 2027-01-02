"""Full screen as if the VM ran right on this computer: its screens fill this computer's real monitors, and its desktop is arranged like them.

This is the part that only thinks: which of this computer's monitors are real and which graphics card each one is on, and which screen of the VM belongs on
which of them. spread.py opens the windows, and the helper in the VM moves the VM's screens, see IN_PLACE in helper/picture.h."""
import glob
import itertools
import os

DRM = "/sys/class/drm"
WAY = "here"                                    # what the settings have under "spread" for a VM that uses this, in place of a choice for each monitor


def plug(name):
    """The name of a connector in a form that is the same for the kernel, the X server and the desktop: HDMI-A-1 is HDMI-1 in the other two."""
    kind, _dash, number = name.rpartition("-")
    return ({"HDMI-A": "HDMI", "HDMI-B": "HDMI", "DVI-A": "DVI", "DVI-D": "DVI", "DVI-I": "DVI"}.get(kind, kind), number)


def cards_of(names, base=DRM):
    """{monitor: address of its graphics card on the PCI bus}, "" for one that is on no real card, such as a simulated monitor. Monitors that the kernel
    doesn't list under this name are left out, because nothing is known about them. names: what the desktop calls its monitors."""
    seen = {}
    for path in sorted(glob.glob(f"{base}/card*-*")):
        try:
            with open(f"{path}/status", encoding="utf-8") as f:
                if f.read().strip() != "connected":
                    continue
        except OSError:                         # unplugged at this moment
            continue
        device = os.path.realpath(f"{path}/device/device")      # the connector's card, and what that card is
        on_bus = os.path.basename(os.path.realpath(f"{device}/subsystem")) == "pci"
        seen.setdefault(plug(os.path.basename(path).split("-", 1)[1]), []).append(os.path.basename(device) if on_bus else "")
    # Two cards can each have a DP-1. The desktop then gives one of them another name, and which one is not known. Being real is what counts, so any will do.
    return {n: max(seen[plug(n)]) for n in names if plug(n) in seen}


def real(monitors, cards):
    """The monitors on real graphics cards. A monitor of which nothing is known counts as real, and when none would be left, all of them stay."""
    return {m: a for m, a in monitors.items() if cards.get(m, "?")} or dict(monitors)


def _middle(area):
    x, y, w, h = area
    return x + w / 2, y + h / 2


def _unlike(here, there, main_here, main_there):
    """How badly a screen of the VM fits a monitor: how differently it stands beside the main one, and how different its size is. Both are measured
    in main monitors, so that a VM with small screens can still be the same arrangement."""
    (ax, ay), (bx, by) = _middle(here), _middle(main_here)
    (cx, cy), (dx, dy) = _middle(there), _middle(main_there)
    across = (ax - bx) / main_here[2] - (cx - dx) / main_there[2]
    down = (ay - by) / main_here[3] - (cy - dy) / main_there[3]
    size = abs(here[2] / here[3] - there[2] / there[3]) + abs(here[2] / main_here[2] - there[2] / main_there[2])
    return abs(across) + abs(down) + size / 4


def matched(monitors, main, screens, order):
    """{monitor: screen of the VM}. The VM's main screen goes on this computer's main monitor, and each other one where it stands most like it does in the VM.

    monitors: {name: (x, y, width, height)}, main: the name of the main one. order: the VM's screens as they are numbered for the person, its main one
    first. screens: {screen: (x, y, width, height)} on the VM's desktop, or {} when that is not known. Then they go by their numbers, from left to right.
    More monitors than screens: the ones that fit worst are left out. More screens than monitors: the same with those."""
    if not monitors or not order:
        return {}
    main = main if main in monitors else min(monitors, key=lambda m: (monitors[m][:2], m))
    others = sorted((m for m in monitors if m != main), key=lambda m: (monitors[m][0], monitors[m][1], m))
    rest = [s for s in order[1:]]
    out = {main: order[0]}
    if not all(s in screens for s in order):
        return {**out, **dict(zip(others, rest))}
    cost = {(m, s): _unlike(monitors[m], screens[s], monitors[main], screens[order[0]]) for m in others for s in rest}
    few, many, turn = (others, rest, False) if len(others) <= len(rest) else (rest, others, True)
    # All ways are tried, which is quick for the numbers that occur: a VM has at most 8 screens here.
    ways = ([(b, a) if turn else (a, b) for a, b in zip(few, way)] for way in itertools.permutations(many, len(few)))
    return {**out, **dict(min(ways, key=lambda way: sum(cost[p] for p in way)))}


def overlap(a, b):
    """Whether two areas (x, y, width, height) have more than an edge in common."""
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def wanted(at, monitors, count, stands=None, desk=None):
    """[(screen, area or None)] for every screen of the VM: where the monitor stands that shows it. See Memory.place_like().

    A screen that this computer doesn't show can still be a real monitor, plugged into the VM's card and standing on the same desk. So it keeps its place beside
    the others, measured from the first one of at, which has the VM's main screen. Only where one of this computer's monitors is, it can't stay:
    None, and the helper puts it at the right end. stands: {screen: area} on the VM's desktop now.

    desk: {screen: area} for the ones whose monitor the person has put in place on the page "Arrange". That is where it really stands, so it counts more
    than where the VM has it."""
    where = {s: monitors[m] for m, s in at.items() if m in monitors}
    first = next(iter(where), None)
    for s, area in (desk or {}).items():
        if s not in where and s < count and not any(overlap(area, other) for other in where.values()):
            where[s] = tuple(area)
    if stands and first in stands:
        (x, y, w, h), (ox, oy, ow, oh) = where[first], stands[first]
        for s, (sx, sy, sw, sh) in sorted(stands.items()):
            area = (round(x + (sx - ox) * w / ow), round(y + (sy - oy) * h / oh), round(sw * w / ow), round(sh * h / oh))
            if s not in where and not any(overlap(area, other) for other in where.values()):
                where[s] = area
    return [(s, where.get(s)) for s in range(count)]


def told(at, monitors, cards, names, left_out):
    """What goes where, in words, for the log and for the person. names: {address of a card: its name}."""
    lines = []
    for m, s in at.items():
        x, y, w, h = monitors[m]
        card = names.get(cards.get(m), "")
        lines.append(f"{m}{f' on {card}' if card else ''}, {w} x {h} at {x}, {y}: monitor {s + 1} of the VM")
    return "; ".join(lines) + (f". Without a screen of the VM: {', '.join(left_out)}" if left_out else "")
