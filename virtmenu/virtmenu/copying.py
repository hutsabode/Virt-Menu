"""Copy and paste between this computer and a VM.

SPICE can do this, but only with SPICE's own agent inside the VM, and a new Windows does not have that. virtual-virtman's helper is in the VM
anyway, and has a connection for the mouse and keyboard (helper/share.c) that also takes and gives copied text. So that connection is used
here, whichever display is open. When SPICE's agent is there it does the work, because it can copy pictures as well, and two at once would
only get in each other's way. Remote Desktop has its own way. Other computers over VNC and MeshCentral carry the text themselves, see screen_text.py.

The text goes over when the VM gets the keyboard, and comes back when it loses it. So a VM only gets to see what was copied while someone
works in it, and it cannot change what was copied here at any other time.
"""
import json
import os
import socket
import time
import weakref

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import core, gpu, patient, screen_text, share  # noqa: E402
from .debug import log  # noqa: E402
from .names import ADD_HELPER, HELPER_DISC

KINDS = ("gpu", "qemu", "spice", "vnc")                 # the displays that leave the copying to us


class Copies:
    """Which VM has the keyboard, and what goes over because of that. The window uses it, and so does the program that shares the mouse, because
    the helper calls only one port and whoever has that port has to do the copying."""

    def __init__(self, guest_at, clipboard, texts):
        """guest_at: gives the connection to the VM at an address, or None. texts: what each VM and this computer have both got already."""
        self.guest_at, self.clipboard, self.texts = guest_at, clipboard, texts
        self.front, self.told = "", None        # the address of the VM with the keyboard, and the connection that knows of it
        self.changes, self.left = 0, {}         # how often something was copied here; connection -> that number when its VM lost the keyboard
        if clipboard:
            clipboard.connect("owner-change", self._copied)

    def look(self, address):
        """address: of the VM that has the keyboard now, or "". This is called again and again, also because a helper may connect later."""
        if address != self.front:
            before, self.told, self.front = self.told, None, address
            if before and before.sock:          # what was copied there may be wanted here now
                before.leave(True)
                before.left = time.monotonic()
                self.left[before] = self.changes
        guest = self.guest_at(address) if address else None
        if guest and guest is not self.told and guest.alive():
            self.told = guest
            self.give()

    def give(self):
        """What was copied here goes to the VM that has the keyboard. The desktop answers later, and by then another one may have it."""
        guest = self.told
        if guest and self.clipboard:
            self.clipboard.request_text(lambda _c, text: guest is self.told and self.send(guest, text))

    def send(self, guest, text):
        """Nothing goes over twice: that would replace what was copied in the VM since."""
        if not text:
            getattr(guest, "nothing", lambda: None)()
        elif len(data := text.encode("utf-8", "replace")) <= share.MOST_TEXT and self.texts.get(guest.uuid) != text:
            self.texts[guest.uuid] = text
            guest.text(data)

    def _copied(self, *_):
        """Something was copied on this computer, by whatever program."""
        self.changes += 1
        self.give()

    def take(self, guest, text):
        """A VM sends what was copied there. It is taken only as the answer to our question, and not if something else was copied here meanwhile."""
        asked = self.left.pop(guest, None)
        if asked is None or time.monotonic() - guest.left > share.SILENT:
            return False
        if text and asked == self.changes and self.texts.get(guest.uuid) != text:
            self.texts[guest.uuid] = text
            self.clipboard.set_text(text, -1)
        return True


def note_path():
    """Where the window tells the program that shares the mouse which VM has the keyboard. The folder belongs to this person alone."""
    return share.status_path() + ".front"


