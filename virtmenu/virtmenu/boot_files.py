"""The two folder panes in the Disk step of a new VM: where its new disk goes, or which image it has.

They are the same panes as on the page for converting, see Commander in image_pages.py, so images can be converted, copied or deleted on the way. This file only adds the two buttons that
tell the new VM what was found. Both ways to a new VM have them, the one that installs itself (build_pages.py) and the one with its own installer (vm_pages.py)."""
import os
import shutil

from gi.repository import Gtk

from . import folders, image_layers, virtualbox
from .later import put
from .ui import BETWEEN, Options, button, label, row, slim


def kept_folder(given):
    """The folder that was chosen for the new disk of a VM that is put together again, or "" when that is a storage pool. Its line has to be in the list before the choice can be put back."""
    pool = given.get("pool") or ((given.get("kept") or {}).get("forms") or {}).get("disk", {}).get("pool") or ""
    return pool if pool.startswith("/") else ""


def free_in(folder):
    """How many GiB are free there, or None when the folder is gone."""
    try:
        return shutil.disk_usage(folder).free >> 30
    except OSError:
        return None


def gone(a):
    """Why the new disk can't go into its folder, or "". a: the answers of a new VM."""
    pool = a.get("pool") or ""
    return f"The folder {pool} is not there now. Choose another one for the new disk." if a.get("disk") == "new" and pool.startswith("/") and not os.path.isdir(pool) else ""


def where(a):
    """Where the new disk goes, in words for the end of a line. Nothing for the default storage, where it goes when nobody asks."""
    return f", in {a['pool']}" if a.get("pool") else ""


def closed(a):
    """A path in the folder of the new disk, for App.with_access(): a home folder is closed to the VMs at first. "" for a storage pool, which is open to them."""
    pool = a.get("pool") or ""
    return os.path.join(pool, "disk") if a.get("disk") == "new" and pool.startswith("/") else ""


def look_at(path):
    """What an image says about the system on it: dict(system, bios, hardware), or None when it can't be read, as with the files of a storage pool that belong to the system.

    system: whether a computer could start from it. bios: whether only an older kind of firmware can. hardware: the kind of computer that the system needs, as in the part Firmware."""
    try:
        with image_layers.Disk([dict(file=path)]) as d:
            head = d.read(0, 512)
            system = head[510:512] == b"\x55\xaa"           # both kinds of partition tables have this, and an empty disk hasn't
            kinds = [head[450 + 16 * i] for i in range(4)] if system else []
            name = virtualbox.guess(d)
            # 0xEE stands for the new kind of table, GPT, and 0xEF for a partition that UEFI starts from
            return dict(system=system, bios=system and not {0xee, 0xef} & set(kinds), hardware=virtualbox.system_of(name)[1] if name else "current")
    except Exception:                           # whatever is wrong with it, the person is asked instead
        return None


