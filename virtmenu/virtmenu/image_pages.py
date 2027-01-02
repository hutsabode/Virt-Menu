"""The pages about disk images from elsewhere: choosing a machine of VirtualBox for a new VM, two folders side by side for converting images, and the progress of both.

What they do is in virtualbox.py, image_layers.py, folders.py and convert.py. The settings of a machine from VirtualBox are shown on the same pages as those of every other new VM, see
manual_draft() in vm_pages.py."""
import os
import re
import time
import xml.etree.ElementTree as ET

from gi.repository import Gdk, GLib, Gtk

from . import assistant as ai
from . import boot_files, convert, core, debug, folders, gpu, image_files, image_layers, new_hardware, vbox_xml, virtualbox
from .advice import tip
from .draft import OVERVIEW
from .names import DRIVER_DISC, HELPER_DISC
from .ui import BETWEEN, Form, Page, Table, OnOff, button, label, make_menu, open_menu, readable, row
from .vm_pages import edited_xml


def clean_name(text):
    """A name from VirtualBox as a VM's name here, which has no spaces."""
    return re.sub(r"[^\w.+-]+", "-", text).strip("-.+")[:100] or "vm"


class ImagePages:
    """A part of the window, see App."""
    image_jobs = {}                             # number -> dict(title, step, percent, running, error, back, …), what is being copied or was copied since the start

    # -- a machine of VirtualBox ------------------------------------------------

    def page_virtualbox(self, uri, name=""):
        """Choose the machine. name: what the person typed on the page before, or ""."""
        p = Page("Import from VirtualBox", "Choose a machine of VirtualBox. virtual-virtman reads its settings and copies its disks, and you see and change all of it before anything is made. "
                 "VirtualBox itself is not needed, and its files stay as they are.")
        f = p.add_row(Form())
        path = f.path("path", "File", "", "The machine's .vbox file, an export (.ova, .ovf, .box), or a single disk (.vdi, .vmdk, .vhd, .vhdx).")
        wrong = label("", "caution")
        wrong.set_no_show_all(True)

        def failed(text):
            wrong.set_text(text)
            wrong.set_visible(True)

        def read(file):
            if not file:
                failed("Choose a file first.")
                return
            wrong.set_visible(False)
            self.open_virtualbox(uri, file, dict(name=name), wrong=failed)
        path.entry.connect("activate", lambda _w: read(f["path"]))
        # Who only wants the disk in another format, and no VM, may well look here first
        p.add_row(row(button("Read it", lambda: read(f["path"]), "suggested-action"),
                      *([button("Only convert a disk image…", lambda: self.go(f"convert|{uri}"))] if self.hosts[uri].local else [])))
        p.add_row(wrong)
        here = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))

        def found(machines):
            if here.in_destruction() or not machines:
                return
            here.pack_start(label("Found on this computer", "section"), False, False, 0)
            for title, file in machines:
                here.pack_start(row(button(title, lambda file=file: (path.entry.set_text(file), read(file))), label(self.short(file), "dim-label")), False, False, 0)
            here.show_all()
        self.bg(virtualbox.machines_here, found, failed=lambda _e: None)
        return p

    def open_virtualbox(self, uri, path, given, said="", wrong=None):
        """Read a machine and show it as a new VM that is not made yet. given: what is chosen already. wrong(text): where to say that it can't be read."""
        h = self.hosts[uri]

        def work():
            m = virtualbox.read(path)
            room = {}
            for q in h.open().listAllStoragePools(core.libvirt.VIR_CONNECT_LIST_STORAGE_POOLS_ACTIVE):
                room[q.name()] = q.info()[3]
            return m, h.os_list(), room, virtualbox.runs_now(m["uuid"])

        def ready(got):
            m, known, room, on = got
            names = {v["real"] for v in self.data[uri]["vms"]}
            stem = clean_name(m["name"])
            name = given.get("name") or next(n for n in (stem, *(f"{stem}-{i}" for i in range(2, 999))) if n not in names)
            osid = vbox_xml.os_name(m, known)
            if uri == gpu.URI:
                self.drop_draft("ai")
            m["room"], m["on"] = room, on
            debug.log.info("From VirtualBox: %s, %s, %s disks", m["ostype"] or "no settings", m["firmware"], len(m["disks"]))
            title = ai.SYSTEMS[m["system"]][0] if m["system"] in ai.SYSTEMS and m["system"] not in ("other", *ai.OLD) else ""
            self.start_draft(self.manual_draft(uri, dict(given, vbox=m["path"], source=m["path"], machine_of=m, system=m["system"], title=title, name=name, os=osid, tpm=m["tpm"], site=""), said))
            self.after_filling(uri, OVERVIEW)

        def failed(e):
            if wrong:
                wrong(str(e))
            else:
                self.message("The VirtualBox machine can't be read.", str(e))
                self.go(f"virtualbox|{uri}|")
        self.bg(work, ready, "Reading the VirtualBox machine", failed)

    def vbox_tips(self, uri, m, a):
        """What there is to know about this machine with the present choices."""
        out = [tip(level, text) for level, text in m["notes"]]
        part = f"part|{uri}|"
        if m.get("on"):
            out.append(tip("bad", "VirtualBox has this machine open now. Shut it down there first, or the copy can be damaged."))
        if a["take"] == "itself":
            out.append(tip("caution", "The VM will change VirtualBox's own file. Never start the machine in VirtualBox while the VM is on, because two systems on one disk destroy it. "
                           "This format is also slower here and has no snapshots in virtual-virtman.", part + "disk", "Disk"))
        else:
            need, room = sum(d["used"] for d in m["disks"]), m["room"].get(a["pool"] or "default")
            if room is not None and need > room:
                out.append(tip("caution", f"The copy needs up to {core.human(need)}, and only {core.human(room)} are free there.", part + "disk", "Disk"))
        first = m["disks"][0]
        windows = m["ostype"].startswith("Windows") or a["os"].startswith("win")
        if first["known"] and a["bus"] != first["bus"] and (windows or not m["ostype"]):
            out.append(tip("caution", "The system had another disk type in VirtualBox. Windows stops with INACCESSIBLE_BOOT_DEVICE when it has no driver for the new one. "
                           "The safe way is to start it as it was, add the drivers, and change the type afterwards.", part + "disk", "Disk"))
        if a["firmware"] in ("uefi", "secure") and m["firmware"] == "bios" or a["firmware"] == "bios" and m["firmware"] in ("uefi", "secure"):
            out.append(tip("caution", f"The system was installed for {'BIOS' if m['firmware'] == 'bios' else 'UEFI'}, so it will probably not start with the other one.", part + "firmware", "Firmware"))
        return out

    def take_over(self, d, a, edits, go):
        """Make the VM from a machine of VirtualBox. d: the new VM that is being put together. a: its choices. go: the button, which rests meanwhile."""
        uri, h, m = d.uri, self.hosts[d.uri], a["machine_of"]
        disks = [x["layers"][0]["file"] for x in m["disks"]] if a["take"] == "itself" else []

        def begin():
            # Asked again now, because it may have been started since its files were read
            if virtualbox.runs_now(m["uuid"]) and not self.ask("Copy a machine that is on?" if not disks else "Use the disk of a machine that is on?",
                                                               f"VirtualBox has {m['name']} open now. " + ("Its disk changes while it is read, so the copy can be damaged and the system in it may not start." if not disks else
                                                                                                          "If the VM starts, too, two systems write to one disk, and everything on it can be lost.") +
                                                               "\n\nShut it down in VirtualBox first.", "Go on anyway", danger=True):
                return
            # All of its hardware is shown before the copy, because that can take an hour
            self.approve_hardware(uri, a, lambda: ET.tostring(edited_xml(h, dict(a, uuid=d.uuid), edits), encoding="unicode"), copy, go)

        def copy(spec):
            """spec: the approved plan for its hardware, or None."""
            go.set_sensitive(False)
            job = self.image_job(f"Taking over {a['name']} from VirtualBox", f"part|{uri}|{OVERVIEW}")

            def told(what, done, total):
                if job["stop"]:
                    raise image_layers.Stopped("It was stopped.")
                job.update(step=what, percent=done * 100 / total)

            def work():
                xml = ET.tostring(edited_xml(h, a, edits), encoding="unicode") if edits else None
                # With hardware of its own it starts only when that is in, see start_with_hardware()
                how = dict(a, uuid=d.uuid, customize=a["customize"] or spec is not None)
                make = lambda: h.create_from_vbox(how, xml, told)       # noqa: E731
                return new_hardware.create(h, how, spec, make) if spec else (make(), None)

            def done(got):
                (new, trouble), result = got
                job.update(running=False)
                # The addresses of the disks as they are now, for the page that compares the VM with what was chosen
                want = dict(a, paths=[p for p, _shared in core.disk_paths(h.xml(new))], cards=a["cards"] + a["devices"], hardware_result=result)
                self.sound_way_chosen(new, a["sound"])
                self.data[uri] = h.snapshot()
                self.forget_kept(d.uuid)
                if self.drafts.get(uri) is d:
                    self.drop_draft(uri)
                self.rebuild_tree()
                self.wanted[new] = want
                job["result"] = f"made|{uri}|{new}"
                if self.current == f"imagejob|{job['id']}":
                    self.go(job["result"])
                else:
                    self.say(f"{a['name']} is here now")
                if trouble:
                    self.message(f"{a['name']} is ready, but it did not start.", trouble)
                if result and not a["customize"]:
                    self.start_with_hardware(uri, new, result)

            def failed(e):
                if d.alive:
                    go.set_sensitive(True)
                job.update(running=False, error="" if isinstance(e, image_layers.Stopped) else str(e), stopped=isinstance(e, image_layers.Stopped))
            self.bg(work, done, f"Copying {a['name']} from VirtualBox", failed)
            self.go(f"imagejob|{job['id']}")
        shown = [a["drivers"], a["floppy"], a["stick"], *(disks or [boot_files.closed(dict(a, disk="new"))])]
        self.with_access(uri, shown, lambda: self.ask_second(uri, "", disks[0] if disks else "", begin))

    def after_virtualbox(self, p, uri, uuid, a):
        """What to do in the system of a machine that was taken over. VirtualBox's Guest Additions talk to a device that only VirtualBox has. Here our helper and the VirtIO drivers do their work.
        Nothing is done by itself: the system in there belongs to the person, and it starts without this, too."""
        kind = a["machine_of"]["ostype"]
        if a["hardware"] != "current" or not self.hosts[uri].local:             # there are no such drivers for systems from that time
            return
        p.heading("Drivers in place of the Guest Additions")
        p.add_row(label("VirtualBox's Guest Additions do nothing here, and normally do no harm. Our helper and the VirtIO drivers take their place, for the size of the screen, the "
                        "clipboard and files. When the system runs, install these first:"))
        p.add_row(row(button(HELPER_DISC, lambda: self.helper_disc(uri, uuid)), *([] if kind.startswith(("Ubuntu", "Debian", "Linux", "Fedora")) else [button(DRIVER_DISC, lambda: self.driver_disc(uri, uuid))])))
        windows, linux = ("In Windows, open Settings, Apps, and uninstall “Oracle VirtualBox Guest Additions”. Restart it afterwards.",
                          "In Linux, remove the packages whose names begin with virtualbox-guest. If they came from VirtualBox's own disc, run the uninstall.sh in /opt/VBoxGuestAdditions-….")
        p.add_row(label("Then remove the old ones. " + (windows if kind.startswith("Windows") else linux if kind.startswith(("Ubuntu", "Debian", "Linux", "Fedora")) else windows + " " + linux)))

    # -- the progress -------------------------------------------------------------

    def image_job(self, title, back):
        """Note down a piece of work that takes long. back: the page to go to after it was stopped or failed."""
        job = dict(id=str(len(self.image_jobs) + 1), title=title, step="Beginning", percent=0, running=True, stop=False, stopped=False, error="", back=back, result="", text="", at=time.monotonic())
        self.image_jobs[job["id"]] = job
        return job

    def job_view(self, job, back=True):
        """How far a piece of work is, as a widget that keeps itself up to date. back: whether to offer the way back to the choices, on a page of its own."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        words, bar, wrong = label(""), Gtk.ProgressBar(), label("", "bad")
        stop = button("Stop", lambda: self.ask("Stop it?", "What is finished stays. The file that is on its turn is given up, and the rest stays as it is." if job.get("many") else "What was made so far is deleted. The original stays as it is.", "Stop") and job.update(stop=True))
        again = button("Back to the choices", lambda: self.go(job["back"]), "suggested-action")
        on = button("Show it", lambda: self.go(job["result"]), "suggested-action")
        for w in (words, bar, wrong, row(stop, again, on)):
            box.pack_start(w, False, False, 0)
        for w in (bar, wrong, stop, again, on):
            w.set_no_show_all(True)

        def look():
            run = job["running"]
            words.set_text(readable("Stopping…" if run and job["stop"] else f"{job['step']}…  {job['percent']:.0f}%" if run else "It was stopped. Nothing was kept." if job["stopped"] else
                           "Not all of it worked." if job.get("kept") else "It did not work. Nothing was kept, and the original is as it was." if job["error"] else job["text"] or "Done."))
            bar.set_fraction(min(1, job["percent"] / 100))
            wrong.set_text(readable(job["error"]))
            for w, visible in ((bar, run), (wrong, bool(job["error"])), (stop, run and not job["stop"]), (again, back and not run and bool(job["stopped"] or job["error"])),
                               (on, not run and bool(job["result"]))):
                w.set_visible(visible)
            return run                          # nothing changes after the end
        # Not with every(), which ends when the person goes to another page. The Disk step of a new VM is still there when they come back
        there = [True]
        box.connect("destroy", lambda _w: there.clear())
        if look():
            GLib.timeout_add(300, lambda: bool(there) and look())
        return box

    def page_imagejob(self, number):
        """The progress of taking over a machine. The person can go to other pages meanwhile."""
        job = self.image_jobs.get(number)
        if job is None:
            GLib.idle_add(lambda: self.go("home") and False)
            return None
        p = Page(job["title"], "You can use other pages meanwhile. Keep virtual-virtman open until this is done.")
        p.add_row(self.job_view(job))
        return p

    def copies_may_close(self):
        """Before the window closes: a copy ends with it. Returns whether to close."""
        on = [j for j in self.image_jobs.values() if j["running"]]
        if on and not self.ask("Close virtual-virtman during the copy?", f"{on[0]['title']}: {on[0]['percent']:.0f}% is done. "
                               + on[0].get("loses", "If you close virtual-virtman now, that is given up and has to begin again. The original stays as it is."), "Stop it and close"):
            return False
        for j in on:
            j["stop"] = True
        until = time.monotonic() + 5            # so that it can delete what it has made so far
        while any(j["running"] for j in on) and time.monotonic() < until:
            while Gtk.events_pending():
                Gtk.main_iteration()
            time.sleep(0.05)
        return True

    # -- converting ------------------------------------------------------------------

    pane_places = ["", ""]                      # where the two panes were, while the program runs

    def page_convert(self, uri, path=""):
        """Two folders side by side, as in Double Commander or Norton Commander: mark an image on one side, and a copy of it in another format goes to the other side.
        path: an image to begin with, when one was chosen on another page."""
        p = Page("Convert disk images", "Mark an image on one side and choose a format. The copy goes into the folder on the other side, and the original stays as it is.")
        return self.with_panes(p, uri, path)

    def page_files(self, uri):
        """The same two panes for work with any files. Its button below the list of VMs is there for who isn't thinking of disk images."""
        return self.with_panes(Page("File Manager", "Mark files or folders on one side, several with Ctrl or Shift. Copy and Move bring them to the folder on the other side. A double click opens folders, .zip files, discs and disk images."), uri)

    def with_panes(self, p, uri, path=""):
        """Put the panes on a page, with everything that belongs to them."""
        if not self.hosts[uri].local:
            p.add_row(label("This works only for the computer that virtual-virtman runs on.", "caution"))
            return p
        both, work = self.two_panes(uri, path)
        p.add_row(both)
        for w in work.below():
            p.add_row(w)
        for job in self.image_jobs.values():    # those that go on since the page was left
            if job["running"] and job["back"].startswith("convert|"):
                work.show_job(job)
        for x in work.panes:
            x.go(x.place)
        return p

    def two_panes(self, uri, path="", height=300):
        """(the two panes side by side, the Commander that has everything else about them). The step for the disk of a new VM has them, too, see boot_files.py. Nothing is read yet: that is
        for whoever shows them. path: an image to begin with. height: of the lists."""
        h = self.hosts[uri]
        home = os.path.expanduser("~")
        # The default storage first, because the right side begins with the first one
        pools = sorted((n for n, _folder, _free in (self.disk_places() if uri == gpu.URI else [])), key=lambda n: n != "default")
        places = [(home, "Home folder"), *((folders.POOL + n, f"Storage: {n}") for n in pools), (folders.VMS, "Disks of all VMs"), (folders.DRIVES, "Hard drives of this computer"),
                  *([(vbox, "VirtualBox VMs")] if os.path.isdir(vbox := os.path.join(home, "VirtualBox VMs")) else []), ("/", "The whole computer")]
        first = self._place_of(h, path) if path else self.pane_places[0] or home
        second = self.pane_places[1] or (folders.POOL + pools[0] if pools else home)
        if path and second == first:            # the copy should not have to go beside the original
            second = home if first != home else folders.POOL + pools[0] if pools else home
        both = Gtk.Box(spacing=10, homogeneous=True)
        panes = [Pane(self, h, places, where, side, height) for side, where in enumerate((first, second))]
        for x in panes:
            both.pack_start(x, True, True, 0)
            x.others = panes
        work = Commander(self, uri, h, panes)
        panes[0].wanted = [path] if path else []
        for x in panes:
            x.connect_keys(work)
        panes[0].be_active()
        return both, work

    @staticmethod
    def _place_of(h, path):
        """Where a pane finds this image."""
        if path.startswith("/dev/"):
            return folders.DRIVES
        if os.access(path, os.R_OK):
            return os.path.dirname(os.path.realpath(path))
        pool = core._try(lambda: h.open().storageVolLookupByPath(path).storagePoolLookupByVolume().name())
        return folders.POOL + pool if pool else folders.VMS


