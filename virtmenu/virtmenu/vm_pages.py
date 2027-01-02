"""Pages for creating and running virtual machines."""
import copy
import datetime
import os
import re
import time
import uuid as uuids
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk

from . import assistant as ai
from . import boot_files, bootlog, bridge, builder, core, debug, discs, drivers, firmware, gpu, in_vm, made, networks, new_hardware, possible, qemu_line, room, share, sound, virtual_screen
from .advice import better, from_records, tip
from .cards import Card, ask_card, yes_or_cancel
from .details import device_keys, mib, put_part, system_of, take_part, thread_count
from .distro import HOST
from .dos_pages import SYSTEM as DOSBOX
from .draft import OVERVIEW, Draft, driver_tick
from .gpu_pages import UsbPicker
from .host_pages import MACS, isos
from .later import put
from .pick_drive import DrivePicker
from .pick_hardware import HardwarePicker
from .ui import EDGE, BETWEEN, Facts, Form, Options, Page, Scroll, Sunken, Table, OnOff, XmlEditor, XmlPage, add_line, beside, button, clear, edit_title, label, menu_button, row


# The XML that belongs to a part of a new VM: elements of the definition, and kinds of devices.
CUTS = {"system": (("name", "uuid", "title", "description", "metadata"), ()), "memory": (("memory", "currentMemory", "memoryBacking"), ()),
        "cpu": (("vcpu", "cpu", "cputune"), ()), "disk": ((), ("disk",)), "network": ((), ("interface",)),
        "display": ((), ("graphics", "video")), "sound": ((), ("sound", "audio")), "firmware": (("os", "features", "clock", "pm"), ("tpm",))}


def edited_xml(h, a, edits):
    """What create_vm(a) would make, with the XML that the person wrote for some parts. Nothing is made."""
    return with_edits(None if OVERVIEW in edits else h.preview(a), edits)


def memory_held(now):
    """Where this computer's memory went, in words, from Host.in_use()."""
    n = len(now["vms"])
    if not n or now["free"] is None:
        return ""
    return (f"The running VM{'s hold' if n > 1 else ' holds'} {now['memory']:.1f} GiB of this computer's memory and give{'' if n > 1 else 's'} it back when "
            f"{'they are' if n > 1 else 'it is'} shut down. {now['free']} GiB is free for another one.")


def with_edits(root, edits):
    """The definition, with the parts that the person wrote."""
    if OVERVIEW in edits:
        return ET.fromstring(edits[OVERVIEW])
    for k, text in edits.items():
        put_part(root, CUTS[k][0], ET.fromstring(text), CUTS[k][1])
    return root


def free_name(taken):
    """A name for the next snapshot. Counting alone is not enough: after one was deleted, the number may belong to another."""
    return next(n for n in (f"snapshot{i}" for i in range(1, len(taken) + 2)) if n not in taken)


def as_it_was(rows, value, text, said="as in VirtualBox"):
    """Possibilities for Options with the one marked that a machine had in VirtualBox. It is added when it is not among them. said: why that one."""
    out = [(v, t, said if v == value else why, v == value) for v, t, why, _best in rows]
    if value not in [x[0] for x in out]:
        out.insert(sum(isinstance(x[0], int) and x[0] < value for x in out) if isinstance(value, int) else 0, (value, text, said, True))
    return out


def take_rows(there, local):
    """What can be done with the disks of a machine of VirtualBox. QEMU can work with the files themselves only when each disk is a single file on this computer."""
    out = [("copy", "Copy it", "into virtual-virtman's storage. The original is only read and stays as it is", True)]
    return out + [("itself", "Use the file itself", "saves time and room, but the VM changes the original", False)] if there and there["direct"] and local else out


def vbox_words(there, a):
    """The disks of such a machine in one line for the overview."""
    if not there:
        return ""
    n = len(there["disks"])
    return (f"{n} disks" if n > 1 else there["disks"][0]["name"]) + f", {made.BUSES[a['bus']]}, " + ("used where they are" if n > 1 and a["take"] == "itself" else "used where it is" if a["take"] == "itself" else "copied")


