"""Full screen on several of this computer's monitors, with one of the VM's screens on each.

Direct Access receives every screen of the VM all the time, so it only takes a further window for each monitor that draws another one of them. The main
window stays what it is: it has the bar at the top and the keyboard. The further windows leave the keyboard to it, so F11, Pause and all that is typed go
where they always go, whichever monitor the mouse is on. Only while one of them holds the mouse, for a game or for a monitor at the VM's card, it has the keyboard, too. The mouse needs nothing special either. It crosses from monitor to monitor as this computer has
them arranged, and each window tells the VM the place on the screen that it shows.

What was on those monitors stays there, behind the windows, and is back as soon as they close.

With RDP, FreeRDP fills the chosen monitors with one window of its own, and Windows makes a screen for each of them, see RdpPane.spread_over(). SPICE and VNC
bring the picture of one screen, so they stay on one monitor.

The person chooses for each VM which of its screens goes on which monitor, or lets virtual-virtman do it: the VM then looks as if it ran right on this computer.
Its screens go where they fit, see like_here.py, and with a helper that can do it, its desktop is arranged like this computer's monitors until full screen
ends. Monitors at the cards of VMs can take part, too: a VM shows its own screens there by itself, and another VM lends its monitor, see borrow(). Where they stand
is known from the page "Arrange". A monitor of this computer is remembered by the name of its connector, such as DP-1, because the
order in which the desktop lists them can change with every start."""
import struct
import time

from gi.repository import Gdk, GLib, Gtk

from . import beyond, desk_more, full_screen, gpu, in_vm, lend, like_here, placement, wall
from .debug import log
from .displays import SpicePane
from .flip import WHEEL
from .glass import Glass
from .identify import Label
from .number_card import FromNumber
from .placement import FREE, STAYS, Now, Wants, free_monitors

LOOK = 200                                      # milliseconds between two looks at whether all is still as it should be
NUMBERS = 8                                     # seconds that each monitor shows its number
ASK_AGAIN = 2                                   # seconds between two tries to get a monitor of a VM that didn't answer
ARRANGED = "arranged"                           # what the arrow beside Full screen passes on for the monitors under Arrange. The settings have no entry then
WHOLE = 3                                       # seconds to wait at the start for screens of the VM that have no picture yet


def uuid_of(view):
    """The VM that a display shows. The names of displays end with it. A saved remote desktop has its number there."""
    return view.node.split("|")[-1]


def for_vm(choices, uuid, value=None, empty_too=False):
    """The settings hold some choices for each VM on its own, as {uuid: choice}. This gives them with the choice of one VM changed, and leaves the old ones as they
    are. Without a value the VM has none any more. empty_too: also keep a value that says no, where that is something else than never having chosen."""
    others = {u: c for u, c in choices.items() if u != uuid}
    return {**others, uuid: value} if value or empty_too else others


def monitors_of(display, extra=False):
    """{name: (number, (x, y, width, height))} of this computer's monitors. Two with the same name, or without one, are told apart by their place. Those that desk_more.py added are
    left out: they are monitors of VMs that show this desktop, and no VM's screen is to go there. extra: with them."""
    out = {}
    for n in range(display.get_n_monitors()):
        m = display.get_monitor(n)
        g = m.get_geometry()
        name = m.get_model() or "Monitor"
        if name in desk_more.NAMES and not extra:
            continue
        if name in out:
            name = f"{name} at {g.x}, {g.y}"
        out[name] = n, (g.x, g.y, g.width, g.height)
    return out


def usable(chosen, monitors, screens):
    """{monitor: screen of the VM} without what is not there now: a monitor that is off, or a screen that the VM does not have. chosen comes from the
    settings file, so nothing about its form is taken for granted."""
    if not isinstance(chosen, dict):
        return {}
    return {m: s for m, s in chosen.items() if m in monitors and s in screens}


def swapped(at, home, before, now):
    """The arrangement after the main window went from one screen of the VM to another one. If that one is on another monitor, the two change places, so
    that no screen shows twice while another one is gone. now: None for all of them in one picture, which changes nothing elsewhere."""
    return {m: now if m == home and now is not None else before if s == now and m != home and before is not None else s for m, s in at.items()}


def now_of(window):
    """The X server's time of right now. GNOME gives the keyboard only to a window that can say that the person asked for it just now."""
    try:
        import gi
        gi.require_version("GdkX11", "3.0")
        from gi.repository import GdkX11
        return GdkX11.x11_get_server_time(window.get_window())
    except (ImportError, ValueError, TypeError):            # not a window of the X server
        return Gdk.CURRENT_TIME


class Further(Gtk.Window):
    """The window on one further monitor. It shows one of the VM's screens and takes the mouse there. The keyboard stays with the main window, except
    while the mouse is held here."""

    def __init__(self, app, pane, number, area, screen):
        super().__init__(title="virtual-virtman", accept_focus=False, focus_on_map=False, skip_taskbar_hint=True, skip_pager_hint=True, decorated=False)
        self.app, self.pane, self.number, self.area = app, pane, number, area
        self.get_style_context().add_class("vm-full")               # black around the picture, as in the main window
        self.set_default_size(area[2], area[3])
        self.glass = Glass(pane, first=pane.area)
        self.add(self.glass)
        pane.further.append(self.glass)
        self.show_screen(screen)
        self.glass.connect("button-press-event", self._pressed)
        self.wheel = Gtk.GestureMultiPress(widget=self, button=WHEEL)       # as in flip.py, where the reasons are
        self.wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.wheel.connect("begin", self._wheel, False)
        self.wheel.connect("end", self._wheel, True)
        # While it holds the mouse it has the keyboard, too. F11, Pause and the like then still belong to the main window, and the rest to the VM.
        for name, act in (("key-press-event", app._key), ("key-release-event", app._key_up)):
            self.connect(name, lambda _w, e, act=act: act(app, e))
        self.connect("delete-event", lambda *_: True)                # it goes with full screen, not alone
        self.come()

    def come(self):
        """Fill the monitor."""
        self.show_all()
        self.move(*self.area[:2])
        self.fullscreen_on_monitor(self.get_screen(), self.number)

    def show_screen(self, screen):
        self.glass.only = screen
        self.pane.share_out()

    def take_keys(self, on):
        """Get the keyboard, or give it back to the main window. See Glass.lock()."""
        self.set_accept_focus(on)
        if on:
            self.glass.grab_focus()
        elif self.app.closed or self.app.get_window().get_state() & Gdk.WindowState.ICONIFIED:
            return                              # the main window is out of the way on purpose, and must not come back for this
        to = self if on else self.app
        to.present_with_time(now_of(to))

    def _pressed(self, _w, e):
        """A click here means the VM, also after the keyboard was with another program. This window cannot take the keyboard, so the main one does."""
        if not self.app.is_active():
            self.app.present_with_time(e.time)
            self.pane.grab()
        return False                            # the VM gets the click as well

    wheel_ours = False

    def _wheel(self, g, seq, up):
        """A click with the wheel goes to the next VM, as on the main monitor."""
        if not up:
            self.wheel_ours = bool(self.app.cfg["next_wheel"] and (not self.pane.locked or self.pane.beyond))
            if self.wheel_ours:
                g.set_state(Gtk.EventSequenceState.CLAIMED)
        elif self.wheel_ours:
            self.wheel_ours = False
            GLib.idle_add(lambda: self.app.next_vm("the wheel") and False)      # after GTK is done with the event. This window goes away then

    def close_down(self):
        """Give the mouse back if it is held here, and go."""
        if self.glass.locked:
            self.glass.lock(False)
        if self.glass in self.pane.further:
            self.pane.further.remove(self.glass)
        self.destroy()


