"""Take a monitor from a running VM and show something else on it: that part of the page "On this VM's monitors". How it works is in lend.py.

Nothing happens until the person presses Show for a monitor. What is shown passes through the VM that the monitor belongs to, which is said plainly before
the first time. Then it is the person's choice."""
import os
import threading
import time

from gi.repository import GLib, Gtk

from . import app_icons, core, desk_more, distro, far, gpu, in_vm, lend, programs, screen_numbers, share, wall
from .core import libvirt
from .debug import log
from .names import ADD_HELPER
from .ui import BETWEEN, button, label, row

HELPER = "2.7.0"                                # the first helper that can lend monitors
DESK = "desk"                                   # stands for this computer's own desktop there, which gets one monitor more, see desk_more.py
MENU = "menu"                                   # stands for virtual-virtman in the list of what can be shown. VMs stand there by their uuid


def named(number, m):
    """How the page calls a monitor. number: from 1, counted from left to right."""
    return f"Monitor {number}:  {m.width} x {m.height}" + (f",  {m.name}" if m.name else "") + (",  the main one" if m.main else "")


def through(lender, shown):
    """What the person should know before another VM's screen goes to a monitor of this VM."""
    return (f"The picture of {shown} then goes into {lender}, and the mouse and keys come back from there. A harmful program in {lender} could see what is on that monitor, "
            f"and click and type in {shown}.\n\nScroll Lock on that monitor, or Give back here, ends it.")


def through_desk(lender):
    """The same before this computer's own desktop goes there. It is the largest step of all, because the VM's keys then reach every program here."""
    return (f"{lender}'s monitor becomes one more monitor of this computer's desktop. Its picture goes into {lender}, and the mouse and keys come back from there. A harmful program in {lender} could see "
            f"what is on that monitor, and click and type in the programs of this computer as you do. A button on the page Move Programs leaves the mouse and keys of the VM out.\n\n"
            "Scroll Lock on that monitor, or Give back, ends it.")


CTRL_ALT_DELETE = [29, 56, 111]                 # Linux' numbers of the keys
OPEN_AFTER, OPEN_AGAIN, OPEN_TOGETHER = 3, 20, 3                  # seconds that a monitor has to be there before keep_open() takes it, and until it tries again. OPEN_TOGETHER: how much longer one waits for others