class BootFiles(Gtk.Box):
    """The panes with their two buttons, as one row of the form of the part Disk."""

    def __init__(self, app, uri, form, use):
        """form: the part Disk, with "disk" (what kind) and "pool" (where a new one goes). use(what, path): called with a file that the person chose. what is "disc" for an installer,
        "vbox" for a machine of VirtualBox, "drive" for a hard drive, "system" for an image whose system is to start, and "disk" for one that a system is to be installed on."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, hexpand=True)
        self.app, self.uri, self.form, self.use = app, uri, form, use
        both, self.work = app.two_panes(uri, height=200)             # lower than on their own page, because the size and the rest of the step stand below
        self.work.open_file = self.use_file     # a double click on a file
        self.work.opens = False                 # and on a disk image: here it is wanted as a whole
        self.work.to.get_style_context().remove_class("suggested-action")       # the main button is another one here
        self.now = label("")
        self.pack_start(self.now, False, False, 0)
        self.pack_start(row(button("New disk in this folder", self.new_here, "suggested-action", tip="The new disk goes into the folder of the highlighted side"),
                            button("Use the marked file", self.use_file, tip="The VM gets the image, the disc or the hard drive that is marked on the highlighted side")), False, False, 0)
        self.pack_start(both, False, False, 0)
        for w in self.work.below():
            self.pack_start(w, False, False, 0)
        slim(self)
        # The new VM stays open while the person is on other pages, where files can come and go. So the folders are read each time this comes into sight, and not before the first time
        self.connect("map", lambda _w: [x.again() for x in self.work.panes])
        form.attach(self, 0, form.n, 2, 1)
        form.rows["files"] = [self]             # so that show_rows() can hide it like any other
        form.n += 1

    def tell(self, a):
        """Say what is chosen now, above the buttons that change it. a: the answers of the new VM."""
        text = f"The VM starts the system on {a['source'] or '…'}." if a.get("method") == "import" else \
            f"The VM uses the image {a['disk_path']}." if a["disk"] == "existing" and a["disk_path"] else "Mark an image below, and press “Use the marked file”." if a["disk"] == "existing" else \
            f"The new disk of {a['size']} GiB goes into {a['pool'] or 'the default storage'}."
        if self.now.get_text() != text:
            self.now.set_text(text)

    def new_here(self):
        """The folder of the side that is on is where the new disk goes."""
        place = self.work.active.place
        if place in (folders.VMS, folders.DRIVES) or folders.box_of(place):
            self.app.message("A new disk can't go there.", "What is shown here can only be read. Choose a folder or a storage pool.", Gtk.MessageType.INFO)
            return
        if place.startswith(folders.POOL):
            pool = place[len(folders.POOL):]
        else:                                   # a folder that is a storage pool already is called by the pool's name, so that there is one line for it and not two
            real = os.path.realpath(place)
            pool = next((n for n, folder, _free in self.app.disk_places() if folder and os.path.realpath(folder) == real), place)
        pool = "" if pool == "default" else pool
        if pool:
            self.offer(pool)
        self.use("new", "")
        put(self.form, "disk", "new")
        put(self.form, "pool", pool)
        self.app.say(f"The new disk goes into {pool or 'the default storage'}")

    def offer(self, folder):
        """Add a folder to the list "Kept in", or a storage pool that was not there yet when the list was made."""
        w, room = self.form.rows["pool"][1], free_in(folder) if folder.startswith("/") else None
        room = "" if room is None else f"{room} GiB free"
        if isinstance(w, Options):
            if folder not in [r[0] for r in w.rows]:
                w.fill([*w.rows, (folder, folder, room, False)])
        elif not w.set_active_id(folder):
            w.append(folder, ", ".join(x for x in (folder, room) if x))

    def use_file(self):
        """Give the VM what is marked. An image can have a system on it, and only the person knows whether that is wanted."""
        i = self.work.item()
        if i is None:
            return
        name = os.path.basename(i.path)
        if i.kind == "folder":
            self.app.message(f"{name} is a folder.", "Open it with a double click and mark a file in it, or let the new disk go there.", Gtk.MessageType.INFO)
        elif i.packed or i.kind == folders.ZIP:
            self.app.message(f"{name} is " + (f"inside of {os.path.basename(folders.box_of(i.path)[0])}." if i.packed else "a .zip file."), "A VM can't use what is packed. Open the .zip with a double click, copy the image to the other side, and mark it there.", Gtk.MessageType.INFO)
        elif i.path.startswith("/dev/") and i.kind not in folders.SPECIAL.values():
            self.use("drive", i.path)
        elif i.kind == "disc":
            self.use("disc", i.path)
        elif i.kind.startswith("VirtualBox"):
            self.use("vbox", i.path)
        elif not i.image:
            self.app.message(f"{name} is no disk image.", "Mark a disk image, or a disc file that ends in .iso.", Gtk.MessageType.INFO)
        else:
            self.app.bg(lambda: look_at(i.path), lambda found: self.gone_now() or self.ask_use(name, i.path, found, i.users), f"Looking at {name}")

    def gone_now(self):
        """Whether the new VM was closed while the image was read."""
        return self.work.panes[0].gone

    def ask_use(self, name, path, found, users=()):
        """users: the names of the VMs that have this image already. Sharing one is allowed, since they can't run at the same time (see disk_use.py), but a new system on it would
        destroy theirs, and this is the last place where that can be said before the installer runs."""
        theirs = f"{' and '.join(users)} {'have' if len(users) > 1 else 'has'} this disk already. The VMs then share it and can't run at the same time, and a new system on it replaces what {'they have' if len(users) > 1 else users[0] + ' has'} there. " if users else ""
        if found and not found["system"]:
            if not theirs or self.app.ask(f"Use {name} anyway?", theirs.strip(), "Use it", danger=True):
                self.use("disk", path)
            return
        said = self.app.ask(f"Start the system on {name}?", theirs + ("There seems to be a system on this image. " if found else "virtual-virtman can't read this image, so it can't see whether a system is on it. ") +
                            "The VM can start that system. Or it can use the image as the disk for a new system: its installer then writes to it, and what is on it now can be lost.",
                            "Start the system on it", other="Install a new system on it")
        if said:
            self.use("disk" if said == "other" else "system", path)
