"""Brings the mouse to the right place in a Linux VM whose desktop has more screens than the one that is shown.

SPICE, QEMU's own VNC and QEMU Screen show one virtual screen. The place of the mouse goes to the VM's tablet as a part of that screen, such as "in the middle". But a tablet doesn't know
about screens, and GNOME, KDE and X11 spread it over the whole desktop. As long as the virtual screen is all there is, both are the same. In a VM that also has a graphics card, or more virtual
screens, the middle of the picture was the middle of all monitors together, and people had to use the picture as a mouse pad while they watched the monitor at the card.

So this asks the VM how its screens stand, works out where the point is on the whole desktop, and sends that. It goes through QEMU's monitor and not through the display's own connection,
because VNC, SPICE and QEMU's line count in pixels of the one screen. With a desktop 5760 pixels wide behind a screen of 1280, the mouse could only go in steps of 4 or 5 pixels.

The VM is asked through its guest agent, so its helper isn't needed. Some systems don't answer: SELinux, in Fedora and its relatives, doesn't let the agent ask the desktop, and a new VM may have
no agent. Then it is found out by trying, see measure(): the mouse is sent to a few places of the whole desktop, and QEMU's line says where the VM's pointer then is on its screen. With neither, everything
stays as it was. SPICE needs none of this in a VM with SPICE's agent, which puts the mouse right inside the VM. So there only VNC and QEMU Screen were off. Windows is left alone: it doesn't spread a tablet over all of its monitors,
but keeps it on the main one, so there is nothing to work out here."""
import collections
import json
import math
import queue
import re
import threading
import time

import libvirt
from gi.repository import Gdk

from . import guest
from .debug import log

try:                                            # it belongs to python3-libvirt
    import libvirt_qemu
except ImportError:
    libvirt_qemu = None

WHOLE = 0x7fff                                  # QEMU's monitor gives places as a part of this
FRESH = 5                                       # seconds that an answer counts while the mouse moves. The person can move the VM's monitors at any time
PATIENCE, SETTLE = 0.3, 0.05                    # seconds for the VM's pointer to come after the mouse was sent, and for it to stand still
AGAIN = 20                                      # seconds until the next try when the VM didn't answer
CHECK = 60                                      # seconds between two looks whether a place that was found by trying is still right
LONGEST = 10                                    # seconds for one answer
NAMES = {1: "left", 2: "middle", 3: "right", 8: "side", 9: "extra"}         # GTK's numbers of the buttons, and QEMU's words
WHEEL = {Gdk.ScrollDirection.UP: "wheel-up", Gdk.ScrollDirection.DOWN: "wheel-down", Gdk.ScrollDirection.LEFT: "wheel-left", Gdk.ScrollDirection.RIGHT: "wheel-right"}

# Runs as root in the VM. It finds who is at the screen, also the sign-in, and asks that person's desktop: GNOME, then KDE, then the X server. The first line of the answer says which one it was.
# Everything here only reads.
ASK = r"""
s=$(loginctl show-seat seat0 -p ActiveSession --value) && [ -n "$s" ] || exit 3
u=$(loginctl show-session "$s" -p User --value) && [ -n "$u" ] || exit 3
as() { setpriv --reuid="$u" --regid="$(id -g "$u" 2>/dev/null || echo "$u")" --clear-groups env XDG_RUNTIME_DIR=/run/user/$u DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$u/bus LC_ALL=C.UTF-8 "$@" 2>/dev/null; }
bus() { as busctl --user --json=short --auto-start=no --timeout=2 call "$1" "$2" "$1" "$3"; }
a=$(bus org.gnome.Mutter.DisplayConfig /org/gnome/Mutter/DisplayConfig GetCurrentState) && [ -n "$a" ] && { echo GNOME; echo "$a"; exit 0; }
a=$(bus org.kde.KWin /KWin supportInformation) && [ -n "$a" ] && { echo KDE; echo "$a"; exit 0; }
for p in $(pgrep -U "$u"); do
    e=$(tr '\0' '\n' < /proc/$p/environ 2>/dev/null) || continue
    d=$(echo "$e" | sed -n 's/^DISPLAY=//p') k=$(echo "$e" | sed -n 's/^XAUTHORITY=//p')
    [ -n "$d" ] || continue
    a=$(as env DISPLAY="$d" ${k:+XAUTHORITY="$k"} xrandr --current) && [ -n "$a" ] && { echo X11; echo "$a"; exit 0; }
done
exit 4
"""


