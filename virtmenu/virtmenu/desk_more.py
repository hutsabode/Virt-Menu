"""One more monitor for this computer's own desktop, shown on a monitor of a VM.

GNOME can add a monitor to the desktop that has no cable: a virtual one, whose picture goes to a program. Here that program is virtual-virtman, which sends it on to a monitor at a VM's
graphics card, see lend.py. The desktop then simply is one monitor larger. Every program that runs on this computer can go there, also one that is open already, because its window
only moves from one monitor to another. The program itself stays where it was, and with it its sound, MIDI and files.

Why GNOME's own interface and not the portal that desk_cast.py uses: the portal gives no say in the size, asks a question for each monitor, and doesn't tell which monitor it made. GNOME's own
remote desktop uses the same interface. Other desktops don't have it, and missing() says so.

Around a program there, the VM's own desktop can stay in sight. Then the helper in the VM covers its monitor only where a window is, and our extension in GNOME says where that is. It also
hears the mouse and the keys that the person uses beside the windows, and those go to the VM. So one mouse serves both: this computer's own pointer over a program, the VM's beside it.

    More      all such monitors together, and where they stand beside the real ones
    Extra     one of them: a picture for a lend.Loan, like FromVnc

Adding a monitor makes GNOME forget how the real ones stand: it puts all of them in one row. So More notes their places before and puts them back at once. There is no GTK in this file."""
import contextlib
import ctypes
import json
import math
import threading
import time

from gi.repository import Gio, GLib

from . import desk_cast, haste, own_monitors, share
from .debug import log
from .picture_memory import BUTTON, KEY, MOVE_TO, WHEEL

# Our small extension inside GNOME, see data/gnome-extension. programs.py uses it, too
DRAG_TO, DROP = 101, 102        # kinds of Input that only the extension has: this computer's mouse while it drags a program on that monitor, see Extra._typed()
ASKED = {1: "place", 2: "move", 3: "front", 4: "close", 5: "small", 6: "back", 7: "large"}        # ASKED_* in helper/show.h
SHELL, PATH, FACE = "org.gnome.Shell", "/org/virtmenu/Windows", "org.virtmenu.Windows"
REMOTE, REMOTE_PATH = "org.gnome.Mutter.RemoteDesktop", "/org/gnome/Mutter/RemoteDesktop"
CAST, CAST_PATH = "org.gnome.Mutter.ScreenCast", "/org/gnome/Mutter/ScreenCast"
NO_POINTER, POINTER_IN_IT = 0, 1                # whether GNOME draws the mouse pointer into the picture. Otherwise our extension tells where it is, and nothing waits for a picture
UNTIL_SIGN_OUT = 1                              # own_monitors.ASK would keep it for good and ask the person first. These places are only for as long as the monitor is there
FASTEST = 60                                    # pictures a second. Somebody works there, so it is more than for the small picture of desk_cast.py
MOST = 144                                      # pictures a second, for a VM's monitor that is faster than FASTEST. See rate_for()
SETTLED = 0.4                                   # seconds without another change of the monitors, before pictures are taken anew. See Extra._link()
POINTER_MOST = 128                              # pixels of the pointer's longer side, see PIC_CURSOR_MAX in helper/picture.h
WAIT = 8                                        # seconds in which GNOME has to make the monitor
# A mouse button that a VM pressed here and never let go makes this whole desktop deaf: the pointer still moves, but no window, no menu and no other mouse gets a click, until the monitor is given back.
# That happens when the VM's helper closes the window of a program while the button is down on it: the end of the click then belongs to no window there, and nobody tells it here. So it is let go here
WINDOW_GONE = 0.5                               # seconds after the window that was pressed has left the VM's monitor. The end of an ordinary click comes sooner
QUIET = 10                                      # seconds with a button down in which the VM's mouse didn't move at all. A hand that drags or holds something doesn't lie so still
BUTTONS = {1: 0x110, 2: 0x112, 3: 0x111, 4: 0x113, 5: 0x114}           # the helper's numbers of the mouse buttons, and Linux' own: left, middle, right, side, extra

DELETE, CTRLS, ALTS = 111, {29, 97}, {56, 100}   # Linux' numbers of these keys, the left and the right one

NAMES = set()                                   # what the desktop calls these monitors. spread.monitors_of() leaves them out, because no VM is to be shown on them


def missing():
    """Why this computer can't do it, as a sentence, or "" when it can. Waits for the desktop's answer, but that comes at once."""
    if packages := desk_cast.missing():
        from . import distro
        return f"This computer still needs {', '.join(distro.package(p) for p in packages)}. In a terminal: {distro.how_to_install(*packages)}"
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        if bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", (CAST,)), None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]:
            return ""
    except GLib.Error as e:
        log.info("One more monitor for the desktop: %s", e.message)
    return "Only GNOME can add a monitor to its desktop in this way so far, and this desktop is another one."


def layout(state):
    """{first name of a monitor: (x, y, width, height)} as GNOME counts them. state: GetCurrentState, unpacked."""
    _serial, monitors, logical, props = state
    sizes = {name: next((m[1:3] for m in modes if m[6].get("is-current")), (0, 0)) for (name, *_), modes, _about in monitors}
    out = {}
    for x, y, scale, turn, _primary, which, _about in logical:
        w, h = sizes[which[0][0]]
        if turn % 2:                            # on its side
            w, h = h, w
        by = scale if props.get("layout-mode", 1) == 1 else 1           # 2: places are counted in real pixels, whatever the scale is
        out[which[0][0]] = x, y, round(w / by), round(h / by)
    return out


def wanted(base, own, area):
    """Where a VM's monitor stands, in GNOME's measure. base: layout() of the real monitors. own: the same monitors as the page Arrange has them, which differs on enlarged desktops.
    area: the VM's monitor there, or None when it has no place yet: then it goes to the right of all."""
    both = [n for n in base if n in own]
    if area is None or not both:
        return max(x + w for x, _y, w, _h in base.values()), min(y for _x, y, _w, _h in base.values())
    away = lambda n: abs(own[n][0] + own[n][2] / 2 - area[0] - area[2] / 2) + abs(own[n][1] + own[n][3] / 2 - area[1] - area[3] / 2)
    near = min(both, key=away)                  # with several scales the closest one gives the best fit
    (x, y, w, _h), (ox, oy, ow, _oh) = base[near], own[near]
    return round(x + (area[0] - ox) * w / ow), round(y + (area[1] - oy) * w / ow)


