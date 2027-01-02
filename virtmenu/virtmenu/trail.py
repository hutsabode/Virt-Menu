"""The back arrow: the screens that were opened, each with its VM, its display and its tab."""
from collections import namedtuple

from gi.repository import Gdk, Gtk

from . import builder
from .here import computer
from .menu import VM_NODES, area_of
from .names import WARNINGS
from .ui import Page

LONGEST = 100
# node: the page. xml: the XML tab of a part was open.
# kind, picked: the display that was shown, and whether the person had chosen it.
# live: whether screens showed and no information, see Menu.live. listing: which computers were in the list, see Menu.show_list().
Place = namedtuple("Place", "node title xml kind picked live listing")


def page_title(widget):
    """The heading of what is shown."""
    if isinstance(widget, Page):
        return widget.title
    for w in widget.get_children() if hasattr(widget, "get_children") else ():
        found = page_title(w)
        if found:
            return found
    return ""


class Trail:
    """A part of the window that remembers the way. Opening the same screen again, for example because something on it changed, is not a step."""
    moving = 0                                  # go() can lead to another page, which is still one step

    before_computer = None                      # the Place that was open when Computer was entered last, for letting its button go

    def start_trail(self):
        self.trail = []

    def place(self):
        """The screen that is open now, or None before the first one."""
        node = self.current
        if not node:
            return None
        kind, *args = node.split("|")
        desk = self.desks.get("|".join(args[:2])) if kind in ("screen", "terminal", "vmrdp") else None
        shown, picked = (desk.kind, desk.picked) if desk else (None, None)
        if kind == "nets" or kind in ("net", "newnet"):     # the network that is chosen in the list
            now = getattr(getattr(self, "network_panel", None), "now", "")
            if now and now != "new" and not now.startswith("edit:"):
                node = f"nets|{args[0]}|{now}"
        return Place(node, self.title_of(node, desk), self.detail_xml, shown, picked, self.live, self.listing)

    def title_of(self, node, desk):
        """The name of a screen for the arrow's text, with the VM's name when it is about one. It takes the words that the person saw there: the
        display's button, the menu entry or the page's title."""
        kind, *args = node.split("|")
        if kind == "vms":
            return "MeshCentral" if self.listing == "mesh" else "All VMs" if self.live else "VM Info"     # as the button that is lit there
        if kind == "ask":
            return "AI"
        if kind == "sharing":                   # its menu entry also says whether it is off, which can be over by the time that the arrow is read
            return "Mouse sharing"
        if kind == "desk":                      # a picture, which has no title that could be read
            return f"{computer()}: its screen"
        if kind == "there" and args[0] in self.hosts:        # the same
            return f"{self.hosts[args[0]].label}: its screen"
        if kind == "warnings":
            return WARNINGS
        if kind == "dos":                       # the same
            return (self.dos_machine(args[0])[0] or {"name": "DOSBox"})["name"]
        v = self.vm(*args[:2]) if kind in VM_NODES else None
        if kind == "facts":
            text = "Details"
        elif kind == "remote" and int(args[0]) < len(self.cfg["remotes"]):      # its live screen has no title that could be read
            r = self.cfg["remotes"][int(args[0])]
            text = f"{r['name'] or r['host']}  ({r['type'].upper()})"
        elif desk:
            text = desk.buttons[desk.kind].get_label() if desk.kind in desk.buttons else "Display"
        else:
            text = self.row_text(node) if kind != "vm" and self.row_text(node) else page_title(self.stack.get_visible_child())
        if not v or v["name"] in text:
            return text or "Back"
        return f"{v['name']}: {text}" if text else v["name"]

    def same_place(self, a, b):
        return a.node == b.node and a.kind == b.kind

    def can_return(self, place):
        return self.still_there(place.node)

    def still_there(self, node):
        """Whether that screen still exists: its VM, or the new VM that was being put together there."""
        kind, *args = node.split("|")
        if kind in VM_NODES:
            return bool(self.vm(*args[:2]))
        if kind == "part" or kind in ("ask", "warnings") and args:
            return args[0] in self.drafts
        if kind == "building":
            return args[0] in self.builds or any(s["uuid"] == args[0] for s in builder.unfinished())
        if kind == "imagejob":
            return args[0] in self.image_jobs
        if kind == "later":
            return any(s["uuid"] == args[0] for s in self.drafts_kept())
        if kind in ("dos", "dosset", "dosconf"):
            return bool(self.dos_machine(args[0])[0])
        if kind in ("newdos", "dosmass"):                    # without DOSBox nothing about it shows any more
            return self.dos_on()
        if kind == "connsteps":                              # only while computers are being connected
            return bool(self.net_term)
        if kind == "connfault":
            return args[0] in self.hosts
        if kind == "there":
            return args[0] in self.hosts
        if kind in ("pool", "poolxml"):
            d = self.data.get(args[0]) if args[0] in self.hosts else None
            return isinstance(d, dict) and any(p["name"] == args[1] for p in d["pools"])
        if kind in ("remote", "remoteset"):
            return int(args[0]) < len(self.cfg["remotes"])
        if kind in ("mesh", "meshnotes", "meshsee", "meshterm", "meshdrives", "meshserver", "meshgroup"):
            return any(s["id"] == args[0] for s in self.cfg.get("mesh", ()))
        return kind not in ("hosterr", "build") and (kind not in ("vms", "nets", "host", "pools", "newpool", "create", "virtualbox", "convert", "files") or args[0] in self.hosts)

    def went_from(self, before, chosen):
        """After a page opened. The same page again, such as after a change, is no step. chosen: the person picked a display."""
        now = self.place()
        self.entered_computer(before)
        if before and (before.node != now.node or chosen and before.kind != now.kind):
            self.trail = [*self.trail, before][-LONGEST:]

    def entered_computer(self, before):
        """After a page opened, on whatever way. When that led into the pages of Computer from outside, remember from where. Within them it stays, however many of them are opened."""
        if before and area_of(before.node) != "pc" and area_of(self.current) == "pc":
            self.before_computer = before

    def leave_computer(self):
        """The button Computer is let go: what was open before comes back as it was, such as a VM's screen with the display that it had. Which page of Computer was open is
        in Menu.last, and the next click on the button leads there. If that VM is gone, the main page comes."""
        if not self.may_leave():
            self.show_tab()                     # the click has let the button go already
            return
        here, to = self.place(), self.before_computer
        self.moving += 1                        # it is one step, which is noted below. return_to() has changed what belongs to this page by the time that go() would do it
        try:
            if to and self.can_return(to):
                self.return_to(to)
            else:
                self.go(self.main_page())
        finally:
            self.moving -= 1
        self.went_from(here, False)             # so the back arrow leads to this page again
        self.show_tab()

    def last_place(self):
        """The screen that the arrow leads to. Forgets those that are gone, or that are open now because the ones between are gone."""
        here = self.place()
        while self.trail and (not self.can_return(self.trail[-1]) or self.same_place(self.trail[-1], here)):
            self.trail.pop()
        return self.trail[-1] if self.trail else None

    def show_arrow(self):
        """The arrow names the screen that it leads to."""
        to = self.last_place()
        there = self.on_main()
        title, on = to.title if to else self.main_title(), bool(to) or not there
        self.back.set_sensitive(on)
        self.leave.set_sensitive(not there)
        self.back_to.set_text(title if on else "")
        self.back.set_tooltip_text(f"Back to {title}" if on else "Back")
        self.back.get_accessible().set_name(self.back.get_tooltip_text())

    def main_title(self):
        """What the arrow calls the main page when no earlier screen is known: the VM whose screen it is, or the list."""
        at = self.vm_of(self.main_page())
        return self.vm(*at)["name"] if at else self.title_of("vms", None)

    def go_back(self):
        """To the screen before this one, as it was. Without one, to the list of all VMs."""
        if not self.may_leave():
            return
        here = self.place()
        while self.last_place():
            to = self.trail.pop()
            self.moving += 1                    # going back is no step forward
            try:
                self.return_to(to)
            finally:
                self.moving -= 1
            if not self.same_place(self.place(), here):
                self.entered_computer(here)
                self.show_tab()
                return
        if not self.on_main():
            self.moving += 1
            try:
                self.go(self.up_from(self.current))
            finally:
                self.moving -= 1
        self.show_tab()

    def close_page(self):
        """The button Close: from any page and any display straight back to the VM that has the cursor: its screen, or with VM Info pressed the information
        about it."""
        if not self.on_main():
            self.go(self.main_page())

    def escape(self):
        """Esc on a page. In a field it first only leaves that, so that what was typed there is not gone with one key. Otherwise it is the back arrow."""
        w = self.get_focus()
        if isinstance(w, (Gtk.Entry, Gtk.TextView)):
            self.set_focus(None)
        elif self.back.get_sensitive():
            self.go_back()
        return True

    typed = False                               # whether something was typed on this page that no button has saved yet

    def note_typing(self, ev):
        """A key was pressed. Remember when it goes into a field of the page. An XML editor and a new VM keep their contents by themselves."""
        w = self.get_focus()
        if isinstance(w, Gtk.Entry) and not isinstance(w, Gtk.SearchEntry) and w.is_ancestor(self.page_slot) and not (self.current or "").startswith("part|"):
            self.typed = self.typed or bool(ev.string and ev.string.isprintable()) or ev.keyval in (Gdk.KEY_BackSpace, Gdk.KEY_Delete)

    def loses_typing(self):
        """Whether leaving the page would lose what was typed. Only a page with a coloured button has something to save. The others use what is typed at once."""
        def waits(w):
            return isinstance(w, Gtk.Button) and w.get_mapped() and w.get_style_context().has_class("suggested-action") or isinstance(w, Gtk.Container) and any(map(waits, w.get_children()))
        return self.typed and (waits(self.page_slot) or waits(self.page_acts))      # Save can be below the page, see Menu.lift_actions()

    def return_to(self, to):
        """Open a remembered screen again with everything that belonged to it. to: the step. The display is chosen before the page opens, so that
        no other one is connected first."""
        self.detail_xml, self.live = to.xml, to.live
        self.show_list(to.listing)
        uri, uuid = (to.node.split("|") + ["", ""])[1:3]
        desk = self.desks.get(f"{uri}|{uuid}") if to.kind else None
        if desk and to.kind != "terminal":
            if to.picked:
                desk.ask_for(to.kind, self.vm(uri, uuid)["state"])
            else:
                desk.pick(None)
        self.go(to.node)