# ---- what the desktops answer. Each gives {name of the screen: (x, y, width, height)} in the desktop's own units

def of_gnome(text):
    """GetCurrentState: (serial, monitors, [(x, y, scale, turned, main, [(plug, ...)], settings)], settings)."""
    _serial, monitors, places, settings = json.loads(text)["data"]
    pixels = settings.get("layout-mode", {}).get("data") == 2               # the desktop is measured in real pixels, whatever is enlarged
    sizes = {m[0][0]: mode[1:3] for m in monitors for mode in m[1] if mode[6].get("is-current", {}).get("data")}
    out = {}
    for x, y, scale, turned, _main, plugs, *_ in places:
        for plug, *_ in plugs:
            if plug in sizes:
                w, h = sizes[plug][::-1] if turned & 1 else sizes[plug]     # a quarter turn swaps them
                out[plug] = (x, y, *((w, h) if pixels else (round(w / scale), round(h / scale))))
    return out


def of_kde(text):
    """KWin tells it as a text for people. A screen that is switched off has a name and no geometry, so each geometry belongs to the last name before it."""
    screens = json.loads(text)["data"][0].partition("\nScreens\n")[2]
    out, name = {}, None
    for line in screens.splitlines():
        if line.startswith("Name: "):
            name = line[6:].strip()
        elif name and (m := re.match(r"Geometry: (-?\d+),(-?\d+),(\d+)x(\d+)", line)):
            out[name], name = tuple(map(int, m.groups())), None
    return out


def of_x11(text):
    return {m[1]: (int(m[4]), int(m[5]), int(m[2]), int(m[3])) for m in re.finditer(r"^(\S+) connected (?:primary )?(\d+)x(\d+)([+-]\d+)([+-]\d+)", text, re.M)}


READ = {"GNOME": of_gnome, "KDE": of_kde, "X11": of_x11}


def screens_in(answer):
    """What ASK printed, as {name: place}. {} when it can't be understood, because a guess would move the mouse somewhere else."""
    kind, _, text = answer.partition("\n")
    try:
        return {n: p for n, p in READ[kind](text).items() if min(p[2:]) > 0}
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):
        return {}


def part_of(screens):
    """(left, top, width, height) of the virtual screen that QEMU shows, as parts of the whole desktop. None when there is nothing to correct.

    QEMU shows the first of the virtual cards. Linux finds the cards in the order of their places in the VM and counts these screens through, so that is the Virtual-… with the lowest number.
    When it isn't on the desktop, because the helper took it off, no place on it leads anywhere, and the mouse is left as it is."""
    virtual = sorted((tuple(map(int, re.findall(r"\d+", n))), n) for n in screens if n.startswith("Virtual"))
    if not virtual or len(set(screens.values())) < 2:       # one place, or the same picture on all of them
        return None
    left, top = min(p[0] for p in screens.values()), min(p[1] for p in screens.values())
    wide, high = max(p[0] + p[2] for p in screens.values()) - left, max(p[1] + p[3] for p in screens.values()) - top
    x, y, w, h = screens[virtual[0][1]]
    return (x - left) / wide, (y - top) / high, w / wide, h / high


def cards_in(root):
    """How many virtual graphics cards a definition has. Each of them is one more screen of the desktop."""
    return sum(m.get("type") != "none" for m in root.iterfind("devices/video/model"))


def on_picture(point, area, size, scale=None):
    """The point as a part of the VM's picture, from 0 to 1 each way. area: (width, height) of the display. size: of the VM's screen. The picture is in the middle, as large as fits.
    scale: units of the display for a pixel of the VM, when it has its real size. Beside the picture, the nearest edge counts, as in every display."""
    k = scale or min(area[0] / size[0], area[1] / size[1])
    return tuple(min(max((p - (a - s * k) / 2) / (s * k), 0), 1) for p, a, s in zip(point, area, size, strict=True))


