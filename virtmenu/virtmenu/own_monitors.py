"""Moves this computer's own monitors, for the person who drags one of them on the page "Arrange".

Between two monitors of this computer the desktop itself decides where the mouse goes, and where windows are. A page that only remembered another arrangement would be wrong
from the first movement on. So the desktop's own display settings change instead, and the page then shows what they say, as always.

GNOME is asked through the interface that its own settings use. It keeps the change only when the person says so in its question, and takes it back by itself after some
seconds. So a mistake here can't leave a screen dark. Other desktops on X11 are asked with xrandr, which holds until the next sign-in. Elsewhere the page opens the display settings."""
import os
import subprocess

from gi.repository import Gio, GLib

from . import share
from .debug import log

NAME, PATH = "org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig"
ASK = 2                                         # keep it for good, after GNOME's question. 1 would be until the next sign-in, 0 only a check
KEEP = ("color-mode", "rgb-range")              # what else a monitor is set to. Left out, GNOME would put these back to normal


def corner(own):
    """The same places with the upper left corner of all of them at 0, 0, as every desktop wants it, and by how much that moved them: ({name: (x, y, w, h)}, (dx, dy))."""
    left, top = min(a[0] for a in own.values()), min(a[1] for a in own.values())
    return {n: (x - left, y - top, w, h) for n, (x, y, w, h) in own.items()}, (-left, -top)


def touch(a, b):
    """Whether these areas share a piece of an edge. A common corner is not enough for the mouse."""
    down, across = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]), min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    return down == 0 and across > 0 or across == 0 and down > 0


def together(areas):
    """Whether the mouse can get from each one to every other one. GNOME refuses anything else."""
    areas = list(areas)
    reached, left = areas[:1], areas[1:]
    while more := [a for a in left if any(touch(a, b) for b in reached)]:
        reached += more
        left = [a for a in left if a not in more]
    return not left


def beside(at, others, taken=()):
    """Where a monitor goes that is let go at this area: the nearest place where it stands edge to edge with another one, with their edges or middles in line when it is near that,
    and covers none. (x, y), or None when there is no other one. taken: areas that it must not cover either, though it need not touch them."""
    x, y, w, h = at
    spots = []
    for ox, oy, ow, oh in others:
        for sx in (ox - w, ox + ow):            # at its left or right, at any height where they still share a good piece
            spots += [(sx, v) for v in _line(y, oy, oh, h)]
        for sy in (oy - h, oy + oh):
            spots += [(v, sy) for v in _line(x, ox, ow, w)]
    free = [(a, b) for a, b in spots if not any(a < o[0] + o[2] and o[0] < a + w and b < o[1] + o[3] and o[1] < b + h for o in (*others, *taken))]
    return min(free, key=lambda p: ((p[0] - x) ** 2 + (p[1] - y) ** 2, p), default=None)


def _line(at, start, length, size):
    """Places along an edge: flush with either end, middle to middle, or else as near to the hand as leaves a quarter of the shorter one shared."""
    flush = (start, start + length - size, start + (length - size) // 2)
    near = min(flush, key=lambda v: abs(v - at))
    if abs(near - at) < min(length, size) / 6:
        return (near,)
    share = min(length, size) // 4
    return (*flush, round(min(max(at, start - size + share), start + length - share)))


def changed(state, own, now):
    """The arguments for GNOME's ApplyMonitorsConfig, or None when its places aren't in the same measure as ours, for example with enlarged monitors.
    state: its GetCurrentState, unpacked. own: {connector: (x, y, w, h)} as they stand now. now: the same as they shall stand."""
    serial, monitors, logical, props = state
    modes, extra = {}, {}
    for (name, *_), some, about in monitors:
        modes[name] = next((m[0] for m in some if m[6].get("is-current")), None)
        extra[name] = {k: about[k] for k in KEEP if k in about}
        if about.get("is-underscanning"):
            extra[name]["underscanning"] = True
    out = []
    for x, y, scale, turn, primary, which, _about in logical:
        names = [m[0] for m in which]           # several when they show the same
        name = next((n for n in names if n in now), None)
        if name is None or own.get(name, ())[:2] != (x, y) or not all(modes.get(n) for n in names):
            return None
        out.append((*now[name][:2], scale, turn, primary, [(n, modes[n], extra[n]) for n in names]))
    if len(out) != len(now):
        return None
    return serial, ASK, out, {"layout-mode": props["layout-mode"]} if props.get("supports-changing-layout-mode") and "layout-mode" in props else {}


def packed(serial, method, logical, props):
    """The same in the form that goes over D-Bus."""
    kinds = {"color-mode": "u", "rgb-range": "u", "layout-mode": "u", "underscanning": "b"}
    some = lambda d: {k: GLib.Variant(kinds[k], v) for k, v in d.items()}
    return GLib.Variant("(uua(iiduba(ssa{sv}))a{sv})", (serial, method, [(x, y, s, t, p, [(n, m, some(e)) for n, m, e in which]) for x, y, s, t, p, which in logical], some(props)))


def move(own, now, then):
    """Have the desktop stand like that. own, now: as in changed(). then("asked"): GNOME asks the person now. then("done"): it stands like that until the next sign-in.
    then("can't"): this desktop takes no orders. then(another text): why it said no. All at once or a moment later, but never while this window stands still."""
    if now == own:
        return
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    except GLib.Error as e:
        log.info("Moving this computer's monitors: %s", e.message)
        _xrandr(own, now, then)
        return

    def ask(method, args, heard, failed):
        def came(b, result):
            try:
                answer = b.call_finish(result).unpack()
            except GLib.Error as e:
                Gio.DBusError.strip_remote_error(e)
                failed(e)
                return
            heard(answer)
        bus.call(NAME, PATH, NAME, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, 10000, None, came)

    def known(state):
        orders = changed(state, own, now)
        if not orders:
            log.info("Moving this computer's monitors: GNOME measures them in another way: %s, and here %s", [(e[:3], [m[0] for m in e[5]]) for e in state[2]], own)
            then("can't")
            return
        still = share.STILL
        still.__enter__()                       # until a moment after the answer, because the monitors change only then

        def answered(what):
            GLib.timeout_add(500, lambda: still.__exit__() and False)
            then(what)
        ask("ApplyMonitorsConfig", packed(*orders), lambda _: answered("asked"), lambda e: answered(e.message))
    ask("GetCurrentState", None, known, lambda _e: _xrandr(own, now, then))


def _xrandr(own, now, then):
    """The X server's own way. In a Wayland session it would only reach the X server for old programs, which doesn't decide anything."""
    program = GLib.find_program_in_path("xrandr")
    if not program or os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
        then("can't")
        return
    # All in one order, so that they never cover each other or leave a gap in between
    order = [program, *(word for name, (x, y, _w, _h) in now.items() for word in ("--output", name, "--pos", f"{x}x{y}"))]
    try:
        done = subprocess.run(order, capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        then(str(e))
        return
    then("done" if not done.returncode else done.stderr.strip() or "can't")
