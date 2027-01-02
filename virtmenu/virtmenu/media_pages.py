"""A VM's discs, floppies and USB sticks, which can be put in, swapped and taken out while the VM runs: the button Put in a CD, and the parts of the
page Hardware that are about them."""
import glob
import os

from gi.repository import GLib, Gtk

from . import disk_use, media
from .cards import ask_card, choose_path, file_card
from .gpu import HELPER_DISC
from .names import PUT_CD
from .ui import BETWEEN, Table, OnOff, button, label, row

# kind from Host.media(): (what goes into it, icon)
KINDS = {"cdrom": ("disc", "media-optical-symbolic"), "floppy": ("floppy", "media-floppy-symbolic"), "stick": ("stick", "media-removable-symbolic")}


class Rows(Gtk.Box):
    """Rows below each other, filled like a page with add_row(), for a part of a page."""
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN)

    def add_row(self, w):
        self.pack_start(w, False, False, 0)
        return w


def short(path, most=24):
    """The name of a file, cut in the middle when it is long. The end stays, because discs of a set differ there."""
    name = os.path.basename(path)
    return name if len(name) <= most else f"{name[:most // 2 - 1]}…{name[-(most // 2):]}"


DISCS = (".iso", ".img")                        # what counts as a disc image. All files can be shown as well
BRING = 300                                     # the answer of the button that takes an image from this computer, see put_in_cd()


