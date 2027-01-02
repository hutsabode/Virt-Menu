"""This computer among the VMs: its line in both lists, its page with the way to its screen, hardware and settings, and its power buttons.

It gets the same things as a VM as far as they make sense. Its hardware and settings have had pages of their own for long, under Settings, so its page
leads there and nothing is there twice. What a VM has and a real computer cannot have, such as clone and delete, is left out.

Its power buttons reach the real computer. Everything on it stops with it, the VMs and virtual-virtman included, so each says so and asks first."""
import getpass
import json

from gi.repository import GLib

from . import core, desk_pane, gpu, in_vm, reach
from .here import HERE, computer
from .usb_panel import HostUsbPanel
from .ui import Form, Page, button, label, make_menu, open_menu, row

# What systemctl is asked for: (the words on the button, what the question says besides the VMs). Suspend stops nothing for good, but VMs with a
# graphics card of their own often don't get over it, because the card loses its power and its driver in the VM is not told.
POWER = {"suspend": ("Suspend", "It sleeps until somebody wakes it up, and so does everything on it. A VM that has a real graphics card may not work after that until it is "
                     "shut down and started again."),
         "reboot": ("Restart", "Everything that is open on it closes, and virtual-virtman, too. What is not saved is lost."),
         "poweroff": ("Shut down", "Everything that is open on it closes, and virtual-virtman, too. What is not saved is lost. Somebody has to turn it on again by hand.")}


def names(vms):
    """The VMs of a warning in words: "A", "A and B" or "A, B and C"."""
    return " and ".join(x for x in (", ".join(vms[:-1]), *vms[-1:]) if x)