class VmPages:
    # -- power -----------------------------------------------------------

    """The pages for running, creating and changing VMs."""
    def power(self, uri, v, action):
        """Start, stop, suspend and so on. What loses work or stops the VM is asked about first. v: the VM's data from the last look at the host."""
        words = {"start": "Starting", "pause": "Suspending", "resume": "Resuming", "shutdown": "Asking to shut down",
                 "reboot": "Asking to restart", "reset": "Resetting", "off": "Turning off", "save": "Saving",
                 "forget": "Discarding the saved state"}
        warn = {"reset": "The VM restarts at once, as if you pressed the reset button. Unsaved work in it is lost.",
                "off": "The VM stops at once, as if you pulled the plug. Unsaved work in it is lost.",
                "pause": "The VM freezes until you resume it."}
        # Turned off now, a system that is installing itself is left half done, and nothing on its screen says that it isn't finished yet
        if action in ("shutdown", "reboot", "reset", "off") and self.installs_itself(uri, v["uuid"]):
            if not self.ask(f"{v['name']} is still installing itself", f"It turns itself off when it is done, so there is nothing to do. The page \"Building {v['name']}\" shows how far it is.\n\nIf it stops "
                            "now, the installation stays half done and the system can't be used. \"Go on\" on that page starts it again.", "Stop it anyway", danger=True):
                return
        elif action in ("shutdown", "reboot", "reset", "off") and uri == gpu.URI and builder.gets_driver(v["uuid"]):
            if not self.ask(f"{v['name']} may still be installing its graphics driver", "That happens at its first start with the card, and can take many minutes without a word on its screen. If it stops now, "
                            f"its desktop may not come up. The page \"Building {v['name']}\" shows when it is done.", "Stop it anyway", danger=True):
                return
        elif action in warn and self.cfg["confirm"] and not self.ask(
                f"{ {'reset': 'Reset', 'off': 'Force off', 'pause': 'Suspend'}[action]} {v['name']}?", warn[action],
                {"reset": "Reset", "off": "Force off", "pause": "Suspend"}[action], danger=action != "pause"):
            return
        ends = {"shutdown": "Shut down", "reboot": "Restart", "off": "Force off", "reset": "Reset", "save": "Save and stop", "pause": "Suspend"}
        if action in ends and in_vm.SHOWN_IN == v["uuid"] and not self.ask(
                f"{ends[action]} the VM that you are looking at?", f"This window is on a monitor of {v['name']}. It stops working or goes away when you do this.", ends[action], danger=True):
            return
        debug.log.info("%s: %s, asked for on the page %s", v["name"], action, self.current)
        if action == "forget" and not self.ask("Discard the saved state?", "The VM will start fresh. Work that was open "
                                               "in it is lost.", "Discard", danger=True):
            return
        # The build gives the VM its hardware after the installation. Started by hand before that, it runs without it, and nothing on its screen says why
        if action == "start" and v["state"] == "shut off" and uri == gpu.URI and not (self.builds.get(v["uuid"]) or {}).get("running"):
            spec = next((s for s in builder.unfinished() if s["uuid"] == v["uuid"] and (builder.half_installed(s) or "install" in s["done"] and builder.lacks_hardware(s))), None)
            if spec and self.ask_go_on(spec, "The installation was cut off." if builder.half_installed(spec) else "Its system is installed, but the last steps were not done.",
                                       "Start it anyway" if builder.half_installed(spec) else "Start without it") != "other":
                return
        if action == "start" and v["state"] != "paused" and not self.confirm_hand_over(uri, v, lambda: self.power(uri, self.vm(uri, v["uuid"]) or v, "start")):
            return
        if action == "start" and v["state"] != "paused":
            self.launch(uri, v["uuid"])
            return
        self.do(f"{words[action]} {v['name']}", lambda: self.hosts[uri].power(v["uuid"], action),
                "reload" if action == "forget" else None)

    def installs_itself(self, uri, uuid):
        """Whether this VM is one that virtual-virtman makes, in the middle of its installation."""
        return uri == gpu.URI and bool(builder.cut_off(uuid))

    def power_buttons(self, uri, v):
        """The buttons that fit the VM's state. While it starts, Run is grey, so that nobody starts it twice."""
        def act(a):
            return lambda: self.power(uri, v, a)
        if v["state"] == "running":
            return [button("Suspend", act("pause")),
                    menu_button("Shut down", [("Shut down", act("shutdown")), ("Restart", act("reboot")), None,
                                              ("Save and stop", act("save")), None,
                                              ("Reset now", act("reset")), ("Force off", act("off"))])]
        if v["state"] == "paused":
            return [button("Resume", act("resume"), "suggested-action"), button("Force off", act("off"))]
        if v["state"] == "starting":
            wait = button("Starting…", lambda: None)
            wait.set_sensitive(False)
            return [wait, button("Force off", act("off"))]
        if v["state"] in ("shutting down", "blocked", "suspended"):
            return [button("Force off", act("off"))]
        return [button("Run", act("start"), "suggested-action")]

    def power_row(self, uri, v):
        r = row(*self.power_buttons(uri, v))
        r.set_halign(Gtk.Align.START)
        return r

    def page_vm(self, uri, uuid):
        """What was chosen for a VM, as it has it now. A click on a part leads to its possibilities."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        on = v["state"] in ("running", "paused")
        p = Page(v["name"], f"This VM is {core.shown(v['state'])}.")
        p.add_row(row(*([button("Show its screen", lambda: self.go(f"screen|{uri}|{uuid}"), "suggested-action")] if on else self.power_buttons(uri, v))))
        lines, now = self.vm_lines(uri, uuid), made.have(h.xml(uuid))
        p.heading("What it has")
        has = h.dom(uuid).info()[1] // 1024 if on else 0
        if 0 < has < now["memory"]:
            p.add_row(label(f"It runs with {room.gib(has)} of memory now. Its setting is {room.gib(now['memory'])}, which counts again from the next start.", "caution"))
        p.add_row(Facts([(what, text, (lambda k=key: self.go(f"{k}|{uri}|{uuid}" if k in ("gpu", "virtual") else f"hardware|{uri}|{uuid}|{k}")) if key else None, False)
                         for what, text, key in lines]))
        p.add_row(label("Click a part, here or in the menu, to see what is possible and change it. You approve every change before it is saved.", "dim-label"))
        self.next_start_note(p, uri, uuid)
        return p

    def vm_lines(self, uri, uuid):
        """What a VM has: [(what, value, the page part that changes it, or None)]. Also for the page beside the list, which asks in the background."""
        h = self.hosts[uri]
        root = h.xml(uuid)
        now, title = made.have(root, h.storage(uuid)), system_of(root)[1]
        devs = list(root.find("devices"))
        keys = dict(zip(device_keys(devs), devs, strict=True))
        names = {a: x.name for a, x in gpu.scan().items() if x.is_gpu} if h.local else {}
        nets = dict(self.network_choices(uri))
        lines = [("System", title or "not recorded", "overview"), ("Processor", thread_count(now["vcpus"]), "cpu"), ("Memory", f"{now['memory'] / 1024:g} GiB", "memory")]
        for k, d in keys.items():
            if d.tag == "disk":
                path = next(iter(d.find("source").attrib.values()), "") if d.find("source") is not None else ""
                full = now["sizes"].get(path)
                lines.append(("Disk" if d.get("device") in (None, "disk", "lun") else "Disc drive", (os.path.basename(path) or "empty") + (
                    f", {full / 2 ** 30:g} GiB" if full and d.get("device") in (None, "disk") else ""), k))
        nics = [k for k, d in keys.items() if d.tag == "interface"]
        lines += [("Network", nets.get(n, n), k) for k, n in zip(nics, now["networks"], strict=True)] or [("Network", "none", None)]
        cards = [k for k in keys if k.startswith("hostdev-") and keys[k].get("type") == "pci"]
        shown = [(names[c], k) for k, c in zip(cards, now["cards"], strict=True) if c in names] or [(c, k) for k, c in zip(cards, now["cards"], strict=True)]
        lines += [("Graphics card", t, k) for t, k in shown] or [("Graphics card", "none", "gpu")]
        lines += [("USB device", core.device_label(d), k) for k, d in keys.items() if d.tag == "hostdev" and d.get("type") == "usb"]
        lines += [("Screen", (qemu_line.NAME if d.get("type") == qemu_line.GRAPHICS else d.get("type", "").upper()) + (f" on port {d.get('port')}" if d.get("type") == "vnc" and d.get("autoport") != "yes" and d.get("port") else ""), k) for k, d in keys.items() if d.tag == "graphics"] or [("Screen", "none", "virtual")]
        lines.append(("Virtual screen", virtual_screen.WHAT[virtual_screen.state(root)], "virtual"))
        lines.append(("Firmware", made.FIRMWARE[now["firmware"]] + (", TPM 2.0" if firmware.tpm(root) == firmware.TPM2 else ", TPM" if now["tpm"] else ""), "firmware"))
        return lines

    def page_facts(self, uri, uuid):
        return self.page_vm(uri, uuid)

    def page_power(self, uri, uuid):
        """The page with the VM's state and its buttons. The addresses come in the background, because the VM may take long to answer."""
        v = self.vm(uri, uuid)
        p = Page(v["name"], f"This VM is {core.shown(v['state'])}.")
        p.add_row(self.power_row(uri, v))
        d = self.hosts[uri].dom(uuid)
        if d.hasManagedSaveImage(0):
            p.add_row(label("This VM was saved. Run continues exactly where it stopped."))
            p.add_row(row(button("Discard the saved state", lambda: self.power(uri, v, "forget"))))
        if v["state"] == "running":
            ips = p.add_row(label(""))
            self.bg(lambda: self.hosts[uri].addresses(uuid),
                    lambda a: ips.set_text("Addresses: " + (", ".join(a) or "none reported yet")), failed=lambda e: None)
        return p

    def start_title(self, uri, v, place):
        """Edit a VM's title in a list. place: the list, the line, the column and its cell. An empty title, or one like the VM's name, brings
        the name back. The name itself stays, so all that goes by it, such as disks and hooks, isn't touched, and the VM may run."""
        self.naming = {}

        def ended(new):
            news, self.naming = self.naming, None
            for host, result in news.items():
                self.take(host, result)
            if new is None:
                return
            self.change_title(uri, v, new)
        edit_title(*place, v["name"], ended)

    def change_title(self, uri, v, new):
        """Give a VM another title, also from the grid of the screens. The grid follows."""
        title = "" if new == v["real"] else new
        shown = title or v["real"]

        def work():
            self.hosts[uri].set_title(v["uuid"], title)
            share.renamed(v["uuid"], shown)
        self.do(f"Changing the title of {v['name']}", work, lambda _r: self.now_called(uri, v["uuid"], shown))

    def now_called(self, uri, uuid, shown):
        """Show the new title at once, without waiting for the next look at the computer."""
        d = self.data[uri]
        if isinstance(d, dict):
            self.take(uri, dict(d, vms=[dict(x, name=shown) if x["uuid"] == uuid else x for x in d["vms"]]))
        v = self.vm(uri, uuid)
        if self.current == f"screen|{uri}|{uuid}" and v and v["state"] != "running":
            self.go(self.current)               # the page that says that the VM is off begins with its title

    def boot_with(self, uri, vms, on, undoing=False):
        """Let these VMs start with the computer, or not. The box is easily hit by accident, and a VM that then starts by itself takes its card and disks. So a short message says what
        changed, with a button that takes it back, and the log names the VM. undoing: this is that button, so it needs no message of its own."""
        change = [v for v in vms if bool(v.get("boot")) != on]
        if not change:
            return
        names = ", ".join(v["name"] for v in change)
        what = f"{names}: " + ("starts with the computer" if on else "no longer starts with the computer")
        self.do(f"Boot box {'on' if on else 'off'} for {names}", lambda: self.hosts[uri].start_with_computer([v["uuid"] for v in change], on),
                None if undoing else lambda _r: self.say_boot(what, lambda: self.boot_with(uri, [dict(v, boot=on) for v in change], not on, True)))

    def say_boot(self, what, undo):
        """Say in large letters what the Boot box just did. It does not wait for an answer, so nothing else stops."""
        debug.log.info("%s", what)
        card = Card(what, self)
        card.get_content_area().add(label("The box Boot in the list was switched. Undo puts it back."))
        card.add_button("Undo", Gtk.ResponseType.REJECT)
        card.add_button("Keep", Gtk.ResponseType.CLOSE)
        card.set_default_response(Gtk.ResponseType.CLOSE)

        def answered(d, answer):
            d.destroy()
            if answer == Gtk.ResponseType.REJECT:
                undo()
        card.connect("response", answered)
        card.show_all()

    # -- creating --------------------------------------------------------

    def network_choices(self, uri):
        """[(what virt-install understands, text)] for a network card. The bridge br0 comes first when it exists. Wi-Fi is left out for direct
        connections, since access points refuse them."""
        out = [(f"network={n['name']}", f"Virtual network: {n['name']}") for n in self.data[uri]["nets"]]
        if self.hosts[uri].local:
            for dev in sorted(os.listdir("/sys/class/net")):
                if os.path.isdir(f"/sys/class/net/{dev}/bridge") and not dev.startswith("virbr"):
                    out.append((f"bridge={dev}", f"Bridge: {dev}"))
                elif os.path.exists(f"/sys/class/net/{dev}/device") and not networks.is_wifi(dev):       # access points refuse a VM's own address
                    out.append((f"type=direct,source={dev},source.mode=bridge", f"Direct to your network: {dev} (macvtap)"))
        if uri.endswith("/session"):
            out.append(("passt", "User networking"))
        home = f"bridge={bridge.NAME}"              # the choice that new VMs start with
        out.sort(key=lambda c: c[0] != home)
        return out + [("none", "No network")]

    # -- create ----------------------------------------------------------

    def page_create(self, uri):
        """The system and a name are enough. Everything else is filled in for that system on the build screen."""
        here = uri == gpu.URI
        names = {v["real"] for v in self.data[uri]["vms"]} | {s["name"] for s in self.drafts_kept(uri)}
        arrow = Gtk.Button.new_from_icon_name("go-next-symbolic", Gtk.IconSize.DND)
        arrow.set_tooltip_text("Go on")
        arrow.get_accessible().set_name("Go on")
        arrow.get_style_context().add_class("suggested-action")
        arrow.set_size_request(72, 44)
        name = Gtk.Entry(width_chars=36)
        name.get_accessible().set_name("Name")
        wrong = label("", "caution")
        wrong.set_no_show_all(True)
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin_start=EDGE, margin_end=EDGE, margin_top=EDGE)
        first = row(label("Create a virtual machine", "page-title"))
        first.pack_end(arrow, False, False, 0)
        # What the person has already comes before the list of systems, and stays in sight while that scrolls: at the end of a long list nobody finds it.
        # Converting only makes a copy of an image and no VM, but this is where people look for it. It works on this computer's own files, so not for another host
        have = row(label("Already have one?"), button("Import from VirtualBox…", lambda: go_on("vbox"), tip="Take over a machine, an .ova export or a single disk, with its settings"),
                   *([button("Convert disk images…", lambda: self.go(f"convert|{uri}"), tip="Copy an image into another format, such as VDI to qcow2")] if self.hosts[uri].local else []))
        for w in (first, row(label("Name"), name, spacing=12), wrong, have):
            top.pack_start(w, False, False, 0)
        p = Page("System", "Everything else is filled in for the system you choose. You can change any of it on the next page, before anything is made.")
        p.box.set_margin_top(18)
        whole = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)       # the name and the arrow stay in sight while the systems scroll
        whole.pack_start(top, False, False, 0)
        whole.pack_start(p, True, True, 0)
        whole.after_show = [name.grab_focus]
        for which in ("ai", uri) if here else (uri,):
            if which in self.drafts:
                a = self.drafts[which].answers()
                p.add_row(row(button(f"Go on with {a['name']}", lambda w=which: self.go(f"part|{w}|{self.drafts[w].now}")), label("You were putting this VM together.")))
        waiting = [s for s in reversed(self.drafts_kept(uri)) if all(d.uuid != s["uuid"] for d in self.drafts.values())]     # the newest first
        for s in waiting[:3]:                   # more would push the choice of the system out of sight
            p.add_row(row(button(f"Go on with {s['name']}", lambda s=s: self.go(f"later|{s['uuid']}")), label(f"Kept for later, {self.kept_state(s)}.")))
        if waiting[3:]:
            p.add_row(label(f"{len(waiting) - 3} more that you kept {'is' if len(waiting) == 4 else 'are'} in the list of all VMs.", "dim-label"))
        for s in builder.unfinished() if here else ():
            p.add_row(row(button(f"Go on with {s['settings']['name']}", lambda s=s: self.go(f"building|{s['uuid']}")), label("This VM is not finished yet.")))
        own = "you click through its installer once"
        why = {"windows11": "installs itself from your disc", "ubuntu26.04": "is downloaded and installs itself", "ubuntu24.04": "is downloaded and installs itself"} if here else {}
        order = ["ubuntu26.04", "windows11", "ubuntu24.04", "windows10", "debian", "fedora", "mint", "arch", "older", "dos"]
        why.update(older="Windows XP, ReactOS, Syllable and others from before 2012", dos="FreeDOS, MS-DOS, Windows 3.1, 95 and 98, from floppies or a disc")
        rows = [(k, ai.SYSTEMS[k][0], why.get(k, own), k == order[0]) for k in order]
        if here:
            rows += [(k, t, "from your own files", False) for k, t in MACS]
        if here and self.dos_on():
            rows.append((DOSBOX, "DOSBox", "DOS programs and games, and the import of disk images, folders and DOSBox setups", False))
        rows.append(("other", "Another system", own, False))
        rows.append(("vbox", "A VirtualBox machine", "or an .ova export, with its disks and settings. The original stays as it is", False))
        system = p.add_row(Options(rows))
        state = dict(auto="")

        def free_name():
            base = {"windows11": "win11", "windows10": "win10", "other": "vm", "vbox": "vm"}.get(system.value, re.sub(r"[^a-z0-9.]+", "-", system.value))
            return next(n for n in (base, *(f"{base}-{i}" for i in range(2, 999))) if n not in names)

        def fill():
            if name.get_text() == state["auto"]:                    # not typed by the person
                state["auto"] = free_name()
                name.set_text(state["auto"])
                name.grab_focus()               # selected, so that typing replaces it

        def go_on(chosen):
            """chosen: a key from the list of systems. The button for VirtualBox gives its own, whatever is marked in the list."""
            wrong.set_text(self.name_problem(name.get_text().strip(), names))
            wrong.set_visible(bool(wrong.get_text()))
            if wrong.get_text():
                return
            if chosen == DOSBOX:                # no VM, so nothing that follows here is about it
                self.go("newdos" if name.get_text() == state["auto"] else f"newdos|{name.get_text().strip()}")      # a name that nobody typed gives way to that of the import
            else:
                # A machine of VirtualBox has a name already. It counts unless the person typed another one
                self.new_vm(uri, chosen, "" if chosen == "vbox" and name.get_text() == state["auto"] else name.get_text().strip())
        system.picked = fill
        name.connect("activate", lambda _w: go_on(system.value))
        arrow.connect("clicked", lambda _w: go_on(system.value))
        fill()
        return whole

    @staticmethod
    def name_problem(name, names):
        """What is wrong with this name for a new VM, or "". names: those that are taken."""
        if name in names:
            return f"There is already a VM called {name}. Choose another name."
        if len(name.encode()) > 100:
            return "This name is too long. Use at most 100 letters."
        return "" if re.match(r"^\w[\w.+-]*\Z", name) else "Start the name with a letter or a number." if re.match(r"^[.+-]", name) else "Use only letters, numbers, dots, dashes and underscores in the name."

    def new_vm(self, uri, system, name):
        """Put a VM together from what is usual for the system, and show all of it."""
        self.talk = ()
        self.talks.pop(("draft", "ai"), None)       # the next new VM starts with an empty page of the AI
        for which in ("ai", uri) if uri == gpu.URI else (uri,):
            if which in self.drafts:
                self.keep_draft(self.drafts[which])
            self.drop_draft(which)
        if system == "vbox":
            self.go(f"virtualbox|{uri}|{name}")
        elif uri == gpu.URI and (builder.can_build(system) or system in dict(MACS)):
            self.start_draft(self.build_draft(dict(system=system, name=name)))
            self.after_filling("ai", OVERVIEW)
        else:
            self.own_installer(uri, dict(system=system, name=name))

    usage = {}                                  # connection -> (when, what the running VMs use)

    def using(self, uri):
        """What the running VMs use now. Looked at again after ten seconds."""
        when, found = self.usage.get(uri, (0, None))
        if found is None or time.monotonic() - when > 10:
            found = core._try(self.hosts[uri].in_use) or dict(memory=0, threads=0, vms=[], cards={}, usb={}, free=None)
            self.usage[uri] = time.monotonic(), found
        return found

    def free_now(self, uri):
        """What possible.choices() has to know about it. Only for this computer, others do not say."""
        now = self.using(uri)
        return dict(free=now["free"], taken=now["threads"]) if self.hosts[uri].local else {}

    def tight(self, uri, gib, cards, devs):
        """Advice when a new VM does not fit next to what is running now."""
        now, out = self.using(uri), []
        if self.hosts[uri].local and now["free"] is not None and gib > now["free"]:
            who = f"{' and '.join(now['vms'])} {'use' if len(now['vms']) > 1 else 'uses'} {now['memory']:.0f} GiB" if now["vms"] else "other programs use the rest"
            out.append(tip("caution", f"It gets {gib:.4g} GiB, but only {now['free']} GiB are free now: {who}. It can be made this way, but it starts only when enough is free."))
        for c in cards:
            if c in now["cards"]:
                out.append(tip("note", f"{now['cards'][c]} is using {devs[c].name} now. Two VMs can have the same card, but only one of them can run at a time."))
        return out

    def own_installer(self, uri, given, said=""):
        """The build screen for a system that the person installs from its own installer."""
        if given.get("vbox"):                   # kept for later. Its files are read again, because they may have changed
            self.open_virtualbox(uri, given["vbox"], given, said)
            return
        title, _os, *_rest, site = ai.SYSTEMS[given["system"]]
        win11 = given["system"] == "windows11"

        def ready(known):
            if uri == gpu.URI:
                self.drop_draft("ai")
            # Secure Boot and the TPM belong together: Windows 11 refuses a VM with only one of them. A disc that is surely another system gets
            # neither, because Secure Boot would keep one that isn't signed from starting.
            asks = win11 and (not given.get("foreign") or given.get("maybe11"))
            self.start_draft(self.manual_draft(uri, dict(given, title=title, site=site, os=ai.os_name(given["system"], known), tpm=asks,
                                                         firmware="secure" if asks else "uefi"), said))
            self.after_filling(uri, OVERVIEW)
        self.bg(self.hosts[uri].os_list, ready, "Filling in the VM", lambda _e: ready(()))

    def discs_for(self, system, d, box, take):
        """Offer the installation discs on this computer that hold the system, by what is on them. take(path) gets the newest one that is not
        damaged. A damaged one is still listed and says so, because the person may know better."""
        def work():
            found = []
            for p in isos()[:20]:
                try:
                    key, title = discs.identify(p)
                except Exception:               # a damaged disc must not hide the others
                    debug.log.exception("Looking at %s", p)
                    continue
                if key and (system in (key, "other") or key == "windows" and system in ("windows11", "windows10")):
                    found.append((p, title, key, key in ("windows", "windows10", "windows11") and discs.damaged(p)))
            # The good ones first, and among them those that say which Windows they are
            return [(p, title + (", looks damaged" if bad else "")) for p, title, key, bad in sorted(found, key=lambda x: (x[3], x[2] == "windows"))]

        def got(found):
            if not d.alive or not found:
                return
            box.pack_start(label("Found on this computer:"), False, False, 0)
            for p, title in found[:6]:
                box.pack_start(row(button(f"Use {os.path.basename(p)}", lambda p=p: take(p, True)), label(f"{title}, in {os.path.dirname(p)}", "dim-label")), False, False, 0)
            box.show_all()
            if system != "other":
                take(found[0][0], False)
        self.bg(work, got, failed=lambda e: None)

    def manual_draft(self, uri, given, said=""):
        """A new VM that gets its system from an installer that the person clicks through. Each part has settings and its XML."""
        h = self.hosts[uri]
        memory, threads = ai.memory_here(), os.cpu_count() or 2
        names = {v["real"] for v in self.data[uri]["vms"]}
        nets = self.network_choices(uri)
        there = given.get("machine_of")         # a machine of VirtualBox that becomes a VM, see virtualbox.read(). Its settings are the suggestions for each part
        pools = [("", "Default storage", "", True)] + [(q["name"], q["name"], "", False) for q in self.data[uri]["pools"] if q["active"] and q["name"] != "default"]
        if folder := boot_files.kept_folder(given):
            pools.append((folder, folder, "", False))
        d = Draft(self, uri, f"create|{uri}", "Build a virtual machine", lambda: (self.drop_draft(uri), self.go(f"create|{uri}")))
        state = dict(last=None, xml={}, uuid=given.get("uuid") or str(uuids.uuid4()), editor=None, busy=False)
        forms = {}
        custom = OnOff("Do not start it yet. I want to change its hardware first.")
        more = []
        if uri == gpu.URI and builder.can_build(given.get("system", "")) and not given.get("foreign"):
            more.append(row(button("Install it for me instead", lambda: self.build_from(self.as_settings(given["system"], answers()), part=OVERVIEW))))

        def xml_tab(key):
            return lambda page: self.with_xml(d, key, page, state, lambda: answers(), lambda a, edits: edited_xml(h, a, edits))
        who = ai.SYSTEMS[given["system"]][0] if given.get("system", "other") != "other" and not given.get("foreign") else "The system on your disc"
        d.add_overview("This is the machine from VirtualBox as a VM, with the settings that it had there. Click a part to change it. Nothing has been created yet." if there else
                       f"This is your VM, filled in and ready. {who} has its own installer, which you click through once on the VM's screen. "
                       "Click a part to change it. Nothing has been created yet.", custom, *more, wrap=xml_tab(OVERVIEW))

        def part(key, icon, title, question):
            f = forms[key] = Form()
            d.add_part(key, icon, title, question, f, wrap=xml_tab(key) if key in CUTS else None)
            return f
        sysf = part("system", "computer-symbolic", "Name and system", "What is it called, and what will run in it?")
        sysf.entry("name", "Name", given.get("name") or next(n for n in ("vm", *(f"vm{i}" for i in range(2, 999))) if n not in names))
        osbox = sysf.combo("os", "Operating system", [("", "Detect automatically")], given.get("os", ""), free=True,
                           hint="Type a short name such as win11 or ubuntu24.04, or leave it to be detected from the disc.")
        self.bg(h.os_list, lambda found: d.alive and [osbox.append(n, n) for n in found], failed=lambda e: None)
        inst = part("disc", "media-optical-symbolic", "Install from", "Where does the system come from?")
        inst.options("method", "Install from", [("iso", "A disc, floppy or USB stick image", "", True), ("url", "An internet address", "for Linux installers", False),
                                                ("import", "A disk image or hard drive that has a system on it", "", False),
                                                ("vbox", "A VirtualBox machine or image", "its .vbox file, an .ova or .ovf export, or a single disk", False), ("pxe", "The network (PXE)", "", False),
                                                ("manual", "Nothing yet", "saves the VM now, you add an installer later", False)], "vbox" if there else given.get("method"))
        source = inst.path("source", "Disc file", given.get("source", ""), browse=h.local)
        found = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inst.attach(found, 1, 40, 1, 1)
        if given.get("site"):
            found.pack_start(row(button(f"Open the download page of {given['title']}", lambda: self.open_site(given["site"]))), False, False, 0)
        if h.local and not given.get("source") and not there:
            self.discs_for(given.get("system", "other"), d, found, lambda p, asked: (asked or not source.entry.get_text()) and source.entry.set_text(p))
        inst.entry("kernel_args", "Installer options", "", "Optional kernel arguments.")
        drives = row(button("Hard drives of this computer…", lambda: self.pick_drive(source.entry.set_text)))        # shown for a system that is there already
        inst.attach(drives, 1, 41, 1, 1)
        found.pack_start(label("A disc, a floppy or an image for a USB stick. virtual-virtman sees which one it is.", "dim-label"), False, False, 0)
        ram = part("memory", "media-flash-symbolic", "Memory", "How much memory should the VM get while it runs?" + (
            f" This computer has {memory} GiB." if h.local else "")).options("memory", "Memory", (), given.get("memory"), "GiB", 1024, 1, memory if h.local else 4096)
        vcpus = part("cpu", "application-x-firmware-symbolic", "Processor", "How much of the processor may the VM use?" + (
            f" This computer has {threads} threads." if h.local else "")).options("vcpus", "Threads", (), given.get("vcpus"), "threads", 1, 1, threads if h.local else 512)
        disk = part("disk", "drive-harddisk-symbolic", "Disk", "Where does the VM keep its files?")
        disk.options("disk", "Disk", [("new", "Create a new disk", "it starts small and grows when it is used", True), ("existing", "Use a disk image that is here already", "", False),
                                      *([("drive", "Use a hard drive of this computer", "the drive or partition itself, not a file on it. No snapshots", False)] if h.local else []),
                                      ("none", "No disk", "", False)], given.get("disk"))
        panes = boot_files.BootFiles(self, uri, disk, lambda what, path: use(what, path)) if h.local else None
        picker = disk.drive("drive", "Hard drive", DrivePicker(self, given.get("drive", ""), lambda: refresh(True))) if h.local else None
        bus = disk.options("bus", "Disk type", (), given.get("bus"))
        disc_tick = driver_tick(disk, given)
        disk.options("take", "VirtualBox's disk", take_rows(there, h.local), given.get("take"))
        size = disk.options("size", "Size", (), given.get("size"), "GiB", 1, 1, 65536)
        disk.options("pool", "Kept in", pools, given.get("pool"))
        bus.least = size.least = 190            # or in a small window, the folder pane at the right would be cut off
        disk.path("disk_path", "Disk image", given.get("disk_path", "") if given.get("disk") == "existing" else "", browse=h.local)
        network = part("network", "network-wired-symbolic", "Network", "How is the VM connected?").options("network", "Network", (), given.get("network"))
        d.networks = networks.add_to(forms["network"], self, uri, network, nets, lambda: refresh(True))
        disp = part("display", "video-display-symbolic", "Screen", "How is the VM's screen shown in virtual-virtman? A graphics card of its own is chosen under Graphics card and hardware.")
        disp.options("graphics", "Screen", [("both", "SPICE and VNC", "beside QEMU Screen, which every VM has. SPICE adds copy and paste and USB, VNC is for other programs, too", True),
                                            ("vnc", "VNC", "simple, works with every system", False), ("spice", "SPICE", "fits its size to the window, shares the clipboard and sound", False),
                                            ("none", "None", "only a text console", False)], self.cfg["screens"])
        voice = part("sound", "audio-card-symbolic", "Sound", "How does the VM's sound reach you?").options("sound", "Sound", sound.rows() if uri == gpu.URI else [r for r in sound.rows() if r[0] == "spice"], given.get("sound"))
        if uri == gpu.URI:
            self.survey_sound(lambda: d.alive and (voice.fill(sound.rows()), refresh(True)))
        fw = part("firmware", "application-x-firmware-symbolic", "Firmware and chipset", "The recommended ones work for every current system and for graphics card passthrough.")
        era = fw.options("hardware", "Kind of computer", [("current", "A current one", "for systems from about 2012 on", True), ("older", "An older one", "for systems from about 1999 to 2012", False),
                                                          ("dos", "A DOS computer", "for DOS, Windows 3.1, 95 and 98", False)])
        firm = fw.options("firmware", "Firmware", [("uefi", "UEFI", "best for passthrough", True), ("secure", "UEFI with Secure Boot", "Windows 11 needs it", False),
                                            ("bios", "BIOS", "for old systems", False)])
        chips = fw.options("machine", "Chipset", [("q35", "Q35", "best for passthrough", True), ("pc", "i440FX", "for old systems", False)])
        chip = fw.check("tpm", "Add a TPM 2.0 (Windows 11 needs it)", given.get("tpm", False))
        ext = part("extras", "media-floppy-symbolic", "Extra disc, floppy and stick", "Optional. They can also be put in and swapped later, while the VM runs.")
        ext.path("drivers", "Extra disc (ISO)", "", "For Windows this can be the virtio driver disc.", browse=h.local)
        ext.path("floppy", "Floppy image", "", browse=h.local)
        ext.check("floppy_drive", "Give it an empty floppy drive", False, "Only needed without a floppy image. A DOS computer always has one.")
        ext.path("stick", "USB stick image", "", browse=h.local)
        devs, hardware, usb = {}, None, None
        if uri == gpu.URI:
            devs, held = gpu.scan(), self.using(uri)
            hardware = HardwarePicker(devs, [*(given.get("cards") or ()), *(given.get("devices") or ())], held["cards"])
            d.add_part("card", "video-display-symbolic", "Graphics card and hardware", "Tick one, several or all. What the motherboard wires together always goes together. It goes into "
                       f"the VM when you create it. You see first what that changes on {HOST}. An installer still runs on the virtual screen, and the VM has the hardware when it starts after that.", hardware)
            usb = UsbPicker(given.get("usb") or (), held=held["usb"])
            d.add_part("usb", "media-removable-symbolic", "USB devices", "Tick what belongs to the VM while it runs.", usb)
        go = d.finish("Create this VM", lambda: make())

        def use(what, path):
            """What the person chose in the folder panes."""
            name = os.path.basename(path)
            if what in ("disc", "system", "vbox"):
                put(inst, "method", {"disc": "iso", "system": "import"}.get(what, what))
                put(inst, "source", path)
                d.say({"disc": f"The VM starts from the disc {name}.", "system": f"The VM starts the system on {name}. You can change that under Install from.", "vbox": f"Reading {name}…"}[what])
                return
            d.say(f"The VM's disk is {name}. Its system comes from an installer, which you choose under Install from." if what == "disk" else "")       # what was said about another choice is over
            if inst["method"] in ("import", "vbox"):        # the disk came with that. Now it is another one, so an installer is needed
                put(inst, "source", "")
                put(inst, "method", "iso")
            if what == "drive":
                put(disk, "disk", "drive")
                picker.choose(path)
            elif what == "disk":
                put(disk, "disk", "existing")
                put(disk, "disk_path", path)

        def by_disc():
            """What the disc needs decides the kind of computer, until the person picks one."""
            if there and inst["method"] == "vbox":
                era.suggest(there["hardware"])
                firm.suggest(there["firmware"] if era.value == "current" else "bios")
                # Disks on IDE need the older chipset, which is also the one that VirtualBox has unless it is told otherwise
                chips.suggest("pc" if era.value != "current" or bus.value == "ide" else "q35")
                if ram.unit != ("GiB" if era.value == "current" else "MB"):
                    ram.unit, ram.factor, ram.high = ("GiB", 1024, memory if h.local else 4096) if era.value == "current" else ("MB", 1, 3584)
                return
            image = source.entry.get_text().strip() if inst["method"] == "import" else ""
            if h.local and state.get("image") != image:             # a system that is there already can't be asked which firmware it was installed for, but its disk shows it
                state.update(image=image, on_it=boot_files.look_at(image) if os.path.isfile(image) else None)
            on_it = state.get("on_it") or {}
            path = source.entry.get_text().strip() if inst["method"] == "iso" else ""
            if h.local and state.get("looked") != path:
                state.update(looked=path, kind=discs.medium(path), starts=discs.starts_with(path) if path and os.path.isfile(path) else None,
                             holds=discs.osinfo(path) if path and os.path.isfile(path) else "")
                if state["holds"] == "win11":   # also when the person chose "Another system". The disc knows better what it asks for
                    chip.set_active(True)
            starts = state.get("starts")
            key = given.get("system")
            old = on_it["hardware"] if on_it else key if key in ai.OLD else "dos" if state.get("kind") == "floppy" else "older" if starts == {"bios"} else "current"
            era.suggest(old)
            now = era.value
            firm.suggest("bios" if now != "current" or starts == {"bios"} or on_it.get("bios") else "secure" if state.get("holds") == "win11" else given.get("firmware", self.cfg["firmware"]))
            chips.suggest("q35" if now == "current" else "pc")
            unit = ("GiB", 1024, memory if h.local else 4096) if now == "current" else ("MB", 1, 3584)
            if ram.unit != unit[0]:
                if state.get("last"):           # what was chosen for another kind of computer does not fit this one
                    ram.touched = vcpus.touched = size.touched = False
                ram.unit, ram.factor, ram.high = unit

        def answers():
            a = {}
            for f in forms.values():
                a.update(f.answers())
            a["tpm"] = a["tpm"] and a["hardware"] == "current"
            if a["disk"] == "drive":            # from here on, a drive is a path like that of a disk image
                a["disk_path"] = a["drive"]
            a.update(cpu=self.cfg["cpu"], format=self.cfg["disk_format"], virt="auto", uuid=state["uuid"], customize=custom.get_active(),
                     cards=hardware.cards() if hardware else [], devices=hardware.others() if hardware else [], usb=usb.chosen() if usb else [],
                     extra_iso=[a["drivers"]] if a["drivers"] else [], machine_of=there,
                     os="" if a["os"] == "Detect automatically" or given.get("foreign") and a["hardware"] != "current" else a["os"])
            return a

        def problems(a):
            out = []
            if self.name_problem(a["name"], names):
                out.append(("system", self.name_problem(a["name"], names)))
            if a["method"] in ("iso", "url", "import") and not a["source"]:
                out.append(("disc", {"iso": "Choose the disc file, or “Nothing yet”.", "url": "Type the address."}.get(a["method"], "Choose the disk image.")))
            elif a["method"] in ("iso", "import") and h.local and not os.path.exists(a["source"]):
                out.append(("disc", "This file is not there."))
            elif a["method"] in ("iso", "import") and h.local and os.path.isdir(a["source"]):
                out.append(("disc", "This is a folder. Choose the disc file in it."))
            if a["method"] == "vbox" and (not there or os.path.realpath(a["source"]) != there["path"]):
                out.append(("disc", state.get("bad") or "Choose the .vbox, .ova or .ovf file, or the disk image."))
            if a["method"] == "vbox" and a["bus"] == "ide" and a["machine"] == "q35":
                out.append(("firmware", "This machine starts from an IDE disk, and the Q35 chipset has no IDE. Choose i440FX here, or SATA under Disk."))
            if a["firmware"] == "secure" and a["machine"] == "pc":
                out.append(("firmware", "Secure Boot works only with the Q35 chipset. Choose Q35, or another firmware."))
            out += [("extras", f"{a[k]} is not there.") for k in ("drivers", "floppy", "stick") if a[k] and h.local and not os.path.exists(a[k])]
            if a["method"] not in ("import", "vbox") and h.local and boot_files.gone(a):
                out.append(("disk", boot_files.gone(a)))
            if a["method"] not in ("import", "vbox") and a["disk"] == "existing" and a["disk_path"] and h.local and not os.path.exists(a["disk_path"]):
                out.append(("disk", "This disk image is not there."))
            if a["method"] not in ("import", "vbox") and a["disk"] == "drive" and not (a["disk_path"] and os.path.exists(a["disk_path"])):
                out.append(("disk", "This hard drive is not there." if a["disk_path"] else "Choose the hard drive."))
            if a["method"] not in ("import", "vbox") and a["disk"] == "existing" and not a["disk_path"]:
                out.append(("disk", "Choose the disk image."))
            return out

        def refresh(force=False):
            if not d.alive:
                return False
            by_disc()
            key = given.get("system") if given.get("system") in ai.SYSTEMS else next((k for k, s in ai.SYSTEMS.items() if s[1] and s[1] == sysf["os"]), "other")
            facts = dict(memory=memory if h.local else 128, threads=threads if h.local else 64, disk=65536, **self.free_now(uri))
            s = dict(system=key, title="" if key != "other" else "a system", source="disc", hardware=era.value, cards=[], size=size.value or 0, memory=ram.value or 0, vcpus=vcpus.value or 0)
            came = there if inst["method"] == "vbox" else None
            for k, _title, rows, _unit in possible.choices(s, facts, nets):
                if came and came.get(k):        # what it had in VirtualBox is recommended, also when that is less or more than what is usual
                    rows = as_it_was(rows, came[k], f"{came[k] / 1024:.4g} GiB" if era.value == "current" and k == "memory" else f"{came[k]} MB" if k == "memory" else str(came[k]),
                                     "fits the system on the disk" if came["bare"] else "as in VirtualBox")
                dict(vcpus=vcpus, memory=ram, size=size, network=network)[k].fill(rows)
            holds = state.get("holds", "") if inst["method"] == "iso" else ""
            named = "" if given.get("foreign") or sysf["os"] == "Detect automatically" else sysf["os"]
            types = possible.disk_types("other" if given.get("foreign") else key, named or holds, era.value, h.local and bool(drivers.disc()))
            if came:                            # the system in the disk has the driver for what it had. Whether it has another one, nobody can see from here
                first = came["disks"][0]
                was = first["bus"] if first["known"] else "ide" if era.value != "current" else "sata"           # when the file doesn't say it, it follows the kind of computer
                types = as_it_was([t for t in types if t[0] != "sata" or era.value == "current"], was, made.BUSES[was], "as in VirtualBox" if first["known"] else "every system from this time can start from it")
            bus.fill(types)
            disc_tick.suggest(h.local and bus.value == "virtio" and not came)
            a = answers()
            only = bool(a["cards"]) and len(gpu.gpus(devs)) == len(a["cards"])
            if usb:                             # with the last graphics card, the desktop closes, and the VM needs the keyboard and the mouse
                usb.suggest(only)
                a["usb"] = usb.chosen()
            now = {k: v for k, v in a.items() if k != "customize"}
            if now == state["last"] and not force:
                return True
            if state["last"] and now != state["last"]:
                self.settings_changed(d, state, {k for k, f in forms.items() if any(now[x] != state["last"][x] for x in f.fields)})
            state["last"] = now
            m = a["method"]
            if m == "vbox" and a["source"] and os.path.realpath(a["source"]) not in ((there or {}).get("path"), state.get("tried")) and os.path.isfile(a["source"]):
                state["tried"] = os.path.realpath(a["source"])      # once, or a file that can't be read would be tried again and again
                self.open_virtualbox(uri, a["source"], dict(name=a["name"] if a["name"] != given.get("name") else ""), wrong=lambda text: d.alive and (state.update(bad=text), refresh(True)))
            inst.show_rows(m in ("iso", "url", "import", "vbox"), "source")
            inst.rows["source"][0].set_text({"url": "Address", "import": "Disk image", "vbox": "VirtualBox file"}.get(m, "Disc file"))
            found.set_visible(m == "iso")
            inst.show_rows(m == "url", "kernel_args")
            whole = m in ("import", "vbox")     # the disk comes with the system on it
            disk.show_rows(not whole, "disk")
            disk.show_rows(m == "vbox" and bool(there), "take")
            disk.show_rows(not whole and a["disk"] == "new", "size")
            disk.show_rows((m == "vbox" and a["take"] != "itself" or not whole and a["disk"] == "new") and len(disk.rows["pool"][1].rows) > 1, "pool")
            disk.show_rows(m == "import" or not whole and a["disk"] in ("new", "existing"), "files")
            disk.show_rows(not whole and a["disk"] == "existing", "disk_path")
            disk.show_rows(not whole and a["disk"] == "drive", "drive")
            drives.set_no_show_all(True)
            drives.set_visible(m == "import" and h.local)
            disk.show_rows(whole or a["disk"] != "none", "bus")
            disk.show_rows(h.local, "driver_disc")
            if panes:
                panes.tell(a)
            wrong = problems(a)
            go.set_sensitive(not wrong)
            (d.next.get_style_context().add_class if wrong else d.next.get_style_context().remove_class)("suggested-action")
            d.set("system", a["name"] + (f": {given['title']}" if given.get("title") and a["os"] == given.get("os", "") else f": {a['os']}" if a["os"] else ""))
            d.set("disc", {"iso": os.path.basename(a["source"]), "url": a["source"], "import": os.path.basename(a["source"]), "vbox": f"VirtualBox: {os.path.basename(a['source'])}", "pxe": "the network", "manual": "nothing yet"}[m])
            d.set("memory", f"{a['memory'] / 1024:.4g} GiB" if a["memory"] >= 1024 else f"{a['memory']} MB")
            d.set("cpu", thread_count(a["vcpus"]))
            d.set("disk", os.path.basename(a["source"]) if m == "import" else vbox_words(there, a) if m == "vbox" else {"new": f"{a['size']} GiB, {made.BUSES[a['bus']]}{boot_files.where(a)}", "existing": os.path.basename(a["disk_path"]), "drive": picker.about() if picker else "", "none": "none"}[a["disk"]])
            d.set("network", dict(nets).get(a["network"], a["network"]).split(": ")[-1])
            d.set("display", {"both": "SPICE and VNC", "spice": "SPICE", "vnc": "VNC"}.get(a["graphics"], "none"))
            d.set("sound", sound.NAMES[a["sound"]])
            d.set("firmware", {"uefi": "UEFI", "secure": "UEFI, Secure Boot"}.get(a["firmware"], "BIOS") + (", TPM" if a["tpm"] else "") + {"older": ", older hardware", "dos": ", hardware for DOS"}.get(a["hardware"], ""))
            d.set("extras", ", ".join([os.path.basename(a[k]) for k in ("drivers", "floppy", "stick") if a[k]] + ["floppy drive"] * (a["floppy_drive"] and not a["floppy"])) or "none")
            if usb:
                d.set("card", hardware.names())
                d.set("usb", ", ".join(u["name"] for u in a["usb"]) or "none")
            for k in state["xml"]:
                d.set(k, (d.parts[k]["value"] + ", XML edited").lstrip(", "))
            tips = [t for w, what in ((vcpus, "Processor threads"), (ram, "Memory"), (size, "Disk")) for t in better(w, what)]
            tips += self.tight(uri, a["memory"] / 1024, a["cards"] + a["devices"], devs)
            if not whole and a["disk"] == "drive":
                tips += picker.tips(f"part|{uri}|disk")
            if h.local and not os.path.exists("/dev/kvm"):
                tips.append(tip("bad", "Hardware virtualization is off, so VMs will be very slow. " + (gpu.NO_SVM if gpu.in_vm() else "Turn on VT-x or SVM in the BIOS setup.")))
            if m == "vbox" and there:
                tips += self.vbox_tips(uri, there, a)
            starts = state.get("starts") if m == "iso" else None
            if m == "import" and state.get("on_it") and state["on_it"]["bios"]:
                tips.append(tip("note" if a["firmware"] == "bios" else "caution", "The system on this image was installed for BIOS" + (", so the VM has that." if a["firmware"] == "bios" else ", and you chose UEFI. It will probably not start."),
                                f"part|{uri}|firmware", "Firmware"))
            if starts == set():
                tips.append(tip("caution", "No computer can start from this image, as far as virtual-virtman can see. The VM is created all the same.", f"part|{uri}|disc", "Install from"))
            elif starts == {"bios"} and a["firmware"] != "bios":
                tips.append(tip("caution", "This disc only starts with BIOS, and you chose UEFI.", f"part|{uri}|firmware", "Firmware"))
            elif starts == {"uefi"} and a["firmware"] == "bios":
                tips.append(tip("caution", "This disc only starts with UEFI, and you chose BIOS.", f"part|{uri}|firmware", "Firmware"))
            elif starts == {"bios"} and a["hardware"] != "current":
                tips.append(tip("note", "This disc starts the way older computers do, so the VM gets hardware from that time: BIOS, an IDE disk and simple graphics.", f"part|{uri}|firmware",
                                "Firmware"))
            if (a["os"] == "win11" or holds == "win11") and not (a["firmware"] == "secure" and a["tpm"]):
                tips.append(tip("caution", "Windows 11 asks for both UEFI with Secure Boot and a TPM 2.0, and refuses to install without them.", f"part|{uri}|firmware", "Firmware"))
            if a["firmware"] == "secure":
                tips.append(tip("note", "Secure Boot only starts systems that are signed for it. If the disc does not start, choose UEFI or BIOS.", f"part|{uri}|firmware", "Firmware"))
            if a["cards"] or a["devices"]:
                tips.append(tip("note", "The hardware goes into the VM when you create it. " + (
                    "The installer runs on the virtual screen first, and the VM has the hardware when it starts after that." if m in new_hardware.INSTALLERS else "The VM has it from its first start on.")))
                tips += [tip("bad", t, f"part|{uri}|card", "Graphics card") for t in gpu.along(devs, a["cards"] + a["devices"])[1]]
            if only:
                tips.append(tip("caution", ("That is every graphics card" if len(a["cards"]) > 1 else "This is the only graphics card") + f", so {HOST}'s desktop closes while the VM runs with it."))
            if a["cards"]:
                tips += from_records(a["cards"], key)
            if hardware:
                tips += [tip("bad" if x.grave else "caution", x.text, f"part|{uri}|card" if x.addr else None, "Look at it") for x in d.warn_vital(devs, hardware.chosen(), a["usb"])]
            d.update(wrong, tips)
            self.keep_draft(d)
            return True

        def make():
            a, edits = answers(), dict(state["xml"])

            if a["method"] == "vbox":
                self.take_over(d, a, edits, go)
                return

            def new_vm(a):
                return h.create_vm(a, ET.tostring(edited_xml(h, a, edits), encoding="unicode") if edits else None)

            def failed(e):
                go.set_sensitive(True)
                self.message("The VM was not created.", str(e))

            def done(got):
                new, result = got
                self.sound_way_chosen(new, a["sound"])     # it was chosen in the form just now
                self.data[uri] = h.snapshot()
                self.forget_kept(state["uuid"])
                self.drop_draft(uri)
                self.rebuild_tree()
                # From here on it is all hardware to hand over, and the page for that tells graphics cards from the rest by itself
                self.wanted[new] = dict(a, cards=a["cards"] + a["devices"], hardware_result=result)
                self.go(f"made|{uri}|{new}")
                if result and a["method"] == "import" and not a["customize"]:
                    self.start_with_hardware(uri, new, result)

            main = a["source"] if a["method"] == "import" else a["disk_path"] if a["disk"] in ("existing", "drive") else ""      # the disk, where it is there already

            def begin(may_start):
                a["customize"] = a["customize"] or not may_start        # this computer still uses its drive, so its first start would be refused
                self.approve_hardware(uri, a, lambda: ET.tostring(edited_xml(h, a, edits), encoding="unicode"), build, go)

            def build(spec):
                """spec: the approved plan for the hardware, or None. A system that is there already starts only after it got the hardware, and an installer starts at once."""
                go.set_sensitive(False)
                how = dict(a, customize=a["customize"] or spec is not None and a["method"] == "import")
                self.bg(lambda: new_hardware.create(h, a, spec, lambda: new_vm(how)) if spec else (new_vm(how), None), done, f"Creating {a['name']}", failed)

            def ask():
                if h.local:
                    self.ask_drive(main, a["name"], begin)
                else:
                    begin(True)
            self.with_access(uri, [a["source"] if a["method"] in ("iso", "import") else "", a["disk_path"], a["drivers"], a["floppy"], a["stick"], boot_files.closed(a) if a["method"] not in ("import", "vbox") else ""], lambda: self.ask_second(uri, "", main, ask))
        d.answers, d.refresh, d.forms, d.edits, d.custom = answers, refresh, forms, state["xml"], custom
        d.uuid, d.uri, d.given = state["uuid"], uri, given
        d.say(said)
        d.open(OVERVIEW)
        GLib.timeout_add(400, refresh)
        return d

    @staticmethod
    def as_settings(system, a):
        """What was chosen for a system with its own installer, for the build that does the installation."""
        return dict({k: a[k] for k in ("name", "memory", "vcpus", "size", "network", "pool", "cards", "devices", "usb", "uuid", "bus", "driver_disc", "disk", "drive") if k in a}, system=system,
                    source=a["source"] if a["method"] == "iso" else "")

    def with_xml(self, d, key, page, state, answers, whole):
        """The settings of a part, with its XML one tab away. What is saved there is used when the VM is created.
        whole(answers, edits) works out the definition so far."""
        tabs, box, slot = Gtk.Stack(), Gtk.Box(orientation=Gtk.Orientation.VERTICAL), Gtk.Box()
        tabs.add_titled(page, "settings", "Settings")
        tabs.add_titled(slot, "xml", "XML")
        box.pack_start(Gtk.StackSwitcher(stack=tabs, halign=Gtk.Align.CENTER, margin_top=8), False, False, 0)
        box.pack_start(tabs, True, True, 0)

        def show(xml):
            def save(text):
                new = ET.fromstring(text)
                put_part(copy.deepcopy(state["root"]), CUTS[key][0], new, CUTS[key][1]) if key != OVERVIEW else None
                if key == OVERVIEW:
                    if new.findtext("uuid") != state["uuid"] or new.findtext("name") != answers()["name"]:
                        raise core.HostError("Keep the name and the uuid here. The name is changed under Name and system.")
                    state["xml"].clear()
                state["xml"][key] = text
                self.say("Your XML is used when the VM is created.")
                d.refresh(True)
                load()

            def checked(text):
                try:
                    save(text)
                except (ET.ParseError, core.HostError) as e:
                    self.message("This XML cannot be used.", str(e))
            clear(slot)
            slot.pack_start(XmlPage(XmlEditor(xml, checked, [("Save what you change here. It is used when the VM is created. Changing a setting of this part "
                                                             "afterwards discards it.", "dim-label")])), True, True, 0)
            slot.show_all()

        def load():
            a = answers()
            clear(slot)
            slot.pack_start(label("Working out the XML…", "dim-label"), False, False, 0)
            slot.show_all()

            def got(root):
                if d.alive:
                    state["root"] = root
                    show(ET.tostring(root if key == OVERVIEW else take_part(root, *CUTS[key]), encoding="unicode"))

            def failed(e):
                if d.alive:
                    clear(slot)
                    slot.pack_start(label(f"The XML can be shown when the settings fit together: {e}", "caution"), False, False, 0)
                    slot.show_all()
            self.bg(lambda: whole(a, dict(state["xml"])), got, failed=failed)
        tabs.connect("notify::visible-child-name", lambda t, _p: t.get_visible_child_name() == "xml" and load())
        box.connect("map", lambda _b: tabs.get_visible_child_name() == "xml" and load())
        return box

    wanted = {}                                 # VM -> what was chosen for it, while the program runs

    def page_made(self, uri, uuid):
        """After creating: what the VM really has, read back from it."""
        v = self.vm(uri, uuid)
        p = Page(f"{v['name']} is created", ("It was started. " + ("The system from VirtualBox" if (self.wanted.get(uuid) or {}).get("method") == "vbox" else "Its installer") + " is on its screen.") if v["state"] == "running" else "It is not started yet.")
        show = button("Show its screen", lambda: self.go(f"screen|{uri}|{uuid}"), "suggested-action") if v["state"] == "running" else self.power_row(uri, v)
        p.add_row(row(show, button("Its hardware", lambda: self.go(f"hardware|{uri}|{uuid}|overview"))))
        want = self.wanted.get(uuid)
        result = (want or {}).get("hardware_result")
        if result:
            try:                                # read now, because the page also opens again later, when the installer is done
                dom = self.hosts[uri].dom(uuid)
                lines = new_hardware.words(result, self.hosts[uri].xml(uuid), ET.fromstring(dom.XMLDesc(0)) if dom.isActive() else None)
            except core.libvirt.libvirtError as e:
                lines = [(f"The VM could not be read: {e}", "caution")]
            for text, kind in lines:
                p.add_row(label(text, kind))
            if result["restart"] and v["state"] != "running":
                p.add_row(row(button("Restart this computer now", lambda: self.offer_restart(f"{HOST} uses the card until then. After the restart it leaves the card alone, and the VM can start while "
                                                                                            "your desktop stays open."))))
        self.made_rows(p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)), uri, uuid, want)
        if want and want.get("method") == "vbox":
            self.after_virtualbox(p, uri, uuid, want)
        if uri == gpu.URI:
            p.add_row(row(*self.report_buttons(lambda: (uuid,), lambda app, at: new_hardware.report(app, at, uuid, want))))
        return p

    def made_rows(self, box, uri, uuid, want):
        """Every choice as the VM has it now. What differs is marked and leads to the place where it is set."""
        h = self.hosts[uri]
        if want is None:
            return
        try:
            devs = gpu.scan() if h.local else {}
            rows = made.compare(want, h.xml(uuid), h.storage(uuid), {a: x.name for a, x in devs.items()}, dict(self.network_choices(uri)))
        except (core.HostError, core.libvirt.libvirtError) as e:
            box.pack_start(label(f"The VM could not be read: {e}", "caution"), False, False, 0)
            box.show_all()
            return
        box.pack_start(label("What the VM has, read back from it", "section"), False, False, 0)
        wrong = [r for r in rows if not r[2]]
        box.pack_start(label("Every choice is in the VM." if not wrong else f"{len(wrong)} of {len(rows)} differ from what you chose.", "caution" if wrong else "good"),
                       False, False, 0)
        for what, text, ok, part in rows:
            line = row(label(f"{'✓' if ok else '✗'}  {what}:  {text}", "good" if ok else "caution"))
            if not ok and part == "card":
                def cards():
                    self.picked_cards = want["cards"]
                    self.go(f"gpu|{uri}|{uuid}")
                line.pack_start(button("Pass them through now", cards), False, False, 0)
            elif not ok:
                line.pack_start(button("Look at it", lambda part=part: self.go(f"hardware|{uri}|{uuid}|{part}")), False, False, 0)
            box.pack_start(line, False, False, 0)
        box.show_all()

    def settings_changed(self, d, state, parts):
        """Settings that changed replace the XML that was written for the same part before."""
        if time.monotonic() < d.settled:        # that was not the person
            return
        gone = [k for k in state["xml"] if k in parts or k == OVERVIEW]
        for k in gone:
            del state["xml"][k]
        if gone:
            self.say("The settings changed, so the XML that you had edited for them is no longer used.")

    # -- details ---------------------------------------------------------

    def next_start_note(self, p, uri, uuid):
        for text, kind in self.next_start_text(uri, uuid):
            p.add_row(label(text, kind))

    def next_start_text(self, uri, uuid):
        if self.vm(uri, uuid)["state"] == "shut off":
            return []
        return [("This VM is on. Changes here apply after it is fully shut down and started again.", "caution")]

    def size_choices(self, uri, root):
        """{"vcpus" or "memory": the possible sizes for this VM on this computer, the best one marked}"""
        local = self.hosts[uri].local
        key, title = system_of(root)
        facts = dict(threads=(os.cpu_count() or 2) if local else 64, disk=65536,
                     memory=ai.memory_here() if local else 128)
        cards = [h for h in root.findall("devices/hostdev") if h.get("type") == "pci"]
        s = dict(system=key, title=title or "a system", source="disc", cards=cards, size=0, memory=mib(root), vcpus=int(root.findtext("vcpu")))
        return facts, {k: rows for k, _title, rows, _unit in possible.choices(s, facts)}

    # -- snapshots -------------------------------------------------------

    def page_snapshots(self, uri, uuid):
        """The VM's snapshots, the oldest first: take, go back to, and delete."""
        h = self.hosts[uri]
        d = h.dom(uuid)
        p = Page("Snapshots", "A snapshot remembers the VM's disks, and its memory if it is on, so you can return to it.")
        rows = []
        cur = core._try(lambda: d.snapshotCurrent().getName(), "") if d.hasCurrentSnapshot() else ""
        for s in d.listAllSnapshots():
            x = ET.fromstring(s.getXMLDesc(0))
            t = datetime.datetime.fromtimestamp(int(x.findtext("creationTime") or 0))
            rows.append(((x.findtext("name") + ("  (current)" if x.findtext("name") == cur else ""),
                          t.strftime("%Y-%m-%d %H:%M"), x.findtext("state") or "", x.findtext("description") or ""), s))
        rows.sort(key=lambda r: r[0][1])
        table = Table(["Name", "Taken", "VM was", "Description"], rows)

        def need(fn):
            return lambda: fn(table.selected) if table.selected else self.message("Select a snapshot first.")

        def revert(s):
            if self.ask(f"Go back to {s.getName()}?", "Everything that changed in the VM since then is lost.", "Go back",
                        danger=True):
                def go_back():
                    """A snapshot of a VM that was on starts the VM again, with the hardware that it had then."""
                    x = ET.fromstring(s.getXMLDesc(0))
                    on = x.findtext("state") in ("running", "paused") and not d.isActive()
                    h.begin(lambda: d.revertToSnapshot(s, 0), *((uuid, x.find("domain")) if on else ()))
                self.do("Restoring the snapshot", go_back, "reload")

        def delete(s):
            if self.ask(f"Delete {s.getName()}?", "The VM itself does not change.", "Delete", danger=True):
                self.do("Deleting the snapshot", lambda: s.delete(0), "reload")

        def describe(s):
            x = ET.fromstring(s.getXMLDesc(0))
            a = self.ask_form("Describe " + s.getName(), lambda f: f.entry("t", "Description", x.findtext("description")), "Save")
            if a:
                el = x.find("description")
                if el is None:
                    el = ET.SubElement(x, "description")
                el.text = a["t"]
                flags = core.libvirt.VIR_DOMAIN_SNAPSHOT_CREATE_REDEFINE
                if s.getName() == cur:
                    flags |= core.libvirt.VIR_DOMAIN_SNAPSHOT_CREATE_CURRENT
                self.do("Saving", lambda: d.snapshotCreateXML(ET.tostring(x, encoding="unicode"), flags), "reload")
        p.add_row(beside(table, button("Go back to it", need(revert)), button("Edit description", need(describe)),
                         button("Delete", need(delete), "destructive-action")))
        p.heading("Take a snapshot")
        f = p.add_row(Form())
        f.entry("name", "Name", free_name([s.getName() for _cells, s in rows]))
        f.entry("desc", "Description", "")
        f.combo("where", "Kind", [("internal", "Inside the disk image (simple)"),
                                  ("external", "Separate files, disks only (works with raw disks)")])

        def take():
            a = f.answers()
            x = ET.Element("domainsnapshot")
            ET.SubElement(x, "name").text = a["name"]
            ET.SubElement(x, "description").text = a["desc"]
            flags = 0
            if a["where"] == "external":
                flags = core.libvirt.VIR_DOMAIN_SNAPSHOT_CREATE_DISK_ONLY | core.libvirt.VIR_DOMAIN_SNAPSHOT_CREATE_ATOMIC
            self.do("Taking the snapshot", lambda: d.snapshotCreateXML(ET.tostring(x, encoding="unicode"), flags), "reload")
        p.add_row(row(button("Take snapshot", take, "suggested-action")))
        return p

    # -- clone, move, delete --------------------------------------------

    def ask_delete(self, uri, v):
        """Delete a VM: only its definition, or its virtual disks as well."""
        self.bg(lambda: self.hosts[uri].storage(v["uuid"]), lambda disks: self._delete_dialog(uri, v, disks), "Looking at the VM's disks")

    def _delete_dialog(self, uri, v, disks):
        """Ask what to delete. Every file is listed with where it is and who else uses it, because a deleted disk does not come back. Cancel is
        what Enter does."""
        name, plan = v["name"], self.gpu_plans().get(v["uuid"]) if uri == gpu.URI else None
        dlg = ask_card(f"Delete {name}?", self)
        dlg.set_default_size(620, -1)
        yes = yes_or_cancel(dlg, "Delete", "destructive-action", Gtk.ResponseType.CANCEL)
        box = dlg.get_content_area()
        box.set_spacing(8)

        def add(w, indent=0):
            w.set_margin_start(indent)
            box.pack_start(w, False, False, 0)
            return w
        add(label(f"What should be deleted of {name}?", "section"))
        only = add(Gtk.RadioButton.new_with_label_from_widget(None, "Only the definition (XML)"))
        add(label("The virtual disks stay as files. A copy of the definition is kept in " + self.short(core.DELETED) + ".", "dim-label"), 28)
        both = add(Gtk.RadioButton.new_with_label_from_widget(only, "The definition and the virtual storage"))
        ticks = []
        listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        for d in disks:
            facts = [os.path.dirname(d["path"]), ", ".join(filter(None, (
                {"qcow2": "qcow2, grows as it is used", "raw": "raw image"}.get(d["kind"], d["kind"]),
                f"uses {core.human(d['size'])}" + (f" of up to {core.human(d['full'])}" if d["full"] and d["full"] > d["size"] else "") if d["size"] is not None
                else "its size cannot be read",
                "last changed " + time.strftime("%Y-%m-%d %H:%M", time.localtime(d["changed"])) if d["changed"] else ""))),
                f"Stays, because {d['keep']}." if d["keep"] else "No other VM on this computer uses it."]
            c = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=not d["keep"], tooltip_text=facts[-1])
            c.path, c.size, c.free = d["path"], d["size"] or 0, not d["keep"]
            ticks.append(c)
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            words.pack_start(label(os.path.basename(d["path"])), False, False, 0)
            words.pack_start(label("\n".join(facts), "dim-label"), False, False, 0)
            line = Gtk.Box(spacing=12)
            for w in (c, Gtk.Image.new_from_icon_name("drive-harddisk-symbolic", Gtk.IconSize.LARGE_TOOLBAR), words):
                line.pack_start(w, w is words, w is words, 0)
            add_line(listing, line)
        free = [c for c in ticks if c.free]
        every = Gtk.CheckButton(label="All of them")
        if disks:
            sw = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
                                    max_content_height=360)
            sw.add(listing)

            def fit(_w, area):
                """Show each disk whole, up to the largest height. GTK asks for the height before it knows how the text wraps, and then the last
                lines of a disk, which say whether another VM needs it, would be cut off."""
                want = min(listing.get_preferred_height_for_width(area.width)[1], 360)
                if want != sw.get_min_content_height():
                    GLib.idle_add(lambda: sw.set_min_content_height(want) and False)       # not during the layout, which this starts again
            listing.connect("size-allocate", fit)
            add(Sunken(sw), 28)
            if len(free) > 1:
                add(every, 38)
        if not free:
            both.set_sensitive(False)
            add(label("This VM has no virtual disk that can be deleted." if disks else "This VM has no virtual disk.", "dim-label"), 28)
        warn = add(label("", "caution"))
        notes = ([f"{name} is on and is turned off at once."] if v["state"] != "shut off" else []) + (
            [f"Its passthrough is undone first, so that {HOST} gets the hardware back. That needs your password."] if plan else [])
        if notes:
            add(label("\n".join(notes), "caution"))

        def changed(*_):
            listing.set_sensitive(both.get_active())
            every.set_sensitive(both.get_active())
            gone = [c for c in free if c.get_active()] if both.get_active() else []
            warn.set_text(f"{len(gone)} of {len(ticks)} disk{'s' if len(ticks) > 1 else ''} will be erased for good. That frees "
                          f"{core.human(sum(c.size for c in gone))}." if gone else "Tick the disks to erase." if both.get_active() else "No disk is erased.")
            yes.set_label("Delete the VM and the ticked disks" if both.get_active() else "Delete the definition")
            yes.set_sensitive(bool(gone) or not both.get_active())
        every.connect("toggled", lambda w: [c.set_active(w.get_active()) for c in free])
        for w in (both, *free):
            w.connect("toggled", changed)
        if len(free) == 1:                      # nothing to choose between
            both.connect("toggled", lambda w: free[0].set_active(w.get_active()))
        changed()
        box.show_all()
        ok = dlg.run() == Gtk.ResponseType.OK
        files = [c.path for c in free if c.get_active()] if both.get_active() else []
        whole = both.get_active()
        dlg.destroy()
        if ok:
            self.delete_vm(uri, v, files, whole, bool(plan))

    @staticmethod
    def short(path):
        home = os.path.expanduser("~")
        return "~" + path[len(home):] if path.startswith(home + "/") else path

    def delete_vm(self, uri, v, files, whole, plan):
        """Delete a VM. files: the disks to delete as well. whole: also what libvirt keeps for it. plan: its passthrough, which is undone first, or
        its setup would stay behind for a VM that is gone."""
        h, uuid, name = self.hosts[uri], v["uuid"], v["name"]
        spec = next((s for s in builder.unfinished() if s["uuid"] == uuid), None) if uri == gpu.URI else None
        restart = []
        self.go(f"vms|{uri}")

        def off():
            """Turn it off, and end a build that still works on it."""
            job = self.builds.get(uuid)
            if job and job["running"]:
                if job.get("build"):
                    job["build"].stop = True
                for _ in range(60):
                    if not job["running"]:
                        break
                    time.sleep(0.5)
            d = h.dom(uuid)
            if d.isActive():
                d.destroy()

        def remove(_r=None):
            def work():
                core.keep_definition(h.dom(uuid))
                problems = h.delete(uuid, files, keep_state=not whole)
                if spec:
                    pool = h.pool_for_new_disks(spec["settings"].get("pool", ""))
                    if builder.seed_name(spec) in pool.listVolumes():        # holds the password of its account
                        pool.storageVolLookupByName(builder.seed_name(spec)).delete()
                    builder.forget(spec)
                return problems
            self.do(f"Deleting {name}", work, done)

        def done(problems):
            self.builds.pop(uuid, None)
            if problems:
                self.message("The VM is gone, but some files are still there.", "\n".join(problems))
            if restart:
                self.offer_restart(f"{HOST} gets the VM's hardware back at the next restart.")

        def undo(_r):
            if not plan:
                remove()
                return

            def undone(out):
                if "REBOOT" in out.split():
                    restart.append(1)
                remove()
            self.root_steps("Undoing passthrough", [(["undo", uuid], None)], undone)
        self.do(f"Turning off {name}", off, undo)

    def page_manage(self, uri, uuid):
        """Clone, move and delete a VM, on one page."""
        v = self.vm(uri, uuid)
        p = Page("Clone, move or delete", v["name"])
        self.clone_rows(p, uri, uuid)
        self.move_rows(p, uri, uuid)
        p.heading("Delete")
        p.add_row(row(button("Delete this VM", lambda: self.ask_delete(uri, v), "destructive-action")))
        return p

    def page_clone(self, uri, uuid):
        p = Page("Clone " + self.vm(uri, uuid)["name"])
        self.clone_rows(p, uri, uuid)
        return p

    def page_move(self, uri, uuid):
        p = Page("Move " + self.vm(uri, uuid)["name"])
        self.move_rows(p, uri, uuid)
        return p

    def clone_rows(self, p, uri, uuid):
        """The part for a copy. The copy gets an automatic VNC port and a log file of its own, since two running VMs cannot share them."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        p.heading("Clone")
        f = p.add_row(Form())
        f.entry("name", "Name of the copy", v["real"] + "-clone")
        f.check("share", "Share the disks instead of copying them", False,
                "Fast, and it takes no room. But then only one of the two VMs can be on at a time, and what one changes on a disk, the other one finds there. To have both on at once, copy them.")

        def clone():
            a = f.answers()
            args = ["--original", v["real"], "--name", a["name"], "--auto-clone"]
            for path, _ro, _shared in h.disks(uuid) if a["share"] else []:
                args += ["--preserve-data", "--file", path]
            if a["share"]:
                args = [x for x in args if x != "--auto-clone"]

            def work():
                h.virt("virt-clone", *args)
                copy_ = h.open().lookupByName(a["name"]).UUIDString()
                root = h.xml(copy_)
                own_log = bootlog.moved(root)
                title = root.find("title")
                if title is not None:           # the lists show the title, and two VMs that look the same there would be mixed up
                    root.remove(title)
                if any(g.get("type") == "vnc" for g in root.findall("devices/graphics")):    # two VMs can't share a port
                    h.define(core.set_vnc(root, h.new_port(copy_)))
                elif own_log or title is not None:
                    h.define(root)
            self.do(f"Cloning {v['name']}", work)
        if v["state"] == "shut off":
            p.add_row(row(button("Clone", clone, "suggested-action")))
        else:
            p.add_row(label("Shut the VM down to clone it.", "caution"))

    def move_rows(self, p, uri, uuid):
        """The part for moving a VM to another computer, with its risks as choices that are off at first."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        p.heading("Move to another computer")
        g = p.add_row(Form())
        g.combo("dest", "New home", [(u, x.label) for u, x in self.hosts.items() if u != uri], free=True,
                hint="Example: qemu+ssh://root@192.168.1.20/system")
        g.check("live", "Keep the VM running while it moves", True)
        g.check("storage", "Copy the disks too", False, "Leave off if both computers see the same storage.")
        g.check("keep", "Leave a copy of the definition here", False)
        g.check("unsafe", "Move even if disk caching makes it risky", False)

        def migrate():
            a = g.answers()
            if not a["dest"]:
                self.message("Choose or type where it should go first.")
                return
            if not self.ask(f"Move {v['name']} to {a['dest']}?", "This can take a while.", "Move"):
                return
            L = core.libvirt
            flags = L.VIR_MIGRATE_PERSIST_DEST | L.VIR_MIGRATE_PEER2PEER | L.VIR_MIGRATE_TUNNELLED
            on = v["state"] in ("running", "paused")
            if a["storage"]:
                flags = (flags & ~L.VIR_MIGRATE_TUNNELLED) | L.VIR_MIGRATE_NON_SHARED_DISK
            flags |= (L.VIR_MIGRATE_LIVE if a["live"] and on else 0) | (L.VIR_MIGRATE_OFFLINE if not on else 0)
            if not on:
                flags &= ~(L.VIR_MIGRATE_TUNNELLED | L.VIR_MIGRATE_NON_SHARED_DISK)
            flags |= (0 if a["keep"] else L.VIR_MIGRATE_UNDEFINE_SOURCE) | (L.VIR_MIGRATE_UNSAFE if a["unsafe"] else 0)
            self.do(f"Moving {v['name']}", lambda: h.dom(uuid).migrateToURI3(a["dest"], {}, flags),
                    lambda _r: self.go(f"vms|{uri}"))
        p.add_row(row(button("Move", migrate)))


# ---------------------------------------------------- definition helpers