OTHER = "other"                                 # in the list of places: a folder that was typed or opened


UP = folders.Item("..", "", "up")               # the first line of a folder, which leads to the folder above. It is no file, so nothing is ever done to it, see Pane.chosen


ICONS = {"folder": "folder", folders.ZIP: "folder", "up": "go-up-symbolic", "disc": "media-optical"}       # a .zip has a folder's, because it opens like one
FOLDERS = ("folder", folders.ZIP)               # what stands before the files


def icon_of(item):
    """The name of the desktop's icon for a line of the list."""
    return ICONS.get(item.kind) or ("drive-harddisk" if item.image else "text-x-generic")


def line_order(model, a, b, by):
    """Which of two lines comes first when a list is sorted by a column. by: what a file is compared by. GTK turns the answer around for the other direction, and ".." has to stay first there, too."""
    x, y = (model[it][model.get_n_columns() - 1] for it in (a, b))
    if x is None or y is None:                  # GTK asks while a line is still being filled in
        return 0
    if UP in (x, y):
        first = (y is UP) - (x is UP)
        return -first if model.get_sort_column_id()[1] == Gtk.SortType.DESCENDING else first
    return (by(x) > by(y)) - (by(x) < by(y))


class Pane(Gtk.Box):
    """One side: a place, and the files in it."""

    def __init__(self, app, h, places, place, side, height=300):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.app, self.h, self.place, self.side, self.wanted, self.others, self.items = app, h, place, side, [], [], []
        self.coming = None                      # (place, chosen) while a folder is being read, see go()
        self.entered = {}                       # {a disk image or the like: the place where it was opened}, for the way back. It can be a storage pool, or the list of a machine's disks
        self.which = Gtk.ComboBoxText(tooltip_text="Go to another place")
        for key, text in places:
            self.which.append(key, text)
        self.places, self.keys = places, [k for k, _t in places]
        self.which.append(OTHER, "Another folder")
        self.which.connect("changed", lambda w: self.path.grab_focus() if w.get_active_id() == OTHER and self.place in self.keys else w.get_active_id() not in (None, OTHER, self.place) and self.go(w.get_active_id(), True))
        # Each side is half of the area that the screen of a VM has, however narrow that is. The longest name in this choice would set a least width otherwise, and with a small
        # window the right side was then cut off
        for cell in self.which.get_cells():
            cell.set_property("ellipsize", 3)
        self.path = Gtk.Entry(placeholder_text="Type a folder and press Enter", width_chars=8)
        self.path.connect("activate", lambda w: self.go(os.path.abspath(os.path.expanduser(w.get_text().strip() or "~")), True))
        top = Gtk.Box(spacing=6)
        top.pack_start(self.which, True, True, 0)
        top.pack_start(button("Up", self.up, tip="The folder above (Backspace)"), False, False, 0)
        self.table = Table(["Name", "Format", "Size"], [], on_select=lambda _i: self.marked(), on_open=self.open, height=height, on_menu=self.right_click, many=True)
        # By size means the number: as text, 9 MiB would come after 10 GiB. Folders stay together before the files
        for n, by in enumerate((lambda i: (i.kind not in FOLDERS, i.name.lower()), lambda i: (i.kind not in FOLDERS, i.words.lower()), lambda i: (i.kind not in FOLDERS, i.size))):
            self.table.store.set_sort_func(n, line_order, by)
        name = self.table.view.get_column(0)
        name.set_expand(True)
        name.set_min_width(110)
        name.get_cells()[0].set_property("ellipsize", 2)         # in the middle, because files of one machine differ only at the end
        icon = Gtk.CellRendererPixbuf(xpad=4)
        name.pack_start(icon, False)
        name.reorder(icon, 0)
        name.set_cell_data_func(icon, lambda _c, cell, model, it, _d: cell.set_property("icon-name", icon_of(model[it][self.table.n])))
        self.about = label("", "dim-label")
        self.about.set_line_wrap(False)         # always one line, or a long name on one side would make the list above it shorter than the other one. The mouse shows all of it
        self.about.set_ellipsize(2)
        # The bar above the list has the desktop's own highlight colour on the side that is on, see be_active(). It is as large on the other side, only without the colour, so that nothing moves
        self.bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.bar.get_style_context().add_class("side-bar")
        for w in (top, self.path):
            self.bar.pack_start(w, False, False, 0)
        for w, much in ((self.bar, False), (self.table, True), (self.about, False)):
            self.pack_start(w, much, much, 0)

    def connect_keys(self, work):
        """work: the Commander that the function keys and the menu belong to."""
        self.work = work
        # A slow folder can answer after the page was left. in_destruction() is only true while GTK takes the pane away, and not afterwards, so this is noted here
        self.gone = False
        self.connect("destroy", lambda *_: (setattr(self, "gone", True), work.keep_open()))
        self.table.view.connect("key-press-event", lambda _w, ev: work.key(self, ev))
        self.table.view.connect("focus-in-event", lambda *_: self.be_active() and False)
        self.table.view.connect("button-press-event", self.pressed)

    def pressed(self, view, ev):
        """A click on a file or folder turns this side on. That can't be left to the keyboard's arrival: the list may have the keyboard already while the other side is on.
        A click where no file is leaves the other side on. It must not get the keyboard here either: F8 would then delete a file of one side while the person is in the list of the other."""
        if self.work.active is self or ev.window != view.get_bin_window():
            return False
        if view.get_path_at_pos(int(ev.x), int(ev.y)):
            self.be_active()
            return False
        return True                             # GTK does nothing more with it

    def be_active(self):
        """Turn this side on: what is done goes from here to there, and the bar above it is highlighted. Only the person changes it, by a click on a file or folder, by opening another place there, or with the Tab key. It stays while
        they use the buttons or anything else. A copy that has just come is marked, too, on the other side, and would turn the direction around otherwise."""
        self.work.active, self.work.turn = self, None       # a folder that was opened before and is still being read doesn't turn its side on any more
        self.work.say_way()
        for x in self.others:
            (x.bar.get_style_context().add_class if x is self else x.bar.get_style_context().remove_class)("active")

    def right_click(self, _item, ev, view):
        """The menu for a line. A right click does not put the keyboard into the list by itself, so the side is turned on here. Otherwise the menu would act on the file of the other side."""
        view.grab_focus()
        self.be_active()
        open_menu(self.work.menu(view), ev)

    @property
    def other(self):
        return self.others[1 - self.side]

    def up(self):
        box = folders.box_of(self.place)
        if box and not box[1]:
            self.wanted = [box[0]]
            self.go(self.outside(), True)
        elif self.place.startswith("/") and self.place != "/":
            self.wanted = [self.place]
            self.go(folders.above(self.place), True)

    def outside(self):
        """The place around the disk image that is shown now, or the place itself when it is in none."""
        box = folders.box_of(self.place)
        return self.entered.get(box[0]) or os.path.dirname(box[0]) if box else self.place

    def go(self, place, chosen=False):
        """Show another place, or the same one again. chosen: the person opened it on this side, which turns the side on, also when the folder is empty. A place that can't be opened does not.
        Reading takes a moment, and a slow folder can answer after one that was opened later. Only what the person did last counts, for this list and for the side that is on. Otherwise the
        highlight could move to the other side while they are about to delete something."""
        self.coming = coming = (place, chosen)
        if chosen:
            self.work.turn = coming
        self.work.keep_open()
        box = image_files.box_of(place)
        opening = box and image_files.way(box[0]) == image_files.IMAGE and box[0] not in image_files.door.open
        self.about.set_text(f"Opening {os.path.basename(box[0])}. This takes some seconds, and may ask for your password…" if opening else "Reading the folder…")     # a full or slow one takes a moment, and the list still shows the old one until then

        def got(items):
            if self.gone or self.coming is not coming:
                return
            self.coming = None
            self.place, self.items = place, items
            self.app.pane_places = [x.outside() for x in self.others]      # not in a disk image: the page would ask for the password as soon as it opens
            self.which.set_active_id(place if place in self.keys else OTHER)
            self.path.set_text(readable(place) if place.startswith("/") else "")
            up = [(("..", "", ""), UP)] if folders.above(place) != place else []
            self.table.fill(up + [((i.name + ("/" if i.kind == "folder" else ""), "" if i.kind == "folder" else i.words, "" if i.kind == "folder" else core.human(i.size)), i) for i in items])
            # Mark what was marked before, or what the person came for
            want, self.wanted = set(self.wanted), []
            exact = {i.path for i in items if i.path in want}
            # The same file can have another path here, such as in a storage pool. But a link and the file that it leads to are never both marked when only one was: Delete would take both
            if rest := {os.path.realpath(w) for w in want - exact}:
                exact |= {i.path for i in items if i.path not in exact and os.path.realpath(i.path) in rest}
            self.mark(exact)
            self.marked()
            if chosen and self.work.turn is coming:
                self.be_active()
            self.work.say_way()

        def failed(e):
            if not self.gone and self.coming is coming:
                self.coming, self.wanted = None, []
                self.work.keep_open()
                self.marked()
                self.which.set_active_id(self.place if self.place in self.keys else OTHER)
                self.app.message(f"{place} can't be opened.", getattr(e, "strerror", None) or str(e))
        self.app.bg(lambda: folders.look(self.h, place), got, f"Opening {os.path.basename(box[0])}" if opening else None, failed)

    def mark(self, paths):
        """Mark the lines with these paths, and no others."""
        sel, first = self.table.view.get_selection(), None
        self.table.quiet = True
        sel.unselect_all()
        for r in self.table.store if paths else ():     # by what each line carries: a sorted list has the lines in another order than items
            if r[self.table.n].path in paths:
                sel.select_path(r.path)
                first = first or r.path
        self.table.quiet = False
        if first:
            self.table.view.scroll_to_cell(first, None, False, 0, 0)

    def select_all(self):
        """Mark everything but ".."."""
        self.table.view.grab_focus()            # so that the keys are about this list next
        self.table.quiet = True
        self.table.view.get_selection().select_all()
        if len(self.table.store) and self.table.store[0][self.table.n] is UP:       # always the first line, see line_order()
            self.table.view.get_selection().unselect_path(self.table.store[0].path)
        self.table.quiet = False
        self.marked()

    def again(self, wanted=()):
        """Look again, because files came or went. wanted: the paths to mark."""
        if self.coming:                         # the person is on the way to another folder, and this must not hold them back
            self.wanted = wanted or self.wanted
            coming, turn = self.coming, self.work.turn
            self.go(*coming)
            if coming[1] and turn is not coming:        # they have turned to the other side since
                self.work.turn = turn
            return
        self.wanted = wanted or [i.path for i in self.chosen]
        self.go(self.place)

    @property
    def chosen(self):
        """The marked files and folders. ".." is none, so that Delete and the like can't mean the folder that is shown."""
        return [i for i in self.table.chosen if i is not UP]

    def open(self, item):
        if item is UP:
            self.up()
        elif item.packed and not item.kind and os.path.splitext(item.name)[1].lower() in (*folders.ENDINGS, *folders.OTHERS):
            self.app.message(f"{item.name} is inside of {os.path.basename(folders.box_of(item.path)[0])}.", "Copy it to the other side, and open it there.", Gtk.MessageType.INFO)
        elif item.opens and (self.work.opens or item.kind in ("folder", folders.ZIP)):
            if item.kind != "folder":
                self.entered[item.path] = self.place
            self.go(item.path, True)
            if item.on:                         # looking does no harm, but what is seen can surprise
                self.app.say(f"{' and '.join(item.on)} {'are' if len(item.on) > 1 else 'is'} on. What it changes now shows here only after you open the disk again")
        else:
            self.work.open_file()

    def marked(self):
        """The line below the list."""
        some = self.chosen
        if len(some) > 1:
            size = sum(i.size for i in some if i.kind != "folder")
            many = sum(i.kind == "folder" for i in some)
            self.about.set_text(f"{len(some)} marked, {core.human(size)}" + (f" and what is in {many} {'folder' if many == 1 else 'folders'}" if many else ""))
            return
        i = some[0] if some else None
        if i is None:
            self.about.set_text(f"{len(self.items)} entries" if len(self.items) != 1 else "1 entry")
            return
        used = f"Used by {', '.join(i.users)}" + (" (running)" if i.on else "") if i.users else ""
        self.about.set_text(readable(". ".join(x for x in (i.name, used) if x)))


