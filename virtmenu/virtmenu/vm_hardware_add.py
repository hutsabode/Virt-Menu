"""Add Hardware as in virt-manager: the kinds of devices at the left, the fields of the chosen one at the right with the views Details and XML, and Cancel and Finish below.

What the fields make is shown in the view XML before anything is added, and can be changed there. A running VM gets the device at once where that is possible."""
import copy
import os

from gi.repository import GLib, Gtk, Pango

from . import core, drivers, gpu, possible
from .core import human
from . import vm_hardware as hw

from .pick_drive import DrivePicker
from .ui import ABOVE, SIDE, Scroll, Sunken, XmlEditor, XmlPage, button, clear, label, row
from .vm_hardware_pages import (ACTIONS, CACHE, DISCARD, POLICIES, READERS, SCSI, SOUNDS, USB, VIDEOS, WATCHDOGS, DEFAULT, HardwareView, Sheet, bus_choices, nic_models)

# (key, name, icon) in virt-manager's order
KINDS = [("storage", "Storage", "drive-harddisk-symbolic"), ("controller", "Controller", hw.KINDS["controller"]), ("network", "Network", hw.KINDS["interface"]), ("input", "Input", hw.KINDS["input"]),
         ("graphics", "Graphics", hw.KINDS["graphics"]), ("sound", "Sound", hw.KINDS["sound"]), ("serial", "Serial", hw.KINDS["serial"]), ("parallel", "Parallel", hw.KINDS["parallel"]),
         ("console", "Console", hw.KINDS["console"]), ("channel", "Channel", hw.KINDS["channel"]), ("usb", "USB Host Device", "media-removable-symbolic"),
         ("pci", "PCI Host Device", hw.KINDS["hostdev"]), ("mdev", "MDEV Host Device", hw.KINDS["hostdev"]), ("video", "Video", hw.KINDS["video"]), ("watchdog", "Watchdog", hw.KINDS["watchdog"]),
         ("filesystem", "Filesystem", hw.KINDS["filesystem"]), ("smartcard", "Smartcard", hw.KINDS["smartcard"]), ("redirdev", "USB Redirection", hw.KINDS["redirdev"]), ("tpm", "TPM", hw.KINDS["tpm"]),
         ("rng", "RNG", hw.KINDS["rng"]), ("panic", "Panic Notifier", hw.KINDS["panic"]), ("vsock", "VirtIO VSOCK", hw.KINDS["vsock"])]
DEVICES = [("disk", "Disk device"), ("cdrom", "CDROM device"), ("floppy", "Floppy device"), ("lun", "LUN Passthrough")]
INPUTS = [(f"{t} {b}", hw.input_name(dict(type=t, bus=b))) for t, b in (("tablet", "usb"), ("mouse", "usb"), ("keyboard", "usb"), ("keyboard", "virtio"), ("tablet", "virtio"))]
CHARS = {"serial": ("pty", "file", "unix", "tcp"), "parallel": ("pty", "file", "unix"), "console": ("pty",), "channel": ("spicevmc", "spiceport", "qemu-vdagent", "pty", "file", "unix")}
CONTROLLERS = [(k, hw.CONTROLLERS[k]) for k in ("scsi", "usb", "virtio-serial", "ccid", "sata")]