class HerePages:
    """This computer's part of the main window beside its turn in Next VM, which here.Here has."""

    here_usb = None                             # the list of USB devices below this computer's screen, once that was open

    def here_host(self):
        """The connection in whose list this computer stands. Two connections can lead to it, the system's and the person's own, and it is there only once."""
        return gpu.URI if gpu.URI in self.hosts else next((uri for uri, h in self.hosts.items() if h.local), None)

    def here_row(self, uri):
        """Its line for the tree of all VMs, below them, as it also comes after them in Next VM: [(id, text, state)]. It is always on, or nobody would see it."""
        return [(HERE, f"{computer()}  (this computer)", "running")] if uri == self.here_host() else []

    def running_here(self):
        """The names of the VMs that would stop with this computer, on all connections to it."""
        return [v["name"] for uri, h in self.hosts.items() if h.local and isinstance(self.data.get(uri), dict) for v in self.data[uri]["vms"] if v["state"] in ("running", "paused")]

    def here_buttons(self):
        return [button(text + "…", lambda w=what: self.here_power(w)) for what, (text, _why) in POWER.items()]

    def here_links(self):
        """[(text, page)] of what a VM has on its own pages, too. The names are those of the pages."""
        uri = self.here_host()
        return [("Notes", "herenotes"), ("Arrange", "wall"), ("Hardware", f"host|{uri}"), ("Storage", f"pools|{uri}"), *([("Mouse and keyboard", "others"), ("Graphics cards and passthrough", "gpu-status")] if uri == gpu.URI else []),
                ("Networking", f"nets|{uri}"), ("Reach this computer", "reach"), ("Settings of Next VM", "next")]

    def page_here(self):
        """Like the page of a VM: its screen first, then its power, then its hardware and settings."""
        p = Page(computer(), "This is the computer that the VMs run on.")
        p.add_row(row(button("Show its screen", lambda: self.go("desk"), "suggested-action"), button("Go to the desktop", self.to_desktop, tip="virtual-virtman gets out of the way"), *self.here_buttons()))
        p.add_row(label("Its screen shows here like that of a VM. With several monitors it is one that virtual-virtman is not on, or the picture would contain itself again and again.", "dim-label"))
        p.heading("Hardware and settings")
        for text, page in self.here_links():
            p.add_row(row(button(text, lambda at=page: self.go(at))))
        return p

    # -- its screen for other computers

    def page_reach(self):
        """The two ways in which other computers get to this one's own screen, see reach.py. The complete installer sets up the same."""
        now = reach.settings()
        near, login, port = bool(now.get("near")), bool(now.get("vnc")), now.get("port", reach.PORT)
        p = Page("Reach this computer", "Shows this computer's own screen to other computers, with its mouse and keyboard, also while the screen is locked and at the sign-in. "
                 "The picture comes from virtual-virtman's helper, the same one that VMs have. There is no sound and no shared clipboard.")

        def tell(where, up, on, off):
            """Say in the background what really answers, because a setting alone shows nothing."""
            self.bg(up, lambda yes: where.set_text(off if yes is None else on if yes else f"It is turned on, but it does not answer. The reason is in: journalctl -u {reach.SERVICE}"), failed=lambda e: where.set_text(str(e)))
        again = lambda _out: self.go("reach")

        # -- the computers under Connect: one switch and nothing to type
        p.heading("Computers joined under Connect")
        state = p.add_row(label("Looking…"))
        # Only the group libvirt may open the file, and a person who was added a moment ago is not in it before the next login. So the service is asked about and not the door
        tell(state, lambda: reach.running() if near else None, "It is on. On the other computer, click this computer's line in the list of VMs. It needs no login.", "It is off.")
        p.add_row(label("They come through SSH with their key, and nothing opens on the network. Whoever uses one of them can use this computer as if they sat in front of it.", "dim-label"))

        def near_off():
            if not near:
                self.say("It is off already")
            elif self.ask("Turn it off?", "The computers under Connect can't see this screen any more, and those that look at it now lose it at once. They still manage the VMs here.", "Turn off"):
                self.root_steps("Turning it off", [(["reach", "near-off"], None)], again)
        p.add_row(row(button("Start again" if near else "Turn on", lambda: self.root_steps("Showing this computer to the others", [(["reach", "near"], None)], again), "suggested-action"),
                      button("Turn off…", near_off)))

        # -- everybody else: a login
        p.heading("Any other VNC viewer")
        state = p.add_row(label("Looking…"))
        places = ", ".join(f"{a}, port {port}" for a in reach.addresses()) or f"this computer, port {port}"
        tell(state, lambda: reach.answers(port) if login else None, f"It is on, for the name {now.get('name')}. Address for the viewer: {places}. TigerVNC wants both in one, with two colons, such as 192.168.1.20::{port}.",
             "It is off. You need it only for computers and phones without virtual-virtman.")
        f = p.add_row(Form())
        f.entry("name", "Login name", now.get("name") or getpass.getuser(), "Only for this. It does not have to be an account.")
        f.entry("password", "Password", "", "Take another one than that of your account. It is not saved, only what is needed to check it." + (" Type it again for every change." if login else ""), secret=True)
        f.entry("again", "Password again", "", secret=True)
        f.spin("port", "Port", port, 1024, 65535, hint="5900 and the next ones belong to the screens of VMs.")
        f.check("easy", "Also let in viewers that can't check a certificate, such as Remmina", now.get("easy", False) if login else True,
                "Their connection is encrypted as well, but they can't tell whether the right computer answers. What may happen: somebody who controls your network could pretend to be this computer and get the "
                "password. When it is off, only viewers such as TigerVNC and virtual-virtman get in, and they ask about the certificate the first time. GNOME Connections gets in with neither.")
        f.entry("old", "Old VNC password", "", "Leave it empty if you can. Some viewers, such as RealVNC and TightVNC, know no encrypted login of this kind and need this one. What may happen: it has 8 letters at most, and the picture "
                "and everything that is typed cross the network without encryption, so others on that network could read along.", secret=True)

        def save():
            a = f.answers()
            want = {"name": a["name"].strip(), "password": a["password"], "port": a["port"], "old": a["old"], "easy": a["easy"]}
            why = reach.wrong_with(want) or ("The two passwords are not the same." if a["password"] != a["again"] else "")
            if why:
                self.message("This does not work yet.", why)
                return
            self.root_steps("Showing this computer to others", [(["reach", "on"], json.dumps(want).encode())], again)

        def off():
            if not login:
                self.say("It is off already")
            elif self.ask("Turn it off?", "Other viewers can't see this screen any more, and those that look at it now lose it at once. The login is forgotten.", "Turn off"):
                self.root_steps("Turning it off", [(["reach", "login-off"], None)], again)
        p.add_row(row(button("Change" if login else "Turn on", save, "suggested-action"), button("Turn off…", off)))
        p.add_row(label("Whoever has this login can use this computer as if they sat in front of it, and sees everything on its screen. The port opens for home networks only, if a firewall is on.", "dim-label"))
        return p

    @staticmethod
    def shows_here():
        """Whether this computer's screen can show in the window, in place of the information about it. Not on the monitors of a VM, see page_desk(). What else can be in the
        way, such as a missing package or a no to the desktop's question, is said in the place of the picture."""
        return not in_vm.SHOWN_IN

    def page_desk(self):
        """This computer's own screen, as a picture in the window."""
        if in_vm.SHOWN_IN:                      # the desktop's permission is one for the person who sits there
            self.say("This computer's own desktop shows only on its own monitors.")
            return self.page_here()

        def keep(word):
            self.cfg["desk_word"] = word
            self.save()

        def again():
            """Without the word, the desktop asks anew."""
            keep("")
            view.start()
        def make(on_end, mode):
            """The picture. Without one, the reason stands there, and where else to look."""
            return desk_pane.DeskPane(lambda why="": on_end("\n\n".join(filter(None, (why, "The button VM Info shows the information about this computer.")))), mode, self.cfg["desk_word"], keep)
        view = self.show_view("desk", computer(), make, [("Go to the desktop", self.to_desktop)])
        view.pane_items = [None, ("Choose again which monitors virtual-virtman may show…", again)]
        view.dress()
        if self.here_usb is None:               # below it, as below the screen of every VM. There is always a connection, or this computer would not be in the list
            self.here_usb = HostUsbPanel(self, self.here_host())
            self.here_usb.show_all()
            self.here_usb.set_margin_top(4)
            self.here_usb.set_no_show_all(True)
            self.notes.pack_start(self.here_usb, False, True, 0)
        GLib.idle_add(lambda: self.here_usb.look() and False)       # once the page is there. Then again and again, because devices come and go
        self.every(3, self.here_usb.look)
        return None

    def here_menu(self, event=None, widget=None, rect=None):
        """Its right-click menu. rect: where it opens without a mouse."""
        entries = [("Show its screen", lambda: self.go("desk")), ("Go to the desktop", self.to_desktop), *((text, lambda at=page: self.go(at)) for text, page in self.here_links()),
                   *((text + "…", lambda w=what: self.here_power(w)) for what, (text, _why) in POWER.items())]
        m = make_menu(entries, widget)
        open_menu(m, None if rect else event, widget, rect)
        self.open_menu = m
        return m

    def here_power(self, what):
        """Shut the real computer down, restart it or let it sleep. Always asks, also when questions are turned off for VMs: this one closes everything."""
        text, why = POWER[what]
        vms = self.running_here()
        with_it = f"\n\nThese VMs run on it now and {'sleep' if what == 'suspend' else 'stop'} with it: {names(vms)}." if vms else ""
        if self.ask(f"{text} the real computer {computer()}, not a VM?", why + with_it, f"{text} this computer", danger=True):
            self.bg(lambda: core.tool(["systemctl", what]), None, f"Asking this computer: {text.lower()}")