class LendPages:
    """The person's side of lend.py, in the first window only."""
    lender = None                               # lend.Lender, once somebody has opened the page. Before that nothing listens
    lent = {}                                   # (uuid of the VM, monitor from 0): (what is shown, lend.Loan)

    lent_over = {}                              # {(uuid, monitor from 0): why the last loan there ended, "" when it was on purpose}

    lent_around = set()                         # {(uuid, monitor from 0)} that Move Programs took, see desk_source()

    more = None                                 # desk_more.More, from the first monitor on that this computer's desktop got

    def desk_extras(self):
        """{what GNOME calls it: (uuid of the VM, its monitor from 0)} of the VMs' monitors that belong to this computer's desktop now."""
        return {loan.source.name: at for at, (what, loan) in self.lent.items() if what == DESK and loan.on and getattr(loan.source, "name", None)}

    def desk_source(self, uuid, n, m):
        """A function that makes one more monitor for this computer's desktop, in the size of that monitor and beside the others as it stands under Arrange."""
        if why := desk_more.missing():
            raise RuntimeError(why)
        self.more = self.more or desk_more.More()
        found = self.wall_pieces()              # also tells self.more how the real monitors stand
        self.more.note(self.wall_own)
        self.more.taken = [wall.area(p) for p in found if not p.mine and p.where is not None]
        area = next((wall.area(p) for p in found if (p.owner, p.number) == (uuid, n) and p.where is not None), None)
        said = [0.0, False]                     # when the program that shares the mouse was asked last, and whether a VM had the mouse

        def may():
            """The VM's mouse and keys count unless the person turned that off. While the shared mouse is in a VM, what comes from there would go round: here it would move the pointer that moves it."""
            if time.monotonic() - said[0] > 0.3:
                said[:] = time.monotonic(), bool(share.running().get("inside"))
            return self.cfg["desk_input"] and not said[1]
        key = [(uuid, n)]                       # a list, because the monitor can get another number in the VM while it is lent, see lend_now()
        if far.is_far(uuid):
            def fine():
                may()                           # looks where the shared mouse is
                return not said[1]
            # Somebody else sits there and looks at that desktop, so it always stays in sight, new windows never open there by themselves, and only the chosen ones can be used, see far_rules.py
            return lambda: desk_more.Extra(self.more, (m.width, m.height), None, fine, lambda: True, lend.turns_of(m), lambda: True, lambda: self.cfg["desk_front"] == "",
                                           lambda: True, far=self.far_manners(uuid))
        # What Move Programs lent leaves the VM's desktop in sight, if the person wants that. "One monitor larger" on the page of the VM means the whole monitor
        source = lambda: desk_more.Extra(self.more, (m.width, m.height), area, may, lambda: bool(self.cfg["desk_around"]) and key[0] in self.lent_around, lend.turns_of(m), lambda: self.cfg["desk_new"] == "own", lambda: self.cfg["desk_front"] == "", lambda: self.cfg["desk_windows"],
                                       lambda: self.cfg["desk_keys"] == "", lambda: threading.Thread(target=self.ctrl_alt_delete, args=(uuid,), daemon=True).start())
        source.key = key
        return source

    def ctrl_alt_delete(self, uuid):
        """Press it on the VM's own keyboard, which QEMU makes. In a thread, because libvirt can take long. Only VMs on this computer have a helper that lends monitors."""
        try:
            self.hosts[gpu.URI].dom(uuid).sendKey(libvirt.VIR_KEYCODE_SET_LINUX, 50, CTRL_ALT_DELETE, len(CTRL_ALT_DELETE), 0)
        except libvirt.libvirtError as e:
            log.info("The VM did not take Ctrl+Alt+Delete: %s", e)

    def screens_numbered(self, uuid, marks, moves, pane=None):
        """A VM's display or a loan has learnt the numbers of its monitors. The arrangement names them by number, so its settings are brought along when those changed, also while nothing
        showed. moves: see Spread.renumbered()."""
        kept = self.cfg["screen_marks"].get(uuid)
        known = {int(n): tuple(m) for n, m in kept.items() if n.isdecimal() and isinstance(m, list)} if isinstance(kept, dict) else {}
        here, now = screen_numbers.renumbered(known, marks)
        if now != known:
            self.cfg["screen_marks"][uuid] = {str(n): list(m) for n, m in now.items()}
            if here:
                log.info("The monitors of VM %s have other numbers than before: %s", uuid[:8], here)
                self.cfg["wall"] = wall.renumbered(self.cfg["wall"], uuid, here)
                self.wall.renumbered(uuid, here)
            self.save()
        if pane:
            self.spread.renumbered(pane, moves, bool(here))

    def screens_beside_loans(self):
        """QEMU Screen and SPICE show the virtual screen, which repeats the card's monitor. When that one is lent or comes back, the VM's helper has to hear of it: see PicturePane._for_lent()."""
        for desk in list(self.desks.values()):
            lent = self.covers(desk.uuid, copied=False)
            if lent != desk.beside_loan:
                desk.beside_loan = lent
                if desk.card_on and desk.kind == desk.picked and desk.kind in ("spice", "qemu"):
                    desk.tell_again = True      # a page that is not open now does it when it opens
                    if self.current == f"screen|{desk.uri}|{desk.uuid}" and not self.full:
                        self.go(self.current)

    def covers(self, uuid, place=None, copied=True):
        """Whether the VM's monitor at this place() shows something else than the VM, and the VM's helper can't leave that out of the pictures it sends. Only Windows can. Where just
        the programs of this computer lie on the VM's own desktop, the VM is still what one sees.

        place: None asks for any of its monitors. copied: False counts every helper, for a screen that repeats the monitor itself and not the helper's copy of it."""
        return any(u == uuid and loan.on and not (copied and loan.guest.can & lend.CAN_HIDE) and not (what == DESK and loan.source and loan.source.around()) and
                   (place is None or bool(lend.same_place(place, loan.guest.monitors, loan.monitor))) for (u, _n), (what, loan) in list(self.lent.items()))

    def lent_said(self, uuid, n):
        """What became of a screen that was put on this monitor, as sentences for the arrangement page. Whether the VM has really drawn it is known only from its answers."""
        what, loan = self.lent.get((uuid, n), (None, None))
        if not loan:
            why = self.lent_over.get((uuid, n))
            return f"The last picture there ended: {why}" if why else ""
        if self.lender and self.lender.covered(loan):
            # Said for each of the two monitors by itself, because each VM needs a helper that can do it
            v = self.vm(gpu.URI, what)
            return (f"This shows what covers {v['name'] if v else 'that VM'}'s own monitor, and not the desktop beneath it. The helper there can't tell the two apart. In Windows, press {ADD_HELPER} on its "
                    "page Mouse and keyboard: from 2.11.0 on it can. In Linux there is no way yet. " + ("Until then both monitors change only every few seconds, because they would flicker. " if loan.turns
                    else "") + "It is as it should be as soon as the other monitor shows something else.")
        return "It shows there now." if loan.pictures else "The picture is on its way, but the VM hasn't said yet that it drew it."

    def start_lending(self):
        """Begin to listen for the helpers. They call within a second."""
        if not self.lender:
            self.lent, self.lent_over, self.lent_around = {}, {}, set()
            self.lender = lend.Lender(gpu.LINK_WAYS[gpu.link_way()] + "1")
            self.lender.way = lambda: self.cfg["desk_way"]
            self.lender.drag = lambda: self.cfg["desk_drag"]
            self.lender.dress = app_icons.Icons().of
            self.lender.by_card = lambda: bool(self.cfg["desk_card"])        # asked again and again, so a change counts at once
            GLib.timeout_add_seconds(1, self.watch_lending)
            self.start_far()

    def stop_lending(self):
        """This window closes, and every VM gets its monitors back. If it ends in any other way, the VMs notice and take them back themselves."""
        if self.lender:
            self.stop_far()
            loans, lender = [loan for _what, loan in self.lent.values()], self.lender
            self.lender = None
            lender.close()
            for loan in loans:                  # a second virtual-virtman may still have something to write down
                loan.over.wait(6)

    def watch_lending(self):
        """A VM that was turned off has no picture any more. Its last one would otherwise stay on the monitor for ever."""
        for what, loan in list(self.lent.values()):
            v = what not in (MENU, DESK) and self.vm(gpu.URI, what)
            if v and v["state"] not in ("running", "paused"):
                loan.stop(f"{v['name']} is off.")
            # The last program has left a monitor of which only the programs were to be seen. Nothing shows that it still belongs to this desktop, so it doesn't any more
            since = what == DESK and loan.source and loan.source.empty
            if since and (not self.is_open() or far.is_far(loan.guest.address)) and loan.source.around() and time.monotonic() - since > 5:
                log.info("Lending: no program is left on monitor %d of VM %s", loan.monitor + 1, loan.guest.address)
                loan.stop()
        if self.lender and self.is_open():
            self.keep_open()
        self.screens_beside_loans()
        return bool(self.lender)

    open_since = {}                             # {(uuid, monitor from 0): since when it could be taken}, see keep_open()
    open_not = frozenset()                      # those that the person gave back one by one. They stay the VM's own until all are opened again
    windows_told = frozenset()                  # the VMs of which was said that they show no real windows yet, so that it is said once and not every second
    flash_asked = False                         # whether it was looked at if GNOME has the part that ends the flash, see programs.old_flash()
    open_told = ""                              # what the log knows of all this already

    def is_open(self):
        """Whether Move Programs is on: every monitor of every running VM is a part of this computer's desktop, so that GNOME alone can drag any window there. It is, unless the person turned it off."""
        return not self.cfg["desk_closed"]

    def open_wanted(self):
        """Whether to listen for the helpers from the start on, and to open what they have. Not before the person has used Move Programs: until then, nothing of this computer goes to a VM by itself."""
        return self.is_open() and (self.cfg["desk_used"] or any(DESK in kinds for kinds in self.cfg["lend_ok"].values()))       # the latter: used before there was desk_used

    def set_open(self, on):
        """The button Move turns it on and off. Off is off altogether, also at the next start: each monitor goes back, whether a program is there or not, and each program
        to where it was before, see window_places.py. Until 1.123.2 a second button did that, and this one left the monitors with programs as they were. So nobody saw how to turn it off.
        All that Move Programs lent is in self.lent under DESK, whatever computer it is at. There is no question: the person has just pressed the button for it, and the same button ends it."""
        self.open_since, self.open_not, self.cfg["desk_closed"] = {}, frozenset(), not on
        # The MeshCentral computers have a screen and a switch of their own, see far_set_open()
        log.info("Move Programs: turned %s", "on. The monitors of all VMs open" if on else "off. All programs come home, and all monitors go back")
        if on:
            self.cfg["desk_used"] = True
            self.keep_open(at_once=True)        # somebody waits for it now. Three seconds without anything to see looked as if the button did nothing, and it was pressed again, which turned it off
        else:
            for (owner, _n), (what, loan) in list(self.lent.items()):
                if what == DESK and not far.is_far(owner):      # films and a VM's own screen on another monitor have nothing to do with it
                    loan.stop()
        self.save()

    def open_count(self):
        """(how many of the monitors that can be open are, how many can)."""
        there = {(m.owner, m.number) for m in self.wall_pieces() if m.owner and not m.mine and m.number is not None}
        return sum(self.lent.get(key, (None, None))[0] == DESK for key in there), len(there)

    def keep_open(self, at_once=False):
        """Once a second: take the monitors that are not a part of the desktop yet. A VM that starts later comes by itself, and one that went away comes back with its helper."""
        if not self.open_wanted():
            return
        now, free, shut = time.monotonic(), {}, []
        for m in self.wall_pieces():
            key = m.owner, m.number
            if not m.owner or m.mine or key in self.lent:
                continue
            why = ("no helper answers" if m.number is None else "given back by hand" if key in self.open_not else self.programs_why(m))
            if why:
                shut.append(f"{m.name}: {why}")
            else:
                free[key] = m
        # A VM that starts, or that gets another monitor, changes them several times in a row. Each one that comes or goes makes GNOME arrange its desktop anew, so it has to last a little
        self.open_since = {key: self.open_since.get(key, now - 2 * OPEN_AFTER if at_once else now) for key in free}
        ages = {key: now - self.open_since[key] for key in free}           # below 0: it was tried just now, and nobody waits for that one
        due = [(key, m) for key, m in free.items() if ages[key] > OPEN_AFTER]
        # The helpers of several VMs answer up to a second or so apart when virtual-virtman starts. One that is ready waits a little for those that soon are, or GNOME would arrange its monitors for
        # each of them again. Not for ever: a VM whose monitors keep changing must not keep the others shut
        if any(0 <= age <= OPEN_AFTER for age in ages.values()) and all(ages[key] <= OPEN_AFTER + OPEN_TOGETHER for key, _m in due):
            due = []
        for key, m in due:                      # all at the same time: then GNOME puts its monitors in their places only once, see desk_more.More.add()
            self.open_since[key] = now + OPEN_AGAIN             # if it doesn't work, not again at once
            # Without its part in GNOME, the empty monitor would cover the VM's own desktop with this computer's wallpaper. While the screen is locked it is off as well
            why = "the extension for GNOME isn't on" if programs.how() != programs.READY else self.programs_monitor(m, told=True)
            if why:
                shut.append(f"{m.name}: {why}")
        if due and not self.flash_asked:        # right when it flashes for the first time, and for those who never open the page Move Programs
            self.flash_asked = True
            windows = self.cfg["desk_windows"]

            def old():
                have = programs.offers()
                return windows and programs.old_windows(have) or programs.old_flash(have)
            self.bg(old, lambda text: text and self.say(text))
        # For those who drag windows with the mouse and never open the page Move Programs, where the same is said with a button beside it
        for u in {u for (u, _n), (what, _loan) in self.lent.items() if what == DESK} - self.windows_told:
            self.programs_old(u)                # it asks the helper for its version, if nobody knows it yet
            if self.no_real_windows(u):
                self.windows_told = self.windows_told | {u}
                self.say(f"{self.vm(gpu.URI, u)['name']} shows no real windows yet. Open Move Programs and press {ADD_HELPER} there.")
        told = f"{self.open_count()} open. " + "; ".join(shut)
        if told != self.open_told and (due or not free):        # for the Debug report: why a window can't be dragged somewhere
            self.open_told = told
            log.info("Move Programs: of the VMs' monitors, %d of %d are open or on their way. %s", *self.open_count(), "; ".join(shut) or "None is left out")

    def lend_part(self, p, uuid, name, address):
        """Add the monitors of this VM to its page. address: on the private network, or ""."""
        self.start_lending()
        p.heading("Take a whole monitor")
        p.add_row(label(f"Show another VM, virtual-virtman or this computer's desktop on one of {name}'s monitors, in full screen. {name} keeps running underneath, and nothing in it is closed."))
        state = p.add_row(label(""))
        box = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN))
        drawn = [None]

        def look():
            """Follow the VM: its monitors, and what is on them."""
            g, v = self.lender and self.lender.guests.get(address), self.vm(gpu.URI, uuid)
            monitors = list(g.monitors) if g else []
            others = [(o["uuid"], o["name"]) for o in core.listed(self.data, gpu.URI) if o["uuid"] != uuid and o["state"] == "running"]
            now = monitors, others, {n: (what, loan.screens()) for (u, n), (what, loan) in self.lent.items() if u == uuid}
            text = ("" if monitors else f"{name} is off. Its monitors appear here when it runs." if not v or v["state"] != "running" else
                    f"Waiting for the helper in {name}. It needs version {HELPER} or newer, which {ADD_HELPER} brings. In Linux, somebody has to be signed in, too.")
            if state.get_text() != text:
                state.set_text(text)
            state.set_visible(bool(text))
            if now != drawn[0]:
                drawn[0] = now
                for w in box.get_children():
                    w.destroy()
                for n, m in enumerate(monitors):
                    self.lend_row(box, uuid, name, n, m, others)
                box.show_all()
            return True
        look()
        self.every(0.5, look)

    def lend_row(self, box, uuid, name, n, m, others):
        """One monitor: what it is, what it shows, and the button."""
        box.pack_start(label(named(n + 1, m)), False, False, 0)
        what, loan = self.lent.get((uuid, n), (None, None))
        if loan:
            shown = "virtual-virtman" if what == MENU else "this computer's desktop" if what == DESK else self.wall.title_of(what) if what.startswith("mesh|") else (self.vm(gpu.URI, what) or {}).get("name", "a VM")
            line = [label(f"✓  It shows {shown}."), button("Give back", loan.give_back, "suggested-action")]
            count, at = loan.screens()
            if count > 1:                       # only for a VM that has several
                pick = Gtk.ComboBoxText()
                pick.append("", "Its main screen")
                for i in range(count):
                    pick.append(str(i), f"Its screen {i + 1}")
                pick.set_active_id("" if at is None else str(at))
                pick.connect("changed", lambda c: loan.pick(int(c.get_active_id()) if c.get_active_id() else None))
                line.insert(1, pick)
            box.pack_start(row(*line), False, False, 0)
            return
        choice = Gtk.ComboBoxText()
        choice.append(MENU, "virtual-virtman")
        choice.append(DESK, "This computer's desktop, one monitor larger")
        for u, other in others:
            choice.append(u, other)
        choice.set_active(2 if others else 0)
        box.pack_start(row(choice, button("Show", lambda: self.lend_now(uuid, name, n, m, choice.get_active_id()))), False, False, 0)

    def lend_now(self, uuid, name, n, m, what, screen=None, again=False, told=False):
        """Show it on this monitor. what: MENU, DESK, a VM's uuid, or a MeshCentral computer as wall.mesh_source() names it. screen: which one of the shown VM's, from 0, or None for its main one. again: it is tried by itself, so what is in the way goes to lent_over without a message. told: the person has read the warning already. Returns the lend.Loan, or None when nothing came of it. The warning comes once for each VM that lends, and once more for virtual-virtman, which is a bigger step."""
        far = what.startswith("mesh|")
        v = what not in (MENU, DESK) and not far and self.vm(gpu.URI, what)
        if what not in (MENU, DESK) and not v and not far:
            return
        shown, fine = v["name"] if v else self.wall.title_of(what) if far else "This computer's desktop" if what == DESK else "virtual-virtman", self.cfg["lend_ok"].get(uuid, [])
        kind = "vm" if v else "mesh" if far else what
        # A VM learns nothing new from its own picture, so there is nothing to warn of
        if kind not in fine and what != uuid and not told:
            from .in_vm_pages import warning
            text = through(name, shown) if v or far else through_desk(name) if what == DESK else warning(name) + "\n\nScroll Lock on that monitor, or Give back here, ends it."
            if not self.ask(f"Show {shown} on a monitor of {name}?", text, "Show it", danger=True):
                log.info("Lending: %s is not shown on monitor %d of %s, because the question was answered with Cancel", shown, n + 1, name)
                return
            self.cfg["lend_ok"][uuid] = [*fine, kind]
            self.save()
        try:
            source = self.far_source(what) if far else self.desk_source(uuid, n, m) if what == DESK else self.menu_source(uuid, n, m) if not v else self.own_source(uuid, n, m, screen) if what == uuid else self.vm_source(what, screen)
        except (OSError, RuntimeError, libvirt.libvirtError) as e:
            self.lent_over[uuid, n] = str(e)
            log.info("Lending: %s can't be shown on monitor %d of %s: %s", shown, n + 1, name, e)
            if not again:
                self.message(f"{shown} can't be shown there.", str(e), Gtk.MessageType.INFO)
            return
        guest = self.lender.guests.get(self.in_vm_address(uuid))
        if not guest:
            self.lent_over[uuid, n] = f"The helper in {name} does not answer now"        # wall_windows.py tells it, and tries again
            log.info("Lending: the helper in %s does not answer", name)
            self.say(f"The helper in {name} does not answer now")
            return
        key = uuid, n

        def ended(why):                         # comes from the loan's own thread
            def tell():
                if self.lent.get(key, (None, None))[1] is loan:     # otherwise something else shows there already, and the monitor is not its own again
                    del self.lent[key]
                    self.lent_over[key] = why
                    if what == DESK and loan.by_hand:   # not when a test or virtual-virtman itself was done with it. Those monitors were shut from then on
                        self.open_not |= {key}
                    self.say(f"Monitor {key[1] + 1} is {name}'s own again" + (f": {why}" if why else ""))
                return False
            GLib.idle_add(tell)

        def moved(to):
            """The same monitor has another number in the VM now. Two can change places, and then the other one may have this one's old key already."""
            def note():
                nonlocal key
                old, key = key, (uuid, to)
                mine = self.lent.get(old, (None, loan))[1] is loan
                if mine:
                    self.lent.pop(old, None)
                if old in self.lent_around:
                    self.lent_around.add(key)
                    if mine:
                        self.lent_around.discard(old)
                if loan.on:
                    self.lent[key] = what, loan
                    self.lent_over.pop(key, None)
                    loan.times.title = f"Monitor {to + 1} of {name} shows {shown}"
                if hasattr(source, "key"):
                    source.key[0] = key
                return False
            GLib.idle_add(note)
        loan = guest.lend(n, source, ended, f"Monitor {n + 1} of {name} shows {shown}")
        # The VM has only one mouse pointer. If a move here went on to the screen that is shown, the pointer would jump there, away from the hand
        loan.only_picture = what == uuid
        if what == DESK:                        # the others go by the number in more places. They end, and are tried again where that is wanted
            loan.moved = moved
        loan.into = self.in_vm_address(what) if v and v is not True else ""
        if v or far:                            # a virtual-virtman that is shown there has these keys itself
            loan.flips = self.card_key(uuid, n)
        self.lent[key] = what, loan
        self.lent_over.pop(key, None)
        log.info("Lending: monitor %d of %s shows %s", n + 1, name, shown)
        self.say(f"Monitor {n + 1} of {name} shows {shown}")
        return loan

    def helper_source(self, uuid, screen=None):
        """A function that opens the picture of this VM's own card, straight from its helper, or None when it has none."""
        if self.sends_main(gpu.URI, uuid):
            plan = self.gpu_plans()[uuid]
            path, window = gpu.P(gpu.frame_path(plan)), plan["window"]
            if os.path.basename(path) in self.hosts[gpu.URI].dom(uuid).XMLDesc(0):          # not when Direct Access was set up after the VM started
                return lambda: lend.FromHelper(path, window["mib"] << 20, gpu.link_end(window), screen, lambda marks: GLib.idle_add(lambda: self.screens_numbered(uuid, marks, None) and False))
        return None

    def own_source(self, uuid, n, m, screen):
        """The same for another monitor of that VM itself: n, m, as in lend_now(). It must not be the picture of that very monitor, see lend.OwnScreen."""
        if self.sends_main(gpu.URI, uuid) and self.helper_source(uuid, screen):
            plan, address = self.gpu_plans()[uuid], self.in_vm_address(uuid)
            window = plan["window"]

            def monitors():
                """As the helper says it now. Empty when it has gone."""
                guest = self.lender and self.lender.guests.get(address)
                return list(guest.monitors) if guest else []
            return lambda: lend.OwnScreen(gpu.P(gpu.frame_path(plan)), window["mib"] << 20, gpu.link_end(window), screen, monitors, n)
        if wall.simulated(m):                   # what comes from QEMU is the simulated screen, and this is it
            raise RuntimeError("This monitor is that screen already.")
        return self.vm_source(uuid, screen)

    def vm_source(self, uuid, screen=None):
        """A function that opens the picture of a running VM: its card's, straight from its helper, or else its virtual screen, straight from QEMU. A VM that
        started without QEMU's own line shows over VNC while it has that, which is smoother than single pictures. screen: as in lend_now()."""
        helper = self.helper_source(uuid, screen)
        if helper:
            return helper
        connect = None if self.has_line(gpu.URI, uuid) else self.vnc_connect(uuid)
        if connect:
            return lambda: lend.FromVnc(connect)
        if not self.servers_of(gpu.URI, uuid)[1]:
            raise RuntimeError("This VM has neither Direct Access nor a virtual screen now. Turn one on under Turn on or off, set up.")
        ways = self.take_feed(gpu.URI, uuid)
        return lambda: lend.FromFeed(*ways)

    def vnc_connect(self, uuid):
        """A function that opens a connection to the VNC server of a VM's simulated screen, or None when it has none."""
        host = self.hosts[gpu.URI]
        index = next((g[1] for g in host.graphics(uuid) if g[0] == "vnc"), None)
        dom = host.dom(uuid)

        def connect():
            import socket
            return socket.socket(fileno=dom.openGraphicsFD(index, 1))
        return None if index is None else connect

    def match_size(self, uuid, size, told):
        """Give a VM's screen the size of the monitor that it shows on, so that no black bars are left. told: called with a sentence about how it went.
        Only the simulated screen can be asked. One at a graphics card has the size of the monitor that is plugged in there, and other people may look at it."""
        name, (w, h) = self.vm(gpu.URI, uuid)["name"], size
        by_hand = f"Choose {w} x {h} in the display settings inside {name}."
        by_card, straight = self.sends_main(gpu.URI, uuid), self.has_line(gpu.URI, uuid)
        connect = None if by_card else self.vnc_connect(uuid)
        if by_card or not straight and not connect:
            told(f"virtual-virtman can't change the size of this screen of {name} from here. {by_hand}")
            return
        log.info("The screen of %s is asked for %d x %d", name, w, h)

        def done(now):
            log.info("The screen of %s has %d x %d", name, *now)
            told(f"The screen of {name} has {w} x {h} now." if now == size else f"{name} was asked for {w} x {h}, but it stays at {now[0]} x {now[1]}. {by_hand}")
        ways = self.take_feed(gpu.URI, uuid) if straight else None
        self.bg(lambda: lend.resized_straight(*ways, size) if straight else lend.resized(connect, size), done, failed=lambda e: told(f"{name} can't be asked for another size: {e}. {by_hand}"))

    def far_source(self, what):
        """A function that connects to a MeshCentral computer. Like any connection there, it can show a message to whoever sits at it, or have to be allowed by them."""
        from .lend_mesh import FromMesh
        _mesh, sid, node, screen = wall.parsed(what)
        c, s, server = self.mesh_computer(sid, node), self.mesh_settings(sid) or {}, self.mesh_servers.get(sid)
        if not c or not c.shows:
            raise RuntimeError("This MeshCentral computer is not on now, or its server doesn't answer.")

        def say(text):
            GLib.idle_add(lambda: self.say(f"{c.name}: {text}") and False)
        return lambda: FromMesh(server, c.id, s.get("quality", 60), s.get("pause", 50), say, self.mesh_display(screen))

    def menu_source(self, uuid, n, m):
        """A function that starts a virtual-virtman of its own for this monitor, in the monitor's size. It ends when the monitor is given back."""
        if not in_vm.there():
            raise RuntimeError(f"This computer still needs a program for it. In a terminal: {distro.how_to_install(in_vm.PACKAGE)}")
        session = in_vm.Session(uuid, self.rooms.look(), self.door_for_second, place=f"{uuid}-{n + 1}", turns=self.turns_for_second)
        return lambda: lend.FromVnc(session.open, (m.width, m.height), session.close)

    def in_vm_address(self, uuid):
        """The VM's address on the private network, or "". A MeshCentral computer has none there, and its helper is known under its own number, see far.py."""
        if far.is_far(uuid):
            return uuid
        from . import share
        return share.address_in(self.hosts[gpu.URI].dom(uuid).XMLDesc(0))