class AddView(HardwareView):
    """The page. It shares the fields for displays, networks, folders and the like with the page Hardware."""

    def __init__(self, app, uri, uuid, key):
        super().__init__(app, uri, uuid, key)
        self.make = None                                # gives the new devices as the fields say, for the view XML and for Finish
        self.own_finish = None                          # what Finish does instead, for a kind that has questions of its own
        self.fresh = None                               # (pool, name, GiB, format) of a disk image that Finish has to make first
        self.acts.foreach(lambda w: w.destroy())
        self.finish_b = button("Finish", self.finish, "suggested-action")
        self.acts.pack_end(self.finish_b, False, False, 0)
        self.acts.pack_end(button("Cancel", self.back), False, False, 0)
        # The button for adding belongs to the other page
        self.list.get_ancestor(Sunken).get_parent().get_children()[1].destroy()

    # -- what works otherwise than on the page Hardware ----------------------------

    def begin(self):
        self.app.hardware_view = self
        self.stack.connect("notify::visible-child-name", self.turned)
        self.root, self.state = self.h.xml(self.uuid), core.state_of(self.h.dom(self.uuid))
        self.filling = True
        for key, text, icon in KINDS:
            line = Gtk.Box(spacing=8, margin_start=SIDE, margin_end=SIDE, margin_top=ABOVE, margin_bottom=ABOVE)
            line.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU), False, False, 0)
            line.pack_start(Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END, width_chars=18), True, True, 0)
            r = Gtk.ListBoxRow()
            r.key, r.text = key, text
            r.add(line)
            self.list.add(r)
        self.list.show_all()
        self.mark()
        self.filling = False
        self.show_part()
        self.app.bg(lambda: (hw.ask_caps(self.h, self.root), hw.networks(self.h)), self.learned, failed=lambda _e: self.learned((hw.Caps(), [])))

    def busy(self):
        """What is half filled in here is no change of the VM. Only XML that was typed is worth a question."""
        ed = self.app.editor
        return ed is not None and ed.text != ed.original

    def leave(self, then=None):
        if self.busy() and not self.app.ask("Leave without adding it?", "Your changes to the XML are lost.", "Leave"):
            return False
        self.app.editor = None
        return True

    def clicked(self, _w, _ev):
        return False

    def menu(self, _ev):
        return True

    def dev(self):
        return None

    def show_buttons(self):
        """Both buttons always work. What is missing is said by Finish."""

    def back(self):
        self.app.go(f"hardware|{self.uri}|{self.uuid}")

    def chose(self, _list, line):
        if self.filling or line is None or line.key == self.key:
            return
        want = line.key

        def go():
            if self.leave():
                self.key = want
                self.show_part()
            else:
                self.filling = True
                self.mark()
                self.filling = False
            return False
        GLib.idle_add(go) if self.busy() else go()

    def show_part(self):
        self.sheet = self.app.editor = self.make = self.fresh = self.own_finish = None
        clear(self.details)
        clear(self.xml)
        self.filling = True
        self.mark()
        self.filling = False
        if self.caps is None:
            self.details.pack_start(label("Loading…", "dim-label"), False, False, 12)
        else:
            s = self.sheet = Sheet(next(t for k, t, _i in KINDS if k == self.key))
            self.make = getattr(self, "new_" + self.key, lambda s: self.new_char(s, self.key))(s)
            s.ready = True
            self.details.pack_start(s, True, True, 0)
        self.details.show_all()
        if self.stack.get_visible_child_name() == "xml":
            self.turned()

    def turned(self, *_):
        """The view XML shows what Finish would add. Going back to Details drops what was typed there, after a question."""
        app = self.app
        if self.stack.get_visible_child_name() != "xml":
            if self.busy():
                GLib.idle_add(lambda: (self.leave() or self.stack.set_visible_child_name("xml")) and False)
            else:
                app.editor = None
            return
        if app.editor or not self.make:
            return
        clear(self.xml)
        wrong = self.sheet.wrong()
        if wrong:
            self.xml.pack_start(label(f"{wrong} Then its XML shows here.", "dim-label"), False, False, 12)
        else:
            devs = self.make()
            # More than one device needs something around it, because XML has one outermost element
            top = devs[0] if len(devs) == 1 else hw.tree("devices", {}, *map(copy.deepcopy, devs))
            ed = XmlEditor(hw.ET.tostring(top, encoding="unicode"), None if not devs else lambda _t: self.finish(), [("Finish adds what stands here.", "dim-label")])
            ed.what = "the XML of the new device"
            ed.save_button.hide()                       # Finish stands below already. Ctrl+S still works
            ed.save_button.set_no_show_all(True)
            app.editor = ed
            self.xml.pack_start(XmlPage(ed), True, True, 0)
        self.xml.show_all()

    # -- Finish ----------------------------------------------------------------------

    def finish(self):
        """Add the device. First come the questions: what is missing, and who else has it."""
        s, h, app, ed = self.sheet, self.h, self.app, self.app.editor
        if not s:
            return
        if ed is None and s.wrong():
            app.message("Something is missing.", s.wrong(), Gtk.MessageType.INFO)
            return
        if ed is None and self.own_finish:
            self.own_finish()
            return
        try:
            if ed is not None:
                top = hw.ET.fromstring(ed.text)
                devs = list(top) if top.tag == "devices" else [top]
            else:
                devs = self.make()
        except hw.ET.ParseError as e:
            app.message("This is not valid XML.", str(e), Gtk.MessageType.INFO)
            return
        fresh = self.fresh
        disks = [hw.get(d, "source/@file") or hw.get(d, "source/@dev") for d in devs if d.tag == "disk"]
        path = next(iter(disks), "") if not fresh else ""

        def work(later):
            made = None
            if fresh:
                made = h.create_volume(*fresh)
            try:
                hw.add(h, self.uuid, devs, later)
            except Exception:
                if made is not None:                    # nobody would find it again
                    core._try(made.delete)
                raise

        def failed(e):
            if isinstance(e, hw.NotNow):
                if app.ask("Add it for the next start?", f"This device could not be attached to the running machine. Would you like to make the device available after the next guest shutdown?\n\n{e}",
                           "Add it"):
                    go(True)
            else:
                app.message("Adding it did not work.", str(e))

        def done(_r):
            app.poll()
            app.editor = None
            keys = [k for k, _t, _i in hw.rows(h.xml(self.uuid))]
            new = next((k for k in keys if k not in had and k.split("-")[0] == devs[-1].tag), "")
            app.go(f"hardware|{self.uri}|{self.uuid}|{new}" if new else f"hardware|{self.uri}|{self.uuid}")
        had = [k for k, _t, _i in hw.rows(self.root)]

        def go(later=False):
            app.bg(lambda: work(later), done, "Adding the device", failed)

        def asked(risks):
            if not risks or app.ask("Add it all the same?", "\n\n".join(risks), "Add it"):
                app.with_access(self.uri, [path] if path else [], lambda: app.ask_second(self.uri, self.uuid, path, go))
        app.bg(lambda: self.risks_of(devs) + s.risks(h), asked, failed=failed)

    def risks_of(self, devs):
        """What can go wrong with these. In the background."""
        out, h = [], self.h
        for d in devs:
            if d.tag == "hostdev" and (names := hw.users_of(h, self.uuid, d)):
                out.append(f"This hardware is already in use by {' and '.join(names)}. Two VMs that have it can't run at the same time.")
            if d.tag == "interface":
                net = hw.get(d, "source/@network")
                if any(n == net and not on for n, _t, _g, on in self.nets):
                    out.append(f"The virtual network '{net}' is not active. The VM does not start until it is. You can turn it on under Networking.")
                mac = hw.get(d, "mac/@address")
                if mac and not h.free_mac(mac.lower(), self.uuid):
                    out.append(f"Another VM has the MAC address {mac}, too. Together on one network, both would lose their connection.")
            if d.tag == "graphics" and any(g.get("type") == d.get("type") for g in self.root.findall("devices/graphics")):
                out.append(f"This VM has a display of the type {hw.screen_name(d.get('type'))} already. QEMU does not start a VM with two of the same type.")
            if d.tag == "tpm" and self.root.find("devices/tpm") is not None or d.tag == "vsock" and self.root.find("devices/vsock") is not None:
                out.append("A VM can have only one of these, and this one has it already. libvirt will refuse a second one.")
        return out

    # -- the kinds: each makes its fields and returns a function that gives the devices ---------------------------------

    def new_storage(self, s):
        """A new image, or one that is there. The new one is only made by Finish."""
        root, h, app, state = self.root, self.h, self.app, {}
        pools = [q["name"] for q in app.data[self.uri]["pools"] if q["active"]]
        best = possible.disk_type_for(root, drivers.seen().get(self.uuid) if h.local else None)      # the fastest that this VM is known to have a driver for
        s.section()
        f = s.form
        way = f.combo("way", "Storage", [("new", "Create a disk image for the virtual machine"), ("own", "Select or create custom storage"),
                                         *([("drive", "Use a hard drive of this computer")] if h.local else [])])
        f.spin("size", "Size (GiB)", 20, 1, 65536)
        room = f._add("room", "", label("", "dim-label"), "")
        pool = f.combo("pool", "Storage pool", pools or [("", "Default")], "default" if "default" in pools else None)
        path = f.path("path", "Path", "", browse=h.local)
        if h.local:
            f.drive("drive", "Hard drive", DrivePicker(app))
        manage = f._add("manage", "", row(button("Manage storage pools…", lambda: app.go(f"pools|{self.uri}"))), "")
        device = f.combo("device", "Device type", DEVICES)
        bus = f.combo("bus", "Bus type", [])
        unsure = s.warn()
        s.section("Advanced options", folded=True)
        g = s.form
        g.combo("cache", "Cache mode", CACHE)
        g.combo("discard", "Discard mode", DISCARD)
        g.check("readonly", "Readonly")
        g.check("shareable", "Shareable")
        g.check("removable", "Removable")
        g.entry("serial", "Serial")
        del manage

        def space(*_):
            """How much room the chosen pool has."""
            name = f["pool"]

            def known(free):
                if not room.in_destruction() and f["pool"] == name:
                    room.set_text(f"{human(free)} available there")
            app.bg(lambda: (h.open().storagePoolLookupByName(name) if name else h.pool_for_new_disks()).info()[3], known, failed=lambda _e: room.in_destruction() or room.set_text(""))

        def show(*_):
            kind = f["device"]
            f.show_rows(kind == "disk", "way")
            new = kind == "disk" and f["way"] == "new"
            f.show_rows(new, "size", "room", "pool")
            drive = kind == "disk" and f["way"] == "drive"
            f.show_rows(drive, *(["drive"] if h.local else []))
            f.show_rows(not new and not drive, "path", "manage")
            unsure("This VM is not known to have a driver for VirtIO. Windows gets it from the driver disc, and does not see the disk before that." if kind == "disk" and f["bus"] == "virtio" and best != "virtio" else "")
            g.show_rows(f["bus"] == "usb", "removable")

        def buses(*_):
            """The connections for this device. virt-manager starts with the one that new disks of this VM would get: the kind that its other disks have."""
            bus.remove_all()
            choices = bus_choices(self.caps, f["device"])
            for b, text in choices:
                bus.append(b, text)
            have = [hw.get(d, "target/@bus") for d in root.findall("devices/disk") if d.get("device", "disk") == f["device"]]
            first = [*have, best if f["device"] == "disk" else "sata" if hw.chipset(root) == "q35" else "ide", choices[0][0] if choices else ""]
            bus.set_active_id(next((b for b in first if b in [c[0] for c in choices]), None))
            show()
        way.connect("changed", show)
        bus.connect("changed", show)
        device.connect("changed", buses)
        pool.connect("changed", space)
        buses()
        space()
        path.entry.connect("changed", lambda _w: state.pop("format", None))

        def where_from():
            """The image or the drive that is there already."""
            return f["drive"] if h.local and f["device"] == "disk" and f["way"] == "drive" else f["path"]

        def is_new():
            return f["device"] == "disk" and f["way"] == "new"

        def make():
            more = {"driver/@cache": g["cache"], "driver/@discard": g["discard"], "readonly/?": g["readonly"], "shareable/?": g["shareable"], "serial/#": g["serial"],
                    **({"target/@removable": "on" if g["removable"] else "off"} if f["bus"] == "usb" else {})}
            self.fresh = None
            if is_new():
                kind = app.cfg["disk_format"]
                where = h.open().storagePoolLookupByName(f["pool"]) if f["pool"] else h.pool_for_new_disks()
                name, have = root.findtext("name"), {v.name() for v in where.listAllVolumes()}
                file = next(n for i in range(1, 9999) if (n := f"{name}-{i}.{kind}") not in have)
                self.fresh = where.name(), file, f["size"], kind
                at, fresh = f"{hw.ET.fromstring(where.XMLDesc(0)).findtext('target/path')}/{file}", kind != "raw"
            else:
                at, fresh = where_from(), False
                kind = hw.disk_format(at, h) if f["device"] not in ("cdrom",) else "raw"
            return [*(hw.new_scsi(root) if f["bus"] == "scsi" else []), hw.new_disk(root, f["device"], f["bus"], at, kind, more, fresh)]
        s.wrong = lambda: "" if is_new() or where_from() or f["device"] in ("cdrom", "floppy") else "Choose the image or the drive."
        if h.local:
            s.heading("USB sticks from a file")
            s.add_row(app.stick_adders(self.uri, self.uuid))
        return make

    def new_controller(self, s):
        f = s.form
        kind = f.combo("type", "Type", CONTROLLERS)
        model = f.combo("model", "Model", SCSI)
        note = s.warn()

        def show(*_):
            model.remove_all()
            for k, text in {"usb": USB, "scsi": SCSI}.get(f["type"], [DEFAULT]):
                model.append(k, text)
            model.set_active(0)
            f.show_rows(f["type"] in ("usb", "scsi"), "model")
            note("This VM has a USB controller already. libvirt may refuse another one. The kind of the present one is changed on its own page."
                 if f["type"] == "usb" and any(c.get("type") == "usb" for c in self.root.findall("devices/controller")) else "")
        kind.connect("changed", show)
        show()
        return lambda: hw.usb_controllers(f["model"]) if f["type"] == "usb" else [hw.tree("controller", dict(type=f["type"], model=f["model"]))]

    def new_network(self, s):
        source, f = self.nic_fields(s), s.form
        mac = "52:54:00:" + ":".join(f"{x:02x}" for x in os.urandom(3))
        have = [hw.get(n, "model/@type") for n in self.root.findall("devices/interface")]
        f.combo("model", "Device model", nic_models(self.root), next(iter(have), "virtio"))
        f.entry("mac", "MAC address", mac, width=20)
        s.wrong = lambda: s.nic_wrong() or ("" if hw.re.fullmatch(r"([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", f["mac"]) else "A MAC address looks like 52:54:00:12:34:56.")
        return lambda: [hw.new_nic(source(), f["model"], f["mac"])]

    def new_input(self, s):
        s.form.combo("kind", "Type", INPUTS)
        return lambda f=s.form: [hw.tree("input", dict(zip(("type", "bus"), f["kind"].split(), strict=True)))]

    def new_graphics(self, s):
        read = self.screen_fields(s)
        return lambda: [hw.new_screen(*read())]

    def new_sound(self, s):
        s.form.combo("model", "Model", SOUNDS, "ich9" if hw.chipset(self.root) == "q35" else "ich6")
        return lambda f=s.form: [hw.tree("sound", dict(model=f["model"]))]

    def new_char(self, s, tag):
        """A serial or parallel port, a console or a channel. The fields depend on where it leads."""
        f = s.form
        kind = f.combo("type", "Device Type", [(k, f"{hw.CHARS[k]} ({k})") for k in CHARS[tag]], "pty")
        f.path("path", "Path", "", browse=False)
        f.entry("host", "Address", "127.0.0.1", "Other computers reach the port only with 0.0.0.0 here. It has no password.")
        f.spin("port", "Port", 4555, 1, 65535)
        f.check("listens", "The VM waits for the connection", True, "When it is off, it connects to a program that waits at that address.")
        f.combo("target", "Target", [("virtio", "VirtIO"), ("serial", "Serial port")])
        auto = f.check("auto", "Auto socket", True)
        f.entry("channel", "Channel", "org.spice-space.webdav.0")
        name = f.combo("name", "Name", list(hw.CHANNELS), "org.qemu.guest_agent.0", free=True)
        f.check("clipboard", "Share clipboard", True)

        def show(*_):
            t = f["type"]
            f.show_rows(t == "unix" and tag == "channel", "auto")
            f.show_rows(t == "file" or t == "unix" and not (tag == "channel" and f["auto"]), "path")
            f.show_rows(t == "tcp", "host", "port", "listens")
            f.show_rows(tag == "console", "target")
            f.show_rows(t == "spiceport", "channel")
            f.show_rows(tag == "channel" and t not in ("spicevmc", "qemu-vdagent"), "name")
            f.show_rows(t == "qemu-vdagent", "clipboard")

        def usual(*_):
            """The name that such a channel always has."""
            name.get_child().set_text({"spiceport": "org.spice-space.webdav.0"}.get(f["type"], "org.qemu.guest_agent.0"))
            show()
        kind.connect("changed", usual)
        auto.connect("toggled", show)
        show()
        own = lambda: f["type"] == "unix" and tag == "channel" and f["auto"]
        s.wrong = lambda: "Type the address." if f["type"] == "tcp" and not f["host"] else "Type the path of the file or socket." if f["type"] in ("file", "unix") and not own() and not f["path"] else ""
        s.risks = lambda _h: ["The Spice agent works only together with a Spice display, which this VM doesn't have."] if f["type"] in ("spicevmc", "spiceport") and \
            not any(g.get("type") == "spice" for g in self.root.findall("devices/graphics")) else []
        return lambda: [hw.new_char(tag, f["type"], "" if own() else f["path"], "com.redhat.spice.0" if f["type"] in ("spicevmc", "qemu-vdagent") else f["name"], f["channel"], f["clipboard"],
                                    (f["host"], f["port"], f["listens"]), f["target"])]

    def host_part(self, s, kind, title):
        """Real hardware: a list of what that computer has."""
        f, found = s.form, {}
        store = Gtk.ListStore(str, str)
        view = Gtk.TreeView(model=store, headers_visible=False)
        cell = Gtk.CellRendererText(ellipsize=Pango.EllipsizeMode.END)
        view.append_column(Gtk.TreeViewColumn("", cell, text=1))
        view.set_tooltip_column(1)
        inside = Scroll(min_content_height=260, vexpand=True)
        inside.add(view)
        s.add_row(Sunken(inside, title), True)
        said = s.add_row(label("Loading…", "dim-label"))
        if kind == "usb_device":
            f.combo("policy", "Startup Policy", POLICIES)

        def loaded(parts):
            if said.in_destruction():
                return
            for name, text, cap, many in parts:
                found[name] = cap, many
                store.append([name, text])
            said.set_text("" if parts else "No Devices Available")
        self.app.bg(lambda: hw.host_parts(self.h, kind), loaded, failed=lambda e: said.in_destruction() or said.set_text(str(e)))

        def chosen():
            _m, it = view.get_selection().get_selected()
            return store[it][0] if it else ""
        s.wrong = lambda: "" if chosen() else "Choose a device in the list."
        s.chosen = chosen

        def make():
            cap, many = found[chosen()]
            return [hw.new_hostdev(cap, many, f["policy"] if kind == "usb_device" else "")]
        return make

    def new_usb(self, s):
        return self.host_part(s, "usb_device", "USB Host Device")

    def new_mdev(self, s):
        return self.host_part(s, "mdev", "MDEV Host Device")

    def new_pci(self, s):
        """virt-manager adds the one device that is chosen. A card is often wired together with others, and the VM only starts when all of them come along. So this says it, and offers them.

        For the VMs of this computer it goes further, see add_pci.py: Finish makes a passthrough setup, which unmounts a disk before the VM takes it, and gives everything back."""
        if self.uri == gpu.URI:
            slot = s.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6))
            self.own_finish, chosen = self.app.add_pci_part(self.uri, self.uuid, slot)
            s.wrong = lambda: "" if chosen() else "Tick a device first. What the VM has already is marked in the list."
            return lambda: [hw.new_hostdev(hw.ET.fromstring(self.h.open().nodeDeviceLookupByName(core.node_of_pci(a)).XMLDesc(0)).find("capability")) for a in chosen()]
        make, h = self.host_part(s, "pci", "PCI Host Device"), self.h
        s.section()
        f, group = s.form, {}
        f.check("all", "Also add everything that is wired together with it (its IOMMU group)", True)

        def together():
            """The device and, with the tick, the others of its group that the VM doesn't have yet."""
            first = make()
            if not f["all"]:
                return first
            name = s.chosen()
            if name not in group:
                group[name] = [n for n in core._try(lambda: h.node_group(name), [name]) if n != name]
            has = {hw.pci_address(d) for d in self.root.findall("devices/hostdev") if d.get("type") == "pci"}
            more = [hw.new_hostdev(hw.ET.fromstring(h.open().nodeDeviceLookupByName(n).XMLDesc(0)).find("capability")) for n in group[name]]
            return [*[d for d in more if hw.pci_address(d) not in has], *first]
        s.risks = lambda _h: ["That computer can't use the hardware while the VM runs, and virtual-virtman can't see what it needs itself. If its own disk, its only network connection or its only "
                              "graphics card is among this, that computer can freeze or be out of reach when the VM starts."]
        return together

    def new_video(self, s):
        s.form.combo("model", "Model", VIDEOS, "virtio")
        return lambda f=s.form: [hw.tree("video", {}, hw.tree("model", dict(type=f["model"])))]

    def new_watchdog(self, s):
        s.form.combo("model", "Model", WATCHDOGS)
        s.form.combo("action", "Action", ACTIONS)
        return lambda f=s.form: [hw.tree("watchdog", dict(model=f["model"], action=f["action"]))]

    def new_filesystem(self, s):
        read = self.folder_fields(s)

        def make():
            kind, folder, name, only = read()
            d = hw.tree("filesystem", dict(type="mount"), hw.tree("source", dict(dir=folder)), hw.tree("target", dict(dir=name)), *([hw.tree("readonly")] if only else []))
            hw.set_folder_driver(None, d, kind)
            return [d]
        return make

    def new_smartcard(self, s):
        s.form.combo("mode", "Mode", READERS)

        def make(f=s.form):
            d = hw.tree("smartcard")
            hw.set_card_reader(None, d, f["mode"])
            return [d]
        return make

    def new_redirdev(self, s):
        s.form.combo("type", "Type", [("spicevmc", "Spice channel")])
        s.risks = lambda _h: [] if any(g.get("type") == "spice" for g in self.root.findall("devices/graphics")) else [
            "USB redirection works only together with a Spice display, which this VM doesn't have."]
        return lambda f=s.form: [hw.tree("redirdev", dict(bus="usb", type=f["type"]))]

    def new_tpm(self, s):
        read = self.tpm_fields(s)

        def make():
            kind, model, version, path = read()
            back = hw.tree("backend", dict(type=kind, version=version if kind == "emulator" else ""), *([hw.tree("device", dict(path=path))] if kind == "passthrough" else []))
            return [hw.tree("tpm", dict(model=model), back)]
        return make

    def new_rng(self, s):
        s.form.entry("device", "Host Device", "/dev/urandom")

        def make(f=s.form):
            back = hw.tree("backend", dict(model="random"))
            back.text = f["device"]
            return [hw.tree("rng", dict(model="virtio"), back)]
        s.wrong = lambda f=s.form: "" if f["device"] else "Type where the random numbers come from, such as /dev/urandom."
        return make

    def new_panic(self, s):
        s.form.combo("model", "Model", [DEFAULT, *(self.caps.values("devices/panic", "model") or ["isa", "hyperv", "pvpanic"])])
        return lambda f=s.form: [hw.tree("panic", dict(model=f["model"]))]

    def new_vsock(self, s):
        read = self.vsock_fields(s)

        def make():
            d = hw.tree("vsock", dict(model="virtio"))
            hw.set_cid(None, d, read())
            return [d]
        return make


class AddHardwarePages:
    """The window's part of it."""

    def page_addhardware(self, uri, uuid, key="storage"):
        return AddView(self, uri, uuid, key)