def taken_by(base, own, areas):
    """These areas of the page Arrange in GNOME's measure, as wanted() has them: where VMs' monitors stand on the desk."""
    out = []
    for area in areas:
        x, y = wanted(base, own, area)
        right, _down = wanted(base, own, (area[0] + area[2], *area[1:]))          # with the same scale on the whole desktop. With several, it is near enough to keep out of the way
        wide = max(right - x, 1)
        out.append((x, y, wide, round(area[3] * wide / area[2])))
    return out


def places(base, extras, taken=(), anywhere=()):
    """{name: (x, y, width, height)} of all monitors with these extra ones. extras: {name: (x, y, width, height) that it would like to have}. Every monitor has to touch another one, or
    GNOME refuses all of it, so each goes to the nearest place where it does.
    anywhere: the names of those without a place of their own, as those of MeshCentral computers. They keep out of taken, the places of VMs' monitors: one of them stood in front of a VM's monitor,
    and the mouse couldn't go to the VM any more. They come last, so that they don't take the place of one that has its own."""
    out = dict(base)
    for name, (x, y, w, h) in sorted(extras.items(), key=lambda e: e[0] in anywhere):
        keep = taken if name in anywhere else ()
        out[name] = (*(own_monitors.beside((x, y, w, h), list(out.values()), keep) or own_monitors.beside((x, y, w, h), list(out.values()))), w, h)
    return own_monitors.corner(out)[0]


def rate_for(turns):
    """How many turns a second the extra monitor makes, for a VM's monitor with so many. 0: not known.

    The same, if possible. Programs draw at the turns of their own monitor, and the VM shows what it gets at the turns of its one. With two different numbers, a film's pictures stay for an uneven
    number of turns, and movement jitters. The number also is the most pictures that GNOME hands over each second, so a very fast monitor gets every second turn: a film fits those just as well."""
    turns += turns % 10 in (3, 9)               # Windows rounds 59.94 and 119.88 down, and 143.9
    while turns > MOST:
        turns = round(turns / 2)
    return max(turns, FASTEST)


def orders(state, now):
    """The arguments for GNOME's ApplyMonitorsConfig that put the monitors at these places, or None when they stand like that already. now: as from places()."""
    serial, monitors, logical, props = state
    if {n: a[:2] for n, a in layout(state).items()} == {n: a[:2] for n, a in now.items()}:
        return None
    modes = {name: next((m[0] for m in some if m[6].get("is-current")), "") for (name, *_), some, _about in monitors}
    extra = {name: {**{k: about[k] for k in own_monitors.KEEP if k in about}, **({"underscanning": True} if about.get("is-underscanning") else {})} for (name, *_), _some, about in monitors}
    out = [(*now[which[0][0]][:2], scale, turn, primary, [(m[0], modes[m[0]], extra[m[0]]) for m in which]) for _x, _y, scale, turn, primary, which, _about in logical]
    return serial, UNTIL_SIGN_OUT, out, {"layout-mode": props["layout-mode"]} if props.get("supports-changing-layout-mode") and "layout-mode" in props else {}


def same_spot(at, before, now):
    """Where the mouse pointer has to be so that it seems not to have moved. at: where it was. before, now: layout(). None when its monitor is gone.
    It can be the same place as before: GNOME puts all monitors into one row for a moment, and that moves the pointer, too."""
    on = next((n for n, (x, y, w, h) in before.items() if x <= at[0] < x + w and y <= at[1] < y + h), None)
    if on not in now:
        return None
    return at[0] - before[on][0] + now[on][0], at[1] - before[on][1] + now[on][1]


