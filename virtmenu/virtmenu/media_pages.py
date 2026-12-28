"""A VM's discs, floppies and USB sticks, which can be put in, swapped and taken out while the VM runs: the button Put in a CD, and the parts of the
page Details, Disks that are about them."""
import glob
import os

from gi.repository import GLib, Gtk

from . import disk_use, media
from .cards import ask_card, choose_path, file_card
from .names import PUT_CD
from .ui import button, label, row

# kind from Host.media(): (what goes into it, icon)
KINDS = {"cdrom": ("disc", "media-optical-symbolic"), "floppy": ("floppy", "media-floppy-symbolic"), "stick": ("stick", "media-removable-symbolic")}


class Rows(Gtk.Box):
    """Rows below each other, filled like a page with add_row(), for a part of a page."""
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)

    def add_row(self, w):
        self.pack_start(w, False, False, 0)
        return w


def short(path, most=24):
    """The name of a file, cut in the middle when it is long. The end stays, because discs of a set differ there."""
    name = os.path.basename(path)
    return name if len(name) <= most else f"{name[:most // 2 - 1]}…{name[-(most // 2):]}"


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
        # The files of another computer can't be shown here, so for a VM there the window has a field to type into, with the same buttons.
        if h.local:
            dlg, typed = file_card(f"{PUT_CD}: {name}", self, Gtk.FileChooserAction.OPEN), None
        else:
            dlg, typed = ask_card(f"{PUT_CD}: {name}", self), Gtk.Entry(width_chars=50, activates_default=True, margin=12)
            box = dlg.get_content_area()
            box.pack_start(label("This VM is on another computer. Type where the disc image is there, for example /var/lib/libvirt/images/disc.iso", margin=12), False, False, 0)
            box.pack_start(typed, False, False, 0)
            box.show_all()
        # Anything from 1 on is free for our own answers, GTK's are below 0.
        for i, m in enumerate(inside):
            dlg.add_button(f"Take out {short(m['path'])}", 100 + i)
        real = sorted(glob.glob("/dev/sr[0-9]*")) if h.local else []
        for i, path in enumerate(real):
            dlg.add_button("Use this computer's CD drive" + (f" {i + 1}" if len(real) > 1 else ""), 200 + i)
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
        answer, path = dlg.run(), typed.get_text().strip() if typed else dlg.get_filename()
        dlg.destroy()
        if 100 <= answer < 200:
            m = inside[answer - 100]
            self.do("Taking out the CD", lambda: h.change_media(uuid, m["target"], ""), lambda _r: self.say(f"{short(m['path'], 60)} is out of {name}"))
            return
        if answer >= 200:
            path = real[answer - 200]
        elif answer != Gtk.ResponseType.OK or not path:
            return
        elif h.local:
            self.cfg["cd_folder"] = os.path.dirname(path)
            self.save()
        self.with_access(uri, [path], lambda: self.do("Putting in the CD", lambda: h.put_disc(uuid, path), lambda _r: self.say(
            f"{'The CD' if path in real else short(path, 60)} is in {name}" + (". It is there when you start the VM" if v["state"] == "shut off" else ""))))

    def disc_adders(self, p, uri, uuid):
        """The end of the page Details, Disks: ways to add sticks and drives. Discs, floppies and sticks can change while the VM runs. A new drive
        cannot, so those buttons wait until it is off."""
        h, on, here = self.hosts[uri], self.vm(uri, uuid)["state"] != "shut off", self.current
        found = h.media(uuid)
        again = lambda _r=None: self.go(here) if self.current == here else None

        def plug(path):
            self.with_access(uri, [path], lambda: self.do("Plugging it in", lambda: h.plug_stick(uuid, path), again))

        def existing():
            for path in self.pick_files("Image of a USB stick", media.FOLDER)[:1]:
                plug(path)
        p.heading("Add drives, floppies and USB sticks")
        add = [button("Plug in a stick from an image…", existing)] if h.local else []
        if h.local:
            size = Gtk.ComboBoxText()
            for k, text in media.STICK.items():
                size.append(k, text)
            size.set_active_id("512")
            add += [button("Plug in a new, empty stick of", lambda: self.bg(
                lambda: media.make_stick(media.new_name(media.FOLDER, "stick"), size.get_active_id()), plug, "Making a USB stick")), size]
        p.add_row(row(*add)) if add else None
        drives = [button("Add a CD/DVD drive", lambda: self.do("Adding a drive", lambda: h.add_drive(uuid, "cdrom"), again))]
        if sum(m["kind"] == "floppy" for m in found) < 2:
            drives.append(button("Add a floppy drive", lambda: self.do("Adding a drive", lambda: h.add_drive(uuid, "floppy"), again)))
        for b in drives:
            b.set_sensitive(not on)
        p.add_row(row(*drives))
        p.add_row(label(("Shut the VM down to add a drive. " if on else "") + "Sticks and floppies that Virt Menu makes are files in "
                        f"{media.FOLDER.replace(os.path.expanduser('~'), '~')}. DOS and Windows 3.1 can't read USB sticks, so use floppies there.", "dim-label"))

    def medium_box(self, uri, uuid, m):
        """One drive or stick of a VM on this computer: what is in it, and what can be done with it. It is a part of its box in Details, Disks.
        m: from Host.media()."""
        name = self.vm(uri, uuid)["name"]
        h, on, here, p = self.hosts[uri], self.vm(uri, uuid)["state"] != "shut off", self.current, Rows()
        again = lambda _r=None: self.go(here) if self.current == here else None
        what, icon = KINDS[m["kind"]]
        path = m["path"]
        stick = m["kind"] == "stick"
        head = [Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.LARGE_TOOLBAR), label(path or "Empty.", *([] if path else ["dim-label"]))]
        p.add_row(row(*head))
        inside = label("", "dim-label")

        def put(new):
            self.with_access(uri, [new], lambda: self.do(f"Putting in the {what}", lambda: h.change_media(uuid, m["target"], new), again))

        def other():
            for new in self.pick_files(f"Image of a {what}", os.path.dirname(path) or media.FOLDER)[:1]:
                put(new)

        def out():
            if stick and not any(d["what"] == "hard disk" for d in disk_use.disks(h.xml(uuid), h.open())) and not self.ask(
                    "Unplug this VM's only disk?", f"{name} has no other disk, so its system may be on this one. " + (f"{name} is on, and would lose it at once. " if on else "")
                    + "The file stays where it is.", "Unplug it", danger=True):
                return
            self.do(f"Taking {os.path.basename(path)} out of {name}", lambda: h.unplug_stick(uuid, m["target"]) if stick else h.change_media(uuid, m["target"], ""), again)

        def copy():
            files = self.pick_files(f"Files to copy onto the {what}", several=True)
            if files:
                self.do("Copying files", lambda: h.while_out(uuid, m, lambda: media.copy_in(path, files)), again)
        acts = []
        if not stick:
            acts.append(button("Put in another…" if path else "Put one in…", other))
            if m["kind"] == "floppy":
                acts.append(button("Put in a new, empty one", lambda: self.bg(
                    lambda: media.make_floppy(media.new_name(media.FOLDER, "floppy")), put, "Making a floppy")))
        if path:
            if m["kind"] != "cdrom":
                b = button("Copy files onto it…", copy)
                b.set_tooltip_text("Virt Menu takes it out, copies the files and puts it back." if on else "")
                acts.append(b)
            b = button("Unplug it" if stick else "Take it out", out)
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