class Doorkeeper:
    """The window's side: listens for the helpers, and hands over to the program that shares the mouse while that runs."""

    def __init__(self, app):
        self.app, self.guests, self.doors, self.known = app, {}, {}, {}
        self.turn, self.shared, self.said = 0, False, ""
        self.carriers = {}                      # an open display -> what carries its text, see screen_text()
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD) if Gdk.Display.get_default() else None
        self.copies = Copies(self.guests.get, clipboard, {})
        # The same for screens that carry the text themselves. Those are their own address
        self.direct = Copies(lambda screen: screen, clipboard, weakref.WeakKeyDictionary())
        self.timer = GLib.timeout_add(250, patient.keep_on(self.tick))
        app.connect("notify::is-active", lambda *_: self.look())        # at once: the person may paste in the next moment

    # -- what is on the screen

    def address(self, uuid):
        """The VM's address on the private network, or "". It is asked for once a minute, since it hardly ever changes."""
        when, address = self.known.get(uuid, (0, ""))
        if not when or time.monotonic() - when > (60 if address else 10):
            try:
                address = share.address_in(self.app.hosts[gpu.URI].dom(uuid).XMLDesc(0))
            except (core.libvirt.libvirtError, patient.Busy, KeyError):
                pass                            # the one from before is still the best guess
            self.known[uuid] = time.monotonic(), address
        return address

    def shown(self):
        """The address of the VM whose screen is open and that needs us for copying, or ""."""
        view = self.app.visible_view()
        desk, pane = getattr(view, "desk", None), getattr(view, "pane", None)
        if not desk or not pane or desk.uri != gpu.URI or view.node.split("view|")[0] not in KINDS or spice_agent(pane):
            return ""
        return self.address(desk.uuid)

    def look(self):
        """Has a VM the keyboard now? The keys go to it if this window is in front and the cursor is in the VM's screen."""
        self.look_direct()
        address = self.shown()
        front = address if address and self.app.is_active() and self.app.typing_in_vm() else ""
        if self.shared:
            self.tell(front)
        else:
            self.copies.look(front)
        return address

    @staticmethod
    def pane_in_use():
        """The display that has the keyboard now, in whichever of the program's windows it is, also one on another monitor. None when it is somewhere else."""
        w = next((top.get_focus() for top in Gtk.Window.list_toplevels() if top.is_active()), None)
        while w and not hasattr(w, "carrier"):
            w = w.get_parent()
        return w

    def screen_text(self, pane):
        """What carries copied text for this display by itself, or None. A VM's own display leaves that to the helper."""
        if not pane or pane.ended:
            return None
        if pane not in self.carriers:
            self.carriers[pane] = pane.carrier(self.came_from, self.app.say)
        return self.carriers[pane]

    def came_from(self, screen, text, only_note=False):
        """A screen gives what was copied there. only_note: it was there before, so it is not new."""
        if only_note:
            self.direct.texts[screen] = text
        else:
            self.direct.take(screen, text)

    def look_direct(self):
        """The same as look() for screens that carry the text themselves."""
        for screen in [s for s in self.direct.left if not s.alive()]:
            del self.direct.left[screen]        # it closed before it answered
        for pane in [p for p in self.carriers if p.ended]:
            del self.carriers[pane]
        self.direct.look(self.screen_text(self.pane_in_use()) or "")

    # -- the connections

    def tick(self):
        """Four times a second. Sharing may start or stop at any time, and only one program can have the door."""
        self.turn += 1
        if self.turn % 4 == 1:
            shared = bool(share.running())
            if shared != self.shared:
                self.shared = shared
                self.copies.look("")
                self.shut()
        address = self.look()
        if self.shared:
            return True
        if address:
            self.open(address.rpartition(".")[0] + ".1")
        if self.turn % 2:
            for guest in list(self.guests.values()):
                guest.beat()                    # a helper that hears nothing believes that we hang
        return True

    def open(self, host):
        if host in self.doors:
            return
        try:
            door = socket.create_server((host, share.PORT), backlog=4)
        except OSError as e:                    # the private network starts with the first VM
            if str(e) != self.said:
                self.said = str(e)
                log.info("Copy and paste: no connection at %s yet: %s", host, e)
            return
        door.setblocking(False)
        self.doors[host] = door, GLib.io_add_watch(door.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, self._called, door)

    def _called(self, _fd, _condition, door):
        """A helper calls. Every VM on the private network may, also one whose screen is not open: sent away, it would call again each second.
        It gets nothing and can say nothing until its VM has the keyboard."""
        from .share_agent import Guest
        try:
            sock, peer = door.accept()
        except OSError:
            return True
        if peer[0] in self.guests:
            self.guests[peer[0]].close("it called again")
        self.guests[peer[0]] = Guest(self, peer[0], sock)
        return True

    def tell(self, front):
        """The program that shares the mouse does the copying. It hears this again each time, because it may have started a moment ago."""
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK) as s:
                s.sendto(json.dumps({"front": front, "shown": self.shown()}).encode(), note_path())
        except OSError:
            pass                                # it is just starting or ending

    def shut(self):
        """Close all connections and doors. The helpers then call whoever opens the next one."""
        for guest in list(self.guests.values()):
            guest.close("virtual-virtman lets go")
        for door, source in self.doors.values():
            GLib.source_remove(source)
            door.close()
        self.doors.clear()

    def close(self):
        """The window closes."""
        if self.shared:
            self.tell("")
        GLib.source_remove(self.timer)
        self.shut()

    # -- what a Guest wants of the one it belongs to

    def name(self, address):
        return f"the VM at {address}"

    def changed(self):
        pass

    def lost(self, guest):
        if self.guests.get(guest.uuid) is guest:
            del self.guests[guest.uuid]
        self.copies.left.pop(guest, None)

    def text_from(self, guest, text):
        self.copies.take(guest, text)

    # -- what the person can ask

    def receives(self, view):
        """Whether something in the VM takes copied text now. If not, typist.py types it. Nothing has to be set up or turned off after an
        installation, because this is asked anew at each Ctrl+V."""
        if spice_agent(view.pane):
            return True
        if view.desk.uri != gpu.URI:            # the helper reaches only the computer that its VM runs on
            return False
        address = self.address(view.desk.uuid)
        if self.shared:                         # the program that shares the mouse has the connections, and notes which helpers answer
            there = share.running().get("vms", {})
            return view.desk.uuid in there or bool(address) and address in there
        guest = self.guests.get(address) if address else None
        return bool(guest and guest.alive())

    def state(self, view):
        """Whether copy and paste works in this display, in words."""
        kind, pane = view.node.split("view|")[0], view.pane
        if kind == "rdp" or getattr(pane, "copies_itself", False):
            return ("Remote Desktop does it by itself, in both directions. If nothing comes over, the other side has it turned off: in Windows, look for “Do not allow Clipboard redirection” in "
                    "its policies, and restart the program rdpclip there.")
        if spice_agent(view.pane):
            return "It works, for text and pictures. SPICE's agent in the VM does it."
        if not view.desk or kind not in KINDS:
            self.screen_text(pane)              # so that it is known what kind this is, also before the first click into it
            return self.state_there(pane)
        uri, uuid = view.desk.uri, view.desk.uuid
        # The same sentence for every VM in which nothing takes the text yet, because then the same thing helps everywhere. See typist.py.
        typed = ("Until then, Ctrl+V in the VM's screen types the copied text as key presses. That also works in Windows Setup, an installer and at a sign-in.\n\n")
        agent = (f"Or install SPICE's agent in the VM. Windows and Ubuntu: press {HELPER_DISC} below the screen, which installs it, too.")
        agent = typed + agent
        if uri != gpu.URI:
            return "It does not work yet. This VM is on another computer, and there it needs SPICE's agent in the VM.\n\n" + agent
        address = self.address(uuid)
        if not address:
            return f"It does not work yet. The VM has no private network card, which virtual-virtman's helper needs for this. Press {ADD_HELPER} below the screen.\n\n" + agent
        guest = self.guests.get(address)
        if self.shared or guest and guest.alive():
            return ("It works, for text. virtual-virtman's helper in the VM does it: copy here, click into the VM's screen, and paste there. The other way "
                    "round, copy in the VM and click outside its screen.\n\nA Linux VM with GNOME does not let the helper do this. It needs "
                    "SPICE's agent: sudo apt install spice-vdagent")
        return (f"It does not work yet. virtual-virtman's helper in the VM does not answer. The VM may still be starting. If it is up, press {ADD_HELPER} "
                "below the screen.\n\n" + agent)


    def state_there(self, pane):
        """The same for another computer, which has no helper of ours for this."""
        how = "Copy here, click into the screen, and paste there. The other way round, copy there and click outside the screen."
        from . import displays                  # not for the program that shares the mouse, which uses this file without any display
        carrier = self.carriers.get(pane)
        if isinstance(carrier, screen_text.Mesh):
            trouble = f"The last text did not go over: {carrier.trouble}\n\n" if carrier.trouble else ""
            return (f"{trouble}MeshCentral's agent there does it, for text. {how}\n\nA Linux computer needs a program for that: sudo apt install xclip, or with a Wayland desktop: sudo apt install wl-clipboard\n\n"
                    "Where it doesn't work, such as at a sign-in, choose “Type the copied text” under More.")
        if isinstance(pane, displays.VncPane) and pane.takes_text:
            return (f"The VNC server there does it, for text, if it has that turned on. {how}\n\nMost VNC servers know only the letters of western Europe this way. Others become question marks or similar "
                    "ones. “Type the copied text” under More works without the server's help.")
        if isinstance(pane, displays.VncPane):
            return ("It does not work over this connection, because virtual-virtman's program there works outside of the desktop and can't reach its copied text. “Type the copied text” under More types it "
                    "as key presses. To copy in both directions, open the computer over Remote Desktop, MeshCentral or a VNC server of its desktop.")
        if isinstance(pane, displays.RealRdpPane):
            return ("It does not work over this connection. Choose VNC for this screen: there, “Type the copied text” under More types it as key presses. To copy in both directions, open the computer over "
                    "its own Remote Desktop or MeshCentral.")
        return "It does not work yet. SPICE needs its agent there: install spice-vdagent on Linux, or the SPICE guest tools on Windows."


def spice_agent(pane):
    """Whether SPICE's agent answers in the VM. A display beside SPICE has a session of its own for the sound, which copies as well."""
    session = getattr(pane, "session", None)
    try:
        return bool(session) and any(c.get_property("agent-connected") for c in session.get_channels() if type(c).__name__ == "MainChannel")
    except TypeError:                           # the session ends just now
        return False


def listen(heard):
    """For the program that shares the mouse: hear from the window which VM has the keyboard. heard(front, shown) gets two addresses, or "".
    Returns the socket."""
    path = note_path()
    try:
        os.unlink(path)                         # from the last time
    except OSError:
        pass
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM | socket.SOCK_NONBLOCK)
    s.bind(path)

    def came(*_):
        try:
            data = json.loads(s.recv(500))
            front, shown = str(data["front"]), str(data["shown"])
        except (OSError, ValueError, KeyError, TypeError):
            return True
        if all(not a or a.startswith("10.213.") for a in (front, shown)):
            heard(front, shown)
        return True
    GLib.io_add_watch(s.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN, came)
    return s
