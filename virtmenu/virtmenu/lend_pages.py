"""Take a monitor from a running VM and show something else on it: that part of the page "On this VM's monitors". How it works is in lend.py.

Nothing happens until the person presses Show for a monitor. What is shown passes through the VM that the monitor belongs to, which is said plainly before
the first time. Then it is the person's choice."""
import os

from gi.repository import GLib, Gtk

from . import distro, gpu, in_vm, lend, wall
from .core import libvirt
from .debug import log
from .names import ADD_HELPER
from .ui import button, label, row

HELPER = "2.7.0"                                # the first helper that can lend monitors
MENU = "menu"                                   # stands for Virt Menu in the list of what can be shown. VMs stand there by their uuid


def named(number, m):
    """How the page calls a monitor. number: from 1, counted from left to right."""
    return f"Monitor {number}:  {m.width} x {m.height}" + (f",  {m.name}" if m.name else "") + (",  the main one" if m.main else "")


def through(lender, shown):
    """What the person should know before another VM's screen goes to a monitor of this VM."""
    return (f"The picture of {shown} then goes into {lender}, and the mouse and keys come back from there. A harmful program in {lender} could see what is on that monitor, "
            f"and click and type in {shown}.\n\nScroll Lock on that monitor, or Give back here, ends it.")


class LendPages:
    """The person's side of lend.py, in the first window only."""
    lender = None                               # lend.Lender, once somebody has opened the page. Before that nothing listens
    lent = {}                                   # (uuid of the VM, monitor from 0): (what is shown, lend.Loan)

    lent_over = {}                              # {(uuid, monitor from 0): why the last loan there ended, "" when it was on purpose}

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
            self.lent, self.lent_over = {}, {}
            self.lender = lend.Lender(gpu.LINK_WAYS[gpu.link_way()] + "1")
            GLib.timeout_add_seconds(1, self.watch_lending)

    def stop_lending(self):
        """This window closes, and every VM gets its monitors back. If it ends in any other way, the VMs notice and take them back themselves."""
        if self.lender:
            loans, lender = [loan for _what, loan in self.lent.values()], self.lender
            self.lender = None
            lender.close()
            for loan in loans:                  # a second Virt Menu may still have something to write down
                loan.over.wait(6)

    def watch_lending(self):
        """A VM that was turned off has no picture any more. Its last one would otherwise stay on the monitor for ever."""
        for what, loan in list(self.lent.values()):
            v = what != MENU and self.vm(gpu.URI, what)
            if v and v["state"] not in ("running", "paused"):
                loan.stop(f"{v['name']} is off.")
        return bool(self.lender)

    def lend_part(self, p, uuid, name, address):
        """Add the monitors of this VM to its page. address: on the private network, or ""."""
        self.start_lending()
        p.heading("Take a whole monitor")
        p.add_row(label(f"Show another VM or Virt Menu on one of {name}'s monitors, in full screen. {name} keeps running underneath, and nothing in it is closed."))
        state = p.add_row(label(""))
        box = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14))
        drawn = [None]

        def look():
            """Follow the VM: its monitors, and what is on them."""
            g, v = self.lender and self.lender.guests.get(address), self.vm(gpu.URI, uuid)
            monitors = list(g.monitors) if g else []
            others = [(o["uuid"], o["name"]) for o in self.data[gpu.URI]["vms"] if o["uuid"] != uuid and o["state"] == "running"]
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
            shown = "Virt Menu" if what == MENU else self.wall.title_of(what) if what.startswith("mesh|") else (self.vm(gpu.URI, what) or {}).get("name", "a VM")
            line = [label(f"✓  It shows {shown}."), button("Give back", loan.stop, "suggested-action")]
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
        choice.append(MENU, "Virt Menu")
        for u, other in others:
            choice.append(u, other)
        choice.set_active(1 if others else 0)
        box.pack_start(row(choice, button("Show", lambda: self.lend_now(uuid, name, n, m, choice.get_active_id()))), False, False, 0)

    def lend_now(self, uuid, name, n, m, what, screen=None, again=False, told=False):
        """Show it on this monitor. what: MENU, a VM's uuid, or a MeshCentral computer as wall.mesh_source() names it. screen: which one of the shown VM's, from 0, or None for its main one. again: it is tried by itself, so what is in the way goes to lent_over without a message. told: the person has read the warning already. Returns the lend.Loan, or None when nothing came of it. The warning comes once for each VM that lends, and once more for Virt Menu, which is a bigger step."""
        far = what.startswith("mesh|")
        v = what != MENU and not far and self.vm(gpu.URI, what)
        if what != MENU and not v and not far:
            return
        shown, fine = v["name"] if v else self.wall.title_of(what) if far else "Virt Menu", self.cfg["lend_ok"].get(uuid, [])
        kind = "vm" if v else "mesh" if far else MENU
        # A VM learns nothing new from its own picture, so there is nothing to warn of
        if kind not in fine and what != uuid and not told:
            from .in_vm_pages import warning
            text = through(name, shown) if v or far else warning(name) + "\n\nScroll Lock on that monitor, or Give back here, ends it."
            if not self.ask(f"Show {shown} on a monitor of {name}?", text, "Show it", danger=True):
                log.info("Lending: %s is not shown on monitor %d of %s, because the question was answered with Cancel", shown, n + 1, name)
                return
            self.cfg["lend_ok"][uuid] = [*fine, kind]
            self.save()
        try:
            source = self.far_source(what) if far else self.menu_source(uuid, n, m) if not v else self.own_source(uuid, n, m, screen) if what == uuid else self.vm_source(what, screen)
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
                    self.say(f"Monitor {n + 1} is {name}'s own again" + (f": {why}" if why else ""))
                return False
            GLib.idle_add(tell)
        loan = guest.lend(n, source, ended, f"Monitor {n + 1} of {name} shows {shown}")
        # The VM has only one mouse pointer. If a move here went on to the screen that is shown, the pointer would jump there, away from the hand
        loan.only_picture = what == uuid
        loan.into = self.in_vm_address(what) if v and v is not True else ""
        if v or far:                            # a Virt Menu that is shown there has these keys itself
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
                return lambda: lend.FromHelper(path, window["mib"] << 20, gpu.link_end(window), screen)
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
            told(f"Virt Menu can't change the size of this screen of {name} from here. {by_hand}")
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
        """A function that starts a Virt Menu of its own for this monitor, in the monitor's size. It ends when the monitor is given back."""
        if not in_vm.there():
            raise RuntimeError(f"This computer still needs a program for it. In a terminal: {distro.how_to_install(in_vm.PACKAGE)}")
        session = in_vm.Session(uuid, self.rooms.look(), self.door_for_second, place=f"{uuid}-{n + 1}", turns=self.turns_for_second)
        return lambda: lend.FromVnc(session.open, (m.width, m.height), session.close)

    def in_vm_address(self, uuid):
        """The VM's address on the private network, or ""."""
        from . import share
        return share.address_in(self.hosts[gpu.URI].dom(uuid).XMLDesc(0))
