"""The list of this computer's hard drives, to pick one for a VM: as the disk of a new VM, and as one more disk of a VM that exists. It looks the same in every place."""
import os

from gi.repository import Gtk

from . import host_drives
from .advice import tip
from .distro import HOST
from .ui import button, clear, label, row


class DrivePicker(Gtk.Box):
    """Buttons for the kind of name on top (sda, UUID, by-label, by-id), and below them each drive with its partitions under that name.

    What a line shows first is what is written into the VM. Changing the kind keeps the drive that is chosen and only changes how it is written.
    Nothing is grey, also not the drive that Ubuntu runs from. What that means is said below the list as soon as it is chosen."""

    def __init__(self, app, value="", changed=lambda: None):
        """app: the window, which looks for the drives in the background. value: the path that is chosen already. changed: called after each choice and after each look."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.app, self.changed, self.places, self.looked, self.quiet = app, changed, [], False, False
        self.kind, self.path = "id", ""         # path: what is chosen, as it is written into the VM
        self.kinds, first = {}, None
        top = Gtk.Box()
        top.get_style_context().add_class("linked")
        for k, text in host_drives.KINDS:
            w = self.kinds[k] = Gtk.RadioButton.new_with_label_from_widget(first, text)
            w.set_mode(False)                   # looks like a button that stays pressed
            first = first or w
            w.connect("toggled", lambda w, k=k: w.get_active() and not self.quiet and self.show_kind(k))
            top.pack_start(w, False, False, 0)
        self.pack_start(row(top, button("Look again", self.look, tip="For a drive that was plugged in just now")), False, False, 0)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.said = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.pack_start(self.list, False, False, 0)
        self.choose(value)
        self.look()

    # -- for the form ------------------------------------------------------------

    def get(self):
        return self.path

    def choose(self, path):
        """Choose a drive from the program, for example the one that was kept with a VM that is not built yet."""
        self.path = path or ""
        if self.path:
            self.kind = host_drives.kind_of(self.path)
        self._fill()

    def place(self):
        """The host_drives.Place that is chosen, or None: nothing is, or the drive isn't there."""
        return host_drives.at(self.places, self.path)

    def about(self):
        """The choice in a few words, for the overview of a new VM."""
        p = self.place()
        return f"{p.short}, {p.drive}" if p else os.path.basename(self.path)

    def tips(self, node):
        """The warnings about the choice again, for the page with the warnings of a new VM. node: the page where the drive is chosen."""
        p = self.place()
        return [tip(style, text, node, "Disk") for style, text in host_drives.warnings(p, self.kind) if style != "dim-label"] if p else []

    # -- the list ------------------------------------------------------------------

    def look(self):
        """Find the drives. That asks other programs, so the window doesn't wait for it."""
        def got(places):
            if not self.in_destruction():
                self.places, self.looked = places, True
                self._fill()
                self.changed()

        def failed(e):
            if not self.in_destruction():
                self.looked = True
                self._fill(f"The drives can't be listed: {e}")
        self.app.bg(host_drives.find, got, failed=failed)

    def show_kind(self, kind):
        """Show the drives under another kind of name. The one that is chosen stays chosen, and is written that way from now on."""
        chosen, self.kind = self.place(), kind
        if chosen:
            self.path = host_drives.name_in(chosen, kind)
        self._fill()
        self.changed()

    def _pick(self, place):
        self.path = host_drives.name_in(place, self.kind)
        self._warn()
        self.changed()

    def _fill(self, wrong=""):
        """Build the list anew."""
        self.quiet = True                       # the buttons that are set here are no clicks
        self.kinds[self.kind].set_active(True)
        if self.said.get_parent():              # it is needed again, so it must not go with the old lines
            self.list.remove(self.said)
        clear(self.list)
        self.lines = {}
        chosen, first = self.place(), Gtk.RadioButton()          # the first one isn't shown. It is active while no drive is chosen
        self.none = first
        for p in self.places:
            w = Gtk.RadioButton.new_from_widget(first)
            w.set_mode(False)                   # a frame that is outlined when it is chosen, as in every other list of choices
            w.get_style_context().add_class("choice")
            w.get_accessible().set_name(f"{host_drives.title(p, self.kind)}, {host_drives.facts(p)}")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.add(label(host_drives.title(p, self.kind)))
            box.add(label(host_drives.facts(p), "dim-label"))
            w.add(box)
            w.set_margin_start(0 if p.whole else 28)            # partitions stand below their drive, a little further in
            w.set_active(p is chosen)
            w.connect("toggled", lambda w, p=p: w.get_active() and not self.quiet and self._pick(p))
            self.list.pack_start(w, False, False, 0)
            self.lines[p.path] = w
        self.list.pack_start(self.said, False, False, 0)
        if not self.places:
            self.list.pack_start(label(wrong or (f"{HOST} sees no hard drive." if self.looked else "Looking for the drives…"), "dim-label"), False, False, 0)
        self.quiet = False
        self._warn()
        for w in self.get_children():           # only the parts: the whole can be hidden while another choice of the form is open
            w.show_all()

    def _warn(self):
        """What to know about the chosen drive, right below its line. At the end of a long list nobody would see it."""
        clear(self.said)
        chosen = self.place()
        self.said.set_margin_start(0 if not chosen or chosen.whole else 28)
        rest = [w for w in self.list.get_children() if w is not self.said]
        self.list.reorder_child(self.said, rest.index(self.lines[chosen.path]) + 1 if chosen else len(rest))
        for style, text in host_drives.warnings(chosen, self.kind) if chosen else ():
            self.said.pack_start(label(text, style), False, False, 0)
        if self.path and not chosen and self.looked:
            self.said.pack_start(label(f"{self.path} is not there now. Plug the drive in and press Look again, or choose another one. While it is missing, the VM can't start.", "caution"),
                                 False, False, 0)
        self.said.show_all()