class More:
    """All extra monitors of this desktop. Several threads use it, one for each monitor, and `turn` lets only one of them change something."""

    def __init__(self):
        self.turn, self.extras = threading.Lock(), {}           # {name: Extra}
        from .window_places import Before       # it needs programs.py, which needs this file
        self.before = Before()                  # where the windows were, for the time when a VM's monitor is given back
        self.coming = set()                     # the extras that are being made and haven't had their turn yet, see add()
        self.change = None                      # (the still picture, layout(), pointer, windows()) from before several of them came, until settle()
        self.taken = []                         # where VMs' monitors stand, as the page Arrange counts, whether they are part of this desktop or not
        self.base, self.own = {}, {}            # how the real monitors stood before the first extra one, as GNOME and as the page Arrange count them

    def note(self, own):
        """How the page Arrange has the real monitors. While there are extra ones, everything can be moved, so what counted before stays."""
        if not self.extras and not NAMES:
            self.own = dict(own)

    def shift(self, own):
        """(right, down): by how much the real monitors are moved now. An extra one at the left or above gets the corner of the desktop, which moves all others, though on the desk nothing did."""
        return next(((own[n][0] - x, own[n][1] - y) for n, (x, y, _w, _h) in self.own.items() if n in own), (0, 0)) if NAMES else (0, 0)

    def state(self, bus):
        return bus.call_sync(own_monitors.NAME, own_monitors.PATH, own_monitors.NAME, "GetCurrentState", None, None, Gio.DBusCallFlags.NONE, 5000, None).unpack()

    def arrange(self, bus):
        """Put all monitors where they belong. Called with `turn`. A refusal is no reason to stop: the monitor works at any place."""
        state = self.state(bus)
        real = {n: a for n, a in layout(state).items() if n not in self.extras}
        if set(real) != set(self.base):         # a real one was plugged in or out meanwhile. Their places of now are the only ones that are known
            self.base = real
        now = places(self.base, {n: (*wanted(self.base, self.own, e.area), *e.size) for n, e in self.extras.items() if n in layout(state)},
                     taken_by(self.base, self.own, self.taken), {n for n, e in self.extras.items() if e.area is None})
        todo = orders(state, now) if set(now) == set(layout(state)) else None
        if todo:
            try:
                bus.call_sync(own_monitors.NAME, own_monitors.PATH, own_monitors.NAME, "ApplyMonitorsConfig", own_monitors.packed(*todo), None, Gio.DBusCallFlags.NONE, 10000, None)
            except GLib.Error as e:
                log.warning("One more monitor for the desktop: GNOME refuses the places %s: %s", now, e.message)
                return
        log.info("The desktop's monitors stand like this: %s", now)

    def pointer(self, bus, to=None):
        """Where the mouse pointer is, or put it somewhere. None without our extension: then the pointer jumps, which does no harm."""
        try:
            return bus.call_sync(SHELL, PATH, FACE, "Point" if to else "Pointer", GLib.Variant("(ii)", to) if to else None, None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None).unpack()
        except GLib.Error as e:
            log.debug("The mouse pointer: %s", e.message)
            return None

    def hold_pointer(self, bus, at, before):
        """After a change: the pointer goes on where it was in the picture. A monitor added at the left moves all numbers. The pointer kept its own, and so it slid into a corner of the
        desktop, where GNOME opens its overview."""
        if at and (to := same_spot(at, before, layout(self.state(bus)))):
            right = 0                           # how often it was there in a row. GNOME moves it a moment after the monitors, so once is not enough
            for _ in range(12):                 # and it guards its corners with barriers: they stop a jump that begins there halfway, and the next one gets through
                right = right + 1 if self.pointer(bus) == to else 0
                if right == 3:
                    break
                if not right:
                    self.pointer(bus, to)
                time.sleep(0.04)

    @contextlib.contextmanager
    def same_picture(self, bus):
        """Everything that adds or takes a monitor goes on in here: this computer's own monitors keep the picture that they had, see Still in data/gnome-extension/extension.js. Otherwise what
        belongs on one of them flashes up on another one, because GNOME moves all monitors and windows on the way. Our extension ends it by itself after a few seconds, if we don't."""
        try:
            real = [n for n in layout(self.state(bus)) if n not in NAMES]
            bus.call_sync(SHELL, PATH, FACE, "Hold", GLib.Variant("(as)", (real,)), None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
        except GLib.Error as e:                 # the extension is off, or GNOME still runs the one from before an update. Then it flashes, and all else works
            log.info("The desktop's monitors change without a still picture: %s", e.message)
        try:
            yield
        finally:
            # also after a failure, because GNOME may only have answered too late. Nobody waits for this one
            bus.call(SHELL, PATH, FACE, "Release", None, None, Gio.DBusCallFlags.NO_AUTO_START, -1, None, None)

    def add(self, bus, extra, start):
        """Make one. start(): has GNOME begin. Returns its name.

        The monitors of several VMs usually come at the same time. GNOME makes each by itself, but putting everything in its place is a second change of all monitors, the real ones too, and that
        is needed only once. So each one that sees another one coming leaves it to that one, and the last one does it for all, behind one still picture."""
        with share.STILL, self.turn:            # in this order: whoever waits for the turn keeps the edges away as well, so they don't come back in between
            self.coming.discard(extra)          # it has its turn now, so nobody waits for it any more
            try:
                there = layout(self.state(bus))
                if not self.change:             # the first one: what is noted here is how all has to look in the end
                    still = self.same_picture(bus)
                    still.__enter__()
                    self.change = still, there, None, None      # at once, so that settle() ends the still picture whatever goes wrong below
                    self.change = still, there, self.pointer(bus), self.windows()
                    if self.change[3]:
                        self.before.note(*self.change[3], NAMES)
                    if not self.extras:
                        self.base = there
                start()
                end = time.monotonic() + WAIT
                while time.monotonic() < end:
                    extra.look()
                    new = [n for n in layout(self.state(bus)) if n not in there]
                    if new:
                        NAMES.add(new[0])
                        self.extras[new[0]] = extra
                        return new[0]
                    time.sleep(0.01)            # not longer, because until then the monitors stand in the wrong places
            finally:                            # also when this one failed: those before it may have left their places to it
                if not self.coming:
                    self.settle(bus)
        raise OSError("The desktop did not make another monitor.")

    def settle(self, bus):
        """Called with `turn`, after one or several monitors came: put all monitors, the pointer and the windows where they belong, and let the still picture go. Nothing to do: nothing happens."""
        if not self.change:
            return
        (still, before, at, seen), self.change = self.change, None
        try:
            self.arrange(bus)
            self.hold_pointer(bus, at, before)
            self.hold_windows(seen)
        except GLib.Error as e:                 # the new monitors work at any place
            log.info("The desktop's monitors after one more: %s", e.message)
        finally:
            still.__exit__(None, None, None)

    def windows(self):
        """programs.look(), or None without our extension: then the windows stay where GNOME puts them."""
        from . import programs
        try:
            return programs.look()
        except GLib.Error as e:
            log.debug("The places of the windows: %s", e.message)
            return None

    def hold_windows(self, seen, gone=None):
        """After a change of the monitors: every window goes on where it was on its own monitor. GNOME puts all monitors into one row for a moment, and that threw the windows of this computer's
        second monitor onto the first one, all in one heap, though nobody had touched them. seen: windows() before the change. gone: the monitor that was given back. Its windows go to
        where they were before they went to the VM.

        GNOME, and extensions that remember windows, may move them a moment later, so this looks again. It ends after a few times: two programs must not pull at a window for ever."""
        from . import programs
        was = self.before.after(*seen, gone) if seen else {}
        todo, moved = [], set()
        for _ in range(6 if was else 0):
            now = self.windows()
            todo = self.before.back(was, *now) if now else []
            if not todo and _:                  # twice, because the first look can come before GNOME moves anything
                break
            for i, at in todo:
                try:
                    programs.place(i, at)
                    moved.add(i)
                except GLib.Error as e:
                    log.info("Window %s could not go back: %s", i, e.message)
            time.sleep(0.15)
        if any(w.came for w in was.values()):
            later = threading.Timer(1.0, self.once_more, (was,))
            later.daemon = True                 # it doesn't keep a program open that ends now
            later.start()
        if moved:
            log.info("%d windows were put back to their places%s", len(moved), f", and {len(todo)} did not stay there" if todo else "")

    def once_more(self, was):
        """A moment after a VM's monitor was given back: Ubuntu's icons on the desktop are drawn anew after each change of the monitors, and then they bring forward whichever window was used last.
        That is one that came back from the VM, in front of what the person has here. So the order is put right once more, and never again after that."""
        with self.turn:
            now = self.windows()
            try:
                for i, at in self.before.back(was, *now) if now else ():
                    from . import programs
                    programs.place(i, at)
            except GLib.Error as e:             # a window that was closed meanwhile
                log.debug("The order of the windows: %s", e.message)

    def remove(self, bus, name, stop):
        """Take one away. The windows on it go back to where they were before they came to it."""
        with share.STILL, self.turn:
            self.settle(bus)                    # one that failed on its way, or goes at once, comes here while others may have left their places to it
            if name:
                self._take(bus, name, stop)
            else:                               # GNOME never made it, so no monitor changes, and there is no picture to hold
                stop()

    def _take(self, bus, name, stop):
        """The part of remove() for a monitor that is there. Called with `turn`."""
        with self.same_picture(bus):
            before = at = None
            seen = self.windows()
            try:
                before, at = layout(self.state(bus)), self.pointer(bus)
            except GLib.Error as e:             # taking it away matters more
                log.info("The desktop's monitors before one less: %s", e.message)
            stop()
            self.extras.pop(name, None)
            try:
                end = time.monotonic() + 3
                while name and name in layout(self.state(bus)) and time.monotonic() < end:
                    time.sleep(0.01)
                if name:
                    self.arrange(bus)           # GNOME brings the old places back itself when the last one goes, but not while others stay
                    self.hold_pointer(bus, at, before)
            except GLib.Error as e:
                log.info("The desktop's monitors after one less: %s", e.message)
            NAMES.discard(name)
            self.hold_windows(seen, name)


class Extra:
    """One extra monitor, as a source for a lend.Loan. It is made and read in that loan's own thread."""
    name = None                                 # what the desktop calls it, once it is there
    played = staticmethod(lambda _kind, _a, _b: None)       # gets the mouse and keys that belong to the VM's own desktop. lend.Loan sets it
    to_front = staticmethod(lambda: None)       # called when a program there was chosen here, and has to come in front of the VM's windows. lend.Loan sets it
    whole = False                               # whether the Delete key that is down belongs to Ctrl+Alt+Delete, see _typed()
    can_turn = False                            # whether the extension knows of windows of the VM that are in front of the programs
    area_now = None                             # (width, height) of it as GNOME counts places, which differs on an enlarged desktop
    dragged = None                              # the window that is being dragged: ((x, y, width, height), since when, (where it was at first, when)), also beyond this monitor. (): none. None: the extension can't tell
    older = False                               # GNOME still runs our extension as it was before an update, and that one knows nothing of parts
    filled = []                                 # the windows that fill all of it, as the log knows them
    refused = ""                                # why the extension didn't take this monitor the last time, "" when it did
    rate = FASTEST                              # turns a second of this monitor. __init__() fits it to the VM's one
    hurried = False                             # whether GStreamer's thread has asked for its place in line, see haste.py
    came = made_at = 0.0                        # when the newest picture came from GNOME, and when the one did that state() gave out last. lend.py tells the VM, see lend.HOLD
    far = None                                  # a far_rules.Manners when this monitor belongs to another real computer, see __init__()
    empty = 0.0                                 # since when no window belongs to this monitor any more, after there was one. See LendPages.watch_lending()

    def __init__(self, more, size, area=None, may=lambda: True, around=lambda: False, turns=0, away=lambda: False, front=lambda: False, own=lambda: False, keys=lambda: False, delete=None, far=None):
        """far: a far_rules.Manners when this monitor belongs to another real computer, where somebody else sits. None: it is a VM's. keys: whether shortcuts such as Alt+Tab go to the VM while the mouse is on this monitor, asked again and again. delete: presses Ctrl+Alt+Delete in the VM, see _typed(). own: whether each program gets a window of its own in the VM. front: whether the window that was clicked last is in front, be it a program or one of the VM's, asked again and again. False: always the programs. away: whether new windows shall open on the computer's own monitors when the mouse is on this one, asked again and again. around: whether the VM's own desktop shall stay in sight around the programs, asked again and again. size: in pixels, that of the VM's monitor. area: where that one stands on the page Arrange, or None. may: whether the mouse and keys that come from the VM count now."""
        from gi.repository import Gst
        Gst.init(None)
        self.Gst, self.more, self.size, self.area, self.may = Gst, more, size, area, may
        self.rate = rate_for(turns)
        self.bus, self.count, self.why, self.closed = Gio.bus_get_sync(Gio.BusType.SESSION), 0, "", False
        self.lock, self.pixels, self.shown = threading.Lock(), None, size
        self.news = threading.Event()           # set when a picture came, see rest()
        self.node, self.line, self.held, self.pressed = None, None, set(), set()
        self.away, self.told_away = away, False         # told_away: what the extension knows of it. It begins with False for each monitor
        self.front, self.own_windows = front, own
        self.keys, self.told_keys, self.delete, self.down = keys, False, delete, set()        # told_keys: as told_away. down: the keys that are down in the VM
        self.far, self.begun = far, time.monotonic()
        if far:
            far.move = lambda number, place: self.asked(number, 2, place)           # 2: ASKED_MOVE
        self.around, self.lent, self.ask_at = around, None, 0.0             # lent: what the extension was told last, None: nothing, or it has forgotten
        self.at, self.shape, self.shapes = (0, 0, 0), (0, 0, 0, 0, b""), 0          # the pointer: (visible, x, y), (its middle x and y, width, height, pixels), how many shapes there were
        self.windows, self.wait, self.had, self.given = [], False, False, None      # windows: the parts, in the picture's pixels. wait: nothing new is to be shown now. given: the last picture
        # Signals come to the loop of the thread that asked for them. This one has no loop, so it gets a context of its own, and look() turns it
        self.context, self.watches = GLib.MainContext.new(), []
        self.context.push_thread_default()
        more.coming.add(self)                   # from here on others leave the last step to this one, see More.add(). close() takes it back if it fails before its turn
        try:
            self.remote, = self._call(REMOTE, REMOTE_PATH, REMOTE, "CreateSession")
            ident = self._call(REMOTE, self.remote, "org.freedesktop.DBus.Properties", "Get", GLib.Variant("(ss)", (f"{REMOTE}.Session", "SessionId")))[0]
            cast, = self._call(CAST, CAST_PATH, CAST, "CreateSession", GLib.Variant("(a{sv})", ({"remote-desktop-session-id": GLib.Variant("s", ident)},)))
            self.apart = self._pointers()
            self.stream, = self._call(CAST, cast, f"{CAST}.Session", "RecordVirtual", GLib.Variant("(a{sv})", ({"cursor-mode": GLib.Variant("u", NO_POINTER if self.apart else POINTER_IN_IT), "is-platform": GLib.Variant("b", True)},)))
            self._watch(CAST, f"{CAST}.Stream", "PipeWireStreamAdded", self.stream, self._added)
            self._watch(REMOTE, f"{REMOTE}.Session", "Closed", self.remote, lambda _v: self._end("The desktop ended it."))
            self.name = more.add(self.bus, self, lambda: self._call(REMOTE, self.remote, f"{REMOTE}.Session", "Start"))
            log.info("One more monitor for the desktop: %s, %d x %d", self.name, *size)
            # Putting it in its place was a change of the monitors, too, and it came before anybody listened for that below. Without this, a monitor that came alone or last stayed with the memory
            # of before: GNOME gave about 28 pictures a second in bursts, with nothing in between for 150 ms, until some other monitor came or went
            self.link_at = time.monotonic() + SETTLED
            self._watch(own_monitors.NAME, own_monitors.NAME, "MonitorsChanged", own_monitors.PATH, self._changed)
            self._watch(SHELL, FACE, "Parts", PATH, self._parts_are)
            self._watch(SHELL, FACE, "Drag", PATH, self._drag_is)
            self._watch(SHELL, FACE, "Pointer", PATH, self._pointer_at)
            self._watch(SHELL, FACE, "Shape", PATH, self._pointer_is)
            self._watch(SHELL, FACE, "Front", PATH, lambda v: self.to_front() if v[0] == self.name else None)
            self._watch(SHELL, FACE, "Input", PATH, lambda v: self._typed(*v[1:]) if v[0] == self.name else None)
        except GLib.Error as e:
            self.close()
            raise OSError(f"The desktop can't add a monitor: {e.message}") from e
        except BaseException:
            self.close()
            raise

    def _call(self, name, path, face, method, args=None):
        return self.bus.call_sync(name, path, face, method, args, None, Gio.DBusCallFlags.NONE, 5000, None).unpack()

    def _watch(self, name, face, signal, path, then):
        self.watches.append(self.bus.signal_subscribe(name, face, signal, path, None, Gio.DBusSignalFlags.NONE, lambda _b, _s, _p, _i, _n, values: then(values.unpack())))

    def look(self):
        """Hear what the desktop has said since the last time, and what has gone wrong with the picture."""
        while self.context.iteration(False):
            pass
        if self.line and (m := self.line.get_bus().pop_filtered(self.Gst.MessageType.ERROR)):
            self._end(f"The picture stopped: {m.parse_error()[0].message}")
        if self.why:
            raise OSError(self.why)
        if self.link_at and time.monotonic() > self.link_at and self.line and not self.closed:
            self.link_at = 0.0
            self._link()

    def _changed(self, _values):
        """The desktop's monitors changed. Several changes come right after each other, for example a new monitor and then its place, so this waits for the last one."""
        self.link_at = time.monotonic() + SETTLED

    link_at = 0.0                               # when to begin anew, see _link(). 0: not

    def _end(self, why):
        if not self.closed:
            self.why = self.why or why

    def _added(self, values):
        """The picture is there in PipeWire. The size that is asked for here is the size that the monitor gets, and GNOME makes the monitor only then."""
        self.node = values[0]
        self._link()

    def _link(self):
        """Begin to take pictures, or begin anew.

        Anew, because each change of the desktop's monitors has GNOME and PipeWire agree on the picture again, and afterwards PipeWire 1.6 hardly gives GNOME any memory back that a picture was in.
        GNOME then has nowhere to put the next one and leaves it out. So the monitor of the first VM fell to two pictures a second as soon as a second VM got one, while this computer had nothing to do
        and every program drew as always. A new connection to the same monitor has fresh memory. The monitor itself and its windows stay, and so does the last picture."""
        if self.line:
            self.line.set_state(self.Gst.State.NULL)
        self.hurried = False                    # GStreamer takes another thread
        w, h = self.size
        self.line = self.Gst.parse_launch(f"pipewiresrc path={self.node} do-timestamp=true ! video/x-raw,format=BGRx,width={w},height={h},max-framerate={self.rate}/1 ! "
                                          "appsink name=out emit-signals=true max-buffers=1 drop=true sync=false")
        self.line.get_by_name("out").connect("new-sample", self._picture)
        self.line.set_state(self.Gst.State.PLAYING)

    def _picture(self, sink):
        """In GStreamer's thread: put the newest picture down for state()."""
        came = time.monotonic()
        if not self.hurried:
            self.hurried = True
            haste.hurry("taking pictures from the desktop")
        sample = sink.emit("pull-sample")
        if sample and not self.closed:
            how, data = sample.get_caps().get_structure(0), sample.get_buffer()
            ok, there = data.map(self.Gst.MapFlags.READ)
            if ok:
                w, h = how.get_value("width"), how.get_value("height")
                # Each look at there.data copies the whole picture, which takes a millisecond or two. So there is one look, and that copy is the one that stays
                new = bytes(there.data)
                row, line = len(new) // h, w * 4
                if row != line:                 # the graphics card may want longer lines than the picture has
                    new = b"".join(new[y * row:y * row + line] for y in range(h))
                data.unmap(there)
                with self.lock:
                    self.pixels, self.shown, self.count, self.came = new, (w, h), self.count + 1, came
                self.news.set()
        return self.Gst.FlowReturn.OK

    # -- the parts, see Lent in data/gnome-extension/extension.js

    def _lend(self, now):
        """Have the extension look after this monitor, also again after it was off, as it is while the screen is locked."""
        want = bool(self.around())
        if want == self.lent and bool(self.away()) != self.told_away:
            self._tell_away(not self.told_away)
        if want and want == self.lent and bool(self.keys()) != self.told_keys:
            self._tell_keys(not self.told_keys)
        if want == self.lent or now < self.ask_at or not self.name:
            return
        self.ask_at = now + 2
        try:
            if self.bus.call_sync(SHELL, PATH, FACE, "Lend", GLib.Variant("(sb)", (self.name, want)), None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None).unpack()[0]:
                self.lent, self.older, self.told_away, self.told_keys, self.refused = want, False, False, False, ""
                self.can_turn = want and self._knows_covers()
            else:                               # the monitor has gone, or isn't there yet
                self._refuse("it doesn't know this monitor")
                return
        except GLib.Error as e:
            # Only an extension that lacks this function and still answers to what it always knew is the one from before an update. Any other failure says nothing about it: GNOME was busy for more
            # than a second, or made a mistake. Those counted as "before an update" once, and then this computer's wallpaper covered the VM's own desktop. When it doesn't answer at all, it is off
            # now, and no window may be seen, because the screen can be locked
            self.older = e.matches(Gio.dbus_error_quark(), Gio.DBusError.UNKNOWN_METHOD) and self._answers()
            self._refuse(e.message)
            return
        try:                                    # by itself: when this failed, it seemed as if the extension had refused, and nobody asked it again
            self.area_now = self.area_now or layout(self.more.state(self.bus)).get(self.name, (0, 0, *self.size))[2:]
        except GLib.Error as e:
            log.info("One more monitor for the desktop: GNOME can't say how large %s is: %s", self.name, e.message)

    def _refuse(self, why):
        """Once for each reason in the log, because it is tried again every two seconds."""
        if why != self.refused:
            log.info("One more monitor for the desktop: GNOME can't say where the windows are on %s: %s", self.name, why)
        self.refused = why

    def _tell_away(self, away):
        self.told_away = away                   # also when it fails: an extension from before an update doesn't know it, and the page says so. See programs.offers()
        try:
            self.bus.call_sync(SHELL, PATH, FACE, "Away", GLib.Variant("(sb)", (self.name, away)), None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
        except GLib.Error as e:
            log.info("One more monitor for the desktop: GNOME can't be told where new windows shall open: %s", e.message)

    def _tell_keys(self, there):
        self.told_keys = there                  # also when it fails, for the same reason
        try:
            self.bus.call_sync(SHELL, PATH, FACE, "Keys", GLib.Variant("(sb)", (self.name, there)), None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
        except GLib.Error as e:
            log.info("One more monitor for the desktop: GNOME can't be told where Alt+Tab goes on %s: %s", self.name, e.message)

    def _typed(self, kind, a, b):
        """The mouse and the keys for the VM's own desktop, on their way to the VM. Windows takes Ctrl+Alt+Delete only from a real keyboard and never from a program such as our helper. So the VM's
        own keyboard presses that one, which QEMU makes and which a Linux VM has as well.
        DRAG_TO and DROP are this computer's mouse while it drags a program there. Only Windows with a window of its own for that program can make something of them."""
        if kind in (DRAG_TO, DROP):
            if self.programs() is None:
                return
            kind, a, b = (MOVE_TO, a, b) if kind == DRAG_TO else (BUTTON, 1, 0)
        if kind == KEY:
            again = a in self.down
            (self.down.add if b else self.down.discard)(a)
            if a == DELETE and b and not again:
                self.whole = bool(self.delete and self.down & CTRLS and self.down & ALTS)
            if a == DELETE and self.whole:      # also when it is let go after the others
                if b and not again:             # and not for each repeat of a key that is held
                    self.delete()
                return
        if not self.far:                        # the mouse and the keys from here are for the programs only, when somebody else sits there
            self.played(kind, a, b)

    def _knows_covers(self):
        """An extension from before an update couldn't say when a program is chosen again, and the programs would stay behind the VM's windows."""
        try:
            self.bus.call_sync(SHELL, PATH, FACE, "Covers", GLib.Variant("(sba(iiii))", (self.name, False, [])), None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
            return True
        except GLib.Error as e:
            log.info("One more monitor for the desktop: the programs stay in front on %s: %s", self.name, e.message)
            return False

    each = None                                 # what GNOME said about every program there: [(id, (x, y, width, height), flags, title)] in the picture's pixels, the lowest one first

    def programs(self):
        """What the VM gives a window of its own to, or None when the programs are shown as one picture."""
        # After an update, GNOME runs the old extension until the next sign-in, and one from before 1.121.0 doesn't tell the windows one by one. An empty list would make all programs vanish in the VM
        them = self.each if self.lent and self.around() and self.own_windows() else None
        return self.far.titled(them) if self.far else them

    def asked(self, number, what, place):
        """Somebody in the VM did something to the window of a program, and the program itself follows. place: in the picture's pixels. This comes in the thread that listens to the VM."""
        if not self.area_now or self.closed or what not in ASKED or self.far and not self.far.asked(number, what):
            return
        a, b = self.area_now[0] / self.size[0], self.area_now[1] / self.size[1]
        x, y, w, h = place or (0, 0, 0, 0)
        there = round(x * a), round(y * b), round(w * a), round(h * b)
        self.bus.call(SHELL, PATH, FACE, "Act", GLib.Variant("(sus(iiii))", (self.name, number, ASKED[what], there)), None, Gio.DBusCallFlags.NO_AUTO_START, -1, None, None)

    def turns_front(self):
        """Whether windows of the VM may come in front of the programs now."""
        return self.can_turn and bool(self.lent) and bool(self.front())

    def covered(self, behind, places):
        """The VM says where its windows are in front of the programs: [(x, y, width, height)] in the picture's pixels. This comes in the thread that listens to the VM, so nobody waits for GNOME."""
        if not self.can_turn or not self.area_now or self.closed:
            return
        a, b = self.area_now[0] / self.size[0], self.area_now[1] / self.size[1]
        there = [(int(x * a), int(y * b), math.ceil(w * a), math.ceil(h * b)) for x, y, w, h in places]
        self.bus.call(SHELL, PATH, FACE, "Covers", GLib.Variant("(sba(iiii))", (self.name, behind, there)), None, Gio.DBusCallFlags.NO_AUTO_START, -1, None, None)

    def _pointers(self):
        """Whether the extension can tell where the pointer is and what it looks like. One from before an update can't, and then the pointer has to be in the picture."""
        try:
            return self.bus.call_sync(SHELL, PATH, FACE, "Pointers", None, None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None).unpack()[0]
        except GLib.Error as e:
            log.info("One more monitor for the desktop: the pointer is a part of the picture: %s", e.message)
            return False

    def _pointer_at(self, values):
        name, there, x, y = values
        if name == self.name and self.area_now:
            self.at = int(there), round(x * self.size[0] / self.area_now[0]), round(y * self.size[1] / self.area_now[1])

    def _pointer_is(self, values):
        """A new shape, as a PNG. x, y: the point that clicks. scale: how much larger it is on the monitor."""
        name, png, x, y, scale = values
        if name != self.name:
            return
        try:
            from gi.repository import GdkPixbuf
            loader = GdkPixbuf.PixbufLoader.new_with_type("png")
            loader.write(bytes(png))
            loader.close()
            image = loader.get_pixbuf().add_alpha(False, 0, 0, 0)
            by = min(scale, POINTER_MOST / max(image.get_width(), image.get_height()))        # the helper has room for so much
            if by != 1:
                image = image.scale_simple(max(1, round(image.get_width() * by)), max(1, round(image.get_height() * by)), GdkPixbuf.InterpType.BILINEAR)
            w, h, line, data = image.get_width(), image.get_height(), image.get_rowstride(), image.get_pixels()
            pixels = bytearray(b"".join(data[k * line:k * line + w * 4] for k in range(h)))
            pixels[0::4], pixels[2::4] = pixels[2::4], pixels[0::4]         # the helper has blue first
        except (GLib.Error, AttributeError, ValueError, ZeroDivisionError) as e:
            log.info("The shape of the mouse pointer: %s", e)
            return
        self.shape = min(max(round(x * by), 0), w - 1), min(max(round(y * by), 0), h - 1), w, h, bytes(pixels)
        self.shapes += 1

    def _answers(self):
        try:
            self.bus.call_sync(SHELL, PATH, FACE, "Pointer", None, None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
            return True
        except GLib.Error:
            return False

    def _parts_are(self, values):
        name, text = values
        if name != self.name:
            return
        try:
            said = json.loads(text)
            if said.get("over"):                # the extension was turned off, or GNOME locks the screen
                self.lent, self.windows, self.wait, self.dragged = None, [], False, None
                return
            self.wait = bool(said.get("wait"))
            if self.wait:
                return
            (wide, high), (w, h) = said["size"], self.size
            self.area_now = wide, high
            scaled = lambda x, y, a, b: (round(x * w / wide), round(y * h / high), max(1, round(a * w / wide)), max(1, round(b * h / high)))
            self.each = [(n, scaled(*at), flags, title) for n, at, flags, title in said.get("each", ())] if "each" in said else None
            self.windows = [(round(x * w / wide), round(y * h / high), round(a * w / wide), round(b * h / high), int(bool(corners))) for x, y, a, b, corners in said["parts"]]
            # For the Debug report. Something of this computer that fills the VM's whole monitor looks like a fault when nobody has put it there, and afterwards nothing tells what it was. Without
            # the title, which can say what somebody works on. The flags are PROGRAM_* in helper/show.h
            filled = [(n, flags) for n, (x, y, a, b), flags, _title in self.each or () if not flags & 4 and x <= 0 and y <= 0 and x + a >= w and y + b >= h]
            if filled != self.filled:
                self.filled = filled
                log.info("One more monitor for the desktop: %s", f"all of {self.name} is covered by window {', '.join(f'{n} (flags {flags})' for n, flags in filled)}" if filled else
                         f"no window covers all of {self.name} any more")
            if said["windows"]:
                self.had, self.empty = True, 0.0
            elif self.had:
                self.empty = self.empty or time.monotonic()
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
            log.info("One more monitor for the desktop: %s is no list of windows: %s", text[:200], e)

    def _drag_is(self, values):
        """Where the window is that somebody drags now. The size of the monitor in GNOME's measure comes along, and the time, by the same clock as time.monotonic()."""
        name, on, x, y, w, h, wide, high, when = values
        if name == self.name and wide and high:
            a, b = self.size[0] / wide, self.size[1] / high
            rect = round(x * a), round(y * b), round(w * a), round(h * b)
            # The first place of a drag stays with it. The loan can be busy with a picture, and by the time it looks the window has gone on
            self.dragged = (rect, when / 1e6, self.dragged[2] if self.dragged else (rect, when)) if on else ()

    def parts(self):
        """[(x, y, width, height, whether its corners can be round)] of what is to be seen on the VM's monitor. None: all of it."""
        return self.windows if self.around() and not self.older else None

    # -- what a loan asks for, see lend.FromVnc

    def state(self, now):
        self.look()
        self.forgotten(time.monotonic())
        self._lend(now)
        if self.wait and self.given:            # GNOME shows its overview. The programs stay on the VM's monitor as they were
            return self.given
        self.given = self._newest()
        return self.given

    def rest(self, seconds):
        """Wait until a new picture is here, but at most this long."""
        self.news.wait(seconds)
        self.news.clear()

    def _newest(self):
        with self.lock:
            self.made_at = self.came
            self.reading = self.pixels          # these must stay until the next call, because the loan reads them by their address
            return (self.count, *self.shown, ctypes.cast(ctypes.c_char_p(self.reading), ctypes.c_void_p).value) if self.count else None

    def pointer(self):
        x, y, w, h, pixels = self.shape
        if not self.apart or not pixels:
            return (0,) * 8, lambda: b""        # it is a part of the picture already
        return (2 * self.shapes, *self.at, x, y, w, h), lambda: pixels       # an odd number would mean that the shape is just being written

    def screens(self):
        return 0, None

    def times(self):
        return {}

    def _tell(self, method, args):
        """Without waiting for an answer, because this comes many times a second and in the thread that listens to the VM."""
        self.bus.call(REMOTE, self.remote, f"{REMOTE}.Session", method, args, None, Gio.DBusCallFlags.NONE, -1, None, None)

    pressed_on, gone_since, moved_at, mouse_at = None, 0.0, 0.0, (0, 0)        # the window under the last press, since when it is gone, when the VM's mouse last did something, and where it was

    def _window_at(self, x, y):
        """The id of the program that the VM's mouse is on, or None: then it is the desktop, or the programs are shown as one picture. Small ones (flag 4) lie only in the VM's taskbar."""
        return next((n for n, (left, top, w, h), flags, _title in reversed(self.each or []) if not flags & 4 and left <= x < left + w and top <= y < top + h), None)

    def _let_go(self, why):
        """Let go of the VM's mouse buttons here, because the VM will not do it any more. Says so in the log: without that, nothing told later why the desktop was deaf."""
        for a in list(self.pressed):
            self.pressed.discard(a)
            self._tell("NotifyPointerButton", GLib.Variant("(ib)", (BUTTONS[a], False)))
            log.info("One more monitor for the desktop: mouse button %d of %s was still down and is let go here: %s", a, self.name, why)

    def forgotten(self, now):
        """Look for a button that is down for no good reason, see WINDOW_GONE. Called all the time while the monitor is lent."""
        if not self.pressed:
            return
        gone = self.pressed_on is not None and self.each is not None and not any(n == self.pressed_on and not flags & 4 for n, _at, flags, _title in self.each)
        self.gone_since = (self.gone_since or now) if gone else 0.0
        if gone and now - self.gone_since > WINDOW_GONE:
            self._let_go("the window that it was pressed on is gone")
        elif now - self.moved_at > QUIET:
            self._let_go(f"the VM's mouse did nothing for {QUIET} seconds")

    def send(self, kind, a, b, _c):
        """The mouse and keys of the VM at this monitor, as GNOME wants them. What is down when `may` changes is still let go."""
        for one in self.far.let(kind, a, b, self.each) if self.far else ((kind, a, b),):
            self._send(*one)

    def _send(self, kind, a, b):
        what, code = kind & 0xffff, kind >> 16
        may = self.may()
        if what in (MOVE_TO, BUTTON, WHEEL):
            self.moved_at = time.monotonic()
        if what == MOVE_TO:
            self.mouse_at = a, b
        if what == MOVE_TO and may:
            self._tell("NotifyPointerMotionAbsolute", GLib.Variant("(sdd)", (self.stream, min(max(a, 0), self.size[0] - 1), min(max(b, 0), self.size[1] - 1))))
        elif what == BUTTON and a in BUTTONS and (may or not b and a in self.pressed):
            if b and a in self.pressed:         # nobody can press it twice, so the end of the last press was lost on the way
                self._let_go("it was pressed again")
            if b:
                self.pressed_on, self.gone_since = self._window_at(*self.mouse_at), 0.0
            elif a not in self.pressed:         # it was let go here already, see forgotten()
                return
            (self.pressed.add if b else self.pressed.discard)(a)
            self._tell("NotifyPointerButton", GLib.Variant("(ib)", (BUTTONS[a], bool(b))))
        elif what == WHEEL and may:
            for axis, turns in ((0, -a), (1, b)):       # 120 is one click of the wheel. GNOME counts down and to the right as more
                if steps := int(turns / 120):
                    self._tell("NotifyPointerAxisDiscrete", GLib.Variant("(ui)", (axis, max(-10, min(10, steps)))))
        elif what == KEY and code and (may or not b and code in self.held):
            (self.held.add if b else self.held.discard)(code)
            self._tell("NotifyKeyboardKeycode", GLib.Variant("(ub)", (code, bool(b))))

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.more.coming.discard(self)

        def stop():
            if getattr(self, "remote", None):
                try:                            # what is still down would stay down for the whole desktop
                    for code in self.held:
                        self._tell("NotifyKeyboardKeycode", GLib.Variant("(ub)", (code, False)))
                    self._let_go("the monitor is given back")
                    self._call(REMOTE, self.remote, f"{REMOTE}.Session", "Stop")
                except GLib.Error as e:         # the desktop ended it already
                    log.debug("One monitor less for the desktop: %s", e.message)
            if self.line:
                self.line.set_state(self.Gst.State.NULL)
        if self.lent is not None:
            try:
                self.bus.call_sync(SHELL, PATH, FACE, "Return", GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None)
            except GLib.Error as e:
                log.debug("One monitor less for the desktop: %s", e.message)
        try:
            self.more.remove(self.bus, self.name, stop)
        finally:
            for watch in self.watches:
                self.bus.signal_unsubscribe(watch)
            # GLib lets go of the functions given to signal_subscribe() only in a later turn of the loop that they belonged to. Nobody turns this one after look() has stopped, so
            # each of them kept this object for ever, and with it the last picture: about 22 MB for each time that a monitor of 1920 x 1080 was lent
            while self.context.iteration(False):
                pass
            self.context.pop_thread_default()
            # The picture's line knows this object through "new-sample", and this object knows the line. Python can't see that ring, so it is opened here
            self.line = None
            with self.lock:
                self.pixels = self.given = None
