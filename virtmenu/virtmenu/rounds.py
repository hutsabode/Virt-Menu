"""The key for the next VM while VMs fill monitors: Pause, Ctrl+F11, Ctrl+Windows+F11 and the wheel, wherever they are pressed.

Under Arrange, a VM can have a monitor of its own. The key leaves those alone and goes through the others on a monitor that nobody has. Which monitor, and which VMs take part, is decided in
placement.py, as for the buttons. This file only looks at how things are, and shows the next one there. In the normal window the key goes through all VMs, as before, see screens.py.

MeshCentral computers are never in the round of the VMs. They have one in each group, which begins when one of the group shows or its list is open, see MeshPages.group_stops().

A place at the card of a VM that is off can't show anything. Such a VM would never be seen if the key left it out, too, so it takes part until its monitor is back."""
from gi.repository import GLib

from . import flip, gpu, identify, placement, spread, wall
from .debug import log
from .here import HERE, computer

LABEL = 2500                                    # milliseconds that the name of the VM stays


def page_of(source):
    """The stop that a source belongs to, see Here.stops(). All screens of a VM are one stop."""
    kind, *rest = wall.parsed(source) or ("",)
    return "|".join(["screen" if kind == "vm" else kind, *rest[:2]]) if kind in ("vm", "mesh") else None


