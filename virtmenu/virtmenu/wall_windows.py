"""Shows the arranged screens: one window in full screen on each of this computer's monitors that got something, and loans for the monitors at VMs' cards, see wall.py and lend.py.

Each window has a display of its own, apart from the main window, which stays as it is behind them. So any mix works: a VM here, two screens of another one there, and a
MeshCentral computer on the third. Screens of one VM in Direct Access share one connection, because the helper in the VM serves one picture memory: the first window has the
display, and the others draw further screens out of it, as in spread.py.

The keyboard goes where the mouse is. With several VMs in sight at once, a click just to say which one is meant would be easy to forget, and the keys would go to the wrong VM.

There must always be a way out. F11 ends it on every monitor, and so does a button in the bar that drops down from the middle of the upper edge of each monitor. Another one there frees
only that monitor."""
import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from . import displays, flip, full_screen, gpu, lend, wall  # noqa: E402
from .arrange import MAIN_SCREEN  # noqa: E402
from .debug import log  # noqa: E402
from .glass import Glass  # noqa: E402
from .spread import monitors_of, now_of  # noqa: E402
from .ui import button, label  # noqa: E402

LOOK, STEP = 300, 40                            # milliseconds between two looks at whether all is right, and at where the pointer is
ASTRAY = 1.5, 5                                 # seconds that a window has to get to its monitor, and how often it is sent there anew, see WallWindow.stay()
AGAIN = 5, 60                                   # seconds until a display that ended is opened again: at first, and at most
EDGE, WIDER, SPREAD = 8, 16, 0.2                # how near the upper edge the pointer calls the bar, the same where a monitor above lets it run on, and how far from the middle, as a part of the width


class Off(RuntimeError):
    """There is nothing to show yet. The text says what is missing, and the display opens by itself when it is there."""


