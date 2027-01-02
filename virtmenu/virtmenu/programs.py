"""The windows of the programs that run on this computer: which there are, where they are, and how one gets to another monitor.

On Wayland only the desktop itself knows that. GNOME is asked through a small extension of ours, data/gnome-extension. GNOME looks for new extensions only when somebody signs in, so
after the installation it takes one new sign-in. how() tells what is missing. The thinking behind the page is here, too, without GTK: see programs_pages.py for the page itself."""
import json
import os
import re
from collections import namedtuple

from gi.repository import Gio, GLib

from . import desk_more, own_monitors, wall
from .debug import log
from .desk_more import FACE, PATH, SHELL

EXTENSION = "programs@virtual-virtman"
READY, OFF, SIGN_IN, OTHER = "ready", "off", "sign in", "other"        # what how() can say

# id: GNOME's number of it. at: (x, y, width, height) on the desktop as GNOME counts it. hidden: minimized or on another workspace. large: it fills its monitor. own: it is virtual-virtman's.
# key: what GNOME tells programs apart by, the name of their .desktop file, or "". icon: that of the program, as Gio writes one down, or ""
Window = namedtuple("Window", "id app title at hidden large own key icon", defaults=(False, "", ""))
# key: of the monitor in wall.pieces(). part: which part of the monitor's width and height is left and above of the window. size: the window's own part of them, or None: it stays as large as it is
Goal = namedtuple("Goal", "key part size", defaults=(None,))


def _call(name, path, face, method, args=None):
    return Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(name, path, face, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None).unpack()


def how(name=EXTENSION):
    """name: of an extension, ours or the front/back button, see depth_gadget.py. Whether the windows can be listed and moved now. READY, OFF: the extension is there but not turned on. SIGN_IN: GNOME doesn't know it before the next sign-in. OTHER: no GNOME."""
    try:
        about, = _call(SHELL, "/org/gnome/Shell", "org.gnome.Shell.Extensions", "GetExtensionInfo", GLib.Variant("(s)", (name,)))
    except GLib.Error:
        return OTHER
    return SIGN_IN if not about else READY if about.get("state") == 1 else OFF


def turn_on(name=EXTENSION):
    """Turn the extension on for this person. It counts at once when GNOME knows it, and otherwise from the next sign-in on. Returns what how() says then."""
    settings = Gio.Settings.new("org.gnome.shell")
    now = settings.get_strv("enabled-extensions")
    if name not in now:
        settings.set_strv("enabled-extensions", [*now, name])
    away = settings.get_strv("disabled-extensions")
    if name in away:                       # turned off by hand once, which goes before the other list
        settings.set_strv("disabled-extensions", [e for e in away if e != name])
    if settings.get_boolean("disable-user-extensions"):
        settings.set_boolean("disable-user-extensions", False)
    Gio.Settings.sync()
    log.info("The extension %s for GNOME is turned on", name)
    return how(name)


def turn_off(name):
    """Turn an extension off for this person, at once. Nothing else in GNOME's lists changes."""
    settings = Gio.Settings.new("org.gnome.shell")
    settings.set_strv("enabled-extensions", [e for e in settings.get_strv("enabled-extensions") if e != name])
    Gio.Settings.sync()
    log.info("The extension %s for GNOME is turned off", name)
    return how(name)


def look():
    """([Window] from the lowest to the topmost, {monitor: (x, y, width, height)}), both as GNOME counts places. Waits for its answer, so not for the window's own thread."""
    listed, = _call(SHELL, PATH, FACE, "List")
    screens = desk_more.layout(_call(own_monitors.NAME, own_monitors.PATH, own_monitors.NAME, "GetCurrentState"))
    mine = lambda w: w["pid"] == os.getpid()    # GNOME knows this program by the name of its file
    return [Window(w["id"], "virtual-virtman" if mine(w) else str(w["app"]) or "A program", str(w["title"]), tuple(w["at"]), bool(w["hidden"]), bool(w["large"]), mine(w), str(w.get("key") or ""), str(w.get("icon") or "")) for w in json.loads(listed)], screens


def offers():
    """What the extension that GNOME runs now can do of what came later: "Drag" says when a window is dragged and let go, "Away" keeps new windows off a VM's monitor, "Covers" lets the VM's windows come in front of the programs, "Keys" sends Alt+Tab and the like to the VM, "Kept" keeps the window in front while monitors come and go. After an update GNOME goes on
    with the old extension until the person signs out. It is asked for what it offers, so this is known without any VM. None: nobody can say, because it is off or GNOME doesn't answer."""
    try:
        said, = _call(SHELL, PATH, "org.freedesktop.DBus.Introspectable", "Introspect")
    except GLib.Error:                          # the windows are listed all the same, or that says by itself what is wrong
        return None
    if 'name="List"' not in said:               # every extension of ours has that. GNOME answers with an empty description when there is none
        return None
    return {what for what in ("Drag", "Away", "Covers", "Keys", "Hold", "Snap", "Kept") if f'name="{what}"' in said}