def events_at(part, spot):
    """QEMU's words for a point of the picture. part: from part_of(). spot: from on_picture()."""
    return [{"type": "abs", "data": {"axis": axis, "value": min(WHOLE, math.floor((part[i] + spot[i] * part[i + 2]) * WHOLE + 0.5))}} for i, axis in enumerate("xy")]


# ---- finding it out by trying

GRID = [(u, v) for v in (0.3, 0.7, 0.1, 0.9) for u in (0.42, 0.58, 0.25, 0.75, 0.08, 0.92)]      # close enough together to hit a screen that has a sixth of the desktop's width


def measure(look, size):
    """Where the shown screen is on the whole desktop, as part_of() gives it, or None when that can't be found out.
    look(u, v): sends the mouse to this part of the whole desktop and returns where the pointer is on the shown screen, in pixels, or None when it isn't there. size: of the shown screen.

    Two points with both of their places give the scale and the beginning. The first two are close together, because nobody knows yet how far the screen goes. What they give is only good enough to
    find two that are far apart, and those give the answer."""
    first = next(((p, at) for p in GRID if (at := look(*p))), None)
    if not first:
        return None
    (u, v), at = first

    def line(p, a, q, b):
        """(beginning, length) of the screen each way, from two points and their places."""
        out = []
        for i in (0, 1):
            if abs(a[i] - b[i]) < 2:
                return None
            scale = (q[i] - p[i]) / (b[i] - a[i])
            out.append((p[i] - a[i] * scale, size[i] * scale))
        return out

    rough = None
    for du, dv in ((0.04, 0.04), (-0.04, -0.04), (0.04, -0.04), (-0.04, 0.04)):
        other = look(u + du, v + dv)
        rough = other and line((u, v), at, (u + du, v + dv), other)
        if rough:
            break
    if not rough or min(n for _b, n in rough) <= 0:
        return None
    near, far = (tuple(min(max(b + n * k, 0.002), 0.998) for b, n in rough) for k in (0.15, 0.85))
    a, b = look(*near), look(*far)
    fine = a and b and line(near, a, far, b)
    if not fine or min(n for _b, n in fine) <= 0 or max(n for _b, n in fine) > 1.05:
        return None
    (x, w), (y, h) = fine
    return x, y, w, h


def tip(shape):
    """Where the point of the VM's pointer is in its picture. shape: see qemu_screen.Feed: (number, pixels with four bytes each, its middle x and y, width, height). Linux can leave the middle out.
    The arrow's point is then its first visible pixel from the top left corner."""
    _n, pixels, mx, my, w, h = shape
    if mx or my or len(pixels) < w * h * 4:
        return mx, my
    return min(((x + y, x, y) for y in range(h) for x in range(w) if pixels[(y * w + x) * 4 + 3] > 100), default=(0, 0, 0))[1:]


def settle(part, size, point):
    """The place from measure(), once it is known what the VM means by the place of its pointer. point: tip().

    Some versions of Linux mean the arrow's point, others the corner of its picture. Fedora 45 means the corner, and every click was 8 pixels off. Nothing says which it is. But a screen almost
    always touches an edge of the whole desktop, at least the upper or the lower one. So the meaning with which it does is the right one."""
    def off(p):
        return min(min(abs(p[i]), abs(p[i] + p[i + 2] - 1)) / p[i + 2] * size[i] for i in (0, 1))       # pixels to the nearest edge
    other = tuple(part[i] - point[i] / size[i] * part[i + 2] for i in (0, 1)) + tuple(part[2:])
    return min(part, other, key=off)


# ---- the mouse of one display

