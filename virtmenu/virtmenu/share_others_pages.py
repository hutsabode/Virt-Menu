"""The page for all screens that share the mouse, also of computers and VMs that run Deskflow, Barrier or Input Leap instead of our helper, and
the page that sets up an empty square of the grid."""
from gi.repository import GLib

from . import __version__, distro, gpu, share, share_foreign
from .debug import log
from .distro import HOST
from .names import ADD_HELPER
from .share_grid import Grid
from .ui import Form, Page, button, label, row

HOW = ("1.  On the other computer or VM, open Deskflow, Barrier or Input Leap and choose Client (\"use another computer's mouse and keyboard\").\n"
       "2.  Type the address from below as the server and start it. Leave TLS (SSL) on if you can. Without TLS it can join too, but what you type there is not encrypted.\n"
       "3.  With TLS, it shows a fingerprint. If it is the one below, trust it.\n"
       "4.  It appears on this page. Click Allow.")

ASK_HINT = ("Ubuntu 26.04 cannot remember your answer to its question, so it asks after every sign-in and every update of virtual-virtman. With this, virtual-virtman takes the mouse from GNOME "
            "directly. It works only in GNOME. Super+Shift+Escape still brings the mouse back.")
TEXT_HINT = "Works with Windows and with KDE, such as Ubuntu Studio. GNOME inside a VM does not let programs do this. A screen gets the text when the mouse goes there."


def firewall_on():
    """Whether Ubuntu's own firewall keeps the port closed. It is off unless somebody turned it on."""
    return "ENABLED=yes" in gpu.read("/etc/ufw/ufw.conf") or distro.firewalld()


def addresses(networks):
    """What to type on the other side: the address in the home network first, then one for each network of VMs."""
    out = [f"{address}  for other computers in your network ({card})" for card, address, _net, ends in networks if not ends]
    return out + [f"{address}  for VMs on {card}" for card, address, _net, ends in networks if ends and card not in ("lo", gpu.LINK_BRIDGE)]


def replaced(vms, key, mac, address, here=()):
    """The entries without encryption that this computer had before: with TLS turned on, or with another address, it comes as a new one. It is the
    same computer when it calls from the same network card, or from the same address if the card was not written down yet. The name alone says
    nothing, because two Windows VMs often have the same, and allowing one must not throw out the other. here: what is connected now."""
    def same(u):
        return vms[u]["mac"] == mac if vms[u].get("mac") else u.removeprefix(share.PLAIN).partition(":")[0] == address
    return [u for u in vms if u != key and u not in here and u.startswith(share.PLAIN) and share.own_name(u) == share.own_name(key) and same(u)]


def cards_in(root):
    """The hardware addresses of a VM's network cards."""
    return {mac.get("address", "").lower() for mac in root.findall("devices/interface/mac")}


def recognise(config, here, owners):
    """Write down which VM on this computer is behind a connection, and call it by the VM's title, which the person knows.
    here: {id: {"mac"}} of what is connected. owners: {hardware address: (uuid, name) of the VM}. Returns whether something changed."""
    before = {u: dict(v) for u, v in config["vms"].items()}
    for u, now in here.items():
        if u not in config["vms"] or not now.get("mac"):
            continue
        entry = config["vms"][u]
        entry["mac"] = now["mac"]
        if now["mac"] in owners:
            entry["vm"] = owners[now["mac"]][0]
        elif owners:                            # it was a VM's card once, and is not any more
            entry.pop("vm", None)
    share.call(config, dict(owners.values()))
    return config["vms"] != before


def square_for(empty, square=""):
    """Which empty square a new computer gets: the one whose page is open, or else the only one that waits for no VM. With several of those nobody can
    know which one is meant, so it is "" then, and the computer gets a free place."""
    open_ones = [i for i, v in empty.items() if not v["for"]]
    return square if square in empty else open_ones[0] if len(open_ones) == 1 and not square else ""


def unplaced(status, config):
    """The addresses on the private network of VMs whose helper is connected, but which have no square. They are here because their screen is open
    in virtual-virtman, for copy and paste. The mouse can never reach them, and nothing would say why."""
    known = {v["address"] for v in config["vms"].values()}
    return sorted(u for u in status.get("vms") or {} if u.startswith(tuple(gpu.LINK_WAYS.values())) and u not in known)