class Rounds:
    """A part of the main window."""
    round = None                                # (monitor, page of the main window) after the way came to this computer: that monitor is empty, and the next press goes on there

    def owners(self):
        """{monitor, or key of one at a VM's card: who has its place there}, for those that can show something now. What Arrange only suggested doesn't count, see Spread.assigned()."""
        kept, found = self.cfg["wall"], self.wall_pieces()
        arranged = wall.shown(kept, found)
        return {p.mine or p.key: wall.parsed(arranged[p.key])[1:3] for p in found if p.key in arranged and kept.get("auto") != [p.key, arranged[p.key]] and (p.mine or p.number is not None)}

    def round_at(self, pressed, at):
        """Where the key that was pressed now goes on: (monitor or key of one at a card, who has a place where), or None when the normal window goes on by itself.
        pressed: the monitor with the window that got the key, or None for the main window and the desktop."""
        if pressed is None:
            if self.round and self.round[1] == self.current:
                pressed = self.round[0]
            elif self.full:
                pressed = self.spread.main_monitor()
            else:
                return None
        owners, monitors = self.owners(), spread.monitors_of(self.get_display())
        going = [m for m, _source in self.wall.extra]
        # A monitor at a card counts only while a VM without a place shows there. The key doesn't take one away from the VM that has the card
        single = pressed not in monitors and pressed not in owners and self.given_at(pressed)
        return (pressed if single else placement.next_monitor(pressed, {m: area for m, (_n, area) in monitors.items()}, self.spread.main_of_all(monitors), owners, going)), owners

    def given_at(self, key):
        """The VM whose full screen virtual-virtman put on this monitor at a card by itself, or None."""
        return next((uuid for uuid, one in self.spread.elsewhere.items() if one.given and key in one.given), None)

    def round_stops(self, spot, owners, at=None, busy=()):
        """(the stops that take part, names of those that were left out because they have another monitor). at: a page of the round. busy: the pages that show on other monitors now."""
        out, left = [], []
        for page, name, on in self.stops_from(at):
            who = tuple(page.split("|")[1:3])
            part = page == HERE and spot not in owners or page != HERE and page not in busy and placement.takes_part([m for m, w in owners.items() if w == who], spot)
            if on and not part and page != HERE:
                left.append(name)
            out.append((page, name, on and part))
        return out, left

    def round_on(self, asked, spot, owners, pressed, at):
        """The next one, on a monitor that is not the main window's own full screen. at: where the way goes on from, or None for what shows there now."""
        if spot is None:
            log.info("Next VM, asked for by %s: every monitor belongs to a VM", asked)
            self.say("Every monitor has a VM of its own under Arrange, so there is none for the next VM")
            return
        shows = {m: page_of(s) for m, s in self.wall.wanted}
        now = shows.get(spot) or (f"screen|{gpu.URI}|{self.given_at(spot)}" if self.given_at(spot) else None)
        stopped = self.round and self.round[0] == spot
        # The round is that of what the person looks at: the VMs, or one group of MeshCentral. It goes on from what shows there already, if that is a part of it
        looked = shows.get(pressed) or now or (HERE if stopped or at == HERE else self.stop_of(self.current))
        # A VM without a place that covers an assigned monitor goes along to the free one, so that the assigned one is left alone again
        moves = pressed != spot and pressed in owners and any(m == pressed for m, _source in self.wall.extra)
        stops, left = self.round_stops(spot, owners, looked, {page for m, page in shows.items() if m != spot and not (moves and m == pressed)})
        at = now if now in [page for page, _name, _on in stops] else looked
        self.round = None
        log.info("Next VM, asked for by %s, on %s, from %s. Left out, because they have a monitor of their own: %s", asked, spot, at, ", ".join(left) or "none")
        from .screens import after, nobody_words        # screens.py needs flip.py first
        self.unlabel()
        passed, way = [], after(stops, at, self.marked_stop())
        if moves and any(page != HERE for page, _name in way):
            self.wall.take_off(pressed, "the key for the next VM")
        else:
            moves = False
        for page, name in way:
            if page == HERE:
                if now and spot in spread.monitors_of(self.get_display()) and not passed:       # an empty monitor shows this computer already
                    self.round = spot, self.current
                    self.wall.take_off(spot, "the key for the next VM")
                    self.mark_stop(HERE)
                    self.round_label(spot, computer(), ["This computer", f"{flip.ways(self.cfg)}: next VM"])
                    return
            elif self.round_show(spot, page):
                self.mark_stop(page)
                on = [p for p, _name, on in stops if on]
                self.round_label(spot, name, [f"{on.index(page) + 1} of {len(on)}", f"{flip.ways(self.cfg)}: next {'computer' if page.startswith('mesh|') else 'VM'}", "F11: ends it",
                                              *([f"No screen to show: {', '.join(passed)}"] if passed else [])])
                if pressed == spot and spot in self.wall.windows:       # the window that had the keyboard is gone
                    GLib.idle_add(lambda: spot in self.wall.windows and self.wall.windows[spot].active() and False)
                return
            else:
                passed.append(name)
        now = now or moves and looked
        if passed and now and now not in [page_of(s) for m, s in self.wall.wanted if m == spot] and not self.given_at(spot):
            self.round_show(spot, now)          # what was there comes back
        nobody, who = nobody_words(stops)
        why = f"No screen to show: {', '.join(passed)}" if passed else f"{', '.join(left)}: on a monitor of {'their' if len(left) > 1 else 'its'} own" if left else who
        self.say(f"{nobody}. {why}")
        self.round_label(spot, nobody, [why])

    def round_show(self, spot, page):
        """Show this stop there. Returns whether it can."""
        kind, *who = page.split("|")
        who, mesh = tuple(who), kind == "mesh"
        source = wall.mesh_source(*who) if mesh else wall.vm_source(*who)
        if spot in self.wall.under and page_of(self.wall.under[spot]) == page:      # the VM that has this monitor waits beneath the one that shows
            return bool(self.wall.take_off(spot, "the key for the next VM") or True)
        # A display that serves one window goes there itself, such as RDP. If it is on another monitor already, it stays there
        view = next((v for v in self.panes.values() if getattr(v, "pane", None) and hasattr(v, "lend") and not v.node.startswith(("terminalview|", "mesh|")) and self.spread.who(v) == who
                     and self.spread.single(v)), None)
        if view and view in self.wall.guests.values() or not mesh and not view and not self.sends_main(*who) and not self.servers_of(*who)[1]:
            return False
        if spot in spread.monitors_of(self.get_display()):
            self.wall.put([(spot, source)], False, view)
            return True
        if not mesh and who[0] != gpu.URI or hasattr(getattr(view, "pane", None), "spread_over"):
            return False                        # a VM on another computer, and RDP, have nothing to send to a card
        old = self.given_at(spot)
        if old:
            self.spread.elsewhere.pop(old).end()
        one = self.spread.elsewhere[who[1]] = spread.Elsewhere(self.spread, *who, {spot: source})
        if not one.loans:
            self.spread.elsewhere.pop(who[1]).end()
        return bool(one.loans)

    def round_label(self, spot, name, lines):
        """The name of what shows now, in the corner of that monitor. A monitor at a card belongs to its VM, where no window of ours can be."""
        area = spread.monitors_of(self.get_display()).get(spot, (0, None))[1]
        self.say(f"{name}: {lines[0]}")
        if area:
            self.unlabel()
            self.labels = [identify.Label(self, name, lines, lambda: area, 0)]
            self.labels_clock = GLib.timeout_add(LABEL, self.desktop_label_over)

    def card_key(self, owner, number):
        """What a lend.Loan asks for each key at a monitor of this VM: whether it is one for the next VM. It comes from the loan's own thread, so only the settings are read there."""
        def ours(code, held):
            by = "the key" if flip.is_code(self.cfg, code, held) else flip.FIXED if code == flip.F11 and held & {29, 97} else None
            if by:
                GLib.idle_add(self.next_at_card, by, owner, number)
            return bool(by)
        return ours

    def next_at_card(self, by, owner, number):
        key = next((p.key for p in self.wall_pieces() if (p.owner, p.number) == (owner, number)), "a card")
        self.next_vm(by, None, key)
        return False