class Aim:
    """Takes the mouse from a display while the VM has several screens, and leaves it to the display otherwise."""

    def __init__(self, name, dom, size, actual, line=None):
        """name: for the log. dom: gives libvirt's object of the VM, in any thread. size: gives the size of the VM's screen in pixels, or None. actual: whether the picture has its real size.
        line: (take, give back) of QEMU's line, see Screens.take_feed(). None where the VM has none."""
        self.name, self.dom, self.size, self.actual = name, dom, size, actual
        self.part, self.asked, self.asking, self.closed = None, -AGAIN, False, False
        self.line, self.hand, self.found = line, False, None        # hand: the person's mouse has been here. found: the place that was found by trying
        self.feeling = self.held = False        # feeling: it tries just now, and the person's movements would mix with that. held: a button is down
        self.told = None                        # the answer for which a click is in the log already
        self.pressed, self.wheel, self.jobs, self.sender, self.said = set(), [0.0, 0.0], queue.Queue(), None, None
        self.ask()                              # so that the answer is there before the mouse is

    def watch(self, widget):
        """For the displays that have their own way with the mouse. Ours come first, and what returns True never reaches them."""
        widget.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        for signal, fn in (("motion-notify-event", self.motion), ("button-press-event", self.button), ("button-release-event", self.button), ("scroll-event", self.scroll)):
            widget.connect(signal, fn)
        for signal in ("focus-out-event", "unmap"):
            widget.connect(signal, lambda *_: self.let_go())

    # -- what the VM says about its screens

    def ask(self):
        """In a thread of its own, because the VM can take seconds. Called at each movement, and does nothing while the last answer is fresh."""
        if not self.asking and not self.closed and time.monotonic() > self.asked:
            self.asking = True
            threading.Thread(target=self._ask, daemon=True, name=f"Screens of {self.name}").start()

    def _ask(self):
        part, wait, why, screens = None, AGAIN, "", {}
        try:
            code, out = guest.Agent(self.dom()).run("/bin/sh", "-c", ASK, wait=LONGEST)
            screens = screens_in(out) if not code else {}
            part, wait = part_of(screens), FRESH if screens else AGAIN
            why = ", ".join(f"{n} {w} x {h} at {x}, {y}" for n, (x, y, w, h) in screens.items()) or "the VM's desktop doesn't tell"
        except Exception as e:                  # the agent is missing, forbids programs, or the VM went off. Without an answer the mouse works as before
            why = f"the VM can't be asked: {e}"
        # Only once the person's mouse is here. It may be on the monitor of the VM's card until then, with a mouse of its own
        if not screens and self.line and self.hand and not self.held and not self.closed:
            try:
                self.feeling = True
                part, more = self._feel()
            except Exception as e:              # the VM went off, or its QEMU takes no places
                part, more = None, f"Trying ended: {e}"
            finally:
                self.feeling = False
            self.found, wait = part, CHECK if part else AGAIN
            if part and max(abs(a - b) for a, b in zip(part, (0, 0, 1, 1), strict=True)) < 0.01:
                part = None                     # this screen is the whole desktop
            why += f". {more}"
        if why != self.said:                    # not every five seconds
            self.said = why
            log.info("The mouse in %s: %s. %s", self.name, why, "It is worked out for the whole desktop" if part else "It goes as the display sends it")
        self.part, self.asked, self.asking = part, time.monotonic() + wait, False

    def _feel(self):
        """Find the place by trying. Returns (the place or None, in words for the log)."""
        take, give = self.line
        feed, nothing, began = take(), lambda _area: None, time.monotonic()
        feed.watch(nothing)
        try:
            while not feed.smooth or not feed.count:       # the line takes a moment to open
                if time.monotonic() - began > 3 or self.closed:
                    return None, "QEMU's line doesn't open"
                time.sleep(0.02)
            size = feed.size

            def look(u, v):
                before = feed.spot[0]
                self._tell([{"type": "abs", "data": {"axis": axis, "value": min(max(round(p * WHOLE), 0), WHOLE)}} for axis, p in (("x", u), ("y", v))])
                end = time.monotonic() + PATIENCE
                while feed.spot[0] == before and time.monotonic() < end:
                    time.sleep(0.005)
                while feed.spot[0] != before:       # until it stands still
                    before = feed.spot[0]
                    time.sleep(SETTLE)
                    if feed.spot[0] == before:
                        return feed.spot[1:3] if feed.spot[3] else None
                return None

            old = self.found
            if old:                             # two places that should be on the screen. Mostly they are, and nobody notices
                a, b = (look(*(old[i] + old[i + 2] * k for i in (0, 1))) for k in (0.45, 0.55))
                if a and b and all(abs((b[i] - a[i]) - size[i] * 0.1) < 4 and abs(a[i] - size[i] * 0.45) < 30 for i in (0, 1)):
                    return old, "Found by trying"
            part = measure(look, size)
            part = part and settle(part, size, tip(feed.shape))
            return part, "Found by trying: " + ", ".join(f"{100 * n:.1f}%" for n in part) if part else "Trying didn't find it, either"
        finally:
            feed.leave(nothing)
            give(feed)

    # -- what the person does

    def _spot(self, widget, e):
        size, a = self.size(), widget.get_allocation()
        if not size or min(size) < 1 or min(a.width, a.height) < 1:
            return None
        return on_picture((e.x, e.y), (a.width, a.height), size, 1 / widget.get_scale_factor() if self.actual() else None)

    def motion(self, widget, e):
        if not self.hand:                       # the first time. The answer from before can't have been found by trying
            self.hand = True
            self.asked = -AGAIN if not self.part else self.asked
        self.held = bool(e.state & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK | Gdk.ModifierType.BUTTON3_MASK))
        self.ask()
        if self.feeling:
            return True
        part, spot = self.part, self._spot(widget, e)
        if not part or not spot:
            return False
        self.send(events_at(part, spot))
        return True

    def button(self, widget, e):
        if e.type not in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):        # a double click comes a third time, as one of its own
            return bool(self.part)
        down, name = e.type == Gdk.EventType.BUTTON_PRESS, NAMES.get(e.button)
        if not down and name not in self.pressed:       # it went down before this knew the VM's screens, so the display has to end it
            return False
        part, spot = self.part, self._spot(widget, e)
        if down and (not part or not spot):
            return False
        if down:
            widget.grab_focus()                 # the display would do that, and the keys follow it
        if part and spot:
            self.send(events_at(part, spot))
            if down and part != self.told:      # one click for each answer shows in a Debug report whether the place was right. Every click would fill the log
                self.told = part
                log.info("The mouse in %s: a click at %.0f%%, %.0f%% of the shown screen went to %.0f%%, %.0f%% of the whole desktop", self.name,
                         *(100 * v for v in spot), *(100 * (part[i] + spot[i] * part[i + 2]) for i in (0, 1)))
        if name:
            (self.pressed.add if down else self.pressed.discard)(name)
            self._press(name, down)
        return True

    def scroll(self, _widget, e):
        if not self.part:
            return False
        if e.direction in WHEEL:
            self._click(WHEEL[e.direction])
            return True
        _ok, *moved = e.get_scroll_deltas()     # a touchpad sends parts of a step
        for i, (d, less, more) in enumerate(zip(moved, ("wheel-left", "wheel-up"), ("wheel-right", "wheel-down"), strict=True)):
            self.wheel[i] += d
            while abs(self.wheel[i]) >= 1:
                self._click(more if self.wheel[i] > 0 else less)
                self.wheel[i] -= 1 if self.wheel[i] > 0 else -1
        return True

    def let_go(self):
        """The person goes elsewhere. A button that stays down in the VM would drag whatever is under the mouse there."""
        for name in self.pressed:
            self._press(name, False)
        self.pressed = set()
        return False

    def _press(self, name, down):
        self.send([{"type": "btn", "data": {"button": name, "down": down}}])

    def _click(self, name):
        self._press(name, True)
        self._press(name, False)

    # -- to QEMU

    def send(self, events):
        """In order, and without waiting: each command takes a moment, and the window must not stand still for it."""
        self.jobs.put(events)
        if not self.sender:
            self.sender = threading.Thread(target=self._send, daemon=True, name=f"Mouse of {self.name}")
            self.sender.start()

    def _send(self):
        """Of several movements that wait, only the last one counts. None ends it."""
        waiting, failed = collections.deque(), False
        while True:
            waiting.append(self.jobs.get())
            while not self.jobs.empty():
                waiting.append(self.jobs.get())
            while waiting:
                events = waiting.popleft()
                if events is None:
                    return
                if events[0]["type"] == "abs" and waiting and waiting[0] and waiting[0][0]["type"] == "abs":
                    continue
                try:
                    self._tell(events)
                except libvirt.libvirtError as e:
                    if not failed:              # once, not for each movement
                        log.warning("The mouse doesn't reach %s through QEMU: %s", self.name, e)
                    failed = True

    def _tell(self, events):
        libvirt_qemu.qemuMonitorCommand(self.dom(), json.dumps({"execute": "input-send-event", "arguments": {"events": events}}), 0)

    def close(self):
        self.let_go()
        self.closed, self.part = True, None
        if self.sender:
            self.jobs.put(None)