# What the switch for all sharing does, for the page under Settings
SWITCH_HINT = ("Off stops the program that watches the edges of the screen, for VMs and for computers with Deskflow or Barrier. The grid and every VM's setup stay as they are, and "
               "work again when you turn it on. While it is off, copied text goes only to and from the VM whose screen is open here.")


def summary(status, config):
    """What decides how the page looks. When it changes, the page is made again."""
    others = status.get("others") or {}
    return (config["off"], config["others"], config["port"], bool(status), status.get("state"), bool(status.get("home")), tuple(unplaced(status, config)), others.get("trouble"), tuple(sorted((others.get("away") or {}).items())),
            tuple(sorted((w["key"], w["name"], w["address"]) for w in others.get("waiting", ()))),
            tuple(sorted((u, now.get("mac", "")) for u, now in (others.get("here") or {}).items())),
            tuple(sorted((u, v["name"], v.get("vm", ""), u in (status.get("vms") or {})) for u, v in config["vms"].items())))


class ShareOthersPages:
    """The page writes only the settings. The mouse itself is handed over by a program in the background, which notices a change of the settings by
    itself and tells in a status file how it goes. So the mouse stays shared when this window is closed."""
    def grid_rows(self, p, chosen=None):
        """The grid with all screens. What is dragged counts at once."""
        config = share.load()
        p.heading("Where the screens are")
        p.add_row(label("Drag the VMs and computers to where their monitors stand. The pointer goes from each one to the next in its row or column. For more squares, hold one at the edge of the grid. Click one to edit or remove it with the buttons below the grid, or click it with the right mouse button."))
        lost = label("", "caution")

        def look():
            status = share.running()
            grid.show_state(status.get("vms") or {}, status.get("inside"))
            return True

        def tell():
            names = [grid.vms[u]["name"] for u in share.out_of_reach(grid.real())]
            lost.set_text(f"!  The pointer cannot reach {', '.join(names)}. Put it in a row or column with another screen." if names else "")
            lost.set_visible(bool(names))

        def moved(_uuid, _spot):
            now = share.load()
            for u, v in grid.vms.items():
                for kind in ("vms", "empty"):
                    if u in now[kind]:
                        now[kind][u]["spot"] = v["spot"]
            share.save(now)
            tell()

        def later(square):                      # not at once, because the grid still handles the mouse, and the new page removes it
            GLib.idle_add(lambda: self.go(f"square|{square}") and False)

        def new(spot):
            now = share.load()
            square = share.add_empty(now, spot)
            share.save(now)
            later(square)
        grid = Grid(config["vms"] | config["empty"], moved, chosen, new, later, lambda uuid: GLib.idle_add(lambda: self.remove_screen(uuid) and False),
                    lambda uuid: GLib.idle_add(lambda: self.go(f"edit|{uuid}" if uuid else "options") and False))
        p.add_row(grid.frame)
        p.add_row(grid.buttons)
        p.add_row(grid.spare)
        p.add_row(lost)
        lost.set_no_show_all(True)
        tell()
        look()
        self.every(1, look)

    def text_row(self, p, config):
        """The switches for copied text and for Ubuntu's question. The settings are read again at the click, because the grid on the same page may
        have changed them meanwhile."""
        def switch(b, what):
            now = share.load()
            now[what] = b.get_active()
            share.save(now)
        f = p.add_row(Form())
        f.check("text", "Share copied text", config["text"], hint=TEXT_HINT).connect("toggled", switch, "text")
        f.check("unasked", f"Start without {HOST}'s question", config["unasked"], hint=ASK_HINT).connect("toggled", switch, "unasked")
        home = bool(share.running().get("home"))
        p.add_row(row(button("Settings for all screens…", lambda: self.go("options")), button("Let the mouse out again" if home else "Lock the mouse to this computer", self.lock_home)))
        if home:
            p.add_row(label("!  The mouse is locked to this computer now, so it goes to no other screen.", "caution"))

    def page_sharing(self):
        """One switch for everything on the page Share Mouse. It counts at once, as the switches there do."""
        p = Page("Mouse sharing", "Whether this computer's mouse and keyboard go to other screens at all.")
        config, status = share.load(), share.running()
        shown = summary(status, config)
        self.every(1, lambda: summary(share.running(), share.load()) == shown or bool(self.go(self.current)))
        f = p.add_row(Form())
        f.check("on", "Share this computer's mouse and keyboard", not config["off"], hint=SWITCH_HINT).connect("toggled", lambda b: self.turn_sharing(b.get_active()))
        if config["off"]:
            p.add_row(label("Off. The mouse and keyboard stay on this computer, also after the next sign-in."))
        elif not share.wanted(config):
            p.add_row(label("On, but there is nothing to share with yet. Add a VM or computer under Share Mouse."))
        elif status.get("state") == "ready":
            p.add_row(label("✓  On.", "good"))
        else:
            self.state_rows(p, status)
        p.add_row(row(button("Share Mouse…", lambda: self.go("others"), tip="Where the screens stand, and all other settings of this")))
        return p

    def turn_sharing(self, on):
        """The switch was clicked, here or on a page that says that sharing is off."""
        share.turn(on, __version__)
        if on:                                  # one that is still on its way out counts as running, so look again when it is gone
            GLib.timeout_add(1500, lambda: share.keep_running(__version__) and False)
        self.go(self.current)

    def off_rows(self, p):
        """Everything on this page can be set while sharing is off, but none of it has an effect. So say that, and offer the way back."""
        p.add_row(label("!  Mouse sharing is turned off, so the mouse goes to no other screen. What you change here is kept for when it is on again.", "caution"))
        p.add_row(row(button("Turn on mouse sharing", lambda: self.turn_sharing(True), "suggested-action")))

    def lock_home(self):
        """The program in the background turns the lock over when this number changes. It knows how it stands, and the page follows its status."""
        config = share.load()
        config["freed"] += 1
        share.save(config)

    def page_others(self, chosen=None):
        """The grid of all screens on top, then Deskflow and Barrier, which only some people need. chosen: the VM whose page led here. It is marked.

        The page looks at the status once a second and opens again only when something on it changed. Otherwise it would jump back to the top
        while the person reads."""
        config, status = share.load(), share.running()
        others = status.get("others") or {}
        self.recognise_screens()
        config = share.load()
        p = Page("Mouse and keyboard", "One mouse and keyboard for this computer, its VMs, and other computers.")
        shown = summary(status, config)
        self.every(1, lambda: summary(share.running(), share.load()) == shown or bool(self.go(self.current)))
        if config["off"]:
            self.off_rows(p)
        elif share.wanted(config):
            self.state_rows(p, status)
        if config["others"]:                    # whoever asks to join comes first, or nobody would see it below the grid
            self.waiting_rows(p, others)
        if self.fresh and self.fresh == chosen and chosen in config["vms"]:
            p.add_row(label(f"✓  {config['vms'][chosen]['name']} is in the grid now. Drag it to where its monitor stands.", "good"))
        self.unplaced_rows(p, config, status)
        self.twice_rows(p, config, status)
        self.grid_rows(p, chosen)
        self.text_row(p, config)
        p.heading("Deskflow and Barrier")
        p.add_row(label("Computers and VMs without virtual-virtman's helper can join with Deskflow, Barrier or Input Leap on them. virtual-virtman takes the place of the server."))
        if not self.others_ready(p, config, others, "This is off. VMs with virtual-virtman's helper do not need it."):
            return p
        known = {u: v for u, v in config["vms"].items() if u.startswith("other:")}
        for key, v in known.items():
            on = key in (status.get("vms") or {})
            p.add_row(row(label(f"{'✓' if on else '•'}  {v['name']}: " + ("connected" if on else "not connected now") + (", not encrypted" if key.startswith(share.PLAIN) else ""),
                                "good" if on else ""),
                          button("Remove", lambda key=key: self.remove_screen(key))))
        self.how_rows(p)
        p.heading("Settings")
        f = p.add_row(Form())
        f.spin("port", "Port", config["port"], 1024, 65535, hint=f"{share.OTHERS_PORT} is what Deskflow and Barrier use. With another one, type the same port on the other computers.")
        p.add_row(row(button("Change the port", lambda: self.others_port(f["port"])), button("Turn off Deskflow and Barrier", self.others_off)))
        return p

    def card_owners(self, others):
        """{hardware address: (uuid, name)} for the network cards of all VMs here. Read only when a computer with Deskflow or Barrier is there."""
        if not others.get("here") and not others.get("waiting"):
            return {}
        out = {}
        for uuid, name, *_ in self.vm_list(gpu.URI) or ():
            try:
                out.update(dict.fromkeys(cards_in(self.hosts[gpu.URI].xml(uuid)), (uuid, name)))
            except Exception as e:              # libvirt's own kind of error: a VM that was deleted a moment ago
                log.info("Sharing the mouse: no network cards of %s: %s", name, e)
        return out

    def recognise_screens(self):
        """Find out which connections come from our own VMs. The window also does this without the page being open, or a VM that joined twice would
        be crossed twice until somebody looks here."""
        others, config = share.running().get("others") or {}, share.load()
        if recognise(config, others.get("here") or {}, self.card_owners(others)):
            share.save(config)
        return False                            # a timer calls it once

    def helpers(self):
        """The status, or what this window sees itself while the program in the background does not run: then the helpers call here, for copy and
        paste (copying.py)."""
        return share.running() or {"vms": {address: g.size for address, g in self.copying.guests.items() if g.alive()}}

    strangers, looks = None, 0                  # what place_new() saw the last time, and how often it looked for those VMs
    LOOKS = 40                                  # two minutes. Then it is no VM of ours, and libvirt is left alone

    def place_new(self):
        """A VM whose helper answers gets a square in the grid, so that putting the helper in is all that there is to do. It does not matter how the helper
        came into the VM. Those that the person took out stay out. A timer calls this every few seconds, and mostly there is nothing to do."""
        config, status = share.load(), self.helpers()
        strangers = unplaced(status, config), config["out"]
        if self.strangers != strangers:
            self.strangers, self.looks = strangers, 0
        if self.looks >= self.LOOKS:            # looked for already. libvirt need not say it again every time
            return True
        self.looks += 1
        known = self.unplaced_vms(config, status) if strangers[0] else []
        if len(known) == len(strangers[0]):     # all of them are known. Otherwise look again: right after the start, the list of VMs is not there yet
            self.looks = self.LOOKS
        found = [v for v in known if v[0] not in config["out"]]
        for uuid, name, address in found:
            share.place(config, uuid, name, address)
            log.info("Sharing the mouse: %s has the helper, so it is in the grid now", name)
        if found:
            share.save(config)
            share.keep_running(__version__)
            if self.by_disc in [v[0] for v in found]:
                self.fresh = self.to_show = self.by_disc
                self.by_disc = None
                if self.current == f"screen|{gpu.URI}|{self.fresh}" and not share.filled():     # nobody is torn out of anything else
                    self.show_in_grid(self.fresh)
            names = " and ".join(name for _u, name, _a in found)
            self.say(f"{names} came into the grid, but mouse sharing is off. See Settings, Mouse sharing" if config["off"] else
                     f"{names} can use the mouse and keyboard now. See Share Mouse under All VMs")
        return True

    fresh = ""                                  # the VM that Add Deskflow brought into the grid last. The page with the grid says so
    to_show = None                              # the same, as long as the person was not taken to the grid yet
    by_disc = None                              # the VM that got the helper's disc: it comes into the grid when the helper answers

    def helper_added(self, uuid, name):
        """Add Deskflow went through. The VM is in the grid from now on, also while it still has to start for the helper to answer. show_in_grid()
        takes the person there. Not for a VM that has its square already: then the button was pressed to renew the helper."""
        address = self.link_address(uuid)
        config = share.load()
        if address and config["vms"].get(uuid, {}).get("address") != address:
            self.fresh = self.to_show = uuid if uuid not in config["vms"] else None
            share.place(config, uuid, name, address)
            share.save(config)
        share.keep_running(__version__)

    def show_in_grid(self, uuid):
        """Once, after a VM came into the grid: open the grid with the VM marked, so that the person can drag it to where its monitor stands. Returns
        whether it did."""
        if self.to_show != uuid:
            return False
        self.to_show = None
        self.go(f"others|{uuid}")
        return True

    def unplaced_vms(self, config, status):
        """[(uuid, title, address)] of the VMs behind unplaced()."""
        out, wanted = [], unplaced(status, config)
        for uuid, name, *_ in (self.vm_list(gpu.URI) or ()) if wanted else ():
            if uuid not in config["vms"] and (address := self.link_address(uuid)) in wanted:
                out.append((uuid, name, address))
        return out

    def link_address(self, uuid):
        """The VM's address on the private network, or "" when it has none or was deleted a moment ago. A new card counts from the VM's next start, and is
        here already."""
        try:
            return share.address_in(self.hosts[gpu.URI].dom(uuid).XMLDesc(2))       # VIR_DOMAIN_XML_INACTIVE
        except Exception as e:                  # libvirt's own kind of error
            log.info("Sharing the mouse: no address of %s: %s", uuid, e)
            return ""

    links_asked, links_known = set(), {}        # the VMs that are being asked right now, and the last answers, for link_known()

    def link_known(self, uuid):
        """The same as link_address(), for what is asked every few moments on the window's own thread: the last answer, at once, while a new one is fetched in the background. None: none came yet.

        libvirt can be busy for seconds, for example while it changes a CD, and the whole window stood still for that long."""
        if uuid not in self.links_asked:
            self.links_asked.add(uuid)

            def came(address):
                self.links_asked.discard(uuid)
                self.links_known[uuid] = address
            self.bg(lambda: self.link_address(uuid), came, failed=lambda _e: self.links_asked.discard(uuid))
        return self.links_known.get(uuid)

    def unplaced_rows(self, p, config, status):
        """Offer the VMs that the person took out of the grid. All others come in by themselves, see place_new()."""
        for uuid, name, address in self.unplaced_vms(config, status):
            p.add_row(label(f"{name} is connected, but it is not in the grid" + (", because you removed it." if uuid in config["out"] else " yet."), "dim-label"))
            p.add_row(row(button(f"Put {name} in the grid", lambda uuid=uuid, name=name, address=address: self.put_in_grid(uuid, name, address), "suggested-action")))

    def put_in_grid(self, uuid, name, address, square=""):
        """Give a VM a square whose helper is connected already, so nothing has to be set up in the VM. square: the empty one that it was chosen for."""
        config = share.load()
        spot = config["empty"].pop(square)["spot"] if square in config["empty"] else None
        share.place(config, uuid, name, address, spot)
        share.save(config)
        share.keep_running(__version__)
        self.go(f"others|{uuid}")

    def twice_rows(self, p, config, status):
        """A VM that has our helper and runs Deskflow too has two squares. Nothing is wrong with that, but one of them does nothing."""
        for u in sorted(share.doubles(config["vms"], status.get("vms") or {})):
            helper = config["vms"][config["vms"][u]["vm"]]["name"]
            p.add_row(label(f"!  {config['vms'][u]['name']} is the same screen as {helper}. It joined twice: with virtual-virtman's helper and with Deskflow or Barrier. "
                            "The pointer uses the helper and passes over the other square. You can quit Deskflow or Barrier in that VM and remove this square.", "caution"))
            p.add_row(row(button(f"Remove {config['vms'][u]['name']}", lambda u=u: self.remove_screen(u))))

    def how_rows(self, p):
        """What to do on the other computer, with the address and the fingerprint of this one."""
        p.heading("How to connect one")
        p.add_row(label(HOW))
        p.add_row(label("The address to type:\n" + ("\n".join(addresses(share_foreign.networks())) or "This computer has no network address now."), selectable=True))
        try:
            p.add_row(label("Fingerprint of this computer (SHA-256):\n" + share_foreign.in_pairs(share_foreign.own_mark()), selectable=True))
        except (OSError, ValueError, KeyError, TypeError):
            pass                                # the background program makes the certificate, a moment from now

    def page_square(self, square):
        """The setup of an empty square: which VM or computer stands there. The square waits in the grid until that is done, also when this page is
        left, and the VM or computer then takes its place.

        Like the page with the grid, this one opens again when something on it changed, such as a computer that asks to join."""
        config, status = share.load(), share.running()
        others, mine = status.get("others") or {}, config["empty"].get(square)
        p = Page("New computer", "Choose what stands in this square. It keeps its place in the grid.")
        p.add_row(row(button("Back to the grid", lambda: self.go("others")), button("Remove this square", lambda: self.forget_square(square))))
        if not mine:                            # set up or removed in the meantime, for example through the back arrow
            p.add_row(label("This square is not empty any more."))
            return p
        shown = summary(status, config)
        self.every(1, lambda: summary(share.running(), share.load()) == shown or bool(self.go(f"square|{square}")))
        p.heading("A VM on this computer")
        free = [(uuid, name) for uuid, name, *_ in self.vm_list(gpu.URI) or () if uuid not in config["vms"]]
        p.add_row(label("virtual-virtman puts its own helper into the VM. Choose the VM, and its page Mouse and keyboard opens." if free else "All VMs on this computer are in the grid already."))
        for uuid, name in free:
            p.add_row(row(button(name, lambda uuid=uuid, name=name: self.square_vm(square, uuid, name)), *([label("chosen for this square, not set up yet", "caution")] if uuid == mine["for"] else [])))
        p.heading("A computer or VM with Deskflow or Barrier")
        if not self.others_ready(p, config, others, "Another computer joins with the program Deskflow, Barrier or Input Leap on it. virtual-virtman takes the place of the server. This is off now."):
            return p
        if others.get("waiting"):
            p.add_row(label("The one that you allow here takes this square."))
        else:
            p.add_row(label("No new computer asks to join yet. As soon as one does, it appears here."))
        self.waiting_rows(p, others, square)
        self.how_rows(p)
        return p

    def square_vm(self, square, uuid, name):
        """A VM was chosen for an empty square. The square waits under the VM's name until the VM is set up on its own page, which can need a restart
        of the VM. share.place then gives it the spot. A VM can wait in one square only."""
        config = share.load()
        ready = {u: address for u, _name, address in self.unplaced_vms(config, share.running())}
        if uuid in ready:                       # its helper is there and connected, so only the square was missing
            self.put_in_grid(uuid, name, ready[uuid], square)
            return
        if address := self.link_address(uuid):  # it has the card for this already. Its own page then says whether the helper is there as well
            self.put_in_grid(uuid, name, address, square)
            self.go(f"share|{gpu.URI}|{uuid}")
            return
        for i, v in config["empty"].items():
            if i == square:
                v.update({"name": name, "for": uuid})
            elif v["for"] == uuid:
                v.update({"name": share.NEW, "for": ""})
        share.save(config)
        self.go(f"share|{gpu.URI}|{uuid}")

    def forget_square(self, square):
        config = share.load()
        config["empty"].pop(square, None)
        share.save(config)
        self.go("others")

    def state_rows(self, p, status):
        """What stands in the way, if anything: Ubuntu asks for permission before a program may take the mouse, and that can be open, refused or
        broken. Nothing is said when all is well."""
        state = status.get("state")
        if not status:
            p.add_row(label("!  The program in the background does not run yet.", "caution"))
        elif state in ("refused", "broken"):
            p.add_row(label(f"!  {HOST} was told not to share the mouse and keyboard. Click Ask again, turn on the switch in {HOST}'s window and click Share." if state == "refused" else
                            f"✗  {HOST} does not hand over the mouse: " + (status.get("trouble") or "no reason was given"), "caution" if state == "refused" else "bad"))
            p.add_row(row(button("Ask again", self.ask_desktop_again, "suggested-action")))
        elif state == "asking":
            p.add_row(label(f"!  {HOST} asks for your permission now. Turn on the switch in its window, then click Share. To never see it again, turn on Start without {HOST}'s question below.", "caution"))

    def waiting_rows(self, p, others, square=""):
        """Computers that knocked and were not let in yet. The person decides, and the fingerprint shows whether it is really the one that they
        mean. square: the empty square that the allowed one gets."""
        owners, sharing = self.card_owners(others), share.running().get("vms") or {}
        for w in others.get("waiting", ()):
            uuid, vm = owners.get(w.get("mac"), ("", ""))
            if uuid in sharing:                 # letting it in would only give the same screen a second square
                p.add_row(label(f"{vm} asks to join with Deskflow or Barrier, but it is in the grid already through virtual-virtman's helper. You can quit Deskflow or Barrier in that VM.", "dim-label"))
                continue
            w = dict(w, shown=f"{w['name']} (your VM {vm})" if vm and vm != w["name"] else w["name"])
            if w.get("plain"):
                known = any(not u.startswith(share.PLAIN) and share.own_name(u) == w["name"] for u in share.load()["vms"] if u.startswith("other:"))
                p.add_row(label(f"{w['shown']} at {w['address']} would like to join, but TLS is turned off there, so it does not encrypt.\n"
                                "If you allow it, others in your network could read what you type and copy there, passwords too. "
                                "It is safer to turn on TLS in its Deskflow or Barrier." +
                                ("\nA computer with this name encrypted before. Allow it only if you turned TLS off there yourself." if known else ""), "caution"))
                p.add_row(row(button("Allow without encryption", lambda w=w: self.allow_other(w, square, owners))))
                continue
            p.add_row(label(f"{w['shown']} at {w['address']} would like to join." + (f"\nIts fingerprint: {share_foreign.in_pairs(w['mark'])}" if w["mark"] else "\nNot encrypted, but it is a VM on this computer.")))
            p.add_row(row(button("Allow", lambda w=w: self.allow_other(w, square, owners), "suggested-action")))
        if others.get("away"):
            p.add_row(label("Could not join:\n" + "\n".join(f"{address}: {why}" for address, why in others["away"].items()), "caution"))

    def allow_other(self, w, square="", owners=()):
        """w: the one that waits, as the program in the background tells it. owners: card_owners(). Let this computer in from now on. It gets the empty square that waits for it, or the place that it had before under another
        key, or a free one. The person can change that."""
        config, spot, key, name = share.load(), None, w["key"], w["name"]
        for old in replaced(config["vms"], key, w.get("mac"), w["address"], share.running().get("vms") or {}):
            entry = config["vms"].pop(old)      # the name and the settings that the person gave it go along
            spot, name = entry["spot"], entry["name"]
            if old in config["own"]:
                config["own"][key] = config["own"].pop(old)
        if (square or not spot) and (square := square_for(config["empty"], square)):
            spot = config["empty"].pop(square)["spot"]
        share.place(config, key, name, "", spot)
        recognise(config, {key: w}, dict(owners))
        share.save(config)
        share.keep_running(__version__)
        self.go("others")

    def remove_screen(self, uuid):
        """Take a VM, a computer or an empty square out of the grid. It asks first, because a computer then has to be allowed again and a VM has to be
        set up again. An empty square holds nothing that could be lost."""
        config = share.load()
        if uuid in config["empty"]:
            return self.forget_square(uuid)
        if uuid not in config["vms"]:           # gone in the meantime
            return self.go("others")
        name = config["vms"][uuid]["name"]
        text = (f"The mouse and keyboard no longer go to {name}. If its Deskflow or Barrier still runs, it asks to join again on this page. It gets nothing until you allow it."
                if uuid.startswith("other:") else
                f"The mouse and keyboard no longer go to {name}. The VM itself is not deleted. It stays out until you put it in again or click {ADD_HELPER} for it.")
        if not self.ask(f"Remove {name} from the grid?", text, "Remove"):
            return
        share.take_out(uuid, __version__)
        self.go("others")

    def others_ready(self, p, config, others, off):
        """Whether Deskflow and Barrier are let in. While they are not, the page p says so with the words in off and offers to turn it on. When they are,
        it only says what is wrong, if anything is."""
        if not config["others"]:
            p.add_row(label(off))
            p.add_row(row(button("Turn on", self.others_on)))
            return False
        if others.get("trouble"):
            p.add_row(label("✗  " + others["trouble"], "bad"))
        return True

    def others_on(self):
        """Turn it on after the person agreed. This opens a port to the network, unlike everything else here, so it says first what that means. The
        firewall is asked for a hole only when it is on, because that needs the password."""
        port = share.load()["port"]
        text = (f"virtual-virtman then listens on port {port}, so other computers in your network can ask to join. They get nothing until you allow them here. "
                "Encrypted computers are known by their certificate. One without encryption can ask too, and the page says so.\n\n"
                "Quit Deskflow, Barrier or Input Leap on this computer first, because they use the same port.")
        if not self.ask("Let Deskflow and Barrier join?", text, "Turn on"):
            return
        if firewall_on():
            self.root_steps(f"Opening the port in {HOST}'s firewall", [(["share-port", "on", str(port)], None)], lambda _out: self.others_switch(True))
        else:
            self.others_switch(True)

    def others_off(self):
        if firewall_on():
            self.root_steps(f"Closing the port in {HOST}'s firewall", [(["share-port", "off", str(share.load()["port"])], None)], lambda _out: self.others_switch(False))
        else:
            self.others_switch(False)

    def others_port(self, port):
        """Listen on another port, and move the hole in the firewall along."""
        old = share.load()["port"]
        if port == old:
            return

        def save(_out=None):
            config = share.load()
            config["port"] = port
            share.save(config)
            self.go("others")
        if firewall_on():
            self.root_steps(f"Changing the port in {HOST}'s firewall", [(["share-port", "on", str(port)], None), (["share-port", "off", str(old)], None)], save)
        else:
            save()

    def others_switch(self, on):
        """Write the choice down, and see to it that the program in the background runs, in this version."""
        config = share.load()
        config["others"] = on
        share.save(config)
        share.keep_running(__version__)
        self.go(self.current if self.current.startswith("square|") else "others")       # turned on from an empty square: go on there