class Commander:
    """What the buttons, menus and keys of the two panes do."""

    def __init__(self, app, uri, h, panes):
        self.app, self.uri, self.h, self.active = app, uri, h, panes[0]
        self.agreed = set()                     # the disk images whose risks the person has accepted while this page is open
        self.turn = None                        # what the person opened last, which turns its side on once it is read, see Pane.go()
        self.check = OnOff("Compare each copy with its original afterwards", active=True, tooltip_text="Takes about as long as the copy itself")
        self.open_file = self.about             # what a double click on a file does
        self.opens = True                       # whether it opens a disk image like a folder. The Disk step of a new VM takes the image instead
        self.replaced = None                    # an old file in a disk image that the next copy replaces, see new_name()
        self.panes, self.jobs = panes, Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN)
        self.way = label("")
        self.to = Gtk.MenuButton(label="Convert to…")
        self.to.get_style_context().add_class("suggested-action")
        self.to.set_popup(self.formats())
        self.buttons = row(self.to, button("Copy", lambda: self.copy(False), tip="F5"), button("Move", lambda: self.copy(True), tip="F6"), button("Rename", self.rename, tip="F2"),
                           button("Select All", lambda: self.active.select_all(), tip="Mark everything on the highlighted side (Ctrl+A)"),
                           button("New folder", self.new_folder, tip="F7"), button("What it is", self.about, tip="F3"), button("Delete", self.delete, "destructive-action", tip="F8"))

    def below(self):
        """What stands below the panes, from top to bottom."""
        return (self.way, self.buttons, self.check, label("Keys: Ctrl+A select all, F2 rename, F3 what it is, F5 copy, F6 move, F7 new folder, F8 delete, F9 convert, Tab other side, Backspace or .. folder above.", "dim-label"),
                self.jobs)

    def say_way(self):
        """Which side is the source now. It changes with a click into the other list, and that has to be seen before something is moved."""
        a, b = (dict(self.active.places).get(x.place, x.place) for x in (self.active, self.active.other))
        self.way.set_text(readable(f"From the {'right' if self.active.side else 'left'} side ({a}) to the {'left' if self.active.side else 'right'} side ({b}):"))

    # -- the menus ------------------------------------------------------------------

    def formats(self):
        """The formats, each with the kinds that it can have."""
        m = Gtk.Menu()
        for key, (name, who, _end, kinds) in convert.FORMATS.items():
            it = Gtk.MenuItem(label=f"{name}  ({who})")
            it.set_submenu(make_menu([(f"{convert.KINDS[k][0]}: {convert.KINDS[k][1]}", lambda key=key, k=k: self.convert(key, k)) for k in kinds]))
            m.append(it)
        # The machine around the disks, for a file of VirtualBox. It stands here for every file, and says what it needs when it is chosen for another one
        m.append(Gtk.SeparatorMenuItem())
        it = Gtk.MenuItem(label="Virt XML  (a VM's settings, from a VirtualBox machine)")
        it.set_submenu(make_menu([("With its disks: copies them beside the XML as qcow2, and the XML names the copies", lambda: self.convert_xml(vbox_xml.COPY)),
                                  ("Only the XML: it names VirtualBox's own disk files, which a VM would then change", lambda: self.convert_xml(vbox_xml.ITSELF))]))
        m.append(it)
        it = Gtk.MenuItem(label="New VM…  (from a VirtualBox machine or disk)")
        it.connect("activate", lambda _w: self.convert_vm())
        m.append(it)
        m.show_all()
        return m

    def menu(self, widget):
        """What the right mouse button offers for a line."""
        m = make_menu([("Copy to the other side\tF5", lambda: self.copy(False)), ("Move to the other side\tF6", lambda: self.copy(True)), ("Rename…\tF2", self.rename), None, ("Select All\tCtrl+A", lambda: self.active.select_all()),
                       ("What it is\tF3", self.about), None, ("Delete…\tF8", self.delete)], widget)
        it = Gtk.MenuItem(label="Convert to")
        it.set_submenu(self.formats())
        m.prepend(it)
        m.show_all()
        return m

    def key(self, pane, ev):
        """The keys that such programs have had since the 1980s. They are always about the side that has the keyboard."""
        if self.active is not pane:
            pane.be_active()
        if ev.state & Gdk.ModifierType.CONTROL_MASK and Gdk.keyval_name(ev.keyval) in ("a", "A"):
            pane.select_all()                   # GTK's own would mark ".." as well
            return True
        do = {"F2": self.rename, "F3": self.about, "F5": lambda: self.copy(False), "F6": lambda: self.copy(True), "F7": self.new_folder, "F8": self.delete, "Delete": self.delete,
              "F9": self.to.clicked, "BackSpace": pane.up, "Tab": pane.other.table.view.grab_focus}.get(Gdk.keyval_name(ev.keyval))
        if do is None or ev.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK):
            return False
        do()
        return True

    # -- the work -------------------------------------------------------------------

    def item(self):
        """The marked line of the active side for what works only with one, or None after saying so."""
        some = self.items()
        if len(some) > 1:
            self.app.message("This works only with one at a time.", f"{len(some)} are marked now. Click the one that you mean.", Gtk.MessageType.INFO)
        return some[0] if len(some) == 1 else None

    def items(self):
        """All that is marked on the active side, or [] after saying that nothing is."""
        some = self.active.chosen
        if not some:
            self.app.message("Mark a file in the list first.", kind=Gtk.MessageType.INFO)
        return some

    def is_packed(self, i):
        """Say that a file in a .zip or on a disc can't be changed, when it is in one. Of several it is enough to look at one, because they are in the same list."""
        why = folders.fixed(i.path) if i.packed else ""
        if why:
            self.app.message(why.partition(". ")[0] + ".", why.partition(". ")[2] + " There you can do anything with it.", Gtk.MessageType.INFO)
        return bool(why)

    def keep_open(self):
        """Tell the root program which disk images the panes show or are about to show. It closes the others."""
        if any(x.gone for x in self.panes):
            image_files.door.wanted.pop(id(self), None)
        else:
            boxes = [image_files.box_of(p) for x in self.panes for p in (x.place, x.coming[0] if x.coming else "")]
            image_files.door.wanted[id(self)] = {b[0] for b in boxes if b}

    def may_change(self, places, go):
        """Before files in disk images are changed: go on with go() when nothing is against it, or when the person decides so. places: where something changes. Other places need no question here."""
        images = list(dict.fromkeys(found[0] for p in places if (found := folders.image_of(p))))
        if not images:
            go()
            return

        def got(found):
            if self.panes[0].gone:
                return
            for path, (never, risk) in zip(images, found, strict=True):
                if never:
                    self.app.message(f"{os.path.basename(path)} is in use.", never, Gtk.MessageType.INFO)
                    return
                if risk and path not in self.agreed:
                    if not self.app.ask(f"Change files in {os.path.basename(path)}?", risk, "Change them anyway", danger=True):
                        return
                    self.agreed.add(path)
            go()
        self.app.bg(lambda: [folders.risks(self.h, p) for p in images], got)

    def target(self):
        """The place on the other side, or "" after saying why nothing can go there."""
        place = self.active.other.place
        why = folders.can_write(place)
        if why:
            self.app.message("The other side can't take it.", why, Gtk.MessageType.INFO)
        return "" if why else place

    def new_name(self, title, name, yes, item, place):
        """Ask for the name on the other side, and what to do when it is taken. Returns the name or "". """
        a = self.app.ask_form(title, lambda f: f.entry("name", "Name there", name), yes)
        name = a["name"].strip() if a else ""
        if not name:
            return ""
        if "/" in name or name in (".", ".."):
            self.app.message("A name can't have a slash in it.", kind=Gtk.MessageType.INFO)
            return ""
        there = next((i for i in self.active.other.items if i.name == name), None)
        self.replaced = None
        # In a disk image the list is all there is to ask, because the question would take a moment, and the copy itself never writes over anything
        if there is None and (folders.image_of(place) or not core._try(lambda: folders.exists(self.h, place, name))):
            return name
        if there is None or there.kind == "folder" or os.path.realpath(there.path) == os.path.realpath(item.path):
            self.app.message(f"{name} is there already.", "Choose another name." if there is None or there.kind == "folder" else "It is the original itself. Choose another name, or another folder.",
                             Gtk.MessageType.INFO)
            return ""
        if not self.app.ask(f"Replace {name}?", f"{core.human(there.size)} are in the old file. It is deleted for good before the new one is made. " + folders.warning(there, "delete"), "Replace", danger=True):
            return ""
        if there.packed:                        # that takes a moment as well, so the job does it
            self.replaced = there
            return name
        try:
            folders.delete(self.h, there)
        except (core.HostError, OSError, core.libvirt.libvirtError) as e:
            self.app.message(f"{name} can't be replaced.", getattr(e, "strerror", None) or str(e))
            return ""
        return name

    def sort_out(self, named, place):
        """Before several files go to the other side: what to do with names that are taken there. named: [(item, name)].
        Returns (the [(item, name)] that can go, {name: the old file to replace}, [(name, why)] of those that stay out), or None when the person gives it up."""
        there, own = {i.name: i for i in self.active.other.items}, {os.path.realpath(i.path) for i, _n in named}
        go, taken, left = [], [], []
        for i, name in named:
            old = there.get(name)
            if old is None:
                go.append((i, name))
            elif os.path.realpath(old.path) in own:     # one of the originals. Deleting that for the copy of another would lose it
                left.append((i.name, f"{name} on the other side is an original that is marked, too."))
            elif old.kind == "folder":
                left.append((i.name, f"A folder {name} is there already."))
            else:
                taken.append((i, name))
        old = {name: there[name] for _i, name in taken}
        if taken:
            first = ", ".join(list(old)[:8]) + (f" and {len(old) - 8} more" if len(old) > 8 else "")
            said = self.app.ask(f"Replace {len(old)} {'file' if len(old) == 1 else 'files'} on the other side?",
                                f"These names are there already: {first}. Each old file is deleted for good before the new one is made. " + folders.warning(folders.all_of(old.values()), "delete"),
                                "Replace them", danger=True, other="Leave them out")
            if not said:
                return None
            if said == "other":
                left += [(i.name, "The name is there already.") for i, _n in taken]
                old = {}
            else:
                go += taken
        if not go:
            self.app.message("There is nothing to do.", "\n".join(f"{n}: {why}" for n, why in left[:12]), Gtk.MessageType.INFO)
            return None
        return go, old, left

    def begin_many(self, title, found, make, done, place, why_not=()):
        """Run make(item, name, told, stopped) for several files, one after the other, as one job. found: from sort_out(). done: such as "copied". why_not: [(name, why)] of files that were left out before."""
        go, old, left = found
        names = {i.path: name for i, name in go}

        def one(i, told, stopped):
            name = names[i.path]
            if name in old:                     # only once: a second file of the same name must not replace the first
                folders.delete(self.h, old.pop(name))
            return make(i, name, told, stopped)
        self.begin(title, lambda told, stopped: folders.for_each([i for i, _n in go], one, done, told, stopped, [*left, *why_not]),
                   lambda new: f"All {len(new)} were {done}. They are in {dict(self.active.places).get(place, place)} now.", many=True)

    def begin(self, title, fn, text, many=False):
        """Run fn(told, stopped) as a job with a progress bar below the panes. text(path): what to say at the end. many: it is about several files, and those that are finished stay when it is stopped."""
        job = self.app.image_job(title, f"convert|{self.uri}|")
        job["many"] = many
        app, panes = self.app, self.panes

        def done(new):
            job.update(running=False, text=text(new))
            debug.log.info("%s: %s", title, new)
            app.say(job["text"])
            again(new)

        def failed(e):
            stopped = isinstance(e, image_layers.Stopped)
            job.update(running=False, stopped=stopped, kept=isinstance(e, folders.Kept), error="" if stopped else getattr(e, "strerror", None) or str(e))
            again(getattr(e, "new", ""))

        def again(new=""):
            for x in panes:
                if not x.gone:
                    x.again((new if isinstance(new, list) else [new] if new else []) if x is self.active.other else [])
        def work():
            if not any(x.place and folders.image_of(x.place) for x in panes):
                image_files.door.before_start()     # a disk that is copied as a whole must not be open for changes
            with image_files.Work():
                return fn(lambda what, percent: job.update(step=what, percent=percent), lambda: job["stop"])
        app.bg(work, done, title, failed)
        self.show_job(job)

    def show_job(self, job):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.pack_start(label(job["title"], "section"), False, False, 0)
        box.pack_start(self.app.job_view(job, back=False), False, False, 0)
        self.jobs.pack_start(box, False, False, 0)
        self.jobs.reorder_child(box, 0)         # the newest one on top, where it is seen
        self.jobs.show_all()

    def convert(self, form, kind):
        some = self.items()
        if len(some) != 1:
            if some:
                self.convert_many(some, form, kind)
            return
        i = some[0]
        if i.packed or i.kind == folders.ZIP:
            self.app.message(f"{i.name} is " + (f"inside of {os.path.basename(folders.box_of(i.path)[0])}." if i.packed else "a .zip file."), "Copy the disk image out of it first. Then it can be converted.", Gtk.MessageType.INFO)
            return
        if not i.image and not i.machine:
            self.app.message(f"{i.name} is no disk image.", "Choose a file with a format in the list, or a machine of VirtualBox.", Gtk.MessageType.INFO)
            return
        place = self.convert_to(form, kind)
        if not place:
            return
        words, end = convert.FORMATS[form][0], convert.FORMATS[form][2]
        base = os.path.basename(i.path)
        stem = os.path.splitext(base)[0] if os.path.splitext(base)[1].lower() in (*folders.ENDINGS, *folders.MACHINES) else base

        def go():
            name = self.new_name(f"Convert {base} to {words}", stem + end, "Convert", i, place)
            if name:
                check, do = self.check.get_active(), convert.machine if i.machine else convert.convert
                self.begin(f"Converting {base} to {words}", lambda told, stopped: do(self.h, i.path, form, kind, name, *folders.into(place), check, told, stopped),
                           lambda new: (f"The disks are {' and '.join(new)}." if isinstance(new, list) and len(new) > 1 else f"The copy is {new[0] if isinstance(new, list) else new}.") +
                           (" It has the same contents as the original." if check and not i.machine else ""))
        self.if_off([i], go)

    def machines(self, what):
        """The marked files that a VM can be made of, or [] after saying why there is none. what: what would come out of it."""
        some = self.items()
        if some and some[0].packed:
            self.app.message(f"This is inside of {os.path.basename(folders.box_of(some[0].path)[0])}.", "Copy it out first. Then it can be converted.", Gtk.MessageType.INFO)
            return []
        out = [i for i in some if i.machine or i.image]
        if some and not out:
            self.app.message(f"This can't become {what}.", "Mark a machine of VirtualBox: its .vbox file, or an .ova or .ovf export. A single disk image works too, with the usual settings around it.", Gtk.MessageType.INFO)
        return out

    def convert_vm(self):
        """Go to the page that makes a VM of a machine, with this one filled in."""
        some = self.machines("a VM")
        if len(some) > 1:
            self.app.message("One machine at a time.", "Every new VM has a page of its own, where its settings can be changed. Mark one of them.", Gtk.MessageType.INFO)
        elif some:
            self.app.open_virtualbox(self.uri, some[0].path, {})

    def convert_xml(self, take):
        """Write the marked machines as virt XML to the other side."""
        some = self.machines("virt XML")
        place = self.convert_to("xml", take) if some else ""
        if not place:
            return
        app, uri = self.app, self.uri
        # What the thread of the work can't ask the window for
        cfg, nets, facts = app.cfg, app.network_choices(uri), dict(memory=ai.memory_here(), threads=os.cpu_count() or 2, disk=65536, **app.free_now(uri))
        taken = {v["real"] for v in app.data[uri]["vms"]}

        def write(i, name, told, stopped):
            def make(m):
                stem = clean_name(os.path.splitext(name)[0])
                vm = next(n for n in (stem, *(f"{stem}-{k}" for k in range(2, 999))) if n not in taken)
                return vbox_xml.answers(m, vm, cfg, facts, nets, self.h.os_list())
            return vbox_xml.write(self.h, i.path, take, name, make, *folders.into(place), check, told, stopped)
        check = self.check.get_active()

        def go():
            if len(some) == 1:
                name = self.new_name(f"Convert {some[0].name} to virt XML", folders.new_names(some, ".xml")[0][1], "Convert", some[0], place)
                if name:
                    self.begin(f"Converting {some[0].name} to virt XML", lambda told, stopped: write(some[0], name, told, stopped),
                               lambda new: f"The XML is {new[0]}. Its disk{' is' if len(new) == 2 else 's are'} {' and '.join(new[1:])}." +
                               (" The XML names VirtualBox's own files. Don't start the machine in VirtualBox while a VM with this XML is on, or everything on them can be lost." if take == vbox_xml.ITSELF else ""))
                return
            found = self.sort_out(folders.new_names(some, ".xml"), place)
            if found:
                self.begin_many(f"Converting {len(found[0])} machines to virt XML", found, write, "converted", place, [(i.name, "It is no machine or disk image.") for i in self.items() if i not in some])
        self.if_off(some, go)

    def if_off(self, some, go):
        """Go on with go(), after a question when VirtualBox runs one of these machines now: its disk changes while it is read."""
        machines = [i.path for i in some if i.machine and i.path.lower().endswith(".vbox")]
        if not machines:
            go()
            return

        def look():
            found = []
            for path in machines:
                try:
                    m = virtualbox.read_vbox(path)
                except (image_layers.Unreadable, OSError):
                    continue                    # the work itself says what is wrong with it
                if virtualbox.runs_now(m["uuid"]):
                    found.append(m["name"])
            return found

        def got(on):
            if not self.panes[0].gone and (not on or self.app.ask("Convert a machine that is on?", f"VirtualBox has {' and '.join(on)} open now. The disk changes while it is read, so the copy can be damaged and "
                                                                  "the system on it may not start. Shut it down in VirtualBox first.", "Convert it anyway", danger=True)):
                go()
        self.app.bg(look, got)

    def convert_to(self, form, kind):
        """The place on the other side, or "" after saying why it can't take this format."""
        place = self.target()
        if place and folders.box_of(place):
            self.app.message("The other side is inside of a disk image.", "Choose a folder or a storage pool there. The converted disk can be copied into the image afterwards.", Gtk.MessageType.INFO)
            return ""
        if place and kind == convert.FULL and form == "vmdk" and place.startswith(folders.POOL):
            self.app.message("A storage pool can't take this kind.", "A VMDK of full size is two files that belong together. Choose a folder on the other side, or let it grow.", Gtk.MessageType.INFO)
            return ""
        return place

    def convert_many(self, some, form, kind):
        """Convert all disk images among the marked files. The others are left out, and the message at the end names them."""
        if some[0].packed:
            self.app.message(f"These are inside of {os.path.basename(folders.box_of(some[0].path)[0])}.", "Copy the disk images out of it first. Then they can be converted.", Gtk.MessageType.INFO)
            return
        images = [i for i in some if i.image or i.machine]
        if not images:
            self.app.message("None of them is a disk image.", "Choose files with a format in the list.", Gtk.MessageType.INFO)
            return
        place = self.convert_to(form, kind)
        if place:
            self.if_off(images, lambda: self.convert_these(some, images, form, kind, place))

    def convert_these(self, some, images, form, kind, place):
        """The next step of convert_many(). some: all that is marked, images: what of it has a disk."""
        found = self.sort_out(folders.new_names(images, convert.FORMATS[form][2]), place)
        if found:
            check = self.check.get_active()
            self.begin_many(f"Converting {len(found[0])} {'image' if len(found[0]) == 1 else 'images'} to {convert.FORMATS[form][0]}", found,
                            lambda i, name, told, stopped: (convert.machine if i.machine else convert.convert)(self.h, i.path, form, kind, name, *folders.into(place), check, told, stopped), "converted", place,
                            [(i.name, "It is no disk image.") for i in some if i not in images])

    def weigh_all(self, some, go):
        """The same as weigh() for several: go(the items with their sizes and VMs, folders.Inside of all of them)."""
        self.app.bg(lambda: folders.together(self.h, some), lambda got: self.panes[0].gone or go(got[1], got[0]), f"Looking into {len(some)} files and folders")

    def weigh(self, i, go):
        """Go on with go(item, what is in it). For a folder, look first how much that is, and which VMs have a disk there: the lists only know that of single files."""
        if i.kind != "folder":
            go(i, None)
            return
        self.app.bg(lambda: folders.inside(self.h, i), lambda got: self.panes[0].gone or go(got[1], got[0]), f"Looking into {i.name}",
                    lambda e: self.app.message(f"{i.name} can't be opened.", getattr(e, "strerror", None) or str(e)))

    @staticmethod
    def amount(x):
        """What is in a folder, in words. x: folders.Inside."""
        if x.folders and not x.files and not x.unread:     # several marked entries, all of them folders
            return "1 empty folder" if x.folders == 1 else f"{x.folders} empty folders"
        return "The folder is empty." if not x.files and not x.unread else f"{x.files} {'file' if x.files == 1 else 'files'} with {core.human(x.size)}" + (
            f", and {x.unread} {'folder' if x.unread == 1 else 'folders'} that you can't look into" if x.unread else "")

    def copy(self, moving):
        some, place = self.items(), None
        if some and not (moving and self.is_packed(some[0])):
            place = self.target()
        if not place:
            return
        self.may_change([place] + [i.path for i in some[:1] if moving and i.packed], lambda: self.copy_on(some, place, moving))

    def copy_on(self, some, place, moving):
        """The next step of copy(), after the questions about disk images."""
        if len(some) > 1:
            self.weigh_all(some, lambda some, _all: self.copy_many(some, place, moving))
            return
        i = some[0]
        if i.kind == "folder" and not place.startswith("/"):
            self.app.message("A storage pool has no folders.", "Choose a folder on the other side.", Gtk.MessageType.INFO)
            return
        self.weigh(i, lambda i, _in: self.copy_to(i, place, moving))

    def copy_many(self, some, place, moving):
        """Copy or move several files and folders, each under its own name. The questions come once for all of them, before anything is done."""
        if moving and some[0].path.startswith("/dev/"):
            self.app.message("Hard drives can't be moved.", "Copy them, or convert them.", Gtk.MessageType.INFO)
            return
        text = folders.warning(folders.all_of(some), "move") if moving else ""
        if text and not self.app.ask(f"Move {len(some)} files and folders?", text, "Move them anyway", danger=True):
            return
        on = list(folders.all_of([i for i in some if i.kind == "folder"]).on)
        if on and not moving and not self.app.ask("Copy folders of a VM that is on?", f"{' and '.join(on)} {'are' if len(on) > 1 else 'is'} on and writes to a disk in these folders. "
                                                  "The copy of that disk can be damaged. To get a good one, shut the VM down first, or copy the disk by itself.", "Copy them anyway", danger=True):
            return
        found = self.sort_out(folders.new_names(some), place)
        if found:
            do = folders.move if moving else folders.copy
            self.begin_many(f"{'Moving' if moving else 'Copying'} {len(found[0])} files and folders", found, lambda i, name, told, stopped: do(self.h, i, place, name, told, stopped),
                            "moved" if moving else "copied", place)

    def copy_to(self, i, place, moving):
        """place: where it goes. moving: whether the original goes away."""
        base = os.path.basename(i.path)
        text = folders.warning(i, "move") if moving else ""
        if text and not self.app.ask(f"Move {base}?", text, "Move it anyway", danger=True):
            return
        if i.kind == "folder" and i.on and not moving and not self.app.ask(f"Copy {base}?", f"{' and '.join(i.on)} {'are' if len(i.on) > 1 else 'is'} on and writes to a disk in this folder. "
                                                                           "The copy of that disk can be damaged. To get a good one, shut the VM down first, or copy the disk by itself.", "Copy it anyway", danger=True):
            return
        if moving and i.path.startswith("/dev/"):
            self.app.message("A hard drive can't be moved.", "Copy it, or convert it.", Gtk.MessageType.INFO)
            return
        name = self.new_name(f"{'Move' if moving else 'Copy'} {base}", base + (".img" if i.path.startswith("/dev/") else ""), "Move" if moving else "Copy", i, place)
        old = self.replaced

        def work(told, stopped):
            if old:
                folders.delete(self.h, old)
            return (folders.move if moving else folders.copy)(self.h, i, place, name, told, stopped)
        if name:
            self.begin(f"{'Moving' if moving else 'Copying'} {base}", work,
                       lambda new: f"It is now {new}." if moving else f"The copy is {new}.")

    def now(self, what, fn, wanted=""):
        """Something that takes no time. The panes look again afterwards."""
        try:
            fn()
        except (core.HostError, OSError, core.libvirt.libvirtError) as e:
            self.app.message(what, getattr(e, "strerror", None) or str(e))
        for x in self.panes:
            x.again([wanted] if wanted and x is self.active else [])

    def later(self, what, doing, fn, wanted=""):
        """The same as now() for a disk image, where it takes a moment."""
        def after(e=None):
            if e:
                self.app.message(what, getattr(e, "strerror", None) or str(e))
            for x in self.panes:
                if not x.gone:
                    x.again([wanted] if wanted and not e and x is self.active else [])
        self.app.bg(fn, lambda _r: after(), doing, after)

    def rename(self):
        i = self.item()
        if i is None or self.is_packed(i):
            return
        if i.packed:
            self.may_change([i.path], lambda: self.rename_it(i))
        else:
            self.weigh(i, lambda i, _in: self.rename_it(i))

    def rename_it(self, i):
        if i.path.startswith("/dev/"):
            self.app.message("A hard drive can't be renamed.", kind=Gtk.MessageType.INFO)
            return
        if not i.packed and not os.access(os.path.dirname(i.path), os.W_OK):         # said before the question about VMs, which would be for nothing
            self.app.message("A storage pool can't give a file another name.", "Copy it under the new name with Copy, and delete the old one.", Gtk.MessageType.INFO)
            return
        text = folders.warning(i, "rename")
        if text and not self.app.ask(f"Rename {os.path.basename(i.path)}?", text, "Rename it anyway", danger=True):
            return
        a = self.app.ask_form(f"Rename {os.path.basename(i.path)}", lambda f: f.entry("name", "New name", os.path.basename(i.path)), "Rename")
        name = a["name"].strip() if a else ""
        if name and "/" not in name and name != readable(os.path.basename(i.path)):
            new = os.path.join(os.path.dirname(i.path), name)
            if i.packed:
                self.later("It was not renamed.", f"Renaming {i.name}", lambda: folders.rename(self.h, i, new), new)
            else:
                self.now("It was not renamed.", lambda: folders.rename(self.h, i, new), new)

    def new_folder(self):
        place = self.active.place
        if not place.startswith("/"):
            self.app.message("A folder can't be made here.", "A storage pool has no folders. Another place for disks can be added under Settings, Storage and files.", Gtk.MessageType.INFO)
            return
        if why := folders.fixed(place):
            self.app.message("A folder can't be made here.", why, Gtk.MessageType.INFO)
            return
        self.may_change([place], lambda: self.new_folder_in(place))

    def new_folder_in(self, place):
        a = self.app.ask_form("New folder", lambda f: f.entry("name", "Name", ""), "Create")
        if a and a["name"].strip() and "/" not in a["name"]:
            new = os.path.join(place, a["name"].strip())
            (self.later if folders.image_of(place) else lambda what, _doing, fn, wanted: self.now(what, fn, wanted))(
                "The folder was not made.", f"Making {os.path.basename(new)}", lambda: folders.new_folder(place, os.path.basename(new)), new)

    def delete(self):
        some = self.items()
        if not some or self.is_packed(some[0]):
            return
        i = some[0]
        if i.path.startswith("/dev/"):
            self.app.message("A hard drive can't be deleted here.", kind=Gtk.MessageType.INFO)
            return
        self.may_change([i.path] if i.packed else [], lambda: self.weigh_all(some, self.delete_many) if len(some) > 1 else self.weigh(i, self.delete_it))

    def delete_many(self, some, x):
        """Ask once, and delete all of them. x: folders.Inside of them together."""
        first = ", ".join(os.path.basename(i.path) for i in some[:8]) + (f" and {len(some) - 8} more" if len(some) > 8 else "")
        # The number first, because more can be marked than the list has room for
        text = f"{first}.\n\n{self.amount(x)} {'is' if x.files == 1 and not x.unread else 'are'} deleted for good" + (", also what is in the folders" if x.folders else "") + ". Nothing goes to the trash. " + folders.warning(folders.all_of(some), "delete")
        if self.app.ask(f"Delete these {len(some)}" + (" and everything in them?" if x.folders else " files?"), text.strip(), "Delete", danger=True):
            self.begin(f"Deleting {len(some)} files and folders", lambda told, stopped: folders.for_each(some, lambda i, _told, _stopped: folders.delete(self.h, i), "deleted", told, stopped) and [],
                       lambda _new: f"All {len(some)} were deleted.", many=True)

    def delete_it(self, i, x):
        """Ask, and delete. x: folders.Inside of a folder, else None."""
        base = os.path.basename(i.path)
        if x and os.path.islink(i.path):        # what it leads to is another folder, which stays
            if self.app.ask(f"Delete the link {base}?", " ".join(t for t in (f"It leads to {os.path.realpath(i.path)}. Only the link is deleted, and that folder stays.", folders.warning(i, "move")) if t), "Delete", danger=True):
                self.now("It was not deleted.", lambda: folders.delete(self.h, i))
            return
        text = f"{core.human(i.size)} are deleted for good. It does not go to the trash." if not x else self.amount(x) if not x.files and not x.unread else \
            self.amount(x) + " are deleted for good, also what is in folders further down. Nothing goes to the trash."
        if not self.app.ask(f"Delete {base}?" if not x or not x.files else f"Delete {base} and everything in it?", " ".join(t for t in (text, folders.warning(i, "delete")) if t), "Delete", danger=True):
            return
        if i.packed:
            self.later("It was not deleted.", f"Deleting {base}", lambda: folders.delete(self.h, i))
            return
        if not x:
            self.now("It was not deleted.", lambda: folders.delete(self.h, i))
            return

        def after(e=None):
            if e:
                self.app.message("Not all of it was deleted.", f"What was deleted until then is gone. {e}")
            for p in self.panes:
                if not p.gone:
                    p.again()
        self.app.bg(lambda: folders.delete(self.h, i), lambda _r: after(), f"Deleting {base}", after)      # it can take long, so the window doesn't wait

    def about(self):
        """Everything that is known about an image. Of several files, how much they are together."""
        if len(some := self.active.chosen) > 1:
            self.weigh_all(some, lambda some, x: self.app.message(f"{len(some)} are marked", self.amount(x) + (f", also in {x.folders} {'folder' if x.folders == 1 else 'folders'}" if x.folders and x.files else "") + "." + (
                f"\nDisks of {', '.join(folders.all_of(some).users)} are among them." if folders.all_of(some).users else ""), Gtk.MessageType.INFO))
            return
        i = self.item()
        if i is None:
            return
        if i.kind == "folder":
            self.weigh(i, lambda i, x: self.app.message(i.name, f"{self.amount(x)}\n{i.path}" + (f"\nDisks of {', '.join(i.users)} are in it." if i.users else ""), Gtk.MessageType.INFO))
            return
        if i.packed or i.kind == folders.ZIP:
            self.app.message(i.name, f"{core.human(i.size)}, " + (f"in {os.path.basename(folders.box_of(i.path)[0])}. Copy brings it to the other side." if i.packed else "a .zip file. A double click opens it like a folder."), Gtk.MessageType.INFO)
            return
        if not i.image:
            self.app.message(i.name, f"{i.words or 'A file'}, {core.human(i.size)}. It can't be converted.", Gtk.MessageType.INFO)
            return

        def got(x):
            used = f"\nUsed by {', '.join(i.users)}" + (", which is on" if i.on else "") if i.users else ""
            self.app.message(os.path.basename(i.path), f"{convert.name_of(x['kind'])}, a disk of {core.human(x['full'])}"
                             + (f", which takes {core.human(x['used'])}" if x["used"] is not None else "") + f"\n{i.path}{used}" + "".join("\n" + n for n in x["notes"]), Gtk.MessageType.INFO)
        self.app.bg(lambda: convert.facts(self.h, i.path), got, failed=lambda e: self.app.message(f"{i.name} can't be read.", str(e)))
