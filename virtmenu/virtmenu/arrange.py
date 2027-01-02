"""Where the monitors of a VM go in one picture: as they stand on the VM's desktop, if that is known, or side by side."""


def _overlap(a, b):
    """The area that two rectangles have in common. Both are (x, y, width, height)."""
    across = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    down = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return max(across, 0) * max(down, 0)


def desktop(monitors):
    """Where these monitors stand on the VM's desktop: [(x, y, width, height)], in pixels of the first one. Empty when that is not known of each, or makes no
    sense. monitors: as for arrange()."""
    if not monitors or not all(m[2] for m in monitors):
        return []
    _x, _y, whole_w, whole_h = monitors[0][2]
    out = [(x / pw * whole_w, y / ph * whole_h, w / pw * whole_w, h / ph * whole_h) for w, h, (x, y, pw, ph) in monitors]
    # An overlap is the same picture on two monitors, or a measurement that went wrong.
    return [] if any(_overlap(a, b) > 0.02 * min(a[2] * a[3], b[2] * b[3]) for i, a in enumerate(out) for b in out[:i]) else out


def arrange(monitors):
    """monitors: [(width, height, place)], place: (x, y, width and height of the whole desktop), in pixels of that monitor, or None.
    Returns ([(x, y, width, height)], (width, height) of all together). The unit is a pixel of the first monitor."""
    if not monitors:
        return [], (0, 0)
    out = desktop(monitors) if len(monitors) > 1 else []
    if not out:                                 # nothing usable: side by side always shows every screen
        at = 0
        for w, h, _place in monitors:
            out.append((at, 0, w, h))
            at += w
    left, top = min(r[0] for r in out), min(r[1] for r in out)
    out = [(x - left, y - top, w, h) for x, y, w, h in out]
    return out, (max(x + w for x, _y, w, _h in out), max(y + h for _x, y, _w, h in out))


def numbered(count, main, simulated=()):
    """The monitors, from 0, in the order in which people see them. Screen 1 is the desktop's main one. main: from 1, 0: not known.

    simulated: those that are not on a real graphics card. They come last and are never Screen 1 beside a real one, also when the VM
    calls one of them its main screen. Windows often does that, because the simulated screen was there first, at boot, and then it is
    an abandoned one: what people work with is on the card.
    """
    return sorted(range(count), key=lambda i: (i in simulated, i != main - 1, i))


MAIN_SCREEN = "main"      # a choice that follows the VM's main screen, wherever the desktop has it


def picked(choice, count, main, simulated=(), lacking=()):
    """The one monitor to show, from 0, or None for all of them in one picture.

    choice: MAIN_SCREEN, the number of a monitor from 0, or None for all. main: from 1, 0: not known.
    lacking: monitors, from 0, that don't show the VM itself now, because they have no picture or are covered with another one, see PicturePane.lacking.
    Nobody is brought to one of those while another has the VM's picture. Who picks it gets it all the same.
    A monitor that is gone gives way to the main screen and not to all of them, because the person sees all only after picking that.
    """
    if choice is None or choice != MAIN_SCREEN and choice < count:
        return choice
    order = numbered(max(count, 1), main, simulated)
    return next((i for i in order if i not in lacking), order[0])


def fit(places, whole, area, middle=True):
    """Bring the places from arrange() into an area of the window. Returns [(x, y, width, height)] in the area's own units.

    The picture gets as large as fits. middle: it stands in the middle, as in full screen, instead of at the top, where it is in the window
    right below the buttons. From side to side it is always in the middle. One scale serves both directions, so that it keeps its proportions, in
    full screen, too. The mouse needs no correction for any of this, because it is worked out from these same places.
    """
    scale = min(area[0] / whole[0], area[1] / whole[1])
    left, top = (area[0] - whole[0] * scale) / 2, (area[1] - whole[1] * scale) / 2 if middle else 0
    return [(left + x * scale, top + y * scale, w * scale, h * scale) for x, y, w, h in places]


def nearest(places, x, y):
    """The number of the place that holds this point, or that is closest to it."""
    def away(r):
        dx, dy = max(r[0] - x, 0, x - r[0] - r[2]), max(r[1] - y, 0, y - r[1] - r[3])
        return dx * dx + dy * dy
    return min(range(len(places)), key=lambda i: away(places[i]))