class Spread:
    """Keeps the further windows right while full screen is on: for the VM that shows, with the screens and monitors that are there."""

    def __init__(self, app):
        self.app, self.view, self.pane = app, None, None
        self.at, self.windows = {}, {}          # {monitor: screen}, {monitor: Further}
        self.home, self.shown, self.before = None, None, None       # the main window's monitor, the screen that it showed last, and what it showed before full screen
        self.timer = 0
        self.stood = {}                         # {VM: its display}, for the VMs whose desktop stands like this computer's monitors now
        self.since, self.fitted = 0, None       # when this VM's turn began, and for which monitors and screens the places were worked out
        self.loans, self.lent_to = [], None     # monitors at other VMs' cards that show this VM, see lend.py, and the display that they belong to
        self.missing, self.tried = {}, 0        # {key of such a monitor: source} for those that are still to come, and when that was tried last
        self.elsewhere = {}                     # {VM: Elsewhere}, for the VMs that show only on monitors at other VMs' cards now
        self.desk_ways = {}                     # {VM: (when, answer)}, see by_desk()
        self.known = {}                         # {VM: {key of a monitor at its own card: screen}}, see desk_of()
        self.rdp = set()                        # the displays whose FreeRDP has a window of its own now
        self.placed_for = {}                    # {VM: (when, the settings it is from, answer)}, see placed()
        app.connect("window-state-event", lambda *_: GLib.idle_add(self.look) and False)

    def placed(self, uuid):
        """wall.of_vm() for this VM, with its main screen by its number. It is asked many times a second, so the answer is kept for a moment, and until something is arranged anew: the settings
        of the page are then another object. A single monitor that was picked in the arrow beside Full screen goes first."""
        if self.app.cfg["full_on"].get(uuid):
            return {}, {}
        kept, now = self.app.cfg["wall"], time.monotonic()
        at, of, answer = self.placed_for.get(uuid, (-100, None, None))
        if now - at > 0.4 or of is not kept:
            own, over = wall.of_vm(kept, self.app.wall_pieces(), uuid)
            # The main screen can be another one than when it was arranged, and that one can have a monitor of its own. Then this is the next one, or two monitors would show the same
            taken, order = {*own.values(), *over.values()}, self.app.wall_order(uuid)
            first = next((i for i in order if i not in taken), order[0])
            answer = tuple({k: first if s is None else s for k, s in part.items()} for part in (own, over))
            self.placed_for[uuid] = now, self.app.cfg["wall"], answer          # wall_pieces() can have changed the settings
        return answer

    def choice(self, uuid):
        """What full screen was told for more than the usual one monitor: like_here.WAY, {monitor of this computer: screen}, which is empty when only monitors at VMs' cards were chosen, or None.
        The monitors are those under Arrange, so that page, Set Screens and Full screen can't disagree."""
        if self.app.cfg["spread"].get(uuid) == like_here.WAY:
            return like_here.WAY
        own, over = self.placed(uuid)
        return own if own or over else None

    def chosen(self, view):
        """What the person chose for this VM, as far as it is there now."""
        pane, uuid = view.pane, uuid_of(view)
        chosen, monitors = self.choice(uuid), monitors_of(self.app.get_display())
        if chosen == like_here.WAY:
            return self.like_here(pane, monitors)
        if hasattr(pane, "spread_over"):        # with RDP, the VM makes a screen for each monitor, so every choice is there
            return usable(chosen, monitors, chosen.values()) if isinstance(chosen, dict) else {}
        if not hasattr(pane, "share_out"):      # SPICE and VNC bring one picture, for one window
            return {}
        return usable(chosen, monitors, [h.index for h in pane.heads if h.shape()])

    def way(self, view):
        """Whether this VM's full screen shall look as if it ran right on this computer."""
        return self.app.cfg["spread"].get(uuid_of(view)) == like_here.WAY

    def desk_of(self, uuid, pane):
        """{screen: area} for the VM's screens whose monitor is not one of this computer's, but has its place on the page "Arrange": those at the VM's own card,
        and those at another VM's card that show one of its screens. This computer can't find out by itself where they stand."""
        found = self.app.wall_pieces()
        # Found out once, before the desktop is arranged: while it changes, the two parts of the helper can disagree for a moment about where the screens stand
        own = self.known.get(uuid) or wall.itself(found, uuid, self.app.wall_guests().get(uuid, ()), pane.stands())
        self.known[uuid] = own
        out = {own[p.key]: wall.area(p) for p in found if p.key in own and p.where}
        if not self.way(self.view):
            out.update({s: wall.area(p) for p in found if p.where and not p.mine and p.owner != uuid and (s := self.over(uuid).get(p.key)) is not None})
        return out

    def over(self, uuid):
        """{key of a monitor at another VM's card: screen of this VM}, as the person chose it for full screen."""
        return self.placed(uuid)[1]

    def tell_mouse(self):
        """Say which places on the desk the display in full screen takes the mouse to by itself. The program that shares the mouse opens the edges to all others.
        While Scroll Lock keeps the mouse in the VM, all of them stay closed."""
        pane = self.view and self.view.pane
        full_screen.keep(None if not self.view or getattr(pane, "locked", False) else [list(a) for a in self.reaches(self.view)])

    def reaches(self, view):
        """Those places. When nothing was chosen for this VM, it takes the mouse nowhere, and then the shared mouse can go to its own monitors as well. If the person
        chose what happens at the edge, that counts."""
        uuid = uuid_of(view)
        if self.by_desk(uuid):
            return []
        what = self.choice(uuid)
        chosen = isinstance(what, dict)
        if not what and not chosen and uuid not in self.app.cfg["at_edge"]:
            return []
        over = self.over(uuid) if chosen else {}
        return [wall.area(p) for p in self.app.wall_pieces() if not p.mine and p.where is not None and (p.owner == uuid or p.key in over)]

    def at_edge(self, uuid):
        """What the mouse does at the edge of this VM's full screen, see beyond.py."""
        return beyond.STAY if self.by_desk(uuid) else self.app.cfg["at_edge"].get(uuid, beyond.CARD if self.choice(uuid) else beyond.STAY)

    def by_desk(self, uuid):
        """Whether the shared mouse takes over at the edges of this VM's full screen.

        The display could take the mouse to the VM's other monitors itself, but it goes by the VM's own desktop, on which they often stand elsewhere than on the person's desk. It then
        found nothing at the edge, and the shared mouse stayed away, because the display had claimed those monitors. The layout is what the person has chosen, so it counts wherever
        the shared mouse can go. Asked many times a second, so the answer is kept for a moment."""
        at, answer = self.desk_ways.get(uuid, (-100, False))
        if time.monotonic() - at > 1:
            over, found = self.over(uuid), self.app.wall_pieces()
            owners = {p.owner for p in found if p.where is not None and not p.mine and p.owner and (p.owner == uuid or p.key in over)}
            answer = bool(owners) and self.app.cfg["at_edge"].get(uuid, beyond.CARD) == beyond.CARD and not any(self.app.mouse_said(o) for o in owners)
            if answer != self.desk_ways.get(uuid, (0, None))[1]:
                log.info("The mouse in full screen of VM %s goes by %s", uuid[:8], "the layout of the monitors" if answer else "the VM's own desktop")
            self.desk_ways[uuid] = time.monotonic(), answer
        return answer

    def matches(self, view):
        """Whether the VM's own desktop shall stand like the monitors while full screen is on. For an arrangement by hand the person can switch it off."""
        keep = self.app.cfg["wall"].get("keep_desktop")
        return self.way(view) or uuid_of(view) not in (keep if isinstance(keep, list) else ())

    def borrow(self, view):
        """Show this VM's screens on the monitors at other VMs' cards, if the person chose some. It may ask first, see LendPages.lend_now()."""
        self.give_back()
        self.lent_to = view
        if len(view.node.split("|")) < 3:       # a saved remote desktop. Only VMs can be shown on other VMs' monitors
            return
        _kind, uri, uuid = view.node.split("|")[:3]
        # Windows gives an RDP session screens of its own, and what the card sends then is only the locked desktop
        if self.choice(uuid) in (None, like_here.WAY) or not self.over(uuid) or hasattr(view.pane, "spread_over"):
            return
        self.missing = {k: wall.vm_source(uri, uuid, s) for k, s in self.over(uuid).items()}
        trouble = self.lend_missing()
        if trouble:
            log.info("Full screen: %s", " ".join(trouble))
            self.app.say(" ".join(trouble))

    def lend_missing(self):
        """Try the monitors that don't show this VM yet. Returns what is in the way. It is tried again while full screen is on, because a VM's helper can take a second to call, or the
        VM starts only later. A monitor that was lent once is not taken again: Scroll Lock on it ends that, and then it is meant."""
        self.tried = time.monotonic()
        self.loans = self.lost(self.loans, self.missing)
        loans, trouble = self.lend_these(self.missing)
        self.loans += loans
        return trouble

    def lend_these(self, missing):
        """Try these monitors: {key: source}. Those that are settled leave missing. Returns (the loans, what is in the way as sentences)."""
        made, trouble = [], []
        for p in self.app.wall_pieces():
            source = missing.get(p.key)
            _windows, loans = wall.plan([p], {p.key: source} if source else {})
            for owner, number, _source in loans:
                loan, why = self.app.wall.lend(owner, number, source)
                if why:
                    trouble.append(why)
                    continue
                missing.pop(p.key, None)        # it shows, or the person said no
                if loan:
                    loan.place = p.key, source  # see lost()
                    made.append(loan)
        return made, trouble

    @staticmethod
    def lost(loans, missing):
        """Loans that ended although nobody wanted it, such as when Windows arranged its monitors anew, go back into missing, so that they are tried again. The person would otherwise see the
        VM's own desktop there from then on. Returns the other loans."""
        out = [loan for loan in loans if not loan.on and loan.why not in ("", lend.ALREADY)]
        missing.update(loan.place for loan in out)
        return [loan for loan in loans if loan not in out]

    def only_elsewhere(self, uuid):
        """Whether this VM's full screen was told to use none of this computer's monitors, only those at VMs' cards. Then the main window has to stay as it is, because the person
        wants to go on working on this computer's own monitors. A choice that was cleared, or whose monitors are all gone, is none: it goes by the usual order then, see placement.py."""
        own = self.choice(uuid)
        return isinstance(own, dict) and self.reachable(uuid) and not any(m in own for m in monitors_of(self.app.get_display()))

    def holds(self, owner, number):
        """Whether the full screen of a single VM has this monitor at a VM's card now."""
        loan = getattr(self.app, "lent", {}).get((owner, number), (None, None))[1]
        return bool(loan and loan.on) and any(loan is mine for one in self.elsewhere.values() for mine in one.loans)

    def assigned(self, view):
        """The wall.Piece of the monitor that this VM or computer has under Arrange, or None. Only one that is there now. Where Arrange put it by itself, because its screen was open, doesn't
        count until the person showed it that way."""
        return self.place_of(self.who(view))

    def place_of(self, who):
        """The same for (connection, VM) or (server, computer)."""
        kept = self.app.cfg["wall"]
        if len(who) < 2 or who[0] in ("remote", "dos"):
            return None
        found = self.app.wall_pieces()
        key = next((k for k, s in wall.shown(kept, found).items() if wall.parsed(s)[1:3] == who and kept.get("auto") != [k, s]), None)
        return next((p for p in found if p.key == key), None)

    def reachable(self, uuid):
        """Whether any of the monitors at VMs' cards that were chosen for this VM can show it: it is known, and the VM that has it runs. Its helper may still have to call."""
        over = self.over(uuid)
        return bool(over) and any(p.key in over and (v := self.app.vm(gpu.URI, p.owner)) and v["state"] == "running" for p in self.app.wall_pieces() if p.owner)

    def show_on_cards(self, view):
        """Full screen on the chosen monitors at VMs' cards alone. Nothing changes on this computer's monitors."""
        _kind, uri, uuid = view.node.split("|")[:3]
        if not in_vm.SHOWN_IN:
            self.app.start_lending()            # the helpers of the VMs that have the cards are reached through it
        self.elsewhere[uuid] = Elsewhere(self, uri, uuid)

    def off_cards(self, view):
        self.elsewhere.pop(uuid_of(view)).end()
        self.app.say("The monitors at the other cards are given back")

    def refused(self):
        """What the card sends during an RDP session is only the locked desktop."""
        self.app.message("RDP can't show on these monitors.", "Only monitors at VMs' cards are chosen for this VM, and they need Direct Access, VNC or SPICE. Choose one of those "
                         "displays, or one of this computer's monitors.", Gtk.MessageType.INFO)

    def give_back(self):
        """Those monitors belong to their VMs again."""
        loans, self.loans, self.lent_to, self.missing = self.loans, [], None, {}
        for loan in loans:
            loan.stop()

    def like_here(self, pane, monitors):
        """The same as chosen(), worked out from how the monitors of both stand."""
        ours = {m: area for m, (_n, area) in monitors.items()}
        ours = like_here.real(ours, like_here.cards_of(ours))
        if hasattr(pane, "spread_over"):        # the RDP server makes its screens after ours, and arranges them the same way
            return {m: i for i, m in enumerate(ours)}
        if not hasattr(pane, "share_out"):
            return {}
        # A screen that only repeats another one's picture is not worth a monitor,
        # nor is the simulated one while the helper is about to take it off the desktop.
        aside = pane.simulated if pane.tidying() and len(pane.simulated) < pane.monitors[0] else ()
        there = [i for i in pane.order() if i not in pane.same and i not in aside and any(h.index == i and h.shape() for h in pane.heads)]
        return like_here.matched(ours, self.main_of_all(monitors), pane.stands(), there)

    def main_of_all(self, monitors):
        """The name of this computer's main monitor."""
        m = self.app.get_display().get_primary_monitor()
        g = m and m.get_geometry()
        return next((name for name, (_n, area) in monitors.items() if g and area == (g.x, g.y, g.width, g.height)), None)

    def fit(self, monitors):
        """Work out the places, and once more when there are other monitors or further screens. Screens can come one after the other while the VM
        starts, or while its desktop is arranged anew. One that goes for a moment changes nothing: its window waits for it."""
        pane = self.pane
        there = {h.index for h in pane.heads if h.shape()}
        if len(there) < pane.monitors[0] and time.monotonic() - self.since < WHOLE or not there:
            return
        ours = tuple((m, area) for m, (_n, area) in monitors.items())
        desk = self.desk_of(uuid_of(self.view), pane) if not self.fitted or not self.fitted[2] else self.fitted[2]       # the helper that knows the monitors can call later
        if self.fitted and self.fitted[0] == ours and there <= self.fitted[1] and desk == self.fitted[2]:
            return
        self.fitted = ours, there | (self.fitted[1] if self.fitted else set()), desk
        at = self.chosen(self.view)
        if not at:
            return
        if at != self.at:
            self.begin(at)
        areas = {m: area for m, (_n, area) in monitors.items()}
        cards = like_here.cards_of(areas)
        log.info("Full screen like this computer: %s", like_here.told(at, areas, cards, card_names(), [m for m in areas if m not in at]))
        if pane.memory.can_place() and len(there) > 1 and self.matches(self.view):
            self.arrange(at, areas)

    def arrange(self, at, areas):
        """Have the VM's desktop stand like the monitors that show it. How it stood is kept in the settings and not only here, so that it can be brought back
        also when virtual-virtman ended in between. What is there already stays, because it is from before the first change."""
        uuid, before = uuid_of(self.view), self.pane.stands()
        if not before:                          # the VM has not said how its screens stand, so nobody could put them back
            log.info("Full screen like this computer: the VM hasn't told how its screens stand, so its desktop stays as it is")
            return
        if uuid not in self.app.cfg["stood"]:
            self.app.cfg["stood"] = {**self.app.cfg["stood"], uuid: [[s, list(area)] for s, area in before.items()]}
            self.app.save()
        self.stood[uuid] = self.view
        self.pane.on_desk = frozenset(at.values()) | frozenset(self.fitted[2])
        self.pane.memory.place_like(like_here.wanted(at, areas, self.pane.monitors[0], before, self.fitted[2]))

    def put_back(self, uuid):
        """The VM's desktop gets its own arrangement again."""
        view, before = self.stood.pop(uuid, None), self.app.cfg["stood"].get(uuid)
        pane = view and view.pane
        if pane:
            pane.on_desk = frozenset()
        if not before or not pane or pane.ended:      # off now. It stays in the settings, for the next time that full screen ends
            return
        try:
            pane.memory.place_like([(int(s), tuple(area)) for s, area in before])
        except (TypeError, ValueError, struct.error) as e:      # the settings file can have anything in it, also numbers that are too large to send
            log.warning("The VM's old arrangement of screens cannot be used: %s", e)
        self.app.cfg["stood"] = for_vm(self.app.cfg["stood"], uuid)
        self.app.save()

    def changed(self):
        """The person chose something else while full screen is on: do it now. With RDP, look_rdp() sees it by itself."""
        for uuid, one in list(self.elsewhere.items()):
            if one.given:                       # it went there by itself, and goes on until this VM gets a choice
                if not self.choice(uuid) and not self.reachable(uuid) and self.app.cfg["full_on"].get(uuid) in (None, FREE):
                    continue
                self.elsewhere.pop(uuid).end()
            elif self.only_elsewhere(uuid):
                one.anew()
            else:                               # this computer's monitors take part now, or nothing was left of the choice
                self.elsewhere.pop(uuid).end()
                self.app.say("The monitors at the other cards are given back")
        view = self.view
        if view and view.pane and hasattr(view.pane, "share_out"):
            uuid = uuid_of(view)
            if not self.choice(uuid) or not self.matches(view):
                self.put_back(uuid)             # otherwise it is arranged anew from where it is, and how it stood at first stays known
            self.drop()
        if view:
            self.borrow(view)
        self.look()

    def now(self, view, fresh=False):
        """How things are for this display, as placement.py wants to know it. fresh: virtual-virtman began to listen for the helpers just now."""
        app, monitors, uuid, who = self.app, monitors_of(self.app.get_display()), uuid_of(view), self.who(view)
        found, kind, pane = app.wall_pieces(), view.node.split("|")[0], view.pane
        arranged, mesh = wall.shown(app.cfg["wall"], found), kind == "mesh"
        me = ("mesh" if mesh else "vm", *who)
        mine = lambda source: wall.parsed(source)[:3] == me
        single, spice = self.single(view), isinstance(pane, SpicePane)
        windows = 0 if not pane or kind == "terminalview" else 1 if single and not mesh else 99
        out = Now({m: area for m, (_n, area) in monitors.items()}, self.main_of_all(monitors), self.main_monitor(), bool(self.beside(*who)), uuid in self.elsewhere,
                  app.wall.arranged, tuple(m for m, s in app.wall.wanted if (m, s) not in app.wall.extra and mine(s)), tuple(m for m, s in app.wall.under.items() if mine(s)),
                  {p.mine for p in found if p.mine and p.key in arranged} | {m for m, _s in app.wall.wanted}, windows, kind != "terminalview" and (not single or spice),
                  mesh or view.node.split("|")[1:2] == [gpu.URI], hasattr(pane, "spread_over"), bool(in_vm.SHOWN_IN), fresh and bool(app.cards_of_vms()))
        if len(monitors) == 1:                  # only then do the cards matter
            guests = app.wall_guests()
            # What is arranged there gives way, and comes back afterwards. Anything else that somebody opened there stays
            busy = {p.key for p in found if p.owner and p.number is not None and (p.owner, p.number) in app.lent and (self.holds(p.owner, p.number) or (p.owner, p.number) not in app.wall.lent)}
            # What QEMU simulates is no monitor that anybody sits at
            busy |= {p.key for p in found if p.number is not None and p.number < len(guests.get(p.owner, ())) and wall.simulated(guests[p.owner][p.number])}
            out.other_cards, out.own_cards = free_monitors(found, uuid, busy, {k for k, s in arranged.items() if wall.parsed(s)[1:3] != who})
        return out

    def wants(self, view):
        """What the person chose for this VM, as placement.py wants to know it."""
        uuid = uuid_of(view)
        return Wants(self.app.cfg["full_on"].get(uuid), self.way(view), self.chosen(view), self.only_elsewhere(uuid), isinstance(self.choice(uuid), dict) and self.reachable(uuid),
                     self.assigned(view))

    def ask(self, pressed, view, fresh=False):
        """The one question of every button: where does this go, or why can't it? See placement.py for the rules."""
        steps = placement.decide(pressed, self.now(view, fresh), self.wants(view))
        log.info("%s for %s: %s", pressed, view.title, "; or else ".join(f"{s.does}{f' {self.named(s.to)}' if s.to else ''}, because {s.why}" for s in steps))
        return steps

    @staticmethod
    def named(to):
        """What a step is about, for the log."""
        return to.name if hasattr(to, "name") else ", ".join(map(str, (getattr(x, "name", x) for x in to))) if isinstance(to, (dict, list, tuple)) else str(to)

    def enter(self, view, apart=False):
        """Full screen, pressed: do the first step of the answer that turns out to be possible. On the monitor with the main window, this window itself becomes the full screen, and True is the
        answer. Everywhere else only the picture opens, in a window of its own, and the main window stays where it is and can be used, because nobody but the person moves it. apart: a window
        of its own in any case, for Set Screens, which leaves the main window alone."""
        fresh = not self.app.lender and not in_vm.SHOWN_IN
        if fresh:
            self.app.start_lending()            # the helpers tell which monitors are at their cards, see desk_of()
        for step in self.ask(placement.APART if apart else placement.FULL, view, fresh):
            if step.does == placement.MAIN:
                return self.fill_main(view, step.to)
            if self.do(step, view, apart):
                break
        return False

    def do(self, step, view, apart):
        """Carry out one step. Returns whether that settled it. If not, the next one is tried."""
        what, to = step.does, step.to
        if what == placement.END_BESIDE:
            self.end_beside(view)
        elif what == placement.CARDS:
            self.show_on_cards(view)
        elif what == placement.END_CARDS:
            self.off_cards(view)
        elif what == placement.REFUSE:
            self.refused()
        elif what == placement.WAIT:
            self.app.say("Looking for a monitor at a VM's card…")
            GLib.timeout_add(1500, lambda: not self.app.covers_all() and self.app.visible_view() is view and
                             (self.enter(view, True) if apart else self.app.toggle_fullscreen("the button, after the helpers had time to call")) and False)
        elif what in (placement.PLACE_CARD, placement.OTHER_CARD, placement.OWN_CARD):
            source = next((s for _m, s in self.places_beside(view, {"": None})), None)
            if not source:                      # its display has ended just now
                return False
            if what == placement.OWN_CARD:
                return self.at_its_own(view, to, source)
            if not self.lend_beside(view, to, source):
                return False
            self.app.say(f"{view.title} fills {to.name}{', its monitor under Arrange' if what == placement.PLACE_CARD else ''}. F11 ends it, here and there")
        else:
            return self.put_beside(view, step)
        return True

    def put_beside(self, view, step):
        """The VM in windows of its own on this computer's monitors, or back on the one where it waits, or off the one where the arrangement shows it."""
        at, uuid = self.chosen(view), uuid_of(view)
        places = self.places_beside(view, step.to if step.does == placement.BESIDE else {step.to: at.get(step.to)})
        if not places:                          # its display has ended just now
            return False
        name = self.app.wall.title_of(places[0][1])
        if step.does == placement.BACK:
            self.app.wall.take_off(step.to, "the VM that has its place there")
            trouble = [f"{name} is back on {step.to}, its place under Arrange"]
        elif step.does == placement.OFF:
            self.app.wall.take_off(step.to, "Full screen of the main window")
            trouble = [f"{name} is off that monitor. Set Screens brings it back"]
        else:
            trouble = self.app.wall.put(places, not at and self.is_whole(view), view if self.single(view) else None)
        if self.over(uuid) and self.choice(uuid) is not None:        # monitors at other VMs' cards go along, and don't need the main window either
            self.elsewhere[uuid] = Elsewhere(self, view.node.split("|")[1], uuid)
        self.app.say(" ".join(trouble) or f"{view.title} fills {', '.join(m for m, _s in places)}. F11 ends it, and so does the bar at the top there")
        return True

    def fill_main(self, view, meant):
        """virtual-virtman's window becomes the full screen, where it is. meant: the monitor where it should have gone, if that is another one."""
        self.borrow(view)                       # first, because a question would be hidden behind the full screen
        if meant:
            log.info("Full screen: this display has no window for another monitor, so it fills the one with virtual-virtman's window, which is never moved")
            self.app.say("This display can't open on another monitor, so it fills this one. virtual-virtman's window isn't moved")
        self.app.fullscreen()
        return True

    def lend_beside(self, view, piece, source):
        """Full screen on this one monitor at a VM's card. Returns whether it got it."""
        _kind, uri, uuid = view.node.split("|")[:3]
        one = self.elsewhere[uuid] = Elsewhere(self, uri, uuid, {piece.key: source})
        if one.loans:
            return True
        self.elsewhere.pop(uuid).end()
        return False

    def at_its_own(self, view, own, source):
        """The VM has a monitor at its own card and shows itself there already. When it is known to show another screen of the VM there, it gets this one. Otherwise nothing would be seen to
        happen, so this says where the picture is, and offers this computer's monitor. Returns whether that settled it."""
        uuid, pane, found, guests = uuid_of(view), view.pane, self.app.wall_pieces(), self.app.wall_guests()
        there = wall.itself(found, uuid, guests.get(uuid, ()), pane.stands()) if hasattr(pane, "stands") else {}
        now = pane.alone if hasattr(pane, "share_out") and pane.alone is not None else pane.order()[0] if hasattr(pane, "share_out") and pane.order() else None
        if there and now is not None and now not in there.values() and self.lend_beside(view, own[0], source):
            self.app.say(f"{view.title} shows this screen on {own[0].name}, at its own card. F11 ends it")
            return True
        names = " and ".join(p.name for p in own)
        return not self.app.ask(f"{view.title} is on {names} already.", f"{'These monitors are' if len(own) > 1 else 'This monitor is'} at the VM's own graphics card, so the VM fills "
                                f"{'them' if len(own) > 1 else 'it'} without virtual-virtman.\n\nThis computer has no second monitor. You can have the VM here as well, over virtual-virtman. To always have it here, "
                                "choose this monitor in the arrow beside Full screen.", "Full screen here")

    @staticmethod
    def is_whole(view):
        """Whether all screens of the VM show in one picture now."""
        return hasattr(view.pane, "share_out") and view.pane.alone is None and view.pane.monitors[0] > 1

    def places_beside(self, view, at):
        """[(monitor, source)] for windows of their own, see Wall.put(). at: {monitor: screen of the VM, None for the one that shows now}. Empty where only the main window can do it: a terminal,
        and RDP on several monitors, which FreeRDP fills with one window of its own."""
        kind, *rest = view.node.split("|")
        pane = view.pane
        if not pane:                            # it has ended just now
            return []
        if kind == "mesh":
            now = pane.alone
            return [(m, wall.mesh_source(*rest[:2], "all" if now is None else now)) for m in at]
        if kind == "terminalview":
            return []
        if self.single(view):
            return [(m, wall.vm_source(*self.who(view))) for m in at] if len(at) == 1 else []
        now = pane.alone if hasattr(pane, "share_out") and not self.is_whole(view) else None
        if now is not None and now == pane.order()[0]:
            now = None                          # the main screen, whichever that is later
        return [(m, wall.vm_source(*rest[:2], now if screen is None else screen)) for m, screen in at.items()]

    @staticmethod
    def single(view):
        """Whether this display can't be shown a second time, because its connection serves one window. Then the display itself goes to the other monitor, see ScreenView.lend()."""
        return view.node.startswith(("remote|", "there|", "spiceview|", "desk", "dos|")) or hasattr(view.pane, "spread_over") or isinstance(view.pane, SpicePane)

    @staticmethod
    def who(view):
        """(connection, VM), (server, computer), ("remote", its number) for a saved remote desktop, ("dos", its uuid) for a DOSBox machine, or ("desk", "") for this computer's own screen."""
        parts = view.node.split("|")
        return tuple(parts[1:3]) if len(parts) > 2 else (parts[0], *(parts[1:] or [""]))

    def beside(self, *who):
        """The monitors that show the full screen of this VM or computer in windows of their own. who: (connection, VM) or (server, computer)."""
        return [m for m, source in self.app.wall.extra if wall.parsed(source)[1:3] == who]

    def end_beside(self, view):
        """End those, if there are any. Returns whether there were."""
        found = self.beside(*self.who(view))
        for m in found:
            self.app.wall.take_off(m, "Full screen of the main window")
        along = self.elsewhere.pop(uuid_of(view), None)
        if along:
            along.end()
        if found or along:
            self.app.say(f"{view.title} is off that monitor again")
        return bool(found or along)

    def places(self, uuid, pick):
        """The entries of the arrow beside Full screen for one monitor, for every VM and display the same. pick(what goes into the settings)."""
        monitors, now, choice = monitors_of(self.app.get_display()), self.app.cfg["full_on"].get(uuid), self.choice(uuid)
        who = next((what[1:3] for s in wall.shown(self.app.cfg["wall"], self.app.wall_pieces()).values() if (what := wall.parsed(s)) and what[2] == uuid), None)
        piece = who and self.place_of(who)
        if choice == like_here.WAY:             # that entry is marked, and not one of these
            now = None
        elif isinstance(choice, dict) or not now and piece and not piece.mine:
            now = ARRANGED                      # several monitors, or one that this list doesn't have
        elif not now and piece:
            now = piece.mine
        elif now != STAYS and now not in monitors:      # one that is unplugged now is not forgotten, but the rule counts meanwhile
            now = FREE
        names = {p.mine: p.name for p in self.app.wall_pieces() if p.mine}
        return [(text, lambda to=to: pick(to), to == now) for text, to in (
            ("Full screen on the monitors that it has under Arrange", ARRANGED), ("Full screen where a monitor is free, beside this computer's main one", FREE), ("Full screen on the monitor with virtual-virtman's window", STAYS),
            *((f"Full screen on {names[m]} ({m})" if names.get(m, m) != m else f"Full screen on {m}", m) for m in monitors))]

    def keep_place(self, uuid, to):
        """Do what such an entry says, for this VM and from now on. A monitor of this computer becomes the VM's place under Arrange, as if it had been dragged there, so that the page and Set
        Screens say the same. The other entries leave the arrangement as it is. Returns what had that monitor before, or ""."""
        piece = next((p for p in self.app.wall_pieces() if p.mine and p.mine == to), None)
        uri, was = self.app.host_of(uuid), ""
        if piece and uri:                       # a saved remote desktop has no place there, so its monitor is kept by its name
            was, to = self.app.wall_move(wall.vm_source(uri, uuid), piece.key), None
        for key, value in (("full_on", None if to == ARRANGED else to), ("spread", None)):
            self.app.cfg[key] = for_vm(self.app.cfg[key], uuid, value)
        self.app.save()
        log.info("Full screen of VM %s: %s", uuid[:8], to or (f"on {piece.name}" if piece else "no monitor of its own, so the usual order counts"))
        return was

    def go_there(self, view):
        """The person chose the monitor while full screen is on, so it goes there now. It begins anew, because the main window and a window of its own take turns with it."""
        if self.app.full:
            if placement.one_monitor(self.now(view), self.wants(view)) == self.main_monitor():
                return
            self.app.leave_full("the choice of another monitor")
        elif not self.end_beside(view):
            return
        GLib.timeout_add(600, lambda: not self.app.covers_all() and self.app.visible_view() is view and self.app.toggle_fullscreen("the choice of a monitor") and False)

    def main_monitor(self):
        """The name of the monitor that has the main window."""
        d = self.app.get_display()
        g = d.get_monitor_at_window(self.app.get_window()).get_geometry()
        return next((name for name, (_n, area) in monitors_of(d).items() if area == (g.x, g.y, g.width, g.height)), None)

    def follow(self, view):
        """Full screen shows this VM now. None: it is over."""
        if view is not self.view:
            self.drop()
            self.view, self.aside = view, None
            self.tell_mouse()
            if view and self.lent_to is not view:
                GLib.idle_add(lambda: self.view is view and self.lent_to is not view and self.borrow(view) and False)       # it may ask, and this must not wait for the answer
        if not view:
            self.give_back()
        if view and not self.timer:
            self.timer = GLib.timeout_add(LOOK, self.again)
        if not view:
            for pane in self.rdp:
                pane.spread_over(())
            self.rdp = set()
            for uuid in list(self.stood):
                self.put_back(uuid)

    def again(self):
        if not self.view or self.app.closed:
            self.timer = 0
            return False
        self.look()
        return True

    def drop(self):
        """Close the further windows, and let the main one show again what it showed before."""
        if self.pane in self.rdp:               # another VM has its turn. The connection stays, for the next time
            self.pane.put_aside(True)
        for w in self.windows.values():
            w.close_down()
        if self.before and not self.pane.ended:
            self.pane.show_again(self.before)
        self.windows, self.at, self.pane, self.before, self.shown, self.home = {}, {}, None, None, None, None
        self.fitted = None

    def renumbered(self, pane, moves, settings):
        """The VM has numbered its monitors anew. moves: {old number: new one} since this display opened, None when it has only just learnt them. settings: whether those of the arrangement
        were changed for it, so that what was begun with them has to begin again."""
        if self.pane is not pane or pane is None:
            return
        new = lambda n: moves.get(n, n)
        if moves:
            self.at, self.before, self.shown = {m: new(s) for m, s in self.at.items()}, new(self.before), new(self.shown)
            self.fitted = None                  # as if the VM ran here: the places are worked out anew
        elif moves is None and settings:
            self.drop()                         # look() begins with the new numbers
        self.known.pop(uuid_of(self.view), None)

    def look(self):
        """Compare what is there with what should be there, and correct it. Screens of the VM come and go while it starts, and a monitor can be unplugged."""
        view = self.view
        if not view:
            return False
        if view.pane is not self.pane:          # connected anew
            self.drop()
            self.pane, self.since = view.pane, time.monotonic()
            self.known.pop(uuid_of(view), None)      # the VM can have started anew, with other monitors
        pane, monitors = self.pane, monitors_of(self.app.get_display())
        gdk = self.app.get_window()
        if pane is not None and not pane.ended and hasattr(pane, "spread_over"):
            self.look_rdp(pane, view, monitors, not gdk or bool(gdk.get_state() & Gdk.WindowState.ICONIFIED))
        if pane is None or pane.ended or not hasattr(pane, "share_out"):
            return False
        if not gdk or gdk.get_state() & Gdk.WindowState.ICONIFIED:       # this computer's own desktop has its turn, see here.py
            for w in self.windows.values():
                w.hide()
            return False
        if not self.way(view) and not self.at:
            self.begin(self.chosen(view))       # at once, because the person said what goes where. Only the VM's desktop waits for all screens
        if self.way(view) or self.at:
            self.fit(monitors)
        if self.missing and time.monotonic() - self.tried > ASK_AGAIN:
            self.lend_missing()
        for m, w in self.windows.items():       # the mouse can have gone on to another screen there, see beyond.py
            self.at[m] = w.glass.only
        now = pane.alone
        if self.at and now != self.shown:       # a button in the bar, or the mouse went over the edge
            self.at, self.shown = swapped(self.at, self.home, self.shown, now), now
        there = usable(self.at, monitors, [h.index for h in pane.heads if h.shape()])
        there.pop(self.home, None)
        for m, w in list(self.windows.items()):
            if m not in there or (w.number, w.area) != monitors[m]:
                self.windows.pop(m).close_down()
        for m, screen in there.items():
            if m not in self.windows:
                log.info("Full screen: monitor %d of the VM shows on %s", screen + 1, m)
                self.windows[m] = Further(self.app, pane, *monitors[m], screen)
            elif self.windows[m].glass.only != screen:
                self.windows[m].show_screen(screen)
            if not self.windows[m].get_visible():
                self.windows[m].come()
        return False

    aside = None                                # whether FreeRDP's own window is out of the way now. None: not known for this VM

    def look_rdp(self, pane, view, monitors, away):
        """The same for RDP. away: this computer's own desktop has its turn."""
        chosen = self.chosen(view)
        pane.spread_over([monitors[m][1] for m in monitors if m in chosen])
        if not pane.apart:
            self.rdp.discard(pane)
            return
        if pane not in self.rdp:
            self.rdp.add(pane)
            self.aside = False                  # a new window comes to the front by itself
        if away != self.aside:
            self.aside = away
            pane.put_aside(away)

    def begin(self, chosen):
        """The VM's screens are known for the first time. A single one that shows where the main window is needs all of this, too, because it says which one."""
        if not chosen:
            return
        self.at, self.home, self.before = chosen, self.main_monitor(), self.before or self.pane.choice
        if self.home in chosen:
            self.pane.show_again(chosen[self.home])
        self.shown = self.pane.alone