def old_windows(have):
    """What to say when GNOME still runs an extension that can't tell a VM the programs one by one, or "". have: from offers(). Without it, each program can't have a real window there."""
    return "" if have is None or "Snap" in have else ("The VMs show programs as one picture until you have signed out of Ubuntu and in again, because GNOME loads the new part of virtual-virtman only then.")


def old_flash(have):
    """What to say when this computer's screens still flash as the VMs' monitors come and go, or "". have: from offers(). The fix is in the extension, and GNOME loads a new one only at the sign-in. That
    stood only in the log, so nobody knew why an update that ends the flash had changed nothing. The same goes for the window in front, which could fall behind another one for a second."""
    if have is not None and "Hold" in have and "Kept" not in have:
        return ("The window in front can still vanish behind another one for a second when VMs' monitors open or close. That ends once you have signed out of Ubuntu and in again, because GNOME loads the new "
                "part of virtual-virtman only then.")
    return "" if have is None or "Hold" in have else ("This computer's screens can still flash when VMs' monitors open or close. That ends once you have signed out of Ubuntu and in again, because GNOME loads the new "
                                                      "part of virtual-virtman only then.")


def place(window, at):
    """Put a window there. Returns whether it is still open."""
    return _call(SHELL, PATH, FACE, "Place", GLib.Variant("(uiiii)", (window, *at)))[0]


def front(window, at):
    """Bring a window in front of the others and give it the keys. at: where it is. The extension does this for a VM that lent a monitor, so with one of those it can be asked for any window. Without
    one, the window is only put where it is already, which raises it."""
    for name in sorted(desk_more.NAMES):
        try:
            _call(SHELL, PATH, FACE, "Act", GLib.Variant("(sus(iiii))", (name, window, "front", (0, 0, 0, 0))))
        except GLib.Error:                      # that monitor has just gone
            continue
        return
    place(window, at)


def kept():
    """The numbers of the windows that came in front by themselves while the monitors changed, and that the extension put back before anybody saw it, see Front there. Empty with one from before an update."""
    try:
        return json.loads(_call(SHELL, PATH, FACE, "Kept")[0])
    except GLib.Error as e:
        log.debug("The window in front: %s", e.message)
        return []


def screen_of(at, screens):
    """The monitor that has the largest part of this window, or None when it is on none."""
    def common(s):
        return max(0, min(at[0] + at[2], s[0] + s[2]) - max(at[0], s[0])) * max(0, min(at[1] + at[3], s[1] + s[3]) - max(at[1], s[1]))
    best = max(screens, key=lambda n: common(screens[n]), default=None)
    return best if best is not None and common(screens[best]) else None


def part_of(at, screen):
    """Where a window is on its monitor and how large: (x, y, width, height), each as a part of the monitor's own size."""
    x, y, w, h = screen
    return (at[0] - x) / w, (at[1] - y) / h, at[2] / w, at[3] / h


def snapped(part, size, steps=(wall.STEPS, wall.STEPS)):
    """The part of a monitor where a window goes that is let go there: with its corner on the grid, or flush with an edge of the monitor, and never beyond it.
    part: (x, y), size: (width, height) of the window, all as parts of the monitor. steps: squares of the grid in its width and height."""
    out = []
    for at, long, n in zip(part, size, steps):
        most = max(0, 1 - long)
        out.append(min([*(k / n for k in range(int(most * n) + 1)), most], key=lambda v: abs(v - at)))
    return tuple(out)


def landing(size, part, screen):
    """(x, y, width, height) for a window of this size on another monitor. One that is larger than the monitor gets smaller, or its edges could not be reached."""
    x, y, w, h = screen
    wide, high = min(size[0], w), min(size[1], h)
    return round(x + min(part[0] * w, w - wide)), round(y + min(part[1] * h, h - high)), wide, high


def shelf(count, wide, high, usual, least=24, gap=4):
    """(size of an icon, how many stand in a row, how many rows) for so many icons at the top of a monitor in the drawing. usual: how large they are when there is room. With many they get smaller
    instead of taking more than part of the monitor, but not smaller than least, because they have to be seen and hit. Only when even those don't fit at all, they get smaller still."""
    for size in range(int(usual), 7, -2):
        across = max(1, int((wide - gap) // (size + gap)))
        rows = max(1, -(-count // across))
        if rows * (size + gap) + gap <= high * (0.45 if size > least else 1):
            break
    return size, across, rows


def is_root(w):
    """Whether a window belongs to a program with the administrator's rights, as far as its name tells: a terminal for root has that in its title or in what GNOME goes by."""
    return bool(re.search(r"(^|\W)root([@:]|$)", w.title) or re.search(r"(^|[\W_])root([\W_]|$)", w.key, re.I))
