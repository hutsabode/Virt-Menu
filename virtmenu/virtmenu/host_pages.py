"""Pages for connections, host details, networks, storage and preferences."""
import os
import re
import xml.etree.ElementTree as ET

from gi.repository import Gtk

from . import bridge, connect, core, distro, gpu, usb
from .cards import ask_card, yes_or_cancel
from .distro import HOST
from .graphs import Graphs, host_sampler
from .ui import Form, Page, Table, OnOff, XmlEditor, XmlPage, beside, button, label, narrow, row


class HostPages:
    """The pages that are about a computer and not about one VM."""
    def page_home(self):
        """The first page for someone new: the things most people come for."""
        p = Page("virtual-virtman", "Pick something in the menu. Right-click a VM there to run, suspend, clone, move or delete it. A running VM's screen opens right here and "
                 "resizes with this window.")
        uri = next(iter(self.hosts), None)
        if uri:
            p.add_row(button("Create a virtual machine", lambda: self.go(f"create|{uri}"), "suggested-action")).set_halign(Gtk.Align.START)
        if "qemu:///system" in self.hosts:
            p.add_row(button("Set up GPU passthrough automatically", lambda: self.go("gpu-auto"))
                      ).set_halign(Gtk.Align.START)
        p.add_row(button("Connect to other computers with VMs", lambda: self.go("connect"))).set_halign(Gtk.Align.START)
        p.add_row(button("Connect to a remote desktop", lambda: self.go("newremote"))).set_halign(Gtk.Align.START)
        if uri:
            p.add_row(button("See what this computer has", lambda: self.go(f"host|{uri}"))).set_halign(Gtk.Align.START)
        return p

    # -- connections -----------------------------------------------------

    def page_connections(self):
        """The computers whose VMs are in the menu, and adding another one. Which fields are shown depends on the type, so that nobody has to guess
        what to leave empty."""
        p = Page("Connections", "Manage VMs on this computer, or on another Linux computer over SSH.")
        table = Table(["Computer", "Address", "Status"], [
            ((h.label, u, "Connected" if isinstance(self.data.get(u), dict) else self.data.get(u) or "Connecting"), u)
            for u, h in self.hosts.items()], height=140)

        def remove():
            u = table.selected
            if not u:
                self.message("Select a connection in the list first.")
            elif self.ask(f"Remove {self.hosts[u].label} from the menu?", "Nothing on that computer changes.",
                              "Remove"):
                self.set_connections([x for x in self.cfg["connections"] if x != u])
        def wrong():
            self.go(f"connfault|{table.selected}") if table.selected else self.message("Select a connection in the list first.")
        p.add_row(table)
        p.add_row(row(button("Remove", remove), button("Find what's wrong", wrong)))
        p.add_row(row(button("Find computers on the network…", lambda: self.go("connect"), "suggested-action", tip="The page Connect: one login, and virtual-virtman sets up the rest"),
                      button("New SSH key…", self.renew_key, tip="Replaces the key with which this computer logs in to the others"),
                      button("Stop sharing…", self.stop_sharing, tip="Removes the account with which other computers manage the VMs of this one")))
        p.heading("Add a connection")
        f = p.add_row(Form())
        kind = f.combo("kind", "Type", [("ssh", "Another computer over SSH"), ("system", "This computer"),
                                        ("session", "This computer, user session"), ("uri", "Custom libvirt address")])
        f.entry("target", "User and computer", "", "Example: root@192.168.1.20. This needs a key that works already. Find computers on the network, above, sets one up.")
        f.entry("uri", "Address", "", "Example: qemu+tls://server/system")
        p.after_show = [lambda: kind_changed()]

        def kind_changed(*_):
            f.show_rows(f["kind"] == "ssh", "target")
            f.show_rows(f["kind"] == "uri", "uri")
        kind.connect("changed", kind_changed)

        def add():
            k = f["kind"]
            uri = {"system": "qemu:///system", "session": "qemu:///session", "uri": f["uri"],
                   "ssh": f"qemu+ssh://{f['target']}/system" if f["target"] else ""}[k]
            if not uri:
                self.message("Fill in the address first.")
            elif uri not in self.cfg["connections"]:
                self.set_connections(self.cfg["connections"] + [uri])
        p.add_row(row(button("Add", add, "suggested-action")))
        return p

    def name_hosts(self):
        """Tell the connections what their computers call themselves, as far as that is known."""
        for uri, h in self.hosts.items():
            h.name = self.cfg["computers"].get(uri, "")

    def set_connections(self, uris, page="connections"):
        """Use these computers from now on, and open that page, if there is one. The displays of the ones that went are closed first, because they still use their connections. The
        computers that stay keep theirs, so that open displays go on."""
        for n, pane in list(self.panes.items()):
            if n.split("|")[1] not in uris and not n.startswith(("remote|", "mesh|", "meshterm|", "dos|")):
                pane.shut()
        for n, desk in list(self.desks.items()):
            if n.split("|")[0] not in uris:
                del self.desks[n]
                desk.destroy()
        self.cfg["connections"] = uris
        for k in ("computers", "logins"):       # what is known about those that went
            self.cfg[k] = {u: x for u, x in self.cfg[k].items() if u in uris}
        self.save()
        for u in set(self.hosts) - set(uris):
            self.data.pop(u, None)
        self.hosts = {u: self.hosts.get(u) or core.Host(u) for u in uris}
        self.name_hosts()
        self.rebuild_tree()
        self.poll_now()
        if page:
            self.go(page)

    def page_hosterr(self, uri):
        """Shown in place of a page whose computer is not connected. For this computer the reason is nearly always the missing group, so the
        command for that is right here."""
        err = self.data.get(uri)
        if err is None:                         # the first second after the start
            return Page("Virtual machines", "Connecting…")
        if isinstance(err, str) and connect.target_of(uri) and (why := connect.in_words(err, "", "")).kind == "changed":
            # libvirt passes on ssh's whole warning, which frightens and doesn't say what to do. Nothing is trusted here without net_trust()'s question
            p = Page(f"{self.hosts[uri].label} isn't connected", str(why))
            p.add_row(narrow(row(button("Trust its new key", lambda: self.net_trust(uri), "suggested-action"), button("Try again", self.poll_now))))
            return p
        p = Page("Not connected", err if isinstance(err, str) else "Still connecting.")
        if uri == "qemu:///system":
            # libvirt's own words tell the two reasons apart. The wrong command would only cost the person time.
            stopped = isinstance(err, str) and re.search(r"No such file|refused", err)
            p.add_row(label("libvirt, which runs the VMs, does not answer. Start it in a terminal:" if stopped else
                            "Your account needs permission to manage VMs. Run this in a terminal, then log out and back in:"))
            cmd = label(f"sudo systemctl start {'libvirtd' if distro.family() == 'debian' else 'virtqemud.socket virtnetworkd.socket virtstoraged.socket virtnodedevd.socket'}" if stopped else "sudo usermod -aG libvirt,kvm $USER")
            cmd.set_selectable(True)
            p.add_row(cmd)
        p.add_row(row(button("Try again", self.poll_now, "suggested-action"), button("Find what's wrong", lambda: self.go(f"connfault|{uri}"))))
        return p

    def page_host(self, uri):
        """What the computer is, and how busy. The facts are read in the background, since another computer can take a while to answer."""
        h = self.hosts[uri]
        p = Page(h.label, uri)
        info = p.add_row(label("Loading…"))

        def load():
            c = h.open()
            n, v = c.getInfo(), c.getVersion()
            hv = f"{v // 1000000}.{v // 1000 % 1000}.{v % 1000}"
            caps = ET.fromstring(c.getCapabilities())
            own = f"Computer name: {c.getHostname()}\nHypervisor: {c.getType()} {hv}"
            # libvirt knows less about the processor than this computer itself, so for this one the rows below tell it.
            return own if h.local else own + (f"\nProcessor: {caps.findtext('host/cpu/model') or n[0]}, {n[2]} threads\n"
                                              f"Memory: {core.human(n[1] * 2 ** 20)}")
        self.bg(load, info.set_text, failed=lambda e: info.set_text(str(e)))
        if h.local:
            self.computer_rows(p)
        p.heading("How busy it is")
        g = p.add_row(Graphs(["Processor", "Memory"]))
        sample = host_sampler(h)
        self.every(self.cfg["interval"], lambda: self.sample_into(g, sample))
        return p

    def sample_into(self, graphs, sample):
        self.bg(sample, lambda r: graphs.get_parent() and graphs.push(r), failed=lambda e: None)
        return True

    # -- networks --------------------------------------------------------

    def first_bridge(self):
        """Offer br0 the first time the program runs on a computer that can have it."""
        if self.cfg["bridge_offered"] or gpu.URI not in self.hosts:
            return

        def found(result):
            if result[0] == "ready":
                self.cfg["bridge_offered"] = True      # once: Cancel means no
                self.save()
                self.make_bridge()
        self.bg(bridge.survey, found)

    def make_bridge(self, then=None):
        if self.ask(f"Create the network bridge {bridge.NAME}?", "VMs on it join your home network like any other computer. This computer's own network stops for a few seconds "
                    "while it is made. If it does not come back, everything is put back as it was.", f"Create {bridge.NAME}"):
            self.root_steps(f"Creating the network bridge {bridge.NAME}", [(["bridge", "create"], None)],
                            lambda _out: then() if then else self.go(self.current))

    def page_netxml(self, uri, name):
        c = self.hosts[uri].open()
        return self.xml_editor(c.networkLookupByName(name).XMLDesc(core.libvirt.VIR_NETWORK_XML_INACTIVE), c.networkDefineXML,
                               [("Changes apply after the network is stopped and started.", "dim-label")], back=f"net|{uri}|{name}")

    def page_poolxml(self, uri, name):
        c = self.hosts[uri].open()
        return self.xml_editor(c.storagePoolLookupByName(name).XMLDesc(core.libvirt.VIR_STORAGE_XML_INACTIVE), c.storagePoolDefineXML,
                               [("Changes apply after the pool is stopped and started.", "dim-label")], back=f"pool|{uri}|{name}")

    def autostart_check(self, value, setter, text):
        c = OnOff(text, value)
        c.connect("toggled", lambda w: self.do("Saving", lambda v=w.get_active(): setter(v)))
        return c

    def xml_editor(self, xml, define, notes=(), back=""):
        """A page with nothing but the editor. back: the page that it belongs to."""
        def save(text):
            node = self.current

            def saved(_result):
                ed.original = text              # no longer an unsaved change
                if self.current == node:
                    self.go(node)
            self.do("Saving the XML", lambda: define(text), saved)

        def leave():
            if ed.text == ed.original or self.ask("Leave without saving?", "Your changes to the XML are lost.", "Leave"):
                self.go(back)
        ed = XmlEditor(xml, save, notes, [button("Back", leave)] if back else [])
        return XmlPage(ed)

    # -- storage ---------------------------------------------------------

    def page_pools(self, uri):
        """All places for disk images. The list comes from the last look at the computer, so it opens at once."""
        p = Page("Storage", "Places where disk images and ISO files live.")
        table = Table(["Name", "State"], [((n["name"], "active" if n["active"] else "stopped"), n["name"]) for n in self.data[uri]["pools"]],
                      on_open=lambda n: self.go(f"pool|{uri}|{n}"))
        p.add_row(beside(table, button("Add a storage pool", lambda: self.go(f"newpool|{uri}"), "suggested-action"),
                         *([button("Convert disk images…", lambda: self.go(f"convert|{uri}"))] if self.hosts[uri].local else [])))
        return p

    def page_pool(self, uri, name):
        """One place for disk images and the files in it. Files can come and go without libvirt, so it looks again before it lists them. A place
        that is stopped can still be started, changed or removed, but its files cannot be listed."""
        h = self.hosts[uri]
        p = Page(f"Storage: {name}")
        try:
            pool = h.open().storagePoolLookupByName(name)
            on = bool(pool.isActive())
            xml = ET.fromstring(pool.XMLDesc(0))
            if on:
                core._try(lambda: pool.refresh(0))
            info = pool.info()
            vols = pool.listAllVolumes() if on else []
            rows = []
            for v in vols:
                i, vx = v.info(), ET.fromstring(v.XMLDesc(0))
                fmt = vx.find("target/format")
                rows.append(((v.name(), core.human(i[1]), core.human(i[2]), fmt.get("type") if fmt is not None else ""), v))
        except core.libvirt.libvirtError as e:
            p.add_row(label(str(e)))
            return p
        where = xml.findtext("target/path") or xml.findtext("source/name") or ""
        p.add_row(label(f"Type: {xml.get('type')}\nLocation: {where}\nState: {'active' if on else 'stopped'}"
                        + (f"\nFree: {core.human(info[3])} of {core.human(info[1])}" if on and info[1] else "")))
        p.add_row(self.autostart_check(bool(pool.autostart()), lambda v: pool.setAutostart(int(v)),
                                       "Start this pool with the computer"))

        def drop():
            if self.ask(f"Remove the storage pool {name}?", "The files in it stay where they are.", "Remove",
                        danger=True):
                self.do("Removing the pool", lambda: (pool.isActive() and pool.destroy(), pool.undefine()),
                        lambda _r: self.go(f"pools|{uri}"))
        p.add_row(row(button("Stop", lambda: self.do("Stopping the pool", pool.destroy, "reload")) if on else
                      button("Start", lambda: self.do("Starting the pool", lambda: pool.create(0), "reload"),
                             "suggested-action"),
                      button("Refresh", lambda: self.go(self.current)),
                      button("Remove", drop, "destructive-action")))
        if not on:
            p.add_row(row(button("Edit XML", lambda: self.go(f"poolxml|{uri}|{name}"))))
            return p
        p.heading("Volumes")
        table = Table(["Name", "Size", "Used", "Format"], rows, height=240)

        def with_volume(fn):
            def inner():
                if table.selected is None:
                    self.message("Select a volume in the list first.")
                else:
                    fn(table.selected)
            return inner

        def delete(v):
            users = [d.name() for d in h.open().listAllDomains()
                     if v.path() in [x[0] for x in core.disk_paths(ET.fromstring(d.XMLDesc(0)))]]
            warn = f" It is used by {', '.join(users)}." if users else ""
            if self.ask(f"Delete {v.name()}?", "Everything on it is lost for good." + warn, "Delete", danger=True):
                self.do("Deleting the volume", lambda: v.delete(0), "reload")

        def resize(v):
            size = self.ask_form("Resize " + v.name(), lambda f: f.spin(
                "size", "New size (GiB)", max(1, round(v.info()[1] / 2 ** 30)), 1, 65536,
                hint="Afterwards, grow the partition inside the VM."), "Resize")
            if size:
                flags = core.libvirt.VIR_STORAGE_VOL_RESIZE_SHRINK if size["size"] * 2 ** 30 < v.info()[1] else 0
                if flags and not self.ask("Shrink this volume?", "Data beyond the new size is destroyed.", "Shrink",
                                          danger=True):
                    return
                self.do("Resizing", lambda: v.resize(size["size"] * 2 ** 30, flags), "reload")

        def clone(v):
            a = self.ask_form("Copy " + v.name(), lambda f: f.entry("name", "New name", "copy-" + v.name()), "Copy")
            if a and a["name"]:
                root = ET.fromstring(v.XMLDesc(0))
                root.find("name").text = a["name"]
                for t in ("key", "target/path"):
                    el = root.find(t)
                    if el is not None:
                        (root.find("target") if "/" in t else root).remove(el)
                self.do("Copying", lambda: pool.createXMLFrom(ET.tostring(root, encoding="unicode"), v, 0), "reload")

        def show_path(v):
            Gtk.Clipboard.get_default(self.get_display()).set_text(v.path(), -1)
            self.say(f"Copied: {v.path()}")
        p.add_row(beside(table, button("Copy", with_volume(clone)), button("Resize", with_volume(resize)),
                         *([button("Convert…", with_volume(lambda v: self.go(f"convert|{uri}|{v.path()}")), tip="Make a copy in another format, such as VDI for VirtualBox")] if h.local else []),
                         button("Copy path", with_volume(show_path)), button("Show XML", with_volume(lambda v: volume_xml(v))),
                         button("Delete", with_volume(delete), "destructive-action")))
        def volume_xml(v):
            dlg = ask_card("XML of " + v.name(), self)
            dlg.set_default_size(760, 480)
            dlg.add_button("Close", Gtk.ResponseType.CLOSE)
            dlg.get_content_area().pack_start(XmlEditor(v.XMLDesc(0), None, [("libvirt does not allow a volume's XML to "
                                                                                "be changed.", "dim-label")]), True, True, 0)
            dlg.connect("response", lambda d, _r: d.destroy())
            dlg.show_all()
        p.heading("Create a volume")
        f = p.add_row(Form())
        f.entry("name", "Name", "disk.qcow2" if xml.get("type") in ("dir", "fs", "netfs") else "disk")
        f.spin("size", "Size (GiB)", 40, 1, 65536)
        f.combo("format", "Format", ["qcow2", "raw"] if xml.get("type") in ("dir", "fs", "netfs", "gluster") else ["raw"])
        f.path("backing", "Based on image", "", "Optional. The new disk only stores differences from this image.",
               browse=h.local)

        def make():
            a = f.answers()
            self.do("Creating the volume", lambda: h.create_volume(name, a["name"], a["size"], a["format"], a["backing"]),
                    "reload")
        p.add_row(row(button("Create volume", make, "suggested-action")))
        p.add_row(row(button("Edit XML", lambda: self.go(f"poolxml|{uri}|{name}"))))
        return p

    def ask_form(self, title, fill, yes):
        """A small dialog with a form. Returns the answers, or None."""
        dlg = ask_card(title, self)
        yes_or_cancel(dlg, yes)
        f = Form()
        fill(f)
        dlg.get_content_area().add(f)
        dlg.show_all()
        out = f.answers() if dlg.run() == Gtk.ResponseType.OK else None
        dlg.destroy()
        return out

    def page_newpool(self, uri):
        """Add a place for disk images. Each type needs other answers, so fields come and go with it, and the hint in the source field says what
        belongs there. Anything that could erase a disk asks once more."""
        p = Page("Add a storage pool")
        f = p.add_row(Form())
        f.entry("name", "Name", "images")
        kind = f.combo("type", "Type", [("dir", "Folder"), ("fs", "Formatted partition"), ("netfs", "Network folder (NFS)"),
                                        ("logical", "LVM volume group"), ("disk", "Whole disk"), ("iscsi", "iSCSI target"),
                                        ("scsi", "SCSI host adapter"), ("mpath", "Multipath devices"),
                                        ("zfs", "ZFS pool"), ("gluster", "Gluster volume")])
        f.path("target", "Folder", "/var/lib/libvirt/images", folder=True, browse=self.hosts[uri].local)
        f.entry("host", "Server", "")
        f.entry("source", "Source", "")
        f.check("build", "Create or format it if needed", False,
                "For a folder this only creates it. For a partition or disk it erases what is there if it is unused.")
        hints = {"fs": "Partition, such as /dev/sdb1", "netfs": "Exported path, such as /srv/vms",
                 "logical": "Volume group name", "disk": "Disk, such as /dev/sdb", "iscsi": "Target IQN",
                 "scsi": "Adapter, such as scsi_host2", "zfs": "ZFS pool name", "gluster": "Path inside the volume"}

        def changed(*_):
            t = f["type"]
            f.show_rows(t in ("dir", "fs", "netfs", "iscsi", "disk", "scsi", "mpath"), "target")
            f.show_rows(t in ("netfs", "iscsi", "gluster"), "host")
            f.show_rows(t in hints, "source")
            f.show_rows(t in ("dir", "fs", "netfs", "disk", "logical"), "build")
            f.rows["source"][1].set_placeholder_text(hints.get(t, ""))
            e = f.rows["target"][1].entry
            if t in ("iscsi", "disk", "scsi", "mpath"):
                e.set_text("/dev/mapper" if t == "mpath" else "/dev" if t == "disk" else "/dev/disk/by-path")
            elif e.get_text().startswith("/dev"):
                e.set_text("/var/lib/libvirt/images")
        kind.connect("changed", changed)
        p.after_show = [changed]

        def make():
            a = f.answers()
            t = a["type"]
            # A field that is hidden may still have text from another type. That must not reach libvirt.
            for k, shown in (("source", t in hints), ("host", t in ("netfs", "iscsi", "gluster")),
                             ("target", t not in ("logical", "zfs", "gluster"))):
                if not shown:
                    a[k] = ""
                elif not a[k]:
                    self.message(f"Fill in the {k} first.")
                    return
            if a["build"] and t in ("fs", "disk", "logical") and not self.ask(
                    f"Format {a['source']}?", "Anything stored on it could be lost.", "Format", danger=True):
                return
            self.do("Adding the pool", lambda: self.hosts[uri].create_pool(a),
                    lambda _r: self.go(f"pool|{uri}|{a['name']}"))
        p.add_row(row(button("Add", make, "suggested-action")))
        return p

    # -- preferences -----------------------------------------------------

    def page_prefs(self):
        """How the program looks, and what a new VM starts with. Existing VMs are not changed by it."""
        p = Page("General")
        f = p.add_row(Form())
        c = self.cfg
        f.combo("firmware", "Firmware for new VMs", [("uefi", "UEFI"), ("secure", "UEFI with Secure Boot"), ("bios", "BIOS")],
                c["firmware"])
        f.combo("screens", "Screen for new VMs", [("both", "SPICE and VNC"), ("vnc", "VNC"), ("spice", "SPICE")], c["screens"])
        f.combo("cpu", "Processor for new VMs", [("host-passthrough", "Same as this computer (fastest)"),
                                                 ("host-model", "Close match (easier to migrate)")], c["cpu"])
        f.combo("disk_format", "Format for new disks", [("qcow2", "qcow2 (grows as needed, snapshots)"),
                                                        ("raw", "raw (slightly faster)")], c["disk_format"])
        f.spin("text_size", "Text size", c["text_size"], -2, 12, 1, f"Sizes above {HOST}'s own text. virtual-virtman starts with 2. Ctrl and + or - does the same on every page.")
        f.check("text_follows", "Text grows with the window", c["text_follows"],
                hint="The size above then counts for every window up to 1500 x 800, and a larger one gets larger text. In a small window, columns and buttons fold away instead. All this can be set under Settings, Colours and sizes.")
        f.spin("interval", "Refresh every (seconds)", c["interval"], 1, 60)
        f.check("confirm", "Ask before forcing a VM off, resetting or suspending it", c["confirm"])
        f.check("bt_pairings", "Take Bluetooth pairings along when an adapter moves", bool(c.get("bt_pairings")),
                hint="Reads the pairing keys of this computer and of running VMs, and replaces older ones there, so that a headset needs no new pairing. When it is off, the noted keys are deleted.")

        def save():
            new, before = f.answers(), c.get("bt_pairings")
            if before is None and not new["bt_pairings"]:
                del new["bt_pairings"]          # nobody has answered that yet, and saving something else is no answer
            c.update(new)
            if (now := c.get("bt_pairings")) != before:         # at once, because a no also deletes what was noted
                for h in list(self.hosts.values()):
                    self.bg(lambda h=h: usb.carry(h, now), lambda _r: None, failed=lambda _e: None)
            self.save()
            from gi.repository import GLib
            GLib.source_remove(self.poll_id)
            self.poll_id = GLib.timeout_add_seconds(c["interval"], self.poll)
            self.fit_text()
            self.arrange()
            self.say("Preferences saved")
        p.add_row(row(button("Save", save, "suggested-action"), button("Layout…", lambda: self.go("layout")), button("AI model…", lambda: self.go("ai"))))
        return p


MACS = [("macos26", "macOS Tahoe 26"), ("macos15", "macOS Sequoia 15"), ("macos14", "macOS Sonoma 14")]


def isos():
    """ISO files in the usual places, newest first."""
    out = []
    for d in ("/var/lib/libvirt/images", os.path.expanduser("~/Downloads"), os.path.expanduser("~")):
        try:
            out += [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".iso")]
        except OSError:
            continue
    return sorted(out, key=lambda f: -os.path.getmtime(f) if os.path.exists(f) else 0)
