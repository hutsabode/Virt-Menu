"""The page "Arrange": the real monitors above, and below them every screen that they can show. What it means is in wall.py, the drawings are in wall_board.py, and
wall_windows.py shows it.

What a VM has here is also where its own full screen goes, which spread.py shows. There was a page of its own for that, with choices of its own, and people could not tell why the two
said different things. wall_adopt() brings those choices over.

What is chosen counts at once and is kept, as everywhere in the grid for the mouse. While it shows, a change is seen on the monitors right away."""
import json
import time
import xml.etree.ElementTree as ET

from gi.repository import Gdk, Gio, GLib, Gtk

from . import __version__, core, desk_more, gpu, in_vm, like_here, mesh, mesh_list, miniatures, own_monitors, placement, share, share_desk, spread, wall
from .debug import log
from .distro import HOST
from .guest import answers
from .lend_pages import HELPER
from .names import ADD_HELPER
from .ui import BETWEEN, Page, OnOff, button, label, make_menu, menu_button, row
from .wall_board import COLOURS, Desk, Folder, Rows

GREY = (0.45, 0.45, 0.48)                       # this computer's own desktop
CARD = "This monitor is plugged into a card that {owner} has, so its picture goes there through {owner}."


def settings_page():
    """Open the desktop's own display settings."""
    for command in ("gnome-control-center display", "systemsettings kcm_kscreen"):
        if GLib.find_program_in_path(command.split()[0]):
            Gio.AppInfo.create_from_commandline(command, None, Gio.AppInfoCreateFlags.NONE).launch(None, None)
            return True
    return False


LAYOUT = ("places", "left", "hand", "cards", "two")     # the parts of the settings that say where the monitors stand and which there are