def card_names():
    """{address: name} of this computer's graphics cards."""
    try:
        return {a: d.name for a, d in gpu.known().items() if d.is_gpu}
    except OSError:                             # only words for the log depend on it
        return {}


class Elsewhere:
    """Full screen of one VM on monitors at other VMs' cards alone. It is apart from the rest of Spread, which goes with the main window: this goes on while the person opens other
    pages or programs, and several VMs can do it at once."""

    def __init__(self, spread, uri, uuid, given=None):
        """given: {key of a monitor: source} when virtual-virtman picked the monitor by itself, see placement.py. Otherwise it goes by what the person chose."""
        self.spread, self.app, self.uri, self.uuid, self.given = spread, spread.app, uri, uuid, given
        self.loans, self.over, self.missing = [], {}, {}
        self.timer = GLib.timeout_add_seconds(ASK_AGAIN, self.again)
        self.begin()

    def begin(self):
        """Show it on the chosen monitors, and say so, because on this computer's own monitors nothing is to be seen of it."""
        self.over = self.spread.over(self.uuid)
        chosen = self.given or {k: wall.vm_source(self.uri, self.uuid, s) for k, s in self.over.items()}
        found = self.app.wall_pieces()
        # Also monitors at the VM's own card, when they are to show another of its screens
        self.missing = {p.key: chosen[p.key] for p in found if p.key in chosen and wall.plan([p], {p.key: chosen[p.key]})[1]}
        if not self.missing:
            self.app.say("The chosen monitors are not there now")
            return
        loans, trouble = self.lend_missing()
        log.info("Full screen only on monitors at VMs' cards: %d show the VM. %s", len(self.loans), " ".join(trouble))
        # What is in the way comes first. It is tried again, since a helper can take a few seconds to call
        if self.given:                          # Spread.do() says where it went, or tries the next monitor
            return
        self.app.say(" ".join(trouble) if trouble else "It shows on the chosen monitors. F11 on this page ends it")

    def lend_missing(self):
        """Try what is still to come. F11 at such a monitor ends all of it, as it does at every monitor that shows a full screen."""
        loans, trouble = self.spread.lend_these(self.missing)
        for loan in loans:
            loan.f11 = lambda: GLib.idle_add(self.by_f11)       # it comes from the thread that listens to the VM
        self.loans += loans
        return loans, trouble

    def by_f11(self):
        if self.spread.elsewhere.get(self.uuid) is self:
            log.info("Full screen on monitors at VMs' cards: F11 there")
            self.spread.elsewhere.pop(self.uuid).end()
            self.app.say("The monitors at the other cards are given back")
        return False

    def again(self):
        """Try those that are still to come. When every monitor was given back, by Scroll Lock there or because a VM went off, it is over, and the button starts it anew."""
        if self.spread.elsewhere.get(self.uuid) is not self or self.app.closed:
            self.timer = 0
            return False
        try:
            self.loans = self.spread.lost(self.loans, self.missing)
            if self.missing:
                self.lend_missing()
        except Exception:                       # a timer whose function fails would never run again
            log.exception("Full screen on monitors at VMs' cards")
        if not self.missing and not any(loan.on for loan in self.loans):
            self.spread.elsewhere.pop(self.uuid)
            self.timer = 0
            return False
        return True

    def anew(self):
        """The choice was changed on the page."""
        if self.over != self.spread.over(self.uuid):
            self.give_back()
            self.begin()

    def give_back(self):
        loans, self.loans, self.missing = self.loans, [], {}
        for loan in loans:
            loan.stop()

    def end(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.give_back()
        log.info("Full screen only on monitors at VMs' cards: over")


class SpreadPages:
    """The person's side of it. Which screen goes on which monitor is chosen on the page Arrange, see page_wall() in wall_pages.py."""

    def name_monitors(self):
        """For a few seconds, each monitor of this computer shows its name, as Identify does it for the VM's screens."""
        self.unlabel()
        self.labels = [Label(self, m, [m, f"{area[2]} x {area[3]}"], lambda area=area: area) for m, (_n, area) in monitors_of(self.get_display()).items()]
        self.labels_clock = GLib.timeout_add_seconds(5, self.desktop_label_over)

    def number_monitors(self, found):
        """The same for all monitors on the page "Arrange", with the numbers that they have there. Those at VMs' cards get a picture for these seconds, see
        number_card.py. One that shows something else for the person now keeps it."""
        self.unlabel()
        own, loans = monitors_of(self.get_display()), []
        self.labels = [Label(self, str(n), ["This computer", p.name], lambda area=own[p.mine][1]: area) for n, p in enumerate(found, 1) if p.mine in own]
        self.labels_clock = GLib.timeout_add_seconds(NUMBERS, self.desktop_label_over)
        silent = 0
        for n, p in enumerate(found, 1):
            guest = self.lender and p.owner and p.number is not None and self.lender.guests.get(self.in_vm_address(p.owner))
            if p.mine or guest and guest.loans.get(p.number):
                continue
            if not guest or p.number >= len(guest.monitors):
                silent += 1
                continue
            loans.append(guest.lend(p.number, lambda p=p, n=n: FromNumber(p.size, [str(n), p.card or p.name]), lambda _why: None, f"Monitor {p.number + 1} shows its number"))
        if silent:
            self.say(f"{silent} of the monitors can't show a number, because the VM that has the card is off or doesn't answer")
        GLib.timeout_add_seconds(NUMBERS, lambda: [loan.stop() for loan in loans] and False)