class WallWindow(Gtk.Window):
    """One monitor. It holds either a display of its own (view), or an area that draws another screen of a display in another window (glass)."""

    def __init__(self, owner, monitor, number, area, source):
        super().__init__(title="virtual-virtman", decorated=False, skip_taskbar_hint=True, skip_pager_hint=True)
        self.owner, self.app, self.monitor, self.number, self.area, self.source = owner, owner.app, monitor, number, area, source
        self.view = self.glass = self.leader = None
        self.guest = self.brought = None        # the main window's view whose display is here for now, and that display, see bring()
        self.failed, self.tried = 0, 0.0        # how often in a row the display ended, and when it was opened last
        self.get_style_context().add_class("vm-full")               # black around the picture, as in the main window
        self.get_style_context().add_class("wall-window")           # and black while there is only a text, because a white monitor would glare beside the others
        self.set_default_size(area[2], area[3])
        self.connect("key-press-event", self._key)
        self.connect("key-release-event", lambda _w, e: self.app.next_key_up(e))
        self.wheel = Gtk.GestureMultiPress(widget=self, button=flip.WHEEL)      # as in flip.py, where the reasons are
        self.wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.wheel.connect("begin", self._wheel, False)
        self.wheel.connect("end", self._wheel, True)
        self.connect("delete-event", lambda *_: owner.end(why="its window was closed") or True)
        full_screen.watch(self, True)           # the shared mouse goes only to monitors on the desk. F11 is a way out there too, see share_agent.py

    def come(self):
        """Fill the monitor."""
        self.sent = time.monotonic()
        self.show_all()
        self.move(*self.area[:2])
        self.fullscreen_on_monitor(self.get_screen(), self.number)

    sent, resent = 0.0, 0                       # when it was sent to its monitor last, and how often it had to be sent there anew

    def stay(self):
        """Send the window to its monitor again when it is on another one.

        The desktop is only told the monitor's number. Show can also take a monitor back from Move Programs, which happens in another thread, and then GNOME counts its monitors anew while this
        window is on its way. So it can end up on a monitor that nobody chose, and afterwards numbers and places are as before, so that Wall.look() sees nothing wrong. This looks where
        the window really is. It gives up after a few times, because a desktop that wants it elsewhere would make it jump for ever."""
        if self.resent >= ASTRAY[1] or time.monotonic() - self.sent < ASTRAY[0] or not self.get_mapped() or not self.get_window():
            return
        _x, x, y = self.get_window().get_origin()
        w, h = self.get_size()
        if wall.holds(self.area, x + w // 2, y + h // 2):
            self.resent = 0
            return
        self.resent += 1
        log.info("Arranged screens: the window for %s at %s is at %d, %d instead, %d x %d, so it is sent there again", self.monitor, self.area, x, y, w, h)
        self.unfullscreen()                     # a window in full screen doesn't let itself be moved
        self.come()

    def _key(self, _w, e):
        """F11 is the way out from everywhere. Escape is one only while there is no display, since a VM needs that key itself. The keys for the next VM work as in the main window."""
        if self.app.next_key(e, self.monitor):
            return True
        if e.keyval == Gdk.KEY_F11 and e.state & Gdk.ModifierType.CONTROL_MASK:
            self.app.next_fixed(self.monitor)
            return True
        if e.keyval == Gdk.KEY_F11 or e.keyval == Gdk.KEY_Escape and not self.pane():
            GLib.idle_add(lambda: self.owner.end(why="F11" if e.keyval == Gdk.KEY_F11 else "Escape") and False)       # after GTK is done with the event, because this window goes away
            return True
        return False

    wheel_ours = False

    def _wheel(self, g, seq, up):
        """A click with the wheel goes to the next VM, unless a game holds the mouse."""
        if not up:
            pane = self.pane()
            self.wheel_ours = bool(self.app.cfg["next_wheel"] and pane and (not getattr(pane, "locked", False) or getattr(pane, "beyond", False)))
            if self.wheel_ours:
                g.set_state(Gtk.EventSequenceState.CLAIMED)
        elif self.wheel_ours:
            self.wheel_ours = False
            GLib.idle_add(lambda: self.app.next_vm("the wheel", None, self.monitor) and False)       # after GTK is done with the event. This window goes away then

    def pane(self):
        """The display that this window shows a part of, or None."""
        if self.guest:
            return self.brought
        view = self.leader.view if self.leader else self.view
        return view.pane if view else None

    def take_keys(self, on):
        """The area holds the mouse for a game, see Glass.lock(). This window can have the keyboard, so nothing has to be given back afterwards."""
        if on:
            self.present_with_time(now_of(self))

    def active(self):
        """Bring the keyboard here."""
        self.present_with_time(now_of(self))
        if self.glass:
            self.glass.grab_focus()
        elif self.pane():
            self.pane().grab()

    # -- a display of its own

    def open(self, title, make):
        from .screens import ScreenView         # screens.py needs the settings and pages, which are there only with the whole program
        self.view = ScreenView(self.app, f"wall|{self.monitor}", title, make)
        for w in self.view.rows:                # the buttons of the normal window
            w.set_no_show_all(True)
            w.hide()
        self.add(self.view)
        self.view.show()
        self.view.slot.show()
        self.start()

    def start(self):
        self.tried = time.monotonic()
        self.view.start()

    def keep(self):
        """Open the display again when it ended, and rarer each time while that doesn't help. A VM that was off comes by itself this way."""
        now = time.monotonic()
        if self.view.pane:
            if now - self.tried > 20:
                self.failed = 0
        elif now - self.tried >= min(AGAIN[1], AGAIN[0] * 2 ** self.failed) or self.owner.just_came(self.source):
            self.failed = min(self.failed + 1, 6)
            self.start()

    def bring(self, view):
        """Take the display of the main window for the time of a full screen, see ScreenView.lend()."""
        self.guest = view
        self.brought = view.lend(self, self.monitor)
        self.add(self.brought)
        self.brought.show()

    def left(self):
        """Whether that display has ended, or was opened anew in the main window."""
        return bool(self.guest and (self.guest.pane is not self.brought or self.brought.ended))

    # -- a part of the display of another window

    def follow(self, leader, screen):
        """Draw this screen of the VM that the other window shows. Its display can have been opened anew since the last look."""
        pane = leader.view.pane if leader.view else None
        if self.glass and (pane is None or self.glass.pane is not pane):
            self.let_go()
        self.leader = leader
        if pane is None:
            if not self.get_child():
                self.add(label("Connecting…"))
                self.show_all()
            return
        if not self.glass:
            for w in self.get_children():
                w.destroy()
            self.glass = Glass(pane, first=pane.area)
            self.add(self.glass)
            pane.further.append(self.glass)
            self.glass.show()
        if self.glass.only != screen:
            self.glass.only = screen
        pane.share_out()

    def let_go(self):
        """Take the area out of the display."""
        g, self.glass = self.glass, None
        if g:
            if g.locked:
                g.lock(False)
            if g in g.pane.further:
                g.pane.further.remove(g)
            if g.get_parent():                  # taken out first, so that it can still tidy up on the graphics card, see Glass._gl_stop()
                g.get_parent().remove(g)
            g.destroy()

    def close_down(self):
        self.let_go()
        if self.guest:
            view, pane, self.guest, self.brought = self.guest, self.brought, None, None
            if pane.get_parent() is self:
                self.remove(pane)
            view.take_back(pane)
        if self.view:
            self.view.shut()
            self.view = None
        self.destroy()


class Bar(Gtk.Window, full_screen.Upward):
    """The way out for the mouse. Each of this computer's monitors that shows something has a bar of its own, which drops from the middle of its upper edge. It takes away the screen on this one
    monitor, or ends everything. It shows by itself for a few seconds at first, because nobody looks for what they have never seen."""
    GREET = 6                                   # seconds

    def __init__(self, owner, w):
        super().__init__(type=Gtk.WindowType.POPUP)
        from .screens import Drop
        self.owner, self.area, self.last = owner, w.area, None
        self.reach = w.area[2] * SPREAD
        self.get_style_context().add_class("full-tab")
        self.name = Gtk.Label(max_width_chars=40, ellipsize=Pango.EllipsizeMode.MIDDLE)
        monitor, buttons = w.monitor, Gtk.Box(spacing=8)
        for b in (button("Take it off this monitor", lambda: GLib.idle_add(owner.take_off, monitor), "suggested-action",
                         tip="This monitor shows its own desktop again. The others go on, and the arrangement stays as it is"),
                  button("Next", lambda: GLib.idle_add(lambda: owner.app.next_vm("the button", None, monitor) and False),
                         tip=f"The next VM, or the next computer of the group in MeshCentral. Also with {flip.ways(owner.app.cfg)}"),
                  button("End all (F11)", lambda: owner.end(why="End in the bar")), button("Back to the arrangement", owner.back), button("Layout", owner.move)):
            buttons.pack_start(b, False, False, 0)
        box = Gtk.Box(spacing=12, margin=8)
        box.pack_start(self.name, False, False, 4)
        box.pack_start(buttons, False, False, 0)
        self.add(box)
        box.show_all()
        if buttons.get_preferred_width()[1] + 340 > w.area[2]:      # the name goes above the buttons on a narrow monitor, such as one that stands upright
            box.set_orientation(Gtk.Orientation.VERTICAL)
        self.drop = Drop(time.monotonic(), self.GREET)

    def look(self, x, y, here, source):
        """Where the pointer is now, and whether the X server still hears of it. The rules for coming and going are those of the bar of full screen, see Drop."""
        now, middle, top = time.monotonic(), self.area[0] + self.area[2] // 2, self.area[1]
        above = self.owner.monitor_above(self.area)
        before, self.last = self.last, (x, y)
        if above and self.went_up(before and (before[0] - middle, before[1] - top), (x - middle, y - top), here):
            self.drop.call(now)
        edge = here and abs(x - middle) <= self.reach and 0 <= y - top <= (WIDER if above else EDGE)
        if edge and above and self.owner.app.mouse_away():          # it only seems to rest at the edge: the mouse is on a VM's monitor above
            edge = False
        self.drop.look(now, "bar" if here and self.get_mapped() and self._holds(x, y) else "edge" if edge else "away", above)
        if self.drop.out and not self.get_mapped():
            self.name.set_text(" ".join([self.owner.title_of(source), *self.owner.trouble[:1]]))     # the page with its notes is covered now
            wide = self.get_preferred_width()[1]
            self.resize(wide, 1)                # as high as it needs to be
            self.move(middle - wide // 2, top)
            self.show()
            self.get_window().raise_()
        elif not self.drop.out and self.get_mapped():
            self.hide()

    def _holds(self, x, y):
        (left, top), (wide, high) = self.get_position(), self.get_size()
        return left - 30 <= x < left + wide + 30 and top <= y < top + high + 30


class Wall:
    """Keeps the windows and loans as the arrangement says, until somebody ends it."""

    def __init__(self, app):
        self.app, self.windows, self.wanted, self.loans, self.bars = app, {}, [], [], {}         # bars: {monitor: Bar}
        self.lent = {}                          # {(VM that owns the monitor, its number there): (source, the lend.Loan)}, the same loans as in self.loans
        self.timers, self.at, self.there = [], None, {}
        self.hopes, self.given, self.trouble = False, set(), []     # see renew(): whether loans are wanted, what was given back on purpose, and what is in the way now
        self.next, self.tries = 0, 0
        self.aside = set()                      # {(this computer's monitor, source)} of what was taken off in the bar, until the next Show
        self.extra = {}                         # {(this computer's monitor, source): whether all its screens show in one picture} for the full screen of one VM beside the main window, see put()
        self.guests = {}                        # {(monitor, source): view of the main window} for those of them whose display itself goes there
        self.f11, self.typed = True, 0.0        # whether F11 was down at the last look, and when the keyboard was looked after last, see f11_there()
        self.under = {}                         # {monitor: source}: what the arrangement shows there as soon as the full screen of a single VM leaves that monitor, see put()
        self.asks = full_screen.Upward()        # whether the pointer is still over a window that the X server knows
        self.frozen, self.began = None, 0.0     # the main window's surface while it must not draw, see rest_main(), and when this showing began

    def renumbered(self, uuid, moves):
        """The VM has numbered its monitors anew. What shows goes on, and is only known by its new number. A loan finds the monitor by itself, see lend.FromHelper."""
        new = lambda source: wall.renumbered(source, uuid, moves)
        self.wanted, self.under = new(self.wanted), new(self.under)
        for w in self.windows.values():
            w.source = new(w.source)
        self.lent = {at: (new(source), loan) for at, (source, loan) in self.lent.items()}
        self.aside = {(m, new(s)) for m, s in self.aside}
        self.extra, self.guests, self.there = {(m, new(s)): v for (m, s), v in self.extra.items()}, {(m, new(s)): v for (m, s), v in self.guests.items()}, {new(s): v for s, v in self.there.items()}

    @property
    def on(self):
        return bool(self.wanted or self.hopes or any(loan.on for loan in self.loans))

    @property
    def arranged(self):
        """Whether the arrangement shows, and not only the full screen of single VMs. The button Set Screens and the page are about the arrangement alone."""
        return bool(self.under or self.hopes or any(loan.on for loan in self.loans) or any(one not in self.extra for one in self.wanted))

    def put(self, places, whole=False, view=None):
        """Full screen of one VM or computer on monitors where the main window is not, so that this one stays as it is. places: [(monitor, source)]. whole: all its screens in one picture.
        view: whose display itself goes there, because it can't be shown twice. What shows on other monitors goes on. What the arrangement shows on these comes back afterwards."""
        self.under.update({m: s for m, s in self.wanted if (m, s) not in self.extra and any(m == at for at, _s in places)})
        for m, s in places:                     # the VM that belongs there takes the monitor itself, so nothing waits beneath it
            if m in self.under and wall.parsed(self.under[m])[:3] == wall.parsed(s)[:3]:
                del self.under[m]
        self.aside -= set(places)
        new = {m for m, _s in places}
        self.extra.update({one: whole for one in places})
        self.guests.update({one: view for one in places if view})
        trouble = self.show([one for one in self.wanted if one[0] not in new] + list(places), self.loans_now())
        self.app.show_tab()
        return trouble

    def loans_now(self):
        """The loans that go on when only the windows here change."""
        found = self.app.wall_pieces()
        return wall.plan(found, wall.shown(self.app.cfg["wall"], found))[1] if self.hopes or self.loans else []

    def show(self, windows, loans):
        """windows, loans: as wall.plan() returns them. Returns what could not be shown, as sentences."""
        windows = [one for one in windows if one not in self.aside]
        self.extra = {one: whole for one, whole in self.extra.items() if one in windows}
        self.guests = {one: view for one, view in self.guests.items() if one in windows}
        self.under = {m: s for m, s in self.under.items() if any(m == at for at, _s in self.extra)}
        # What stays the same goes on, so that a change on one monitor is not seen on the others. Above all a MeshCentral computer would tell whoever sits there of each new connection, or ask
        before, self.lent, self.loans = self.lent, {}, []
        stay = self.staying(windows)
        self.end(quiet=True, stay=stay)
        trouble = []
        for owner, number, source in loans:     # first, because these may ask, and a question would be hidden behind the windows
            what, old = before.get((owner, number), (None, None))
            if old and old.on and what == source:
                loan, why = old, ""
            else:
                loan, why = self.try_lend(owner, number, source)    # it takes over from the old one, see lend.Guest.lend()
            if loan:
                self.lent[owner, number] = source, loan
                self.loans.append(loan)
            elif not why:
                self.given.add((owner, number, source))             # the person said no
            trouble += [why] if why else []
        self.hopes, self.trouble, self.next, self.tries = bool(loans), trouble, time.monotonic() + 1, 0
        if loans:
            log.info("Arranged screens: %d of %d monitors at VMs' cards get a picture now. %s", len(self.loans), len(loans), " ".join(trouble))
        for key, (_source, old) in before.items():
            if not any(old is loan for loan in self.loans):         # also one that was taken over from, where this changes nothing any more
                old.stop()
        if windows:
            if self.app.covers_all():
                self.app.leave_full("the arranged screens")
            if not stay:
                self.began = time.monotonic()
            self.wanted = sorted(windows, key=lambda one: one[0] not in stay or not stay[one[0]].view)   # a display that is open stays the one that others of its VM draw from, see look()
            self.there = {s: self.available(s) for _m, s in windows}
            log.info("Arranged screens: %s", "; ".join(f"{m} {'still shows' if m in stay else 'shows'} {self.title_of(s)}" for m, s in windows))
            self.look()
            self.rest_main()
            self.timers = [GLib.timeout_add(STEP, self.pointer)]
        self.timers.append(GLib.timeout_add(LOOK, self.again))
        return trouble

    def staying(self, windows):
        """{monitor: its window} for those that go on as they are: the same source, and a display that is open. One that failed begins anew, because Show also means "try again"."""
        same = {m: self.windows[m] for m, s in windows if m in self.windows and self.windows[m].source == s and self.windows[m].pane()}
        return {m: w for m, w in same.items() if not w.leader or w.leader in same.values()}     # a window without a display of its own needs the one that it draws from

    def try_lend(self, owner, number, source, again=False):
        """lend(), which also says what lend_now() left in lent_over. Without a loan and without a reason, the person said no."""
        self.app.lent_over.pop((owner, number), None)
        loan, why = self.lend(owner, number, source, again)
        return loan, why or ("" if loan else self.app.lent_over.get((owner, number), ""))

    def renew(self):
        """A loan ends when anything about the VM's monitors changes: Windows arranges them anew, the main one is another, the virtual screen comes or goes, the helper starts again. The person
        still wants the picture there, and saw only the VM's own desktop from then on. So whatever is missing is tried again, under the number that the monitor has now. Only what was given
        back on purpose, with Scroll Lock or in the VM, stays that way until the arrangement changes or Show is pressed."""
        if not self.hopes:
            return
        if any(not loan.on and loan.pictures for _source, loan in self.lent.values()):
            # One that did show was lost just now. What went wrong before says nothing about that, so it doesn't wait for the long pause that came from those tries
            self.tries, self.next = 0, min(self.next, time.monotonic())
        if time.monotonic() < self.next:
            return
        found, trouble, open_ = self.app.wall_pieces(), [], False
        chosen = wall.shown(self.app.cfg["wall"], found)
        want = {(o, n): s for o, n, s in wall.plan(found, chosen)[1]}
        # The full screen of a single VM can have such a monitor for a while. What is arranged there waits until it is over
        for key in [k for k in want if self.app.spread.holds(*k)]:
            del want[key]
            self.lent.pop(key, None)
            open_ = True
        for key, (source, loan) in list(self.lent.items()):
            if loan.on and want.get(key) == source:
                open_ = True
                continue
            if loan.on:                         # this number means another monitor now
                loan.stop()
            elif loan.why in ("", lend.ALREADY):
                self.given.add((*key, source))
            else:
                log.info("Arranged screens: monitor %d of VM %s lost its picture, and it is tried again: %s", key[1] + 1, key[0][:8], loan.why)
            del self.lent[key]
        for (owner, number), source in want.items():
            if (owner, number) in self.lent or (owner, number, source) in self.given:
                continue
            loan, why = self.try_lend(owner, number, source, True)
            if loan:
                self.lent[owner, number] = source, loan
            elif not why:
                self.given.add((owner, number, source))
            open_ = open_ or bool(loan or why)
            trouble += [why] if why else []
        self.loans = [loan for _source, loan in self.lent.values()]
        # Soon after a change, and then more and more seldom, because a VM can be off for hours
        fine = not trouble and all(loan.pictures for loan in self.loans)
        self.tries = 0 if fine else self.tries + 1
        self.next = time.monotonic() + (1 if fine else min(2 ** (self.tries - 1), 15))
        if trouble != self.trouble:
            self.trouble = trouble
            log.info("Arranged screens: %s", " ".join(trouble) or "nothing is in the way any more")
        self.hopes = open_


    def lend(self, owner, number, source, again=False):
        """Show a VM's screen, or a MeshCentral computer, on a monitor at another VM's card. Returns (lend.Loan or None, what is in the way or "").
        told: the page says what the owner of the monitor could see and do as soon as a screen is put there. A question at Show came on top of that, with Cancel as its answer to Enter, and
        after a Cancel nothing said why the monitor stayed as it was."""
        kind, *rest = wall.parsed(source)
        v = self.app.vm(gpu.URI, owner)
        name = v["name"] if v else "a VM"
        guest = self.app.lender and v and v["state"] == "running" and self.app.lender.guests.get(self.app.in_vm_address(owner))
        if not guest or number is None or number >= len(guest.monitors):
            return None, self.app.card_why(owner) or f"{name} doesn't answer, so its monitor stays as it is."
        if kind == "mesh":
            if not self.available(source):
                return None, f"{self.title_of(source)} is not on, so the monitor of {name} stays as it is."
            return self.app.lend_now(owner, name, number, guest.monitors[number], source, again=again, told=True), ""
        uri, uuid, screen = rest
        what = self.app.vm(uri, uuid)
        if uri != gpu.URI or not what or not self.available(source):       # by the same rule as on this computer's monitors, so that a VM never shows on one kind and not on the other
            return None, f"{self.title_of(source)} is not running here, so the monitor of {name} stays as it is."
        return self.app.lend_now(owner, name, number, guest.monitors[number], uuid, screen, again, told=True), ""

    def end(self, quiet=False, why="virtual-virtman closes", stay=()):
        """Close all of it. What was on the monitors is there again. why: for the log, because a showing that ended by itself would look the same there. stay: the monitors whose windows go on."""
        was = self.on
        for t in self.timers:
            GLib.source_remove(t)
        self.timers, self.wanted = [], []
        for w in sorted((w for m, w in self.windows.items() if m not in stay), key=lambda w: w.leader is None):     # those that draw from another one's display first
            w.close_down()
        self.windows = {m: w for m, w in self.windows.items() if m in stay}
        if not self.windows:
            self.rest_main()                    # it is in sight again
        for m in [m for m in self.bars if m not in stay]:
            self.bars.pop(m).destroy()
        if not self.windows:
            self.asks.stop_asking()
            self.asks = full_screen.Upward()
        if not quiet:
            self.aside, self.extra, self.guests, self.under = set(), {}, {}, {}
        for loan in self.loans:
            loan.stop()
        self.loans, self.lent, self.hopes, self.given, self.trouble = [], {}, False, set(), []
        if was and not self.app.closed:
            self.app.show_tab()                 # Set Screens, below the list of VMs, is lit only while this shows
        if was and not quiet:
            log.info("Arranged screens: over, by %s", why)
            if not self.app.closed:
                self.app.present_with_time(now_of(self.app))

    def take_off(self, monitor, why="its bar"):
        """Only this monitor is free again. The arrangement keeps what belongs there, for the next Show. Otherwise a look at the desktop would cost the person a part of their arrangement."""
        source = next((s for m, s in self.wanted if m == monitor), None)
        if source is None:
            return False
        log.info("Arranged screens: %s is taken off %s by %s", self.title_of(source), monitor, why)
        if (monitor, source) not in self.extra:         # the full screen of one VM is not a part of the arrangement that Show would bring back
            self.aside.add((monitor, source))
        # The answer to the click comes first: closing the display and arranging the rest can take a moment, and until then the click seemed to be lost
        for w in (self.bars.get(monitor), self.windows.get(monitor)):
            if w:
                w.hide()
        self.app.get_display().flush()
        loans = self.loans_now()
        rest = [one for one in self.wanted if one[0] != monitor]
        if monitor in self.under:               # the arranged screen that waited for its monitor
            rest.append((monitor, self.under.pop(monitor)))
        if rest or loans:
            self.show(rest, loans)              # what stays the same goes on, also where another window drew from the display of this one
        else:
            self.end(why="the last screen was taken off")
        self.app.show_tab()                     # Set Screens is lit while the arrangement shows
        return False

    def back(self):
        self.end(why="Back to the arrangement in the bar")
        self.app.go("wall")

    def move(self):
        """The same, but to its first step."""
        self.end(why="Layout in the bar")
        self.app.place_monitors()

    # -- while it shows

    def again(self):
        """One look, and the next one in any case: a timer whose function fails would never run again, and with it the display that it keeps."""
        try:
            self.renew()
            if self.wanted:
                self.look()
        except Exception:
            log.exception("The arranged screens")
        return True

    def look(self):
        """Bring the windows in line with the monitors that are there now, and with the VMs."""
        monitors = monitors_of(self.app.get_display())
        for m, w in list(self.windows.items()):
            if m not in monitors or monitors[m] != (w.number, w.area):      # unplugged, or moved in the display settings
                for other in [o for o in self.windows.values() if o.leader is w]:
                    self.windows.pop(other.monitor).close_down()
                if m in self.windows:
                    self.windows.pop(m).close_down()
        for m, source in self.wanted:
            if m in monitors and m not in self.windows:
                w = self.windows[m] = WallWindow(self, m, *monitors[m], source)
                w.come()
        for w in self.windows.values():
            w.stay()
        leaders = {}
        for m, source in self.wanted:
            w = self.windows.get(m)
            if not w:
                continue
            if (m, source) in self.guests:
                if not w.guest:
                    w.bring(self.guests[m, source])
                elif w.left():
                    GLib.idle_add(self.take_off, m, "the end of its connection")
                continue
            what = wall.parsed(source)
            shared = what[:3] if what[0] == "vm" and self.by_card(*what[1:3]) else None
            if shared in leaders and not w.view:
                pane = leaders[shared].pane()
                w.follow(leaders[shared], self.screen_of(pane, what[3]) if pane else None)
                continue
            if shared:
                leaders.setdefault(shared, w)
            if not w.view:
                w.let_go()
                w.leader = None
                for old in w.get_children():
                    old.destroy()
                w.open(self.title_of(source), lambda on_end, mode, w=w, source=source: self.make(w, source, on_end, mode))
            w.keep()
            if shared and w.view.pane and hasattr(w.view.pane, "show_again"):
                self._pick(w.view.pane, what[3], self.extra.get((m, source), False))
        self.there = {s: self.available(s) for _m, s in self.wanted}
        for m, bar in list(self.bars.items()):
            if m not in self.windows or bar.area != self.windows[m].area:       # its monitor was unplugged or moved
                self.bars.pop(m).destroy()
        for m, w in self.windows.items():
            if m not in self.bars:
                self.bars[m] = Bar(self, w)

    @staticmethod
    def screen_of(pane, screen):
        """The number of the VM's screen, from 0. None stands for the main one, which can change at any time."""
        return pane.order()[0] if screen is None else screen

    def _pick(self, pane, screen, whole=False):
        choice = None if whole else MAIN_SCREEN if screen is None else screen
        if pane.choice != choice:
            pane.show_again(choice)

    def pointer(self):
        """Many times a second: the keyboard follows the mouse to another window, and the bar comes and goes."""
        try:
            _s, x, y, mask = self.app.get_screen().get_root_window().get_device_position(self.app.get_display().get_default_seat().get_pointer())
            moved, self.at = (x, y) != self.at, (x, y)
            w = self.window_at(x, y)
            held = mask & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK | Gdk.ModifierType.BUTTON3_MASK)
            locked = any(getattr(v.pane(), "locked", False) for v in self.windows.values())
            # Not during a drag, which belongs to the window where it began, nor while a game holds the mouse. The main window lies behind at the start, and still has the
            # keyboard when the mouse stands still after the click on Show
            if (moved or self.app.is_active() and w and w.get_mapped()) and w and not held and not locked and not w.is_active():
                w.active()
            self.rest_main()
            if self.guests and self.f11_there():
                GLib.idle_add(lambda: self.end(why="F11") and False)
                return True
            if self.bars and not locked:
                here = moved or self.asks.pointer_here()        # a pointer that moves is there for sure
                for m, bar in self.bars.items():
                    if m in self.windows and self.windows[m].get_mapped():
                        bar.look(x, y, here, self.windows[m].source)
        except Exception:
            if not self.failed:
                log.exception("The bar of the arranged screens")
            self.failed = True
        return True

    failed = False

    def f11_there(self):
        """Whether F11 was pressed in a window with FreeRDP. That takes the whole keyboard, so GTK never hears of the key, and the X server is asked whether it is down."""
        there = [w.brought for w in self.windows.values() if w.guest and isinstance(w.brought, displays.EmbedPane) and w.brought.x and (w.is_active() or w.brought.has_keyboard())]
        # A click can give the keyboard back to our own window around it. In the main window that may be meant for a menu, but here is nothing else to type in
        if there and time.monotonic() - self.typed > 0.3:
            self.typed = time.monotonic()
            for w in self.windows.values():
                if w.guest and w.is_active() and w.brought in there and not w.brought.has_keyboard():
                    w.brought.grab()
        before, self.f11 = self.f11, bool(there) and there[0].key_down("F11") and not (there[0].key_down("Control_L") or there[0].key_down("Control_R"))      # with Ctrl it means the next VM, see flip.RdpWatch
        return self.f11 and not before

    def covered(self):
        """Whether nothing of the main window is in sight, because each monitor that it reaches has one of these windows."""
        (x, y), (wide, high) = self.app.get_position(), self.app.get_size()
        reached = [m for m, (_n, (left, top, w, h)) in monitors_of(self.app.get_display()).items() if x < left + w and left < x + wide and y < top + h and top < y + high]
        return bool(reached) and all(m in self.windows and self.windows[m].get_mapped() for m in reached)

    def rest_main(self):
        """The main window doesn't draw while it is covered. In a Wayland session, a window that nobody sees is told about once a second that its picture was shown, and OpenGL waits for that
        after each picture. All windows here share one thread, so the pictures on the monitors, the bar and every click waited along with it. This is most likely what left both monitors black
        at first; it could not be measured on a real graphics card.
        It draws when it has the keyboard, apart from the first seconds, when it still has that from the click on Show, and while one of its questions is open."""
        app = self.app
        asks = any(t.get_visible() and t.get_transient_for() is app for t in Gtk.Window.list_toplevels())
        still = bool(self.windows) and not asks and (not app.is_active() or time.monotonic() - self.began < 3) and self.covered()
        if still and not self.frozen and app.get_window():
            self.frozen = app.get_window()
            self.frozen.freeze_updates()        # with it rests the window's clock, which asks the VM for pictures, as on a page that isn't open
            log.info("Arranged screens: the main window is covered, so it draws nothing")
        elif self.frozen and not still:
            window, self.frozen = self.frozen, None
            if not window.is_destroyed():
                window.thaw_updates()
                app.queue_draw()

    def window_at(self, x, y):
        return next((w for w in self.windows.values() if 0 <= x - w.area[0] < w.area[2] and 0 <= y - w.area[1] < w.area[3]), None)

    def monitor_above(self, area):
        """Whether a monitor begins right above, this computer's or a VM's on the desk, so that the pointer doesn't stop at the edge."""
        x, y = area[0] + area[2] // 2, area[1] - 1
        return self.app.desk_above(x, y) or any(ax <= x < ax + aw and ay <= y < ay + ah for _n, (ax, ay, aw, ah) in monitors_of(self.app.get_display()).values())

    # -- what a source is

    def guest_of(self, source):
        """The view of the main window that lends its display for this source, or None."""
        return next((view for (_m, s), view in self.guests.items() if s == source), None)

    def title_of(self, source):
        if self.guest_of(source):
            return self.guest_of(source).title
        what = wall.parsed(source)
        if what and what[0] == "vm":
            v = self.app.vm(*what[1:3])
            return (v["name"] if v else "A VM that is gone") + (f", screen {self.app.wall_number(what[2], what[3])}" if what[3] is not None else "")
        if what and what[0] == "mesh":
            c = self.app.mesh_computer(*what[1:3])
            screen = self.app.mesh_screen_name(*what[1:])
            return (c.name if c else "A MeshCentral computer") + (f": {screen}" if screen else "")
        return "This computer"

    def available(self, source):
        """Whether there is something to connect to now."""
        if self.guest_of(source):
            return True
        what = wall.parsed(source)
        if what[0] == "vm":
            v = self.app.vm(*what[1:3])
            return bool(v and v["state"] in ("running", "paused"))
        c = self.app.mesh_computer(*what[1:3])
        return bool(c and c.shows)

    def just_came(self, source):
        """Whether it came since the last look. Then nobody should have to wait until the next try."""
        return self.available(source) and not self.there.get(source)

    def by_card(self, uri, uuid):
        return self.app.sends_main(uri, uuid)

    def make(self, w, source, on_end, mode):
        """Open the display for a window: the card's picture where the VM has one, or else what comes straight from QEMU, which any number of windows can watch.
        A VM that started without QEMU's own line shows over VNC while it has that, which is smoother than single pictures, or else over SPICE."""
        app, what = self.app, wall.parsed(source)
        title = self.title_of(source)
        if not self.available(source):
            raise Off(f"{title} is not on. Its screen comes here by itself as soon as it is.")
        if what[0] == "mesh":
            from . import mesh_pane
            sid, c = what[1], app.mesh_computer(*what[1:3])
            s = app.mesh_settings(sid)
            return mesh_pane.MeshPane(on_end, displays.FIT, app.mesh_servers[sid], c.id, c.mac, s.get("quality", 60), s.get("pause", 50), s.get("by_number", False), c.here,
                                      None if c.here and what[3] is None else app.mesh_display(what[3]))        # of this computer, one that doesn't have this very window in it
        uri, uuid = what[1:3]
        app.desk_of(uri, uuid)                  # Direct Access asks it for the person's choices
        if self.by_card(uri, uuid):
            pane = app.open_picture(uri, uuid, on_end)
            if f"gpuview|{uri}|{uuid}" not in app.panes:        # the main window's display has the sound if there is one, and SPICE carries it only once
                pane.talk(True)
            return pane
        there = app.servers_of(uri, uuid)[1]
        if "vnc" in there and not app.has_line(uri, uuid):
            return app.open_console(uri, uuid, "vnc", on_end, displays.FIT, w.view)
        if not there:
            raise RuntimeError(f"{title} has neither Direct Access nor a virtual screen now. Turn one on under Turn on or off, set up.")
        elsewhere = any(o is not w and o.view and o.view.pane and wall.parsed(o.source)[:3] == what[:3] for o in self.windows.values())
        if "spice" in there and not app.has_line(uri, uuid) and not elsewhere:         # SPICE shows a VM in one place at a time, and is smoother than single pictures
            if f"spiceview|{uri}|{uuid}" in app.panes:         # the view stays, or the main window would have nothing there, not even its buttons
                app.panes[f"spiceview|{uri}|{uuid}"].ended("SPICE shows a VM in one place at a time. It is on another monitor now, and can be opened here again after that.")
            return app.open_console(uri, uuid, "spice", on_end, displays.FIT, w.view)
        return app.open_straight(uri, uuid, on_end, displays.FIT)