class WallPages:
    """The person's side of it."""
    wall_marks = ((), {}, {})                   # this computer's monitors, and their marks and cards. Read again when there are other monitors
    wall_cards, wall_cards_asked, wall_said = (-100, {}), False, None    # cards_of_vms(): when, and what it found. The last lines of cards_said()
    wall_both, wall_offered = {}, None          # wall.doubles(), and the last wall.offered()
    wall_addresses = {}                         # {uuid: (when, address on the private network)}, because libvirt is slow to ask twice a second
    minis, mesh_minis = None, {}                # the small pictures: a miniatures.Miniatures, and {("mesh", server, node): (when, picture)}
    on_miniature = staticmethod(lambda: None)   # draws them on the page that is open

    # -- what there is

    def wall_guests(self):
        """{uuid: [lend.Monitor]} of the VMs whose helper answers. In a virtual-virtman that a VM shows, this belongs to the first one."""
        d, out, now = self.data.get(gpu.URI), {}, time.monotonic()
        if not self.lender or not isinstance(d, dict):
            return out
        for v in d["vms"]:
            if v["state"] != "running":
                self.wall_addresses.pop(v["uuid"], None)
                continue
            at, address = self.wall_addresses.get(v["uuid"], (-100, ""))
            if now - at > 10:
                try:
                    address = self.in_vm_address(v["uuid"])
                except Exception as e:          # it was turned off or deleted at this moment
                    log.debug("The address of a VM: %s", e)
                    address = ""
                self.wall_addresses[v["uuid"]] = now, address
            # After Use MeshCentral, the helper tells its monitors on that line only. They are the same ones, and the mouse goes there by another part of the helper, which keeps the private network.
            # Without this, such a VM had no monitors here, and the mouse stopped at the edge
            guest = self.lender.guests.get(address) or self.lender.guests.get(self.far_meshed(v["uuid"]))
            if guest and guest.monitors:
                out[v["uuid"]] = list(guest.monitors)
        if any(not wall.split_name(m.name)[1] for monitors in out.values() for m in monitors):          # Linux doesn't say at which card they are, see wall.at_card()
            cards = list(self.cards_of_vms().values())
            out = {u: wall.at_card(monitors, [name for name, uuid in cards if uuid == u]) for u, monitors in out.items()}
        return out

    def wall_pieces(self):
        """All monitors of the desk now. Those of VMs are remembered on the way."""
        own = {m: area for m, (_n, area) in spread.monitors_of(self.get_display()).items()}
        # A monitor of a VM that belongs to this desktop now, see desk_more.py, can move the real ones to other numbers. On the desk they stand where they stood
        right, down = self.more.shift(own) if self.more else (0, 0)
        own = {m: (x - right, y - down, w, h) for m, (x, y, w, h) in own.items()}
        if self.wall_marks[0] != tuple(own):
            self.wall_marks = tuple(own), wall.own_marks(own), like_here.cards_of(own)
            log.info("This computer's monitors: %s", "; ".join(f"{m} at {a}, {' '.join(self.wall_marks[1].get(m, ('no marks',)))}" for m, a in own.items()))
        self.wall_shift(own)
        self.wall_own, guests = own, self.wall_guests()
        found = wall.pieces(own, self.wall_marks[1], guests, self.cfg["wall"])
        if any(p.number is not None and p.where is None and (self.cfg["wall"].get("hand") or "@" in p.key) for p in found):            # the helper told of a new one
            matched = wall.matched(self.cfg["wall"], found, self.cards_by_vm(guests))
            if matched:
                self.wall_keep(matched)
                found = wall.pieces(own, self.wall_marks[1], guests, matched)
        if self.cfg["wall"].get("hand") and guests:
            settled = wall.settled(self.cfg["wall"], found, self.cards_by_vm(guests))
            if settled:
                log.info("Arranging: what stood for the monitors of a card is taken off the desk, because its real ones are there")
                self.wall_keep(settled)
                found = wall.pieces(own, self.wall_marks[1], guests, settled)
        if any(p.number is None and p.owner and p.card for p in found):         # its VM is off or silent, and perhaps another one has the card now
            followed = wall.follow(self.cfg["wall"], self.cards_of_vms(), {v["uuid"] for v in core.listed(self.data, gpu.URI) if v["state"] == "running"}, guests)
            if followed:
                self.wall_keep(followed)
                found = wall.pieces(own, self.wall_marks[1], guests, followed)
        self.wall_both = wall.doubles(own, self.wall_marks[1], guests, self.cfg["wall"])
        offered = wall.offered(found, guests, self.wall_both, self.cfg["wall"])
        if offered != self.wall_offered:        # the Debug report then shows what the person saw, and why something was missing
            self.wall_offered = offered
            log.info("Monitors on the page: %s", " | ".join(offered))
        kept = wall.remember(self.cfg["wall"], found)
        if kept:
            self.wall_keep(kept)
        if self.cfg["wall"].get("over") or any(isinstance(own, dict) for own in self.cfg["spread"].values()):
            self.wall_adopt(found)
        return found

    wall_moved = None                           # [places before, places after, by how much the corner moved, whether it has happened], after a move of this computer's monitors

    def wall_shift(self, own):
        """The desktop counts from the upper left corner of its monitors. One that goes left of the others makes all numbers different, although the others stand where they
        stood. So the VMs' monitors get other numbers, too, at the moment when the desktop has really done it, and their old ones when the person takes it back."""
        if not self.wall_moved:
            return
        before, after, (dx, dy), done = self.wall_moved
        if own != (before if done else after):
            return
        k = -1 if done else 1
        self.wall_moved = None if done else [before, after, (dx, dy), True]
        places = self.cfg["wall"].get("places")
        if (dx or dy) and isinstance(places, dict):
            self.wall_keep({**self.cfg["wall"], "places": {key: [p[0] + k * dx, p[1] + k * dy] if wall._spot(p) else p for key, p in places.items()}})

    def wall_keep(self, kept):
        self.cfg["wall"] = kept
        self.save()

    # -- the mouse, see share_desk.py

    def desk_begin(self):
        """At the start of the program: from now on, tell the program that shares the mouse how the monitors stand. In a virtual-virtman that a VM shows, this belongs to the first one."""
        if not in_vm.SHOWN_IN:
            GLib.timeout_add_seconds(2, self.desk_tell)
            GLib.timeout_add_seconds(3, self.join_later)

    desk_told = mouse_why = None                # the last file about the desk, and the last mouse_said() of each VM
    desk_others = ()                            # the places of the VMs' monitors that the mouse goes to over an edge

    def desk_above(self, x, y):
        """Whether a VM's monitor stands at this place, right above an upper edge. The pointer can go on there, so the bar of full screen must not come at the first touch."""
        return any(left <= x < left + w and top <= y < top + h for left, top, w, h in self.desk_others)

    @staticmethod
    def mouse_away():
        """Whether a VM or another computer has the shared mouse. This computer's pointer then waits at the edge where it went out, which calls nothing."""
        return bool(share.running().get("inside"))

    def desk_welcome(self, uuid, asked):
        """A VM whose monitor stands on the desk gets the mouse without more ado, so it needs its square in the grid. asked: the person has just put the monitor there. Otherwise a VM that
        they took out of the grid stays out."""
        config = share.load()
        if uuid in config["vms"] or uuid in config["out"] and not asked:
            return
        # From the timer, only what is known already: waiting for libvirt here made the whole window stand still
        v, address = self.vm(gpu.URI, uuid), self.link_address(uuid) if asked else self.link_known(uuid)
        if v and address:                       # without an address its helper can't call, see special() on the page
            share.place(config, uuid, v["name"], address)
            share.save(config)
            share.keep_running(__version__)
            log.info("Sharing the mouse: a monitor of %s stands on the desk, so it is in the grid now", v["name"])

    def mouse_said(self, uuid):
        """Why the mouse doesn't go to the monitors of this VM's card that stand on the desk, or "" when it does. In the order in which the parts need each other."""
        v, status = self.vm(gpu.URI, uuid) if uuid else None, share.running()
        name = v["name"] if v else "no VM"
        if not self.cfg["wall"].get("mouse", True):
            return "The mouse stays on this computer's monitors, because that is turned off on this page."
        if share.load()["off"]:
            return "The mouse stays on this computer's monitors, because mouse sharing is turned off. Turn it on in Settings under Mouse sharing."
        if not v or v["state"] != "running":
            return "The mouse goes there only while the VM that has the card runs."
        if uuid not in share.load()["vms"]:
            address = self.link_known(uuid)
            if address is None:
                return f"Looking whether {name} has a connection for the mouse…"
            if address:
                return f"The mouse doesn't go to this monitor, because {name} was taken out of the grid under All VMs, Input. Move the monitor here, and it goes there again."
            return f"The mouse can't go to this monitor yet, because {name} has no connection for it. Press {ADD_HELPER} on its page Mouse and keyboard."
        if not status:
            return "The mouse can't go there, because the program that shares it doesn't run."
        if uuid not in (status.get("vms") or {}):
            return f"The mouse can't go there yet, because the helper in {name} hasn't connected for the mouse. Somebody has to be signed in there. If that is so, press {ADD_HELPER} on its page Mouse and keyboard."
        if status.get("home"):
            return "The mouse stays on this computer's monitors now, because it was brought back with the hotkey. The same hotkey lets it go again."
        if status.get("state") == "asking":
            return f"{HOST} asks whether virtual-virtman may share the mouse. Its question can be behind another window. The mouse goes on to the monitor once you allow it."
        if status.get("state") != "ready":
            return f"The mouse can't go there, because {HOST} does not hand it over: {status.get('trouble') or status.get('state') or 'no reason was given'}."
        if not status.get("fits", True):
            return f"The mouse can't go there, because {HOST} reports other places for this computer's monitors than this page has."
        found = self.wall_pieces()
        own, mine = [wall.area(p) for p in found if p.mine], [wall.area(p) for p in found if p.owner == uuid and p.where is not None]
        if not any(share_desk._side_of(a, b) for a in own for b in mine):
            return "The mouse can't go there straight, because no monitor of this VM touches one of this computer's here. Drag it right beside one."
        return ""

    def desk_tell(self):
        """Write it down when it is new. The program in the background goes on with it also when this window is closed."""
        try:
            places = self.cfg["wall"].get("places")
            if not (isinstance(places, dict) and places) and self.desk_told is None and not share_desk.load()[1]:
                return True                     # nobody has put a monitor on the desk, so nothing needs to listen either
            self.start_lending()                # the helpers say where their monitors stand on the VMs' desktops
            found, guests = self.wall_pieces(), self.wall_guests()
            for uuid in {p.owner for p in found if p.owner and not p.mine and p.where is not None} if self.cfg["wall"].get("mouse", True) else ():
                self.desk_welcome(uuid, False)
            self.spread.tell_mouse()            # monitors can come and go during full screen
            before = {(s.vm, s.at): s for s in share_desk.load({**share.read(share_desk.path()), "on": True})[1]}
            monitors = []
            for p in found:
                if p.mine or p.where is None:
                    continue
                all_of = guests.get(p.owner, ())
                if p.number is not None and p.number < len(all_of):
                    left, top = min(m.x for m in all_of), min(m.y for m in all_of)
                    m = all_of[p.number]
                    monitors.append((p.owner, wall.area(p), (m.x - left, m.y - top), (max(o.x + o.width for o in all_of) - left, max(o.y + o.height for o in all_of) - top)))
                elif old := before.get((p.owner, wall.area(p))):        # off now. It will most likely come back as it was
                    monitors.append((p.owner, wall.area(p), old.inside, old.of))
            monitors, own = self.desk_with_extras(monitors, [wall.area(p) for p in found if p.mine])
            extras = set(self.desk_extras().values())
            gone = {u for u, _n in extras if all((u, n) in extras for n in range(len(guests.get(u, ()))))}      # all their monitors are parts of this computer's desktop now
            text = share_desk.described(self.cfg["wall"].get("mouse", True), own, monitors, gone)
            if text != self.desk_told:
                share_desk.write(text)
                self.desk_told = text
                self.desk_others = [s.at for s in share_desk.load(json.loads(text))[1]]
            said = {p.owner: self.mouse_said(p.owner) for p in found if p.owner and p.where is not None}
            if said != self.mouse_why:
                self.mouse_why = said
                log.info("The mouse on the desk: %s", " | ".join(f"VM {u[:8]}: {t or 'goes to its monitors'}" for u, t in said.items()) or "no monitor of a VM has a place")
        except Exception:                       # a timer whose function fails would never run again
            log.exception("The places of the monitors for the mouse")
        return True

    def desk_with_extras(self, monitors, own):
        """(monitors, own) for desk_tell() while VMs' monitors belong to this computer's desktop, see desk_more.py. The desktop itself takes the mouse there, so such a monitor counts as one of
        this computer's, and all places as the desktop has them now. Without any, both stay as they are."""
        if not desk_more.NAMES or not self.more:
            return monitors, own
        real = {m: area for m, (_n, area) in spread.monitors_of(self.get_display()).items()}
        extra = [area for m, (_n, area) in spread.monitors_of(self.get_display(), True).items() if m not in real]
        right, down = self.more.shift(real)
        moved = lambda a: (a[0] + right, a[1] + down, *a[2:])
        lent = {(p.owner, wall.area(p)) for p in self.wall_pieces() if p.where is not None and (p.owner, p.number) in self.desk_extras().values()}
        others = [(u, moved(at), inside, of) for u, at, inside, of in monitors if (u, at) not in lent]
        # GNOME can put the extra one a little beside the place that it has under Arrange. No other VM's monitor may cover it there, or the mouse would have two ways
        return [o for o in others if not any(wall.overlap(o[1], e) for e in extra)], [*(moved(a) for a in own), *extra]

    def wall_order(self, uuid):
        """The screens of a VM, from 0, in the order in which they are numbered for the person. The last known ones, because a VM that is off can't say it."""
        for view in (self.panes.get(f"gpuview|{gpu.URI}|{uuid}"), *(w.view for w in self.wall.windows.values() if w.view and f"|{uuid}|" in w.source)):
            pane = view and view.pane
            if pane and hasattr(pane, "order") and pane.monitors[0]:
                order = list(pane.order())
                screens = self.cfg["wall"].get("screens")
                screens = screens if isinstance(screens, dict) else {}
                if screens.get(uuid) != order:
                    self.wall_keep({**self.cfg["wall"], "screens": {**screens, uuid: order}})
                return order
        kept = self.cfg["wall"].get("screens")
        kept = kept.get(uuid) if isinstance(kept, dict) else None
        if isinstance(kept, list) and kept and all(isinstance(i, int) for i in kept):
            return kept
        return list(range(len(self.wall_guests().get(uuid, ())))) or [0]

    def wall_number(self, uuid, screen):
        """The number that the person knows a screen by."""
        order = self.wall_order(uuid)
        return order.index(screen) + 1 if screen in order else screen + 1

    def host_of(self, uuid):
        """The connection that has this VM, or "" when it is none, such as a saved remote desktop."""
        return next((uri for uri in self.hosts if self.vm(uri, uuid)), "")

    def wall_move(self, source, key):
        """A screen goes on a monitor, as by a drag on the page. For one VM's place, picked in the arrow beside Full screen, so all its other places end. Returns what had that monitor
        before, or "". The page offers to put that back."""
        kept = wall.withdrawn(self.cfg["wall"])         # what Arrange only offered doesn't become a choice by this one
        if (what := wall.parsed(source))[0] == "vm":
            kept = wall.refused(kept, *what[1:3])
        now, who = kept.get("now"), wall.parsed(source)[:3]
        now = now if isinstance(now, dict) else {}
        old = now.get(key) if (wall.parsed(now.get(key)) or (wall.HERE,))[:3] not in (who, (wall.HERE,)) else None
        rest = {k: s for k, s in now.items() if k != key and (wall.parsed(s) or ())[:3] != who}
        self.wall_keep({**kept, "now": {**rest, key: source}, "auto": None, "swapped": [key, old, source] if old else None})
        return self.wall.title_of(old) if old else ""

    def wall_adopt(self, found):
        """Bring over what was chosen on the former page for one VM, see wall.adopted(). As soon as its VM and its monitors are known, and only once."""
        every = self.cfg["wall"].get("over")
        every = every if isinstance(every, dict) else {}
        names = {p.mine for p in found if p.mine}
        for uuid in {u for u, own in self.cfg["spread"].items() if isinstance(own, dict) and (not own or names & set(own))} | set(every):
            uri = self.host_of(uuid)
            if not uri:                         # deleted, or its connection hasn't answered yet
                continue
            own = self.cfg["spread"].get(uuid)
            kept, rest = wall.adopted(self.cfg["wall"], uri, uuid, self.vm(uri, uuid)["name"], own if isinstance(own, dict) else {}, self.wall_order(uuid)[0], found)
            log.info("Arranging: the former choice for the full screen of %s is a part of Arrange now: %s at this computer, %s at cards", uuid[:8], own, every.get(uuid))
            if isinstance(own, dict):
                self.cfg["spread"] = spread.for_vm(self.cfg["spread"], uuid, rest)
                if own:                         # that choice went before one for a single monitor, and still does
                    self.cfg["full_on"] = spread.for_vm(self.cfg["full_on"], uuid)
            self.wall_keep(kept)

    def more_tiles(self, uri, uuid, order):
        """Screens of this VM that it doesn't have right now: it can be off, or get them over RDP only. So there is at least one for each of this computer's monitors."""
        return [(wall.vm_source(uri, uuid, i), f"Screen {k}", "not there now") for k, i in enumerate(sorted(set(range(len(spread.monitors_of(self.get_display())))) - set(order)), len(order) + 1)]

    def mesh_group(self, place):
        """MeshCentral's part of it at this place, see mesh_list.py: its servers, the groups of one, or the computers of a group. Nothing connects to a computer for that."""
        _place, title, found = mesh_list.look(self.cfg["mesh"], self.mesh_servers, place)
        tiles = []
        for r in found:
            if r.kind == "computer":
                node, off = r.computer.id, "" if r.computer.shows else "is off"
                screens = self.mesh_screens(r.sid, node)
                # As with a VM, the first one goes by no number. Several get a tile each, and one more for all in one picture
                tiles += [(wall.mesh_source(r.sid, node, n if k else None), f"{r.name}: {name}" if len(screens) > 1 else r.name, off) for k, (n, name) in enumerate(screens or [(None, "")])]
                if len(screens) > 1:
                    tiles.append((wall.mesh_source(r.sid, node, "all"), f"{r.name}: all in one", off))
            elif r.kind == "up":
                tiles.append((Folder(r.place), "<  Back", f"to {r.name}"))
            else:                               # a server or a group, or a note about the server
                tiles.append((Folder(r.place) if r.place is not None else None, r.name, r.note or f"{r.on} of {r.of} on"))
        return "MeshCentral" + (f": {title}" if title else ""), self.mesh_colour(place[0] if place else ""), tiles

    def mesh_screens(self, sid, node):
        """[(number, name)] of a MeshCentral computer's monitors. They are known from the first time that it was shown on, because asking it means connecting, which its user can be told of."""
        server, far = self.mesh_servers.get(sid), self.cfg["wall"].get("far")
        far, at = far if isinstance(far, dict) else {}, f"{sid}|{node}"
        now = [list(one) for one in server.layouts.get(node, ())] if server else []
        if now and now != far.get(at):
            far = {**{k: v for k, v in far.items() if k.split("|")[0] in self.mesh_servers}, at: now}
            self.wall_keep({**self.cfg["wall"], "far": far})
            log.info("MeshCentral: a computer has the monitors %s", now)
        known = far.get(at)
        good = isinstance(known, list) and all(isinstance(one, list) and len(one) == 5 and all(isinstance(v, int) for v in one) for one in known)
        if not good or not known:
            return []
        c, own = self.mesh_computer(sid, node), self.wall_own
        same = wall.paired(known, own) if c and c.here else {}          # this computer's own monitors have names here
        return [(one[0], (self.wall_marks[1].get(same[one[0]], ("", ""))[1] or same[one[0]]) if one[0] in same else f"Screen {k}") for k, one in enumerate(known, 1)]

    wall_own = {}                               # {name: (x, y, width, height)} of this computer's monitors at the last look

    def mesh_screen_name(self, sid, node, screen):
        """What one monitor of a MeshCentral computer is called, or "" when it has only one, as far as is known."""
        screens = self.mesh_screens(sid, node)
        if screen == "all":
            return "all in one"
        if screen is None:
            return screens[0][1] if len(screens) > 1 else ""
        return next((name for n, name in screens if n == screen), f"Screen {screen}")

    @staticmethod
    def mesh_display(screen):
        """The same as mesh.Screen wants it."""
        return mesh.FIRST if screen is None else mesh.ALL if screen == "all" else screen

    def mesh_colour(self, sid):
        """Each server has its own colour, after those of the VMs."""
        n = next((n for n, s in enumerate(self.cfg["mesh"]) if s["id"] == sid), 0)
        return COLOURS[(sum(len(d["vms"]) for uri in self.hosts if isinstance(d := self.data.get(uri), dict)) + n) % len(COLOURS)]

    def wall_groups(self, place=(), about=None):
        """Everything that a monitor can show, as Rows wants it. The colours go by the place in the list, so one VM has the same one above and below. place: how far in
        the person is among MeshCentral's computers. about: (uri, uuid) of the VM that the page is about. It has the screens that it could have, too. For all VMs, these would fill the page."""
        out, n = [("This computer", GREY, [(wall.HERE, "Its desktop", "as it is")])], 0
        for uri in self.hosts:
            d = self.data.get(uri)
            for v in d["vms"] if isinstance(d, dict) else ():
                order = self.wall_order(v["uuid"]) if self.sends_main(uri, v["uuid"]) else [0]
                state = "" if v["state"] == "running" else v["state"]
                # The first one stands for the main screen, whichever that is later, and not for its number
                tiles = [(wall.vm_source(uri, v["uuid"], i if k else None), f"Screen {k + 1}" if len(order) > 1 else "Its screen", "main" if len(order) > 1 and not k else "") for k, i in enumerate(order)]
                if (uri, v["uuid"]) == about:
                    more = self.more_tiles(uri, v["uuid"], order)
                    tiles = [(tiles[0][0], "Screen 1", "main"), *tiles[1:], *more] if more else tiles
                out.append((v["name"] + (f"  ({state})" if state else ""), COLOURS[n % len(COLOURS)], tiles))
                n += 1
        if self.cfg["mesh"]:
            out.append(self.mesh_group(place))
        return out

    # -- the page

    place_first = False                         # whether the page begins with the first step, although every monitor has its place already

    def place_monitors(self):
        """Straight to the first step, from any menu. It comes by itself only when a monitor has no place yet, and people want to change the places later, too."""
        self.place_first = True
        self.go("wall")

    show_first = False                          # whether the page puts everything on the monitors as soon as it is there

    view_first = None                           # (uri, uuid) of the VM whose screen was open when the person came to the page, see viewed()

    def arrange_items(self):
        """The last entries of the arrow beside Full screen, the same for every VM. They have no mark, so each click opens the page, whatever is chosen, shows or runs."""
        return [None, ("Arrange", self.arrange_viewed), ("Choose the layout of the monitors…", self.place_monitors)]

    def viewed(self):
        """The VM whose screen is open now, as (uri, uuid), or None. Whoever goes from there to the arrangement wants to work with that VM."""
        kind, *vm = (self.current or "").split("|")
        return tuple(vm[:2]) if kind == "screen" and len(vm) > 1 and self.vm(*vm[:2]) else None

    def arrange_viewed(self):
        """The button Arrange, and the entry in the menu beside Full screen."""
        self.view_first = self.viewed()
        self.go("wall")

    def main_monitor(self, found):
        """This computer's main monitor among those on the page, or None. Some desktops name none. Then it is the first one."""
        first = self.spread.main_of_all(spread.monitors_of(self.get_display()))
        mine = [m for m in found if m.mine]
        return next((m for m in mine if m.mine == first), mine[0] if mine else None)

    def set_screens(self):
        """The button Set Screens: what Show on the page does, from anywhere. It goes by way of the page, because that one knows the monitors, and says what could not be shown or that nothing is
        arranged yet. While everything shows already, it ends that.

        The VM whose screen is open belongs to it, too. One without a place under Arrange goes on a monitor by the order of Full screen, on top of what is arranged there, which comes back
        when that VM is taken off. One with a place gets its monitor back from such a VM."""
        from .screens import ScreenView         # screens.py needs this module itself
        view = self.visible_view()
        view = view if isinstance(view, ScreenView) and view.pane and not view.node.startswith("terminalview|") else None
        # Without a VM on the screen, only the arrangement itself matters
        step = self.spread.ask(placement.SET, view)[0] if view else placement.decide(placement.SET, placement.Now(arranged=self.wall.arranged, windows=0), placement.Wants())[0]
        if step.does == placement.BACK:
            self.wall.take_off(step.to, "Set Screens for the VM that belongs there")
        elif step.does == placement.SHOW_WITH:
            self.set_unassigned(view)
            self.show_tab()
        elif step.does == placement.END_ALL and view and not self.spread.assigned(view):
            self.spread.end_beside(view)
            self.wall.end(why="the button Set Screens")
            self.show_tab()
        else:
            if step.does == placement.END_ALL:
                self.wall.end(why="the button Set Screens")
            else:
                self.show_first = True
            self.go("wall")

    def set_unassigned(self, view):
        """Set Screens for a VM without a place: the arrangement as it is saved, and this VM on a monitor until it is taken off or everything ends."""
        if not in_vm.SHOWN_IN:
            self.start_lending()
        if not self.wall.arranged:
            self.wall.aside.clear()
            found = self.wall_pieces()
            windows, loans = wall.plan(found, wall.decided(self.cfg["wall"], found))
            if windows or loans:
                self.wall.show(windows, loans)
        log.info("Set Screens: %s has no place under Arrange, so it goes where Full screen would", view.title)
        if self.spread.enter(view, True):       # only a display that can do nothing else fills the main window, such as RDP on several monitors
            self.fill(view)

    def page_wall(self):
        """Everything on this page follows what happens outside of it: monitors, display settings, VMs and servers. There is one such page for all VMs. What belongs to a single one, such as its
        full screen, is about the VM on the monitor that is chosen, or else the one whose screen was open before, see about_vm()."""
        if not in_vm.SHOWN_IN:
            self.start_lending()                # the helpers in the VMs tell which monitors are at their cards
        p, came_with = Page("Arrange"), self.view_first
        # placing: the first of the two steps shows. This computer can't find out where a monitor at a VM's card stands, so without it the second one would mean little
        state = {"found": [], "groups": [], "filling": False, "place": (), "placing": self.place_first, "drawn": None, "asked": False, "wrong": "", "about": came_with}
        self.place_first = False                # only for the page that place_monitors() opened
        step = p.add_row(label(""))
        show = button("Show", lambda: start(), "suggested-action", tip="Everything in full screen at once. F11 ends it")
        # Both steps are always one click away, whichever is open, and whatever virtual-virtman knows or doesn't know at the moment. The open one is coloured
        layout = button("1. Layout", lambda: place_again(), tip="Where each monitor stands")
        screens = button("2. Screens", lambda: placed_all(), tip="What each monitor shows")
        clear = button("Clear the layout", lambda: cleared(), tip=f"Every monitor at a VM's card waits for its place again. This computer's own ones stay as {HOST} has them")
        undo = button("Bring the layout back", lambda: uncleared(), tip="As it was before Clear the layout")
        empty = button("Clear the screens", lambda: clear_all(), tip="Nothing is chosen any more, so every monitor shows its own desktop. The layout stays")
        # The same as Delete and as the menu of a right click. It is never grey: without a chosen monitor it says what to do
        single = button("Clear this monitor", lambda: clear_one(desk.chosen), tip="Only the one that you clicked. A right click on it, or the Delete key, does the same")
        other = button("Put it back", lambda: swapped_back(), tip="The VM that you were looking at took the place of another screen on this computer's main monitor. This undoes it")
        numbers = button("Number the monitors", lambda: self.number_monitors(state["found"]), tip="For a few seconds, to see which one is which")
        for w in (show, empty, numbers, undo, other):
            w.set_no_show_all(True)
        p.add_row(row(layout, screens, show, other, single, empty, clear, undo, numbers))            # above the drawing, because in a small window everything below it is out of sight
        desk = p.add_row(Desk(lambda key, spot: placed(key, spot), lambda key: picked(key), lambda m, spot: own(m, spot), lambda key: clear_one(key), lambda key, e: menu_of(key, e)))
        desk.on_carry = lambda key, to, out: carried(key, to, out)
        adding = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))        # a button for each card, and what is known about it, see show_cards()
        adding.set_no_show_all(True)
        about, pick, tools, note = label(""), Gtk.ComboBoxText(), Gtk.Box(spacing=8), label("")
        pick.set_property("popup-fixed-width", False)
        about.set_line_wrap(False)          # with several buttons beside it, it was squeezed into one letter a line
        line = p.add_row(row(about, pick, tools))
        p.add_row(note)
        note.set_no_show_all(True)
        entry = Gtk.Entry(placeholder_text="A name for this arrangement", width_chars=26)
        rows = Rows(desk, lambda source, key: put(source, key), lambda source: took(source), lambda place: into(place))
        p.add_row(rows)                         # right below the drawing, because one is dragged onto the other
        acts = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN))

        def about_vm():
            """(uri, uuid) of the VM that the page is about, or None. It stays the last one when a monitor without a VM is clicked, so that nothing jumps."""
            what = wall.parsed(current().get(desk.chosen))
            if what and what[0] == "vm" and self.vm(*what[1:3]):
                state["about"] = what[1:3]
            elif state["about"] and not self.vm(*state["about"]):       # deleted in the meantime
                state["about"] = None
            return state["about"]

        def of(key):
            return next((m for m in state["found"] if m.key == key), None)

        def name_of(source):
            """(what it is called on a monitor, its colour). A VM with one screen needs only its own name."""
            return next(((t if source.startswith("mesh|") else title.split("  (")[0] + (f": {t}" if source == wall.HERE or len(tiles) > 1 else ""), colour) for title, colour, tiles in state["groups"] for s, t, _n in tiles if s == source),
                        (self.wall.title_of(source), self.mesh_colour(source.split("|")[1]) if source.startswith("mesh|") else GREY))

        def current():
            """{key: source} of the monitors that are here now."""
            return wall.shown(self.cfg["wall"], state["found"])

        def all_kept():
            """The same with those that are not here now."""
            now = self.cfg["wall"].get("now")
            return now if isinstance(now, dict) else {}

        def own_screens():
            """{key: (VM, screen from 0)} of the monitors at cards that show a screen of their own VM by themselves. Known for those VMs whose picture virtual-virtman has now."""
            out, guests = {}, self.wall_guests()
            for uuid in {m.owner for m in state["found"] if m.owner}:
                view = self.panes.get(f"gpuview|{gpu.URI}|{uuid}")
                stands = view.pane.stands() if view and view.pane else {}
                if stands:
                    out.update({k: (uuid, i) for k, i in wall.itself(state["found"], uuid, guests.get(uuid, ()), stands).items()})
            return out

        def by_itself():
            """The same with the numbers that the person knows them by."""
            return {k: self.wall_number(uuid, s) for k, (uuid, s) in own_screens().items()}

        def texts():
            chosen, own, out = current(), by_itself(), {}
            ours = self.desk_extras().values()          # the VMs' monitors that Move Programs has now
            for m in state["found"]:
                size = f"{m.size[0]} x {m.size[1]}" + (", main screen" if self.is_main(m) else "") + (f", {m.mine}" if m.mine and m.mine != m.name else "")
                if m.key in chosen:
                    what, colour = name_of(chosen[m.key])
                    out[m.key] = (what, size), colour
                else:
                    # The first line is the same for every monitor, so that a cleared one looks cleared, also at the card of a VM, where the VM's own desktop is to be seen all the same
                    alone = "Its own desktop" if m.mine else "A part of this computer's desktop" if (m.owner, m.number) in ours else f"{owner(m)}'s own desktop" + (f", Screen {own[m.key]}" if m.key in own else "")
                    out[m.key] = ("Nothing chosen", alone, size), None
            return out

        def owner(m):
            v = self.vm(gpu.URI, m.owner)
            return v["name"] if v else "a VM"

        def tell(text=""):
            """The note is about the monitor that is chosen, and only there when it has something special."""
            note.set_text(text)
            note.set_visible(bool(text))

        def about_it(key):
            """What the person should know about this monitor with what it shows."""
            m, what = of(key), wall.parsed(current().get(key))
            if not m:
                return ""
            if m.mine and (double := next((at for at, k in self.wall_both.items() if k == key), None)):
                v = self.vm(gpu.URI, double[0])
                return (f"This monitor seems to have a second cable, to a card that {v['name'] if v else 'a VM'} has, so it is here only once. If you have two monitors of this kind, press "
                        "There are two of this kind.")
            if what and any(s == current()[key] and note == "not there now" for _t, _c, tiles in state["groups"] for s, _n, note in tiles):
                return f"{self.vm(*what[1:3])['name']} doesn't have this screen now, so the monitor stays as it is until it does. With RDP, Windows makes the screen when full screen begins."
            if key.startswith("card:"):
                if not m.owner:
                    return "virtual-virtman can't see this monitor yet, so nothing can show on it. Its graphics card is hidden from this computer, and no VM has it."
                return f"virtual-virtman can't see this monitor yet, so nothing can show on it. Start {owner(m)} with the helper in it, and the real monitor takes this place, with what you chose for it."
            if m.owner and not what:
                return f"This monitor is plugged into a card that {owner(m)} has. It shows that VM's own desktop while the VM runs, until you put another screen on it."
            if m.owner and what[0] == "vm" and what[2] == m.owner:
                return (f"In full screen this monitor shows a picture of that screen of {owner(m)}, or its own if it is the same one. It is only a picture, because {owner(m)} has one mouse "
                        "pointer: click and type on the screen itself. To move the taskbar here instead, press Make it the main screen.")
            if m.owner:
                return CARD.format(owner=owner(m)) + f" {owner(m)} has to run, and could see what is on this monitor, and click and type in it."
            if what and what[0] == "vm" and not self.wall.by_card(*what[1:3]) and sum(wall.parsed(s)[:3] == what[:3] for s in current().values()) > 1:
                return "This VM shows here from QEMU, or over VNC or SPICE, which bring one screen. So its monitors show the same."
            return ""

        def by_now(key):
            """Whether what was put on this monitor is there already, because dragging alone shows nothing yet."""
            m = of(key)
            if not m or key not in current():
                return ""
            what = wall.parsed(current()[key])
            on = self.wall.arranged or what[0] == "vm" and (what[2] in self.spread.elsewhere or bool(self.spread.beside(*what[1:3])))
            if on and (m.mine, current()[key]) in self.wall.aside:
                return "You took it off this monitor in the bar there. It comes back with End and Show."
            said = self.lent_said(m.owner, m.number) if m.owner else ""
            return said or ("" if on else "It is not shown yet. Press Show.")

        def upright(m):
            """What to do about a picture that is tipped sideways. virtual-virtman turns no picture: it is the system with the monitor that turns everything there, when its display settings say that the monitor stands upright."""
            if not m or not m.size or m.size[0] >= m.size[1]:
                return ""
            who = "This computer" if m.mine else owner(m)
            return f"{who} has this monitor turned upright, {m.size[0]} x {m.size[1]}. If everything is tipped sideways on it, choose Landscape in the display settings {'here' if m.mine else 'inside ' + who}."

        def special(key):
            """The same with whether it shows, and why the mouse doesn't go there, when it doesn't."""
            m = of(key)
            if m and m.owner and m.number is None and (why := self.card_why(m.owner, key)):
                return why                      # "Press Show" and what the mouse needs would only lead away from the one thing that is missing
            return " ".join(t for t in (by_now(key), upright(m), about_it(key), self.mouse_said(m.owner) if m and m.owner and m.where is not None else "") if t)

        def paint():
            """Only the small pictures: those of the rows, and on each monitor that of what it shows."""
            of_rows = {s: shot for _t, _c, tiles in state["groups"] for s, _n, _x in tiles if isinstance(s, str) and (shot := self.miniature(s))}
            of_desk = {}
            if not state["placing"]:            # only of what was chosen. A picture of what a VM shows there by itself looked the same as a chosen screen, and seemed to be there again after each Clear
                of_desk = {k: shot for k, s in current().items() if (shot := self.miniature(s))}
            for drawing, shots in ((rows, of_rows), (desk, of_desk)):
                if shots != drawing.shots:      # each picture is an object of its own, so a new one differs
                    drawing.shots = shots
                    drawing.queue_draw()

        def draw():
            """Bring everything in line, twice a second. Libvirt can be busy or a VM can go at any moment, and a timer whose function fails never runs again. The page would then stand still, or
            open without its buttons. So the step is shown first, which needs nothing from outside, and what went wrong is said."""
            show_step()
            try:
                drawn()
                state["wrong"] = ""
                return True
            except Exception as e:
                if state["wrong"] != str(e):
                    log.exception("The page with the arranged screens")
                state["wrong"] = str(e)
                tell(f"This page isn't complete at the moment: {e or type(e).__name__}. It tries again by itself.")
                return True

        def drawn():
            state["found"] = self.wall_pieces()
            told = wall.cards_told(self.cfg["wall"], self.cards_of_vms(), state["found"])
            if told:                            # a card without a monitor yet gets one to begin with
                self.wall_keep(told)
                state["found"] = self.wall_pieces()
            state["groups"] = self.wall_groups(state["place"], about_vm())
            if not state["asked"] and self.wall_cards[0] >= 0:              # only when the page opens. Later it would take the page away from under the person's hand, such as when a VM starts
                state["asked"] = True
                state["placing"] = state["placing"] or bool(wall.unknown(state["found"], self.cfg["wall"].get("left")))
            show_step()
            old = before_view()
            other.set_visible(bool(old) and not state["placing"])
            if old:
                other.set_label(f"Put {name_of(old[1])[0]} back")
            undo.set_visible(isinstance(self.cfg["wall"].get("before"), dict))
            show_cards()
            desk.show(*((numbered(), {m.key: ([m.name, "This computer" if m.mine else m.card or f"a card of {owner(m)}", f"{m.size[0]} x {m.size[1]}"], None) for m in state["found"]}) if state["placing"] else
                        (state["found"], texts())))
            sources = {s for _t, _c, tiles in state["groups"] for s, _n, _x in tiles if isinstance(s, str)}
            if not state["placing"]:            # nothing is fetched for what nobody sees
                self.want_miniatures(sources | set(current().values()))
            desk.carries = None if state["placing"] else frozenset(current())
            # Each screen is there once: one that is on a monitor has left the rows, and it comes back when that monitor is cleared or gets another one
            used = set(current().values())
            rows.show([(title, colour, rest) for title, colour, tiles in state["groups"] if (rest := [t for t in tiles if t[0] not in used])], frozenset(s for s in sources if self.has_miniature(s)))
            paint()
            choices = [(s, name_of(s)[0]) for _t, _c, tiles in state["groups"] for s, _n, _x in tiles if isinstance(s, str)]
            m = of(desk.chosen)
            now = current().get(desk.chosen, wall.HERE)
            if m and m.owner:
                choices[0] = wall.HERE, f"{owner(m)}'s own desktop"
            if now not in dict(choices):        # deleted, or its server doesn't answer. It stays chosen until the person changes it
                choices.append((now, name_of(now)[0]))
            line.set_visible(bool(m))
            pick.set_visible(not state["placing"])
            wanted = m, tuple(choices), now, bool(m and m.owner and m.where), state["placing"], bool(m) and self.is_main(m), bool(m and m.owner and m.number is None) and (self.vm(gpu.URI, m.owner) or {}).get("state")
            if m and wanted != state.get("line"):
                state["line"], state["filling"] = wanted, True
                about.set_text(m.name + ("" if state["placing"] else " shows"))
                pick.remove_all()
                for s, text in choices:
                    pick.append(s, text)
                pick.set_active_id(now)
                state["filling"] = False
                for b in tools.get_children():
                    b.destroy()
                if m.key in self.wall_both.values():
                    tools.pack_start(button("There are two of this kind", lambda: two(m.key)), False, False, 0)
                shows = wall.parsed(now)
                if not state["placing"] and shows and shows[0] == "vm" and shows[1] == gpu.URI and shows[2] != m.owner:
                    tools.pack_start(button("Match its size", lambda uuid=shows[2]: self.match_size(uuid, tuple(m.size), tell),
                                            tip="A screen of another shape has black bars at two sides. This asks the VM for the size of the monitor"), False, False, 0)
                if m.mine:
                    tools.pack_start(button("Display settings", self.wall_settings, tip="This computer's own monitors stand as they do there"), False, False, 0)
                else:
                    if wanted[-1]:              # its VM is there but doesn't tell of this monitor: the way to what is missing
                        tools.pack_start(button(f"Connect {owner(m)}", lambda: self.go(f"share|{gpu.URI}|{m.owner}"), "suggested-action", tip=f"To its page Mouse and keyboard, where {ADD_HELPER} brings the helper")
                                         if wanted[-1] in ("running", "paused") else button(f"Start {owner(m)}", lambda: self.launch(gpu.URI, m.owner), "suggested-action"), False, False, 0)
                    if m.number is not None and m.where is not None and not self.is_main(m):
                        tools.pack_start(button("Make it the main screen", lambda: main(m), tip=f"{owner(m)} then has its taskbar there and opens new windows there"), False, False, 0)
                    if m.number is not None:
                        tools.pack_start(button(f"Place them as {owner(m)} has them", lambda: as_the_vm(m.owner)), False, False, 0)
                    tools.pack_start(button("Take it off the desk", lambda: taken_off(m.key)), False, False, 0)
                    if m.key.startswith("card:"):
                        tools.pack_start(button("Remove it", lambda: removed(m.key)), False, False, 0)
                tools.show_all()
            show.set_label("End (F11)" if self.wall.arranged else "Show")
            names = tuple(sorted(saved())), tuple(title for title, _c, _t in state["groups"]), about_vm()       # the menu with all VMs has to follow, too
            if names != state.get("names"):
                state["names"] = names
                fill_acts(names[0])
                acts.set_visible(not state["placing"])       # show_all() in there shows it in any case
            return True

        def numbered():
            """The monitors with the numbers that number_monitors() puts on them. The number stands alone in the first line, so it can be read however small the drawing is."""
            return [m._replace(name=str(n)) for n, m in enumerate(state["found"], 1)]

        def show_step():
            """Only what belongs to the step is there: where the monitors stand, or what they show."""
            first = state["placing"]
            if state["drawn"] == first:
                return
            state["drawn"] = first
            single.set_label("Take this one off the desk" if first else "Clear this monitor")
            step.set_text("Step 1, the layout: where do your monitors stand? This computer can't know it for those at the graphics cards of VMs. Drag each of them from the right to where it "
                          "really stands on your desk. Then press 2. Screens." if first else
                          "Step 2, the screens: drag a screen from below onto a monitor, or click the screen and then the monitor. Then press Show. F11 ends it.")
            for w, on in ((show, not first), (empty, not first), (numbers, first), (acts, not first), (rows, not first), (adding, first)):
                if w:
                    w.set_visible(on)
            for w, on in ((layout, first), (screens, not first)):
                (w.get_style_context().add_class if on else w.get_style_context().remove_class)("suggested-action")

        def show_cards():
            """In the first step, one line for each card that is there for VMs. It changes by itself when a VM starts or its helper answers."""
            if not state["placing"]:
                return
            cards = self.cards_of_vms()
            said = tuple(zip(cards.items(), self.cards_said(cards, state["found"])))        # one line for each card, in the same order
            if said == state.get("said"):
                return
            state["said"] = said
            for w in adding.get_children():
                w.destroy()
            for (a, (name, uuid)), text in said:
                adding.pack_start(row(button(f"Add a monitor on the {wall.brand(name) or name}", lambda a=a, name=name, uuid=uuid: add_at(a, name, uuid),
                                             tip="One that this computer can't see. Drag it to where it stands"), label(text)), False, False, 0)
            if not said:
                adding.pack_start(label("virtual-virtman found no graphics card that is hidden from this computer or that a VM has."), False, False, 0)
            for w in adding.get_children():     # adding itself is left out of show_all(), so that the page can't bring it back in the second step
                w.show_all()

        def placed_all():
            """On to the second step. Whoever leaves a monitor beside the desk is not asked for it again."""
            self.wall_keep({**self.cfg["wall"], "left": [m.key for m in state["found"] if m.where is None]})
            state["placing"] = False
            tell()
            draw()

        def cleared():
            """The layout from scratch. What the monitors show is another matter and stays, for when they have their places again. The old layout is kept for one step back."""
            kept = self.cfg["wall"]
            before = {k: kept[k] for k in LAYOUT if k in kept}
            self.wall_keep({**{k: v for k, v in kept.items() if k not in LAYOUT}, "before": before})
            self.wall_cards = -100, self.wall_cards[1]          # read the cards anew, too
            desk.chosen = None
            place_again()
            tell("The layout is empty now. Drag each monitor from the right to where it stands.")

        def uncleared():
            kept = self.cfg["wall"]
            self.wall_keep({**{k: v for k, v in kept.items() if k not in LAYOUT and k != "before"}, **kept.get("before", {})})
            tell("The layout is as it was.")
            draw()

        def place_again():
            state["placing"] = True
            tell()
            draw()

        def saved():
            s = self.cfg["wall"].get("saved")
            return s if isinstance(s, dict) else {}

        def fill_acts(names):
            for w in (entry,):                  # this one stays, with what is typed in there
                if w.get_parent():
                    w.get_parent().remove(w)
            for w in acts.get_children():
                w.destroy()
            one = about_vm()
            if one:                             # the VM that the page is about, by its name, because the page has all of them
                name = self.vm(*one)["name"]
                acts.pack_start(row(button(f"Full screen of {name}", lambda: whole(one), tip="Only this VM, on the monitors that it has here. Nothing else shows. F11 ends it.\n"
                                           "RDP connects anew for it, which takes a few seconds. QEMU Screen, SPICE and VNC show one screen, so they use one monitor of this computer"),
                                    button(f"Add a screen to {name}…", lambda: self.add_screen(*one), tip="One more screen for this VM, without a cable")), False, False, 0)
                match = OnOff(f"Arrange {name}'s own desktop the same way until its full screen ends", active=one[1] not in kept_desktops())
                match.get_child().set_line_wrap(True)       # a long name of a VM would otherwise make the page wider than its window, which cuts off everything on the right
                match.connect("toggled", lambda c: matched(c, one[1]))
                acts.pack_start(match, False, False, 0)
            items = [(n, lambda n=n: load(n)) for n in names] + [None] + [(f"Delete {n}", lambda n=n: drop(n)) for n in names]
            mouse = OnOff("The mouse goes from monitor to monitor as they stand here", active=bool(self.cfg["wall"].get("mouse", True)),
                                    tooltip_text="Also onto the monitors at VMs' cards and back, without full screen as well. The keyboard goes with it. Super+Shift+Escape always brings both back")
            mouse.get_child().set_line_wrap(True)       # otherwise this one line makes the page wider than a small window
            mouse.connect("toggled", lambda c: (self.wall_keep({**self.cfg["wall"], "mouse": c.get_active()}), tell(special(desk.chosen))))
            acts.pack_start(mouse, False, False, 0)
            acts.pack_start(row(one_vm(), more(), button("Show the monitors' names", self.name_monitors)), False, False, 0)
            acts.pack_start(row(entry, button("Save", store), menu_button("Saved arrangements", items if names else [("Nothing is saved yet", lambda: None)])), False, False, 0)
            acts.show_all()

        def one_vm():
            """The usual wish needs no dragging: one VM on all of this computer's monitors."""
            items = [(title.split("  (")[0], lambda tiles=tiles: keep(wall.spread_out(state["found"], [s for s, _n, _x in tiles]))) for title, _c, tiles in state["groups"][1:] if str(tiles[0][0]).startswith("vm|")]
            return menu_button("One VM on all", items or [("There is no VM yet", lambda: None)])

        def more():
            """A VM offers only the screens that it has. Here it gets another one."""
            vms = [(v["name"], lambda at=(uri, v["uuid"]): self.add_screen(*at)) for uri in self.hosts for v in core.listed(self.data, uri)]
            return menu_button("Add a screen to a VM", vms or [("There is no VM yet", lambda: None)])

        def kept_desktops():
            """The VMs whose desktop shall stay as it is."""
            kept = self.cfg["wall"].get("keep_desktop")
            return kept if isinstance(kept, list) else []

        def matched(c, uuid):
            self.wall_keep({**self.cfg["wall"], "keep_desktop": [u for u in kept_desktops() if u != uuid] + ([] if c.get_active() else [uuid])})
            self.spread.changed()

        def whole(one):
            """Full screen of this VM alone, on the monitors that it has here. One without any goes where Full screen sends it."""
            if self.wall.arranged:              # it covers these monitors, and would stay in front
                self.wall.end(why="the full screen of one VM")
            if not owners_on({k: s for k, s in current().items() if wall.parsed(s)[1:3] == one}):
                return
            self.cfg["wall"] = {**self.cfg["wall"], "auto": None}      # the person shows it there now, see Spread.assigned()
            newest({one[1]})
            self.go(f"screen|{one[0]}|{one[1]}")
            if self.vm(*one)["state"] != "running":
                self.say(f"{self.vm(*one)['name']} is off. Full screen uses these monitors when it runs")
            elif self.showing_screen() and not self.covers_all() and one[1] not in self.spread.elsewhere and not self.spread.beside(*one):
                self.toggle_fullscreen("the page about its monitors")

        def newest(uuids):
            """The person decided here where these VMs go, so what was picked for them in the arrow beside Full screen before doesn't count any more."""
            for part in ("full_on", "spread"):
                self.cfg[part] = {u: c for u, c in self.cfg[part].items() if u not in uuids or isinstance(c, dict)}     # a dict still waits for wall_adopt()
            self.save()
            view = self.spread.view
            if uuids & {*self.spread.elsewhere, *([spread.uuid_of(view)] if view else ())}:       # a full screen that is on follows at once. Others are left alone, because they would flicker
                self.spread.changed()

        def keep(now, quiet=False, offer=False):
            """Save what the monitors show. What was chosen for monitors that are not there stays, unless all of it is replaced. quiet: virtual-virtman did it, and not the person.
            offer: what bring() put on the main monitor is no choice yet, and this doesn't make it one."""
            of_vms = lambda at: {(k, s) for k, s in at.items() if (wall.parsed(s) or "")[:1] == ("vm",)}
            other = of_vms(now) ^ of_vms(all_kept())
            self.wall_keep({**self.cfg["wall"], "now": now, **({} if quiet or offer else {"auto": None})})
            if other and not quiet:
                newest({wall.parsed(s)[2] for _k, s in other})
            draw()
            tell(special(desk.chosen))
            if self.wall.arranged and not quiet:
                start(again=True)

        def put(source, key, how="a drag"):
            """A screen goes on a monitor. key: None when it was let go beside all of them."""
            if key is None:
                log.info("Arranging: %s was let go beside all monitors", source)
                tell(f"{name_of(source)[0]} was let go beside the monitors, so nothing changed. Let it go on one of them.")
                return
            desk.chosen = key
            m = of(key)
            # In the log, too, because "I put it there" and "nothing was chosen for it" look the same in a Debug report otherwise
            log.info("Arranging: %s (%s) goes on %s, by %s", self.wall.title_of(source), source, f"{m.name} ({m.mine or m.card or 'a card of a VM'}, {key})" if m else key, how)
            # The VM that bring() put on the main monitor by itself goes, unless this is about that VM or that monitor. The person decides now, and nothing may show where nobody wanted it
            offer = self.cfg["wall"].get("auto")
            self.cfg["wall"] = wall.withdrawn(self.cfg["wall"])
            if (what := wall.parsed(source)) and what[0] == "vm":
                self.cfg["wall"] = wall.refused(self.cfg["wall"], *what[1:3])
            elif source == wall.HERE:           # the list below the drawing can clear a monitor, too
                decline(key)
            left = offer if self.cfg["wall"].get("auto") != offer and offer[0] != key and offer[1] != source else None
            if left:
                log.info("Arranging: %s leaves %s again, because it was only put there by itself, and nobody chose it", self.wall.title_of(left[1]), left[0])
            # A screen is on one monitor at a time, so it leaves the one that it was on. That one may be away now, and would bring a second one when it is back
            now = {k: s for k, s in all_kept().items() if k != key and s != source}
            keep(now if source == wall.HERE else {**now, key: source})
            if left and (main_one := of(left[0])):      # it goes out of the drawing before the person's eyes, so say why, and how to have it
                tell(f"{name_of(left[1])[0]} was on {main_one.name} only because you came from its screen, so it isn't there any more. If you want it there too, drag it there. " + note.get_text())

        def before_view():
            """(key, source) of what bring() replaced, or None. Only as long as the VM that replaced it is still there and the old one isn't on another monitor."""
            was, now = self.cfg["wall"].get("swapped"), all_kept()
            good = isinstance(was, list) and len(was) == 3 and all(isinstance(w, str) for w in was)
            return (was[0], was[1]) if good and now.get(was[0]) == was[2] and was[1] not in now.values() else None

        def swapped_back():
            if old := before_view():
                put(old[1], old[0], "the button that puts it back")

        def bring(uri, uuid):
            """The person was looking at this VM. If it has a monitor already, that one is chosen. Otherwise it goes on this computer's main monitor."""
            v, m, source = self.vm(uri, uuid), self.main_monitor(state["found"]), wall.vm_source(uri, uuid)
            offer = self.cfg["wall"].get("auto")
            if isinstance(offer, list) and offer[1:] != [source]:          # the VM of an earlier visit goes, if nobody chose it. What it had replaced is there again
                self.wall_keep(wall.withdrawn(self.cfg["wall"]))
            now = all_kept()
            at = wall.placed_at(current(), uri, uuid)
            about = placement.Now(piece=m, at=at, away=not at and bool(wall.placed_at(now, uri, uuid)), runs=bool(v) and v["state"] in ("running", "paused"))
            does = placement.decide(placement.ARRANGE, about, placement.Wants())[0].does if v or at else placement.NOTHING
            if does == placement.SELECT:
                desk.chosen = at
                draw()
                tell(special(at))
            elif does == placement.NOTHING:
                return
            elif source in (self.cfg["wall"].get("declined") or ()):
                tell(f"{v['name']} isn't on a monitor, because you cleared it from {m.name}. Drag it to a monitor if you want it to show.")
            elif does == placement.TELL_OFF:
                tell(f"{v['name']} is off, so it wasn't put on a monitor. Drag it there if you want it to show as soon as it runs.")
            else:
                old = now.get(m.key)
                log.info("Arranging: %s goes on %s (%s), because its screen was open%s", v["name"], m.name, m.mine, f". Before: {self.wall.title_of(old)}" if old else "")
                desk.chosen = m.key
                self.wall_keep({**self.cfg["wall"], "swapped": [m.key, old, source] if old else None})
                # quiet: while the monitors show the arrangement, it would cover the main monitor at once, with this very page on it
                self.cfg["wall"] = {**self.cfg["wall"], "auto": [m.key, source]}
                keep({**now, m.key: source}, quiet=True)
                tell(f"{v['name']} is on {m.name}, this computer's main monitor, because you were looking at it." + (f" {name_of(old)[0]} was there before." if old else "")
                     + (" It shows there after End and Show." if self.wall.arranged else " It is not shown yet. Press Show."))

        def decline(key):
            """Before a monitor is cleared, or all with None: see wall.declined()."""
            main_one = self.main_monitor(state["found"])
            self.cfg["wall"] = wall.declined(self.cfg["wall"], key, main_one and main_one.key)

        def clear_all():
            log.info("Arranging: all monitors are cleared")
            decline(None)
            keep({})

        def clear_one(key):
            """Only this monitor starts anew, and all others stay as they are: in the second step it shows its own desktop again, and in the first it waits for its place again."""
            m = of(key)
            if not m:
                tell("Click the monitor first that you want to clear.")
            elif state["placing"]:
                if m.mine:
                    tell(f"{m.name} is this computer's own monitor, so it stays where its display settings have it. Drag it to move it.")
                else:
                    log.info("Arranging: %s is taken off the desk", m.name)
                    taken_off(key)
            elif key not in current():
                tell(f"Nothing is chosen for {m.name}, so there is nothing to clear." + (f" It is plugged into a graphics card of {owner(m)}, so {owner(m)}'s own desktop shows there by itself while "
                     f"{owner(m)} runs. To see something else there, drag a screen onto it and press Show." if m.owner else ""))
            else:
                log.info("Arranging: %s (%s) is cleared", m.name, key)
                decline(key)
                keep({k: s for k, s in all_kept().items() if k != key}, offer=True)

        def carried(key, to, out):
            """In the second step, what a monitor shows was dragged off it: onto another monitor, or out of the drawing, which clears it. The monitors themselves only move in the first
            step. Before, a hand that slipped here could move this computer's own monitors in its display settings."""
            m, source = of(key), current().get(key)
            if not m or to == key:
                return
            desk.chosen = key
            if source is None:
                draw()
                tell(f"Nothing was put on {m.name}, so there is nothing to drag away. To move the monitor itself, press 1. Layout.")
            elif to:
                put(source, to, "a drag from another monitor")
            elif out:
                clear_one(key)

        def menu_of(key, e):
            """The menu of one monitor: what this step can do with it. e: the click, or None from the keyboard."""
            m = of(key)
            if not m:
                return
            draw()                              # the line below the drawing is about this monitor now, too
            items = [("Display settings", self.wall_settings) if m.mine else ("Take it off the desk", lambda: clear_one(key))] if state["placing"] else \
                [("Clear this monitor", lambda: clear_one(key)), ("Clear the screens", lambda: clear_all())]
            if not m.mine and m.number is not None and m.where is not None and not self.is_main(m):
                items.append(("Make it the main screen", lambda: main(m)))
            menu = make_menu(items, desk)         # it lives as long as the drawing, or until the next one takes its place
            if state.get("menu"):
                state["menu"].destroy()
            state["menu"] = menu
            if e:
                menu.popup_at_pointer(e)
            else:
                x, y, w, h = desk.places[key]
                at = Gdk.Rectangle()
                at.x, at.y, at.width, at.height = round(x), round(y), round(w), round(h)
                menu.popup_at_rect(desk.get_window(), at, Gdk.Gravity.CENTER, Gdk.Gravity.NORTH_WEST, None)

        def picked(key):
            if rows.taken:                      # the second click of two: this screen, on that monitor
                source, rows.taken = rows.taken, None
                rows.queue_draw()
                put(source, key, "a click on the screen and one on the monitor")
                return
            draw()
            tell(special(key))

        def into(place):
            """Another level of MeshCentral's computers."""
            state["place"] = place
            draw()

        def took(source):
            tell(f"Now click the monitor that shall show {name_of(source)[0]}." if source else special(desk.chosen))

        def placed(key, spot):
            """A VM's monitor got a place on the desk, or None: it waits beside it again."""
            places = {k: s for k, s in (self.cfg["wall"].get("places") if isinstance(self.cfg["wall"].get("places"), dict) else {}).items() if k != key}
            self.wall_keep({**self.cfg["wall"], "places": {**places, **({key: list(spot)} if spot else {})}})
            if spot and (m := of(key)) and m.owner:
                self.desk_welcome(m.owner, True)
            draw()

        def add_at(address, name, uuid):
            self.wall_keep(wall.by_hand(self.cfg["wall"], address, name, uuid))
            draw()

        def removed(key):
            """Away with a monitor that was added by hand."""
            self.wall_keep({**self.cfg["wall"], "hand": {k: h for k, h in self.cfg["wall"].get("hand", {}).items() if k != key}})
            draw()

        def main(m):
            """The VM's taskbar goes to this monitor. The helper counts the monitors of the picture in another order than those of the desk, so wall.itself() has to say which one it is."""
            view = self.panes.get(f"gpuview|{gpu.URI}|{m.owner}")
            stands = view.pane.stands() if view and view.pane and hasattr(view.pane, "stands") else {}
            screen = wall.itself(state["found"], m.owner, self.wall_guests().get(m.owner, ()), stands).get(m.key) if stands else None
            if screen is None:
                self.message("Open the VM's screen once.", f"virtual-virtman changes the main screen through Direct Access, which isn't open for {owner(m)}. Open its page Direct Access, wait for the picture, "
                             "and press this button again.", Gtk.MessageType.INFO)
                return
            view.make_main(self.wall_number(m.owner, screen), screen)

        def two(key):
            """The person has two monitors of this kind, so the one at the VM's card gets an icon of its own."""
            before = self.cfg["wall"].get("two")
            self.wall_keep({**self.cfg["wall"], "two": [*(before if isinstance(before, list) else []), key]})
            tell()
            draw()

        def owners_on(chosen):
            """Before something goes to monitors at VMs' cards: only a running VM can show it there, so offer to start those that are off. False when the person stops here."""
            off = {m.owner for m in state["found"] if m.owner and chosen.get(m.key, wall.HERE) != wall.HERE and (v := self.vm(gpu.URI, m.owner)) and v["state"] in ("shut off", "crashed", "no state")}
            for uuid in off:
                name = self.vm(gpu.URI, uuid)["name"]
                said = self.ask(f"Start {name}?", f"You chose monitors that are plugged into a graphics card of {name}. Only {name} can put a picture on them, and it is off. Once it runs and "
                                "somebody is signed in there, the picture comes by itself.", "Start it", other="Go on without it")
                if not said:
                    return False
                if said != "other":
                    self.launch(gpu.URI, uuid)
            return True

        def taken_off(key):
            """It waits beside the desk again. That was on purpose, so the first step doesn't come back for it."""
            left = self.cfg["wall"].get("left")
            self.wall_keep({**self.cfg["wall"], "left": [*(left if isinstance(left, list) else []), key]})
            placed(key, None)

        def as_the_vm(uuid):
            spots = wall.like_the_vm(state["found"], uuid, self.wall_guests().get(uuid, []))
            for key, spot in spots.items():
                placed(key, spot)

        def own(m, spot):
            """One of this computer's monitors was dragged, so its display settings change. The page shows it as soon as the desktop has done it."""
            desk.chosen = m.key
            draw()
            before = {p.mine: wall.area(p) for p in state["found"] if p.mine}
            if desk_more.NAMES:                 # GNOME would have to be told of those as well, and they go away again
                tell("A VM's monitor belongs to this computer's desktop now. Give it back first, on the page Move Programs. Then this one can be moved.")
                return
            if spot is None:
                tell(f"{m.name} is this computer's only monitor, so there is nothing to move it beside. The VMs' monitors can be moved around it.")
                return
            moved, by = own_monitors.corner({**before, m.mine: (*spot, *m.size)})
            if not own_monitors.together(moved.values()):
                tell("This computer's own monitors must all touch each other, because its desktop goes from one to the next. Move the others first.")
                return
            self.wall_moved = [before, moved, by, False]

            def came(what):
                if what == "asked":
                    tell(f"{m.name} moves in this computer's display settings. The desktop asks whether to keep that. Without an answer it goes back.")
                elif what == "done":
                    tell(f"{m.name} has moved on this computer's desktop, until the next sign-in.")
                else:
                    self.wall_moved = None
                    why = "" if what == "can't" else f" It says: {what}"
                    tell(f"This desktop doesn't let virtual-virtman move {m.name}.{why} Move it in the display settings, and it moves here too.")
            own_monitors.move(before, moved, came)

        def store():
            name = entry.get_text().strip()
            if not name:
                tell("Type a name first, then press Save.")
                entry.grab_focus()
                return
            self.wall_keep({**self.cfg["wall"], "saved": {**saved(), name: wall.shown(self.cfg["wall"], state["found"])}})
            entry.set_text("")
            draw()
            self.say(f"Saved as {name}")

        def load(name):
            got = saved().get(name)
            keep(dict(got) if isinstance(got, dict) else {})
            log.info("Arranging: the saved arrangement %s was chosen", name)
            self.say(f"{name} is chosen now")

        def drop(name):
            self.wall_keep({**self.cfg["wall"], "saved": {n: a for n, a in saved().items() if n != name}})
            draw()

        def start(again=False):
            rows.taken = None                   # a screen that still waited for its monitor would go to the first one that is clicked after the showing
            if not again:
                self.wall.aside.clear()         # Show means all of it, also what was taken off a monitor in the bar there
            if self.wall.arranged and not again:
                self.wall.end(why="the button End")
                draw()
                return
            if not again and not owners_on(wall.shown(self.cfg["wall"], state["found"])):
                return
            # again: the monitors only follow a change, and nobody pressed Show for the VM that bring() put on the main one, so that one isn't covered
            chosen_now = (wall.decided if again else wall.shown)(self.cfg["wall"], state["found"])
            log.info("Arranging: %s", "; ".join(f"{m.name} ({m.mine or m.card or 'a card of a VM'}{'' if m.mine else f', number {m.number}'}) shows {self.wall.title_of(chosen_now[m.key]) if m.key in chosen_now else 'its own desktop'}"
                                                for m in state["found"]))
            windows, loans = wall.plan(state["found"], chosen_now)
            if not windows and not loans:
                self.wall.end(quiet=True, why="nothing is left to show")
                if not again:
                    tell("Nothing is chosen yet, so every monitor stays as it is. Drag a screen onto a monitor first.")
                return
            if not again:                       # what was shown on purpose is a place, also when virtual-virtman had suggested it
                self.cfg["wall"] = {**self.cfg["wall"], "auto": None}
            trouble = self.wall.show(windows, loans)
            tell(" ".join(trouble))
            draw()
            self.show_tab()                     # Set Screens, below the list of VMs, is lit now

        def chosen(c):
            if not state["filling"] and c.get_active_id() and desk.chosen:
                put(c.get_active_id(), desk.chosen, "the list below the drawing")
        pick.connect("changed", chosen)
        entry.connect("activate", lambda *_: store())
        self.on_miniature = paint               # only one such page is there at a time
        p.after_show = [lambda: draw() and tell()]
        vm, self.view_first = self.view_first, None
        if vm:                      # straight to the screens, because that is where the VM is
            state["placing"], state["asked"] = False, True
            p.after_show.append(lambda: bring(*vm))
        if self.show_first:         # set_screens() opened it. The places of the monitors are not asked for first: those without one stay as they are
            self.show_first = state["placing"] = False
            state["asked"] = True
            p.after_show.append(start)
        self.every(0.5, draw)
        return p

    # -- small pictures of the screens, see miniatures.py

    def has_miniature(self, source):
        """Whether there is, or soon will be, a small picture of this."""
        what = wall.parsed(source)
        if what and what[0] == "vm":
            v = self.vm(*what[1:3])
            return bool(v) and v["state"] in ("running", "paused")
        return self.miniature(source) is not None

    def want_miniatures(self, sources):
        """Keep the pictures of these coming. It is called every half second while the page shows them."""
        if not self.minis:
            self.minis = miniatures.Miniatures(lambda: self.on_miniature())
        for what in {w[:3] for s in sources if (w := wall.parsed(s)) and w[0] in ("vm", "mesh")}:
            if what[0] == "mesh":               # only out of a screen that is open, see miniatures.py
                view, now = self.panes.get("|".join(what)), time.monotonic()
                if not view or not view.pane:
                    self.mesh_minis.pop(what, None)
                elif now - self.mesh_minis.get(what, (0, None))[0] >= miniatures.EACH:
                    self.mesh_minis[what] = now, miniatures.of_pixbuf(view.pane.screenshot())
                continue
            uri, uuid = what[1:]
            v, host = self.vm(uri, uuid), self.hosts.get(uri)
            if not host or not v or v["state"] not in ("running", "paused"):
                self.minis.drop(what)
                continue

            def helper(uuid=uuid, mine=uri == gpu.URI and not in_vm.SHOWN_IN):          # a virtual-virtman in a VM has no way to the helpers of others
                try:
                    return self.helper_source(uuid) if mine else None
                except Exception as e:          # libvirt's, when the VM goes off at this moment
                    log.info("No small pictures from the helper: %s", e)
                    return None
            self.minis.want(what, v["name"], helper, lambda host=host, uuid=uuid: host.picture(uuid), uri != gpu.URI)

    def miniature(self, source):
        """The small picture of this, or None."""
        what = wall.parsed(source)
        if not what or what[0] == wall.HERE:
            return None                         # this computer's desktop lets no program look at it without asking the person each time
        if what[0] == "mesh":
            view, screens = self.panes.get("|".join(what[:3])), self.mesh_screens(*what[1:3])
            wanted = None if what[3] == "all" else what[3] or (screens[0][0] if screens else None)
            if len(screens) > 1 and view and view.pane and view.pane.alone != wanted:
                return None                     # the open display shows another one of its monitors
            return self.mesh_minis.get(what[:3], (0, None))[1]
        if not self.minis:
            return None
        order = self.wall_order(what[2]) if self.sends_main(*what[1:3]) else [0]
        screen = order[0] if what[3] is None else what[3]
        return self.minis.of(what[:3], screen, screen == order[0])

    def is_main(self, p):
        """Whether this is the main monitor of the VM that has it, as the helper says."""
        all_of = self.wall_guests().get(p.owner, ()) if p.number is not None else ()
        return len(all_of) > (p.number or 0) and bool(all_of[p.number].main)

    def cards_by_vm(self, uuids):
        """{uuid: [the addresses of the graphics cards that this VM has]}"""
        cards = self.cards_of_vms()
        return {u: [a for a, (_name, uuid) in cards.items() if uuid == u] for u in uuids}

    def cards_of_vms(self):
        """{address: (name of the card, uuid of the VM that has it, or "")} for all graphics cards that are there for VMs.

        A card can come to a VM in several ways, and each of them counts: it is in the VM's saved definition, the running VM has it, or it is ticked in virtual-virtman. One that is hidden from
        this computer counts even when no VM has it at the moment, because it has monitors all the same. Several VMs can take turns with a card: the one that runs with it counts, or else the
        first.

        It never waits. The page asks twice a second and gets what was found last, and a thread looks again every few seconds. Here was the longest standstill of the window: 33 seconds, while a VM
        with a card crashed. Until the first answer there are none, and wall_cards begins with a negative time."""
        at, out = self.wall_cards
        if time.monotonic() - at < 5 or self.wall_cards_asked:
            return out
        host, vms = self.hosts.get(gpu.URI), list(core.listed(self.data, gpu.URI))
        if host and not isinstance(self.data.get(gpu.URI), dict):       # not heard from yet, or it doesn't answer at the moment. That doesn't take the cards from the VMs
            if isinstance(self.data.get(gpu.URI), str) and at < 0:      # it gives no answer, so nobody has to wait for a first one
                self.wall_cards = 0.0, out
            return self.wall_cards[1]

        def work():
            devs, plans = gpu.scan(), self.gpu_plans()
            has = {}                            # {address: [(whether it has the card right now, uuid)]}
            for v in vms if host else ():
                try:
                    mine = {d.addr: False for d in gpu.own_gpus(host.xml(v["uuid"]), devs)}
                except core.libvirt.libvirtError as e:          # it was deleted at this moment
                    log.debug("The definition of a VM: %s", e)
                    mine = {}
                mine.update({a: False for a in (plans.get(v["uuid"]) or {}).get("devices") or () if a in devs and devs[a].is_gpu})
                if v["state"] in ("running", "paused"):
                    try:
                        mine.update({d.addr: True for d in gpu.own_gpus(ET.fromstring(host.dom(v["uuid"]).XMLDesc(0)), devs)})
                    except Exception as e:      # libvirt's, when it is turned off at this moment
                        log.debug("The cards of a VM: %s", e)
                for a, now in mine.items():
                    has.setdefault(a, []).append((now, v["uuid"]))
            found = {a: (devs[a].name, max(who, key=lambda w: w[0])[1]) for a, who in has.items() if a in devs}          # max() takes the first of equal ones
            found.update({a: (d.name, "") for a, d in devs.items() if d.is_gpu and a not in found and d.driver == "vfio-pci"})
            return found

        def got(found):
            self.wall_cards, self.wall_cards_asked = (time.monotonic(), found), False

        def failed(e):                          # what was known before stays, and it is asked again soon
            log.info("The graphics cards for VMs: %s", e)
            got(self.wall_cards[1])
        self.wall_cards_asked = True
        self.bg(work, got, failed=failed)
        return self.wall_cards[1]

    def cards_said(self, cards, found):
        """What virtual-virtman knows about each card's monitors, and what is missing, in one line for each. Without it the person sees only that something isn't there."""
        lines, guests = [], self.wall_guests()
        for a, (name, uuid) in cards.items():
            v = self.vm(gpu.URI, uuid) if uuid else None
            real = [p for p in found if p.number is not None and p.owner == uuid and (wall.brand(p.card) == wall.brand(name) or not wall.brand(p.card))]
            if not v:
                text = "hidden from this computer, and no VM has it. Its monitors can be told once a VM that has it runs."
            elif v["state"] != "running":
                text = f"in {v['name']}, which is not running. Start it, and its monitors are found by themselves."
            elif real:
                text = f"in {v['name']}: {len(real)} monitor{'s' if len(real) > 1 else ''} found."
            elif uuid in guests:
                text = f"in {v['name']}, whose helper answers and says that no monitor of this card is in use. Is one plugged in, and turned on in the VM's display settings?"
            elif not self.wall_addresses.get(uuid, (0, ""))[1]:
                text = f"in {v['name']}, which isn't on the private network. {ADD_HELPER} on its page Mouse and keyboard connects it."
            elif self.lender and self.lender.trouble:
                text = f"in {v['name']}. virtual-virtman can't listen for its helper: {self.lender.trouble}. A second virtual-virtman that is open can be the reason."
            else:
                self.ask_version(uuid)
                have = self.helpers_now.get(uuid)
                old = f" It is {'.'.join(map(str, have)) if have else '2.6.3 or older'}, and this needs {HELPER}." if have is not None and tuple(have) < tuple(map(int, HELPER.split("."))) else ""
                text = f"in {v['name']}, whose helper hasn't told its monitors.{old} " + (f"Press {ADD_HELPER} on its page Mouse and keyboard. That brings the new one." if old else
                    f"It does so when somebody is signed in there. If that is so, press {ADD_HELPER} on its page Mouse and keyboard. That brings the newest helper.")
            lines.append(f"{name} ({a}): {text}")
        if lines != self.wall_said:
            self.wall_said = lines
            log.info("Cards for VMs: %s", " | ".join(lines) or "none")
        return lines

    version_asked = {}                          # {uuid: when its helper was last asked for its version}

    def ask_version(self, uuid):
        """Direct Access works with older helpers than the monitors on this page. So a VM can show its picture everywhere, and nothing says why its monitors are missing here. Ask in the
        background, and not often, because each time takes some seconds. The answer is in the text of the next look."""
        if time.monotonic() - self.version_asked.get(uuid, -100) < 20:
            return
        self.version_asked = {**self.version_asked, uuid: time.monotonic()}

        def told(version):
            if version and version != self.helpers_now.get(uuid):
                log.info("The helper in VM %s is %s. Its monitors need %s", uuid[:8], ".".join(map(str, version)), HELPER)
                self.helpers_now = {**self.helpers_now, uuid: version}
        self.bg(lambda: answers(self.hosts[gpu.URI].dom(uuid)), told, failed=lambda _e: None)

    def card_why(self, owner, key=None):
        """Why nothing can show on a monitor of this VM now, with what the person can do about it. The names of the card and of the VM that has it are in there. key: only about this monitor."""
        found, cards = self.wall_pieces(), self.cards_of_vms()
        said = dict(zip(cards, self.cards_said(cards, found)))
        for p in found:
            if p.owner == owner and p.number is None and p.card and key in (None, p.key):
                lines = [said[a] for a, (name, _u) in cards.items() if wall.brand(name) == wall.brand(p.card)]
                if len(lines) == 1:
                    return f"{p.name} stays as it is. {lines[0]}"
        return ""

    def wall_settings(self):
        if not settings_page():
            self.say("Open the display settings of your desktop to move this computer's own monitors")