class FarFiles(Gtk.Box):
    """The files of another computer, to choose a disc image from: a field for the folder, and a list of what is in it. GTK's own list of files only knows this computer.
    It has the three things that put_in_cd() needs of GTK's own: get_filename(), set_current_folder() and the choice between disc images and all files."""

    def __init__(self, app, host, chosen):
        """chosen: called after a double click on a file."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.app, self.host, self.chosen, self.folder, self.found = app, host, chosen, "/", ([], [])
        self.where = Gtk.Entry(hexpand=True)
        self.where.connect("activate", lambda _e: self.enter(self.where.get_text().strip()))
        self.all = OnOff("All files")
        self.all.connect("toggled", lambda _b: self.fill())
        self.list = Table(["Name", "Size"], [], on_open=self.opened, height=300)
        self.note = label("", "dim-label")
        top = Gtk.Box(spacing=8)
        top.pack_start(button("Up", lambda: self.enter(os.path.dirname(self.folder)), tip="To the folder above"), False, False, 0)
        top.pack_start(self.where, True, True, 0)
        top.pack_start(button("Open", lambda: self.enter(self.where.get_text().strip()), tip="Shows the folder in the field, or takes the file in it"), False, False, 0)
        top.pack_start(self.all, False, False, 0)
        for w, grow in ((top, False), (self.list, True), (self.note, False)):
            self.pack_start(w, grow, grow, 0)

    def set_current_folder(self, folder):
        """Show a folder. libvirt over there reads it, which can take a moment, so the list stays as it was until the answer is here."""
        self.note.set_text("Reading the folder…")

        def show(found):
            if self.get_parent():               # the person may have closed it meanwhile
                self.folder, self.found = folder, found
                self.where.set_text(folder)
                self.fill()

        def failed(e):
            if self.get_parent():
                self.note.set_text(f"{folder} can't be shown: {e}")
        self.app.bg(lambda: self.host.look_into(folder), show, failed=failed)

    def enter(self, path):
        """What was typed: a folder, or the whole path of a file."""
        if not path.startswith("/"):
            self.note.set_text("Type the whole path, from the first / on.")
        elif path.lower().endswith(DISCS):
            self.where.set_text(path)
            self.chosen()
        else:
            self.set_current_folder(os.path.normpath(path))

    def fill(self):
        """Bring the list in line with the folder and the tick box."""
        every, (folders, files) = self.all.get_active(), self.found
        folders = [n for n in folders if every or not n.startswith(".")]
        shown = [f for f in files if every or f[0].lower().endswith(DISCS)]
        self.list.fill([((f"{n}/", ""), ("folder", n)) for n in folders] + [((n, f"{size / 1e6:,.0f} MB"), ("file", n)) for n, size in shown])
        hidden = len(files) - len(shown)
        text = [f"{hidden} other file{'s are' if hidden > 1 else ' is'} hidden. All files shows them."] if hidden else [] if shown else ["No files are in here."]
        if self.folder.split("/")[1] in ("home", "root"):
            text.append("VMs may not read in home folders unless somebody has allowed it on that computer. A disc from here can be refused.")
        self.note.set_text(" ".join(text))

    def opened(self, what):
        """A double click on a line."""
        if what[0] == "folder":
            self.set_current_folder(os.path.join(self.folder, what[1]))
        else:
            self.chosen()

    def get_filename(self):
        """The chosen file: the marked line, or a path that was typed into the field. A folder counts as nothing."""
        typed, marked = self.where.get_text().strip(), self.list.selected
        if typed != self.folder and typed.startswith("/"):
            return typed
        return os.path.join(self.folder, marked[1]) if marked and marked[0] == "file" else None


class MediaPages:
    """Everything that can be put into a VM and taken out again."""
    def pick_files(self, title, folder=None, several=False):
        """Let the person choose files of this computer. Returns a list, empty after Cancel."""
        found = choose_path(title, self, action=Gtk.FileChooserAction.OPEN, folder=folder, several=several)
        return found if several else [found] if found else []

    def put_in_cd(self, uri, uuid):
        """The button Put in a CD, below every VM's screen. It opens the choice of files at once, also when the VM is off.

        Everything about the CD is in that one window: a disc image, the real CD in this computer's drive, and taking out what is in now. The buttons
        for the last two are only there when they can do something. The VM needs no drive for this, because it gets one when it has none."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        if not v:                               # deleted a moment ago, and the list does not know it yet
            return
        name = v["name"]
        inside = [m for m in h.media(uuid) if m["kind"] == "cdrom" and m["path"]]
        # A VM can only read files of the computer that it runs on. For a VM on another one, the window has the files there, with the same buttons and one more.
        if h.local:
            dlg = files = file_card(f"{PUT_CD}: {name}", self, Gtk.FileChooserAction.OPEN)
        else:
            dlg = ask_card(f"{PUT_CD}: {name}", self)
            files = FarFiles(self, h, lambda: dlg.response(Gtk.ResponseType.OK))
            box = dlg.get_content_area()
            box.pack_start(label(f"This VM runs on {h.label}. These are the files of that computer. An image that is on this computer is copied there first."), False, False, 6)
            box.pack_start(files, True, True, 0)
            box.show_all()
        # Anything from 1 on is free for our own answers, GTK's are below 0.
        for i, m in enumerate(inside):
            dlg.add_button(f"Take out {short(m['path'])}", 100 + i).set_tooltip_text(m["path"])         # the button has the short name only
        real = sorted(glob.glob("/dev/sr[0-9]*")) if h.local else h.cd_drives()
        for i, path in enumerate(real):
            dlg.add_button(f"Use {'this' if h.local else 'that'} computer's CD drive" + (f" {i + 1}" if len(real) > 1 else ""), 200 + i)
        if not h.local:
            dlg.add_button("Choose from this computer…", BRING)
        dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Put it in", Gtk.ResponseType.OK)
        dlg.set_default_response(Gtk.ResponseType.OK)
        for title, patterns in (("Disc images", ("*.[iI][sS][oO]", "*.[iI][mM][gG]")), ("All files", ("*",))) if h.local else ():
            kind = Gtk.FileFilter()
            kind.set_name(title)
            for x in patterns:
                kind.add_pattern(x)
            dlg.add_filter(kind)
        # Where the last disc came from, or where a browser puts downloads.
        for folder in (self.cfg.get("cd_folder"), GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)) if h.local else ():
            if folder and os.path.isdir(folder):
                dlg.set_current_folder(folder)
                break
        if not h.local:                         # each computer has its own last folder. libvirt's is there on all of them
            files.set_current_folder(self.cfg["cd_folders"].get(uri) or os.path.dirname(HELPER_DISC))
        answer, path = dlg.run(), files.get_filename()
        dlg.destroy()
        if 100 <= answer < 200:
            m = inside[answer - 100]
            self.do("Taking out the CD", lambda: h.change_media(uuid, m["target"], ""), lambda _r: self.say(f"{short(m['path'], 60)} is out of {name}"))
            return
        if answer == BRING:
            for path in self.pick_files(f"Disc image for {name}", self.cfg.get("cd_folder"))[:1]:
                self.cfg["cd_folder"] = os.path.dirname(path)
                self.save()
                self.do(f"Copying {short(path)} to {h.label}", lambda: h.put_disc(uuid, h.bring(path, told=self.copied(short(path), h))),
                        lambda _r: self.say(f"{short(path, 60)} is in {name}"))
            return
        if answer >= 200:
            path = real[answer - 200]
        elif answer != Gtk.ResponseType.OK or not path:
            return
        else:
            if h.local:
                self.cfg["cd_folder"] = os.path.dirname(path)
            else:
                self.cfg["cd_folders"][uri] = os.path.dirname(path)
            self.save()
        self.with_access(uri, [path], lambda: self.do("Putting in the CD", lambda: h.put_disc(uuid, path), lambda _r: self.say(
            f"{'The CD' if path in real else short(path, 60)} is in {name}" + (". It is there when you start the VM" if v["state"] == "shut off" else ""))))

    def copied(self, what, h):
        """A function (done, total) for Host.bring(), which says at the bottom of the window how far a copy to another computer is. It is called for every
        piece, off the window's thread, so only a new percentage is passed on."""
        last = [-1]

        def told(done, total):
            now = done * 100 // total if total else 100
            if now != last[0]:
                last[0] = now
                GLib.idle_add(lambda: self.say(f"Copying {what} to {h.label}: {now} %") and False)
        return told

    def stick_adders(self, uri, uuid):
        """Ways to plug in a USB stick that is only a file. They stand on the page Storage of Add Hardware, and work while the VM runs."""
        h, p = self.hosts[uri], Rows()

        def plug(path):
            self.with_access(uri, [path], lambda: self.do("Plugging it in", lambda: h.plug_stick(uuid, path), lambda _r: self.go(f"hardware|{uri}|{uuid}|disks")))

        def existing():
            for path in self.pick_files("Image of a USB stick", media.FOLDER)[:1]:
                plug(path)
        size = Gtk.ComboBoxText()
        for k, text in media.STICK.items():
            size.append(k, text)
        size.set_active_id("512")
        p.add_row(row(button("Plug in a stick from an image…", existing)))
        p.add_row(row(button("Plug in a new, empty stick of", lambda: self.bg(lambda: media.make_stick(media.new_name(media.FOLDER, "stick"), size.get_active_id()), plug, "Making a USB stick")), size))
        p.add_row(label(f"New sticks are files in {media.FOLDER.replace(os.path.expanduser('~'), '~')}. DOS and Windows 3.1 can't read USB sticks, so use floppies there.", "dim-label"))
        return p

    def medium_box(self, uri, uuid, m):
        """What can be done with a floppy, disc or stick of a VM on this computer, besides choosing another one: that is the field above. m: from Host.media()."""
        name = self.vm(uri, uuid)["name"]
        h, on, here, p = self.hosts[uri], self.vm(uri, uuid)["state"] != "shut off", self.current, Rows()
        again = lambda _r=None: self.go(here) if self.current == here else None
        what = KINDS[m["kind"]][0]
        path = m["path"]
        stick = m["kind"] == "stick"
        inside = label("", "dim-label")

        def put(new):
            self.with_access(uri, [new], lambda: self.do(f"Putting in the {what}", lambda: h.change_media(uuid, m["target"], new), again))

        def out():
            if not any(d["what"] == "hard disk" for d in disk_use.disks(h.xml(uuid), h.open())) and not self.ask(
                    "Unplug this VM's only disk?", f"{name} has no other disk, so its system may be on this one. " + (f"{name} is on, and would lose it at once. " if on else "")
                    + "The file stays where it is.", "Unplug it", danger=True):
                return
            self.do(f"Taking {os.path.basename(path)} out of {name}", lambda: h.unplug_stick(uuid, m["target"]), again)

        def copy():
            files = self.pick_files(f"Files to copy onto the {what}", several=True)
            if files:
                self.do("Copying files", lambda: h.while_out(uuid, m, lambda: media.copy_in(path, files)), again)
        acts = []
        if m["kind"] == "floppy":
            acts.append(button("Put in a new, empty one", lambda: self.bg(lambda: media.make_floppy(media.new_name(media.FOLDER, "floppy")), put, "Making a floppy")))
        if path:
            if m["kind"] != "cdrom":
                b = button("Copy files onto it…", copy)
                b.set_tooltip_text("virtual-virtman takes it out, copies the files and puts it back." if on else "")
                acts.append(b)
            if stick:
                b = button("Unplug it", out)
                b.set_tooltip_text(f"Takes {os.path.basename(path)} out {'at once, and ' if on else ''}for every later start. The file stays where it is.")
                acts.append(b)
        p.add_row(row(*acts)) if acts else None
        if not (path and os.path.isfile(path)):
            return p
        if not stick:
            self.set_row(p, path, put)
        if m["kind"] != "cdrom":
            p.add_row(inside)

            def shown(names):
                inside.set_text("" if names is None else "It holds nothing yet." if not names else
                                "It holds " + ", ".join(names[:12]) + (f" and {len(names) - 12} more." if len(names) > 12 else "."))
            self.bg(lambda: media.listing(path), shown, failed=lambda e: None)
        return p

    @staticmethod
    def set_row(p, path, put):
        """The other images in the same folder, so that the next floppy of a set is one click away."""
        all_ = media.set_of(path)
        if len(all_) < 2:
            return
        box = Gtk.ComboBoxText()
        for x in all_:
            box.append(x, os.path.basename(x))
        box.set_active_id(path)
        box.connect("changed", lambda w: w.get_active_id() != path and put(w.get_active_id()))
        i = all_.index(path)
        step = [button(f"Next: {os.path.basename(all_[i + 1])}", lambda: put(all_[i + 1]))] if i + 1 < len(all_) else []
        p.add_row(row(label("From the same folder:"), box, *step))
