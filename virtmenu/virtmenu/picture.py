"""The picture of a VM's own graphics card, inside this window.

A small helper in the VM copies each finished picture into memory that the VM and this program share. Here
it goes from that memory to Ubuntu's graphics card, which scales it to the window. The VM keeps its resolution,
and its own monitor keeps showing the same thing. helper/picture.h describes the memory.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import cairo
from gi.repository import Gdk, GLib, Gtk

from .arrange import MAIN_SCREEN, arrange, desktop, numbered, picked
from .screen_numbers import AWAY, found, kept, marks_in, read, renumbered, steady
from .bootlog_pages import F_NAMES
from .debug import log
from .displays import FIT, Beside
from .glass import Glass, Head
from . import link as links
from .ui import BETWEEN, tight
from .link import LinkMemory
from .miniatures import decoded
from .names import ADD_HELPER
from .picture_memory import AS_IT_IS, BOTH, CARD_ONLY, CARD_ONLY_NOW, GONE, HEADS, KEY, MAIN, MONITOR, ONLY, PATIENCE, SAME, Memory, or_stand_in
from .scancodes import SCANCODES
from .virtual_screen import VIRTUAL

FAULTS = {1: "The shared memory is too small for the VM's resolution of {w} x {h}. Choose a larger one under Direct Access.",
          2: "The VM's graphics card is not showing anything. Plug in or switch on its monitor, or use a dummy plug.",
          3: "The helper runs in the VM, but the graphics driver there does not let it read the picture. Create a debug report, which says why. SPICE and RDP still work."}


SCREEN_FAULTS = {1: "Screen {n} ({w} x {h}) does not fit into the shared memory any more. Choose a larger resolution under Direct Access and press " + ADD_HELPER + " there.",
                 2: "Screen {n} shows nothing.", 3: "Screen {n} cannot be read. Create a debug report, which says why.",
                 "silent": "Screen {n} has not sent a picture. Create a debug report, which says why.",
                 "away": "Screen {n} does not arrive here. Create a debug report, which says why."}
# The helper names the driver in its log when it starts to copy a monitor. This is the usual reason on an NVIDIA card, and the person can do something about it
NOUVEAU = " The NVIDIA card in this VM runs with the driver that Linux brings, nouveau. NVIDIA's own one usually cures this. In an Ubuntu VM, open a terminal and run: sudo ubuntu-drivers install. Then restart the VM."
F_KEYS = set(F_NAMES)
CTRL, ALT = {29, 97}, {56, 100}


def pixels(host, uuid):
    """What the VM has on its virtual screen, or b"" without one."""
    try:
        return decoded(host.picture(uuid)).get_pixels()
    except Exception as e:                      # the VM may also just have been turned off
        log.info("The virtual screen can't be read: %s", e)
        return b""


def changed(a, b):
    """How many bytes differ between two pictures."""
    if len(a) != len(b):
        return max(len(a), len(b))
    return len((int.from_bytes(a, "little") ^ int.from_bytes(b, "little")).to_bytes(len(a), "little").translate(None, b"\0"))


def fresh_lines(lines, last, most=40):
    """What came after the line that was seen last. The helper sends its whole log again after each new connection, so counting would report
    everything twice. Each line begins with its time, so the last one is found reliably. If it is gone, only the newest lines count,
    because the helper may have been running for days."""
    if last in lines:
        lines = lines[len(lines) - lines[::-1].index(last):]
    return lines[-most:]


LONG = 90                                       # seconds without a word from the helper, after which the VM should be up, so something else is wrong


SETTLED = 0.5                                   # seconds for which the names of the VM's monitors must stay before they count


class PicturePane(Beside):
    """The Direct Access view of one VM: the picture itself, the text that stands there until it comes, and the way for keys and mouse.

    The pictures come through shared memory, or over a private network for VMs that cannot use that. Both look the same from here on,
    as a Memory for each monitor. The window's clock calls tick(), and everything that changes is noticed there.
    """
    modes = (FIT,)

    def __init__(self, on_end, path, size=0, sound=None, helper=None, link=None, talk=True, boot=None, both=None, repeat=None, at_edge=None, card="", covered=None, numbers=None):
        """covered: says of a place() whether that monitor shows something else than the VM now, see LendPages.covers(). card: what to say about the VM's card on the private network when the helper stays silent for long, see silent_card()."""
        super().__init__(on_end)
        self.card, self.silent_since = card, time.monotonic()
        self.path, self.bytes, self.stats_at = path, size, time.monotonic()
        self.link = links.shared(*link) if link else None      # for a VM that cannot use the shared memory
        self.main = Head(0, or_stand_in(path, size, bool(link)))
        if self.memory.gone:
            log.warning("Direct Access: %s is gone. The picture can only come over the private network", path)
        self.heads, self.division = [self.main], None
        self.on_desk = frozenset()              # the ones that stand on the VM's desktop now as their monitors do in the room, see Spread.arrange()
        self.simulated = frozenset()            # the numbers of the monitors, from 0, that are not on a real card
        self.choice = MAIN_SCREEN               # what the person wants to see, see picked(). At first the screen with the task bar or panel
        # The chosen monitor's mark, () while it isn't known; whether that monitor is not there now; and the monitors that don't show the VM itself
        self.wanted, self.away, self.lacking, self.covered = (), False, frozenset(), covered or (lambda _place=None, copied=True: False)
        # What is known of the monitors' numbers, see screen_numbers.renumbered(), and whom to tell: with the marks of now, and {old number: new one}, None the first time
        self.known, self.met, self.numbers = {}, (None, 0.0), numbers or (lambda _pane, _marks, _moves: None)       # met: the marks at the last look, and since when
        self.brought, self.brought_at = 0, 0.0  # how often the VM was asked for its virtual screen because its others are lent, see _for_lent()
        log.info("Direct Access: opened %s, %d MiB", path, self.memory.size >> 20)
        self.helper, self.get_sound = helper, sound
        self.lit, self.lit_at, self.dark_since = False, 0.0, None
        self.asked, self.on_monitors, self.monitors, self.chief = 0.0, None, (0, 0), 0
        self.short_since = time.monotonic()     # when all monitors were last here
        self.both = both or (lambda: True)      # whether the VM's desktop shall use the virtual screen besides the card's. True: leave it as it is
        self.repeat = repeat or (lambda: False) # whether the virtual screen shall repeat the card's picture, because SPICE shows it
        self.at_edge = at_edge or (lambda: "")  # what the mouse does at the edge in full screen when the VM has another screen there, see beyond.py
        self.same = {}                          # which screens show the same picture as others, see doubled()
        self.fake_since = None                  # when a virtual screen was first seen on the desktop, see tidying()
        self.heard, self.last_line, self.places = 0, "", None       # how far the helper's log is in ours, and where the monitors were, see _keep_record()
        self.hide_note()
        over = Gtk.Overlay()
        self.pack_start(over, True, True, 0)
        self.area, self.further = Glass(self, [self.main]), []       # further: the areas on other monitors in full screen, see spread.py
        over.add(self.area)
        self.held = set()
        box = self.waiting = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin=24, halign=Gtk.Align.CENTER,
                                     valign=Gtk.Align.CENTER, no_show_all=True)
        box.get_style_context().add_class("picture-note")
        self.text = tight(Gtk.Label(wrap=True, max_width_chars=60, justify=Gtk.Justification.CENTER))
        self.how = Gtk.Button(label="Set up the helper", halign=Gtk.Align.CENTER)
        self.how.connect("clicked", lambda *_: helper and helper())
        for w in (self.text, self.how):
            box.pack_start(w, False, False, 0)
        self.console, self.console_seq, self.switch, self.last_f, self.consoles = False, 0, None, None, set()         # Ctrl+Alt+F1 and the like, see _switch()
        self.before, self.looking = None, ThreadPoolExecutor(1, "console")
        self.leave = Gtk.Button(label="Back to the graphics card's picture", halign=Gtk.Align.CENTER)
        self.leave.connect("clicked", lambda *_: self._console(False))
        box.pack_start(self.leave, False, False, 0)
        self.boot = boot() if boot else None    # meanwhile, the VM's BIOS and what its system says
        if self.boot:
            box.pack_start(self.boot, True, True, 0)       # it has the place of the picture until that comes
            for w in (box, self.boot):
                w.set_halign(Gtk.Align.FILL)
                w.set_valign(Gtk.Align.FILL)
            box.set_property("margin", 0)
            box.get_style_context().add_class("whole")
            self.text.set_max_width_chars(120)
            self.boot.on_picture = self.grab
            self.boot.switch_console = lambda code: self.send(["Control_L", "Alt_L", F_NAMES[code]])
        over.add_overlay(box)
        line = self.missing = Gtk.Box(spacing=12, margin=12, halign=Gtk.Align.CENTER, valign=Gtk.Align.END, no_show_all=True)
        line.get_style_context().add_class("picture-line")
        self.missing_text = tight(Gtk.Label(wrap=True, max_width_chars=80))
        self.missing_how = Gtk.Button(label="Direct Access", valign=Gtk.Align.CENTER)
        self.missing_how.connect("clicked", lambda *_: helper and helper())
        for w in (self.missing_text, self.missing_how):
            line.pack_start(w, False, False, 0)
            w.show()
        over.add_overlay(line)
        self.talk(talk)

    @property
    def alone(self):
        """The number of the one monitor to show, from 0, or None for all of them. Worked out afresh each time, because the VM can
        make another monitor its main one, or lose one, at any moment."""
        return picked(MAIN_SCREEN if self.away else self.choice, self.monitors[0], self.chief, self.simulated, self.lacking)

    @property
    def memory(self):
        """The first monitor's, which also takes the mouse and the keyboard for all of them."""
        return self.main.memory

    def shape(self):
        """See Pane.shape(). It covers the screens that are shown now, one or all of them."""
        return None if self.settling() else self.area.whole()

    def room(self):
        """See Pane.room()."""
        a = self.area.get_allocation()
        return a.width, a.height

    def settling(self):
        """Whether the picture is not there yet. The text or the boot messages have its place then."""
        return self.waiting.get_visible()

    free_key = "Scroll Lock"

    @property
    def locked(self):
        """Whether the mouse belongs to the VM alone, for games. The glass decides that."""
        return any(g.locked for g in self.glasses())

    @property
    def beyond(self):
        """Whether the VM's pointer is on a monitor of its own card now, and this computer's pointer is held here meanwhile."""
        return any(g.beyond for g in self.glasses())

    def glasses(self):
        """Every area that shows screens of this VM: the one in the main window, and those on further monitors."""
        return [self.area, *self.further]

    def elsewhere(self, glass, head):
        """Whether another area than this one shows that screen. The mouse then gets there over this computer's own monitors."""
        return any(head in g.heads for g in self.glasses() if g is not glass)

    # -- following the VM --------------------------------------------------

    def tick(self):
        """One turn of the window's clock. False ends it, once the view is closed."""
        return not self.ended and self.follow()

    def newest(self):
        """The number of the newest picture of each monitor. It changes when something new shows on any of them."""
        return [s and s[4] for s in (h.memory.state() for h in self.heads)]

    def shows_picture(self):
        """Whether a live picture of the card is to be seen now. Memory that a stopped helper left behind does not count."""
        return bool(self.main.moving and self.lit and self._came() and time.monotonic() - self.main.seen_at < 3)

    def _came(self):
        """Whether any of the VM's screens has sent a picture. Not only the first one is asked: that one can be a second monitor on
        which nothing moves, or one that cannot be copied, while the desktop is on another. Waiting for it would leave the boot screen
        here for good, although the main screen is there."""
        return any(h.has_picture() for h in self.heads)

    def _look_for_light(self, now):
        """While the VM starts, its card shows nothing for a while. Until it does, the boot messages stay, and so do its errors."""
        if self.lit or now - self.lit_at < 0.5:
            return
        self.lit_at, self.dark_since = now, self.dark_since or now
        self.lit = now - self.dark_since > 120                          # a desktop may also really be black
        # The screen that will be shown decides. If it stays dark, another one that shows something counts, too, after a while: the VM is up
        # then, and a line below the picture says what is wrong with the dark one.
        for h in self.heads if now - self.dark_since > 10 else self.area.heads:
            m, s = h.memory, h.memory.state()
            if self.lit or not h.has_picture():
                continue
            w, h, at, rows = s[1], s[2], m.frame(s[1], s[2], s[5]), 0
            for y in range(0, h, max(1, h // 200)):
                row = m.map[at + y * w * 4:at + (y + 1) * w * 4]
                rows += max(max(row[c::4], default=0) for c in range(3)) > 40
            self.lit = rows > 5                                         # more than a cursor

    def follow(self):
        """One look at what the VM sent. The window's clock calls this while the picture is visible."""
        m, now = self.memory, time.monotonic()
        if self.link and m is not self.link:
            self.link.tick()
            if self.link.sock:
                log.info("Direct Access: comes over the private network")
                self.main = Head(0, self.link)
                self._keep([self.main])
                m = self.link
        m.tick()
        s, alive = self.main.look(now)
        came = alive and self._came()
        if alive:
            self.silent_since = now
        if came:
            self._look_for_light(now)
        elif not alive:
            # The VM restarts, for example. The boot screen comes back, and each screen gets its time to show something again.
            self.lit, self.dark_since = False, None
            for h in self.heads:
                h.arrived = now
        for h in self.heads:                    # from its last picture on, a screen has some seconds for the next one before a line complains:
            if h.has_picture():                 # the memory is shared out anew when the number of screens changes, and all start afresh then
                h.arrived = now
        self._say("" if came and self.lit and not self.console else self._why(s, alive), helper=not s and not (self.link and self.link.taken) and not self.memory.gone)
        if self.console and alive and self.lit and self.newest() != self.console_seq:
            self._console(False)                # the desktop draws again
        if alive:
            self._follow_monitors(now)
            self._follow_heads()
            self._keep_record()
        self._say_missing(s, alive, now)
        for a in self.glasses():
            a.look_beyond(alive)
            if a.news():                        # while the window is out of sight, GTK keeps this for later, see unseen_window.py
                a.queue_render()
            a._show_shape()
        a = self.area
        if now - self.stats_at > 30:
            if a.frames:
                log.info("Direct Access: %s", self.stats())
            a.frames, a.uploads, self.stats_at = 0, 0.0, now
        return True

    def _follow_monitors(self, now):
        """Ask for all monitors, again and again, because the helper forgets it when it starts anew. An older one shows a single monitor."""
        if now - self.asked > 1:
            self.ask(now)
        seen, chief = self.memory.monitors(), self.memory.main()
        before = self.monitors, self.chief, self.simulated, self.same, self.lacking, self.choice, self.away
        self.monitors, self.chief = seen, chief
        self.simulated = self._find_simulated()
        self.fake_since = (self.fake_since or now) if self.simulated else None
        self.same = self.doubled()
        self.lacking = self._find_lacking(now)
        marks = self.marks()
        if marks != self.met[0]:
            self.met = marks, now
        if now - self.met[1] >= SETTLED:        # while the helper shares the memory out anew, a part can still have the name of another monitor in it
            self._stay()
            self._renumber()
        if (seen, chief, self.simulated, self.same, self.lacking, self.choice, self.away) != before:
            log.info("Direct Access: monitor %d of %d, main one %s", seen[1] + 1, seen[0], chief or "not known")
            if self.same:
                log.info("Direct Access: %s", ", ".join(f"monitor {i + 1} shows {words}" for i, words in self.same.items()))
            if self.lacking != before[4] or (self.choice, self.away) != before[5:]:
                log.info("Direct Access: without the VM's own picture: %s. Shown: %s", ", ".join(f"monitor {i + 1}" for i in sorted(self.lacking)) or "none",
                         "all" if self.alone is None else f"monitor {self.alone + 1}")
            self._choose()                      # the main one may be another one now
            if self.on_monitors:
                self.on_monitors()

    def _keep_record(self):
        """Put into our own log what the helper reports, and where it says that the monitors stand. The mouse depends on both, and a person who
        sends the log of virtual-virtman would otherwise leave out the half that is in the VM."""
        total = self.memory.logged()
        if total != self.heard and self.memory.log_is_whole():
            self.heard = total
            lines = self.memory.log().splitlines()
            for line in fresh_lines(lines, self.last_line):
                log.info("Helper in the VM: %s", line)
            self.last_line = lines[-1] if lines else ""
        places = [h.memory.place() for h in self.heads]
        if places != self.places:
            self.places = places
            log.info("Direct Access: places on the VM's desktop (x, y, all of its width and height): %s", ", ".join(str(p or "not known") for p in places))
            self.area.clicks = 0                # the next few clicks are worth a look again

    def order(self):
        """The monitors, from 0, as they are numbered for the person."""
        return numbered(max(self.monitors[0], 1), self.chief, self.simulated)

    def _find_simulated(self):
        """Which monitors are not on a real graphics card, by the name of the card that each one comes with. A main one that has not
        connected yet counts as simulated, too, for that moment. Otherwise the picture would jump there and back again."""
        names = {h.index: h.memory.adapter() for h in self.heads}
        return frozenset(i for i in range(self.monitors[0]) if VIRTUAL.search(names.get(i, "")) or i and i == self.chief - 1 and not names.get(i))

    def _find_lacking(self, now):
        """The monitors, from 0, that don't show the VM itself: no picture has come for some seconds, or the picture is what the monitor is lent for. With Move Programs, that
        is every monitor on a card, and in Linux the helper can't leave it out. The page then showed this computer's desktop in place of the VM."""
        return frozenset(h.index for h in self.heads if not h.has_picture() and now - h.arrived > 3 or h.has_picture() and self.covered(h.memory.place()))

    def marks(self):
        """{monitor, from 0: what tells it from the others}, for those that have said it."""
        return marks_in({h.index: h.memory for h in self.heads})

    def _renumber(self):
        """Bring the further areas along when the VM numbers its monitors anew, and tell it, for whatever else names them by number."""
        marks = self.marks()
        if not steady(marks, self.monitors[0]) or all(self.known.get(n) == mark for n, mark in marks.items()):
            return
        first, (moves, self.known) = not self.known, renumbered(self.known, marks)
        if moves:
            log.info("Direct Access: the VM's monitors have other numbers now: %s", ", ".join(f"{a + 1} is {'not there' if b >= AWAY else b + 1}" for a, b in moves.items()))
            for g in self.further:
                g.only = moves.get(g.only, g.only)
            self.share_out()
        self.numbers(self, marks, None if first else moves)

    def _stay(self):
        """Keep to the monitor that was chosen, also when the VM numbers them anew. While it is away, the main screen stands in for it."""
        if self.choice in (None, MAIN_SCREEN):
            self.wanted, self.away = (), False
            return
        marks = self.marks()
        if not self.wanted:
            self.wanted = marks.get(self.choice, ())
        elif len(marks) >= self.monitors[0]:    # while some are still connecting, nobody knows which one is missing
            n = found(self.choice, self.wanted, marks)
            self.away, self.choice = n is None, self.choice if n is None else n

    def recall(self, said):
        """Show what the person chose the last time. said: see screen_numbers.kept()."""
        choice = read(said)
        if choice:
            self.choice, self.wanted = choice
            self._choose()

    def to_keep(self):
        """The choice for the settings. None: the main screen, which needs no note."""
        return None if self.choice == MAIN_SCREEN else kept(self.choice, self.wanted or self.marks().get(self.choice))

    def main_aside(self):
        """Whether the VM calls the simulated screen its main one, although it has one on a real card. Its task bar is then not on Screen 1."""
        i = self.chief - 1
        return i in self.simulated and self.order()[0] != i and any(h.index == i and h.memory.adapter() for h in self.heads)

    def doubled(self):
        """{monitor, from 0: words} for screens whose picture several of the VM's monitors show. Windows then counts them as one, so without this a person
        looks for the second one in vain. Linux goes on listing both, and they are at the same place."""
        out, seen = {}, {}
        order = self.order()
        for h in sorted((h for h in self.heads if h.index in order), key=lambda h: order.index(h.index)):
            name, place = h.memory.monitor_name() or "", h.memory.place()
            if " + " in name:
                out[h.index] = f"the same on {name.count(' + ') + 1} monitors"
            elif place and place in seen:
                out[h.index] = f"the same as Screen {seen[place]}"
            if place:
                seen.setdefault(place, order.index(h.index) + 1)
        return out

    def stands(self):
        """{screen: (x, y, width, height)} on the VM's desktop, for the screens that have something to show. {} when the VM hasn't said how they stand."""
        heads = [h for h in self.heads if h.shape()]
        return {h.index: tuple(round(v) for v in area) for h, area in zip(heads, desktop([h.shape() for h in heads]))}

    def no_places(self):
        """Why the helper does not know how the VM's screens are arranged, as a sentence for a message. Empty when it knows, or is too old to say."""
        said = [line for line in self.memory.log().splitlines() if "arrangement" in line]
        return f"The helper in the VM says: {said[-1].split(' ', 1)[-1]} " if said and "is not known" in said[-1] else ""

    def make_main(self, number):
        """Move the panels of the VM's desktop to this monitor, from 0. The desktop keeps that."""
        log.info("Direct Access: monitor %d becomes the main one", number + 1)
        self.memory.send(MAIN, number)

    def ask(self, now):
        """Tell the helper what is wanted: all monitors at once (the 1). An older helper knows only the number before it, and sends that one."""
        self.asked = now
        self.memory.send(MONITOR, self.alone or 0, 1)
        if self.memory.can_only():
            lent = self.covered(copied=not self.repeat())
            self.memory.send(ONLY, AS_IT_IS if self.both() else self._for_lent(now) if lent else SAME if self.repeat() else CARD_ONLY)
            if not lent:
                self.brought = 0

    def apart(self):
        """Whether the VM's desktop has a virtual screen that shows a part of its own, and not the same as a monitor on the card."""
        return any(h.index in self.simulated and h.index not in self.same and h.shape() for h in self.heads)

    def _for_lent(self, now):
        """What to say with ONLY while a monitor on the card is lent and shows something else. Repeating that one on the virtual screen showed this computer's desktop in place of the VM
        in QEMU Screen, and without the virtual screen nothing of the VM would be left to see. So that one shall stand beside the others. This is asked for a few times only, because
        a VM may have none, and the helper tries it anew each time."""
        if self.brought < 3 and not self.apart() and now - self.brought_at > 5:
            self.brought, self.brought_at = self.brought + 1, now
            log.info("Direct Access: a monitor of the VM is lent, so its virtual screen shall show a part of its own")
            return BOTH
        return AS_IT_IS

    def use_virtual(self, both):
        """A person chose whether the VM's desktop uses the virtual screen as well. The helper does it now, whatever was done before."""
        log.info("Direct Access: the VM's desktop shall use %s", "the virtual screen as well" if both else "only the card's screens")
        self.fake_since = None
        self.memory.send(ONLY, BOTH if both else CARD_ONLY_NOW)

    def repeated(self):
        """Whether the helper is through with that. None: it has not answered yet. It says how it went in its log, and the newest line counts."""
        said = [line for line in self.memory.log().splitlines() if "repeat the card's picture" in line or "repeats the card's picture" in line
                or "uses only the graphics card's screens" in line or "uses all screens again" in line]
        return None if not said or "repeat" not in said[-1] else "repeats" in said[-1]

    def tidying(self, now=None):
        """Whether the helper is still about to take the virtual screen off the desktop. Until it had its time, there is nothing to complain about."""
        return bool(self.simulated and self.memory.can_only() and not self.both() and (now or time.monotonic()) - (self.fake_since or 0) < 40)

    def _follow_heads(self):
        """The further monitors: parts of the shared memory, or connections of their own."""
        if self.link:
            self.link.want_all(self.memory is self.link, self)
        if self.memory is self.link:
            now = {k: h for k, h in dict(self.link.heads).items() if h.sock}
            have = {h.index: h for h in self.heads[1:]}
            if {k: h.memory for k, h in have.items()} != now:
                self._keep([self.main, *(have[k] if k in have and have[k].memory is m else Head(k, m) for k, m in sorted(now.items()))])
        else:
            split = self.memory.split()
            if split and split[0] != self.division:
                self.division = split[0]
                heads = [self.main]
                for k, part in enumerate(split[1][1:], 1):
                    try:
                        heads.append(Head(k, Memory(self.path, part=part)))
                    except (OSError, ValueError) as e:
                        log.warning("Direct Access: monitor %d: %s", k + 1, e)
                self._keep(heads)
        now = time.monotonic()
        for h in self.heads[1:]:
            h.memory.tick()
            h.look(now)

    def _keep(self, heads):
        """These are the monitors now."""
        if heads != self.heads:
            log.info("Direct Access: %d monitors at once", len(heads))
        gone, self.heads = [h for h in self.heads if h not in heads], heads
        self._choose()
        for h in gone:
            if isinstance(h.memory, LinkMemory):
                continue                        # the link closes it
            h.memory.close()

    def _choose(self):
        """Give the picture area the one monitor to show, or all of them.

        A further monitor can take a second or two to connect, and an older helper sends only one, always as the first. So the first one
        stands in when the wanted one is not here: all of them would be a picture that nobody asked for."""
        alone = self.alone
        self.area.show_heads(self.heads if alone is None else [h for h in self.heads if h.index == alone] or self.heads[:1])
        self.share_out()

    def share_out(self):
        """Give each further area its screen. Screens are made anew when their number changes, so they are looked up by number each time."""
        for g in self.further:
            g.show_heads([h for h in self.heads if h.index == g.only])

    def show_again(self, choice):
        """Show what was chosen before, or what full screen on several monitors wants here. The buttons that say which one shows follow."""
        self.choice, self.wanted, self.away = choice, (), False
        self._choose()
        if self.on_monitors:
            self.on_monitors()

    def show_only(self, index=None):
        """One monitor, or with None all of them in one picture. Whoever picks the main screen stays with the main screen, so the
        picture follows when the VM makes another one its main screen."""
        self.choice = MAIN_SCREEN if index is not None and index == picked(MAIN_SCREEN, self.monitors[0], self.chief, self.simulated, self.lacking) else index
        self.wanted, self.away = (), False
        self._choose()
        if self.memory.state():
            self.ask(time.monotonic())

    def show_next(self, index, glass=None):
        """The mouse went over the edge to this screen, so it is the one to show. The buttons that say which one shows have to follow."""
        log.info("Direct Access: the mouse went on to monitor %d, which shows here now", index + 1)
        if glass in self.further:               # that happened on another monitor, so the picture changes there
            glass.only = index
            self.share_out()
            return
        self.show_only(index)
        if self.on_monitors:
            self.on_monitors()

    def stats(self):
        """How fast the pictures come, since the last time this was reset. For the log and the debug report."""
        took, w = max(time.monotonic() - self.stats_at, 0.001), [h.shape() for h in self.heads]
        frames, uploads = self.area.frames, self.area.uploads
        return (f"{', '.join(f'{s[0]} x {s[1]}' for s in w if s) or 'nothing'}, {frames / took:.0f} new pictures a second, "
                f"{self.memory.copy_us() / 1000:.1f} ms to copy in the VM, "
                f"{uploads / max(frames, 1) * 1000:.1f} ms to draw here" + (f", stopped {stops} times because nobody saw it" if (stops := self.area.keeper.pace.stops if self.area.keeper else 0) else ""))

    def _why(self, s, alive):
        """Why there is no picture now, for the person. The order matters: the first thing that is wrong explains the ones after it."""
        if self.area.error:
            return self.area.error
        if self.link and self.link.taken and not alive:
            return self.link.taken
        if self.memory.gone and not alive and time.monotonic() - self.silent_since > PATIENCE:
            return GONE                         # the helper would have come over the private network by now
        late = f"\n\n{self.card}" if self.card and not alive and time.monotonic() - self.silent_since > LONG else ""
        if late:                                # before the usual sentences, which would send the person to set up a helper that is there already
            return "The helper in the VM is not answering." + late
        if not s and self.boot:
            return "The card's picture comes as soon as the virtual-virtman helper runs in the VM. Until then this is the VM's own console. If the helper is not in the VM yet, set it up once."
        if not s:
            return "Waiting for the virtual-virtman helper inside the VM. If the VM is running and you have not installed it there yet, set it up once."
        if not alive:
            return "The helper in the VM is not answering yet. The VM may be starting, busy or asleep." + (" This is its own console meanwhile." if self.boot else "")
        if self.console and self.boot.speaks:
            return "This is a text console of the VM, over its serial port. Ctrl+Alt+F1 or F2 usually goes back to the desktop."
        if self.console:
            return "The VM writes this text console to its virtual screen, not to the graphics card. Ctrl+Alt+F1 or F2 usually goes back to the desktop."
        if s[6] in FAULTS:
            return FAULTS[s[6]].format(w=s[1], h=s[2]) + (self._driver_hint() if s[6] == 3 else "")
        return "Waiting for the first picture…"

    def _driver_hint(self):
        """What to do about a picture that can't be read, if the card's driver is the likely reason."""
        return NOUVEAU if "from nouveau (" in self.memory.log() else ""

    def _say(self, text, helper=False):
        """Show this text in place of the picture, or with an empty one the picture. helper: also offer the button that sets the helper up.
        Called at every tick, so it returns at once when nothing changed. Otherwise the log would fill up."""
        if text == self.text.get_text() and self.waiting.get_visible() == bool(text):
            return
        log.info("Direct Access: %s", text or "showing")
        self.text.set_text(text)
        self.text.show()
        self.how.set_visible(helper and self.helper is not None)
        typed = self.boot and self.waiting.get_visible() and not text and self.boot.text.has_focus()
        self.waiting.set_visible(bool(text))
        if typed:                               # the keyboard goes on to the desktop
            self.grab()

    def _say_missing(self, s, alive, now):
        """A line at the lower edge when a monitor that was asked for does not come. It speaks only of monitors that are to be seen
        now: with one screen picked, trouble with another one would only be in the way."""
        count, text = self.monitors[0], ""
        if alive and not self.waiting.get_visible():
            if not self.memory.can_all():
                if count != 1:                  # the oldest ones do not say how many there are
                    text = f"The helper in this VM is an older one and shows one screen at a time. Press {ADD_HELPER} to see all of them."
            else:
                here, wrong = {h.index: h for h in self.heads}, None
                if count <= len(here):
                    self.short_since = now
                alone = self.alone
                for n, i in enumerate(self.order()[:HEADS], 1):
                    if alone not in (None, i):
                        continue
                    h, state = here.get(i), here[i].memory.state() if i in here else None
                    if not h:
                        wrong = "away" if now - self.short_since > 6 else None
                    elif now - h.arrived > 6 and state and not state[6] and not (state[3] and state[4]):
                        wrong = "silent"
                    elif now - h.arrived > 3 and state and state[6] in SCREEN_FAULTS:
                        wrong = state[6]
                    if wrong:
                        text = SCREEN_FAULTS[wrong].format(n=n, w=state and state[1], h=state and state[2]) + (self._driver_hint() if wrong == 3 else "")
                        break
        if text != self.missing_text.get_text() or bool(text) != self.missing.get_visible():
            if text:
                log.info("Direct Access: %s", text)
            self.missing_text.set_text(text)
            self.missing.set_visible(bool(text))

    # -- keyboard ----------------------------------------------------------

    def press(self, code, down):
        """Send a key to the VM. code: the Linux key code. The helper also gets the PC scan code, which Windows programs may look at.

        Keys that are down are kept in self.held, so that let_go() can release them. Ctrl+Alt+F1 and the like get extra care, because they
        can take the desktop off the card, see _switch().
        """
        scan, extended = SCANCODES.get(code, (code if code <= 88 else 0, 0))
        if not 0 < code < 248:
            return
        (self.held.add if down else self.held.discard)(code)
        if down and self.boot and self.held & CTRL and self.held & ALT:
            if code in CTRL | ALT:
                self.before = self.looking.submit(pixels, self.boot.host, self.boot.uuid)
            elif code in F_KEYS and self.before:
                self._switch(code)
        if self.boot and self.waiting.get_visible():        # no helper takes keys yet, but the VM's own keyboard does
            if down:
                self.boot.key(code, self.held)
            return
        self.memory.send(KEY | code << 16, scan, int(down), extended)

    def send(self, names):
        """Press these keys together and let go in reverse order, as for the Send key menu. names: GTK's key names."""
        entries = [Gdk.Keymap.get_for_display(self.get_display()).get_entries_for_keyval(Gdk.keyval_from_name(n)) for n in names]
        codes = [keys[0].keycode - 8 for ok, keys in entries if ok and keys]
        if not codes:
            return
        *hold, last = codes
        for c in hold:
            self.press(c, True)

        def rest():
            if self.ended:
                return False
            if last in F_KEYS and self.before and not self.before.done():
                return True                     # how the virtual screen looked before has to be known first
            self.press(last, True)
            for c in reversed(codes):
                self.press(c, False)
            return False
        if rest():
            GLib.timeout_add(20, rest)

    def _switch(self, code):
        """Linux changes to another text console. It writes that to one screen only, often the virtual one, while the card's picture
        stands still. So look whether that happens, and show the console here then."""
        self.switch = mine = object()
        was_console, same_key, self.last_f = self.console, code == self.last_f, code
        fetched, host, uuid, seq = self.before, self.boot.host, self.boot.uuid, [None]

        def settled():                          # what the card shows once the change is over
            seq[0] = None if self.ended else self.newest()
            return False
        GLib.timeout_add(1000, settled)

        def work():
            before, shots = fetched.result(), []
            time.sleep(1.2)
            for _ in range(4):                  # the cursor blinks
                shots.append(pixels(host, uuid))
                time.sleep(0.3)
            moved = changed(before, shots[-1])
            lit = len(shots[-1].translate(None, bytes(range(41)))) > 1500           # more than a cursor
            GLib.idle_add(done, before, shots, moved, lit)

        def done(before, shots, moved, lit):
            s = None if self.ended else self.memory.state()
            if self.switch is not mine or not s or not before or not all(shots):
                return False
            if was_console:
                if before in shots and not same_key:        # the desktop is back, and it does not draw on the virtual screen
                    self._console(False)
                else:
                    self.consoles.add(code)
            elif self.newest() == seq[0] and lit and (moved > 2000 or code in self.consoles):        # it may still be there from the last time
                self.consoles.add(code)
                self._console(True)
            return False
        threading.Thread(target=work, daemon=True).start()

    def _console(self, on):
        """Change between the card's picture and the VM's own console, which is shown while a text console is not on the card."""
        self.console, self.console_seq = on, self.newest()
        self.leave.set_visible(on)
        log.info("Direct Access: %s", "the VM's text console is on its virtual screen" if on else "back to the card")
        self.follow()

    def let_go(self):
        """Release every key that is still down in the VM."""
        for code in list(self.held):            # or a key would stay down in the VM
            self.press(code, False)

    def lock(self, on):
        """Give the mouse to the VM, or take it back."""
        if on:
            # Where the mouse is now. The desktop lets a program hold the pointer only in the window that it is over.
            next((g for g in self.further if g.has_pointer()), self.area).lock(True)
            return
        for g in self.glasses():
            if g.locked:
                g.lock(False)

    # -- the rest of a pane ------------------------------------------------

    def small(self, number, width):
        """A small picture of this monitor, from 0, or None for all: a cairo surface so many pixels wide. None when it has no picture."""
        shown = [(h.memory, s, h.shape()) for h in self.heads if number in (None, h.index) and h.has_picture() and (s := h.memory.state()) and h.shape()]
        if not shown:
            return None
        places, (w, h) = arrange([shape for _m, _s, shape in shown])
        k = min(width / w, width * 9 / 16 / h)
        out = cairo.ImageSurface(cairo.FORMAT_RGB24, max(1, round(w * k)), max(1, round(h * k)))
        ctx = cairo.Context(out)
        for (m, s, _shape), (x, y, pw, ph) in zip(shown, places):
            at = m.frame(s[1], s[2], s[5])
            ctx.save()
            ctx.translate(x * k, y * k)
            ctx.scale(pw * k / s[1], ph * k / s[2])
            ctx.set_source_surface(cairo.ImageSurface.create_for_data(bytearray(m.map[at:at + s[1] * s[2] * 4]), cairo.FORMAT_RGB24, s[1], s[2]))
            ctx.paint()
            ctx.restore()
        return out

    def screenshot(self):
        """All monitors that this window shows, each with all of its pixels."""
        shown = [(h.memory, s, h.shape()) for h in self.area.heads if (s := h.memory.state()) and s[3] and h.shape()]
        places, (w, h) = arrange([shape for _m, _s, shape in shown])
        if not shown:
            return None
        k = max(s[1] / p[2] for (_m, s, _shape), p in zip(shown, places))
        out = cairo.ImageSurface(cairo.FORMAT_RGB24, round(w * k), round(h * k))
        ctx = cairo.Context(out)
        for (m, s, _shape), (x, y, pw, ph) in zip(shown, places):
            at = m.frame(s[1], s[2], s[5])
            data = bytearray(m.map[at:at + s[1] * s[2] * 4])
            ctx.save()
            ctx.translate(round(x * k), round(y * k))
            ctx.scale(pw * k / s[1], ph * k / s[2])
            ctx.set_source_surface(cairo.ImageSurface.create_for_data(data, cairo.FORMAT_RGB24, s[1], s[2]))
            ctx.paint()
            ctx.restore()
        return Gdk.pixbuf_get_from_surface(out, 0, 0, out.get_width(), out.get_height())

    def redraw(self):
        """Draw again, for example after another window covered this one."""
        for g in self.glasses():
            g.queue_render()

    def grab(self):
        """Let the keyboard go to the VM: to its console while that is what shows, otherwise to the picture. It happens a moment later,
        because a widget that has just been made visible cannot take the keyboard yet."""
        def now():
            w = self.boot.text if self.boot and self.waiting.get_visible() and self.boot.is_text else self.area
            if w.get_mapped():
                w.grab_focus()
            return False
        GLib.idle_add(now)

    def close(self):
        """End the view: release keys and mouse in the VM first, while it can still be reached, and then the memory and the connections."""
        super().close()
        self.ended = True
        log.info("Direct Access: closed")
        self.area._focus_out()
        self._keep([self.main])
        if self.link:
            self.link.close(self)
        self.looking.shutdown(wait=False)
