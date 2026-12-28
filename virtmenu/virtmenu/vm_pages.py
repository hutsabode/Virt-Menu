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
from . import bootlog, bridge, builder, core, debug, devices, discs, disk_use, drivers, firmware, gpu, in_vm, made, networks, possible, qemu_line, room, share, sound, virtual_screen
from .advice import better, from_records, tip
from .cards import ask_card, yes_or_cancel
from .details import device_keys, kind_of, mib, put_mib, put_part, system_of, take_part, thread_count
from .distro import HOST
from .draft import OVERVIEW, Draft, driver_tick
from .gpu_pages import UsbPicker
from .graphs import VM_GRAPHS, Graphs, vm_sampler
from .host_pages import MACS, isos
from .pick_drive import DrivePicker
from .pick_hardware import HardwarePicker
from .ui import Facts, Form, Lines, Options, Page, Scroll, Sunken, Table, XmlEditor, XmlPage, add_line, beside, button, clear, edit_title, label, menu_button, row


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
        if action in warn and self.cfg["confirm"] and not self.ask(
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
        if action == "start" and v["state"] != "paused" and not self.confirm_hand_over(uri, v, lambda: self.power(uri, self.vm(uri, v["uuid"]) or v, "start")):
            return
        if action == "start" and v["state"] != "paused":
            self.launch(uri, v["uuid"])
            return
        self.do(f"{words[action]} {v['name']}", lambda: self.hosts[uri].power(v["uuid"], action),
                "reload" if action == "forget" else None)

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
        p.add_row(Facts([(what, text, (lambda k=key: self.go(f"{k}|{uri}|{uuid}" if k in ("gpu", "virtual") else f"hw|{uri}|{uuid}|{k}")) if key else None, False)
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

    def boot_with(self, uri, vms, on):
        """Let these VMs start with the computer, or not."""
        change = [v["uuid"] for v in vms if bool(v.get("boot")) != on]
        if change:
            self.do("Saving", lambda: self.hosts[uri].start_with_computer(change, on))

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
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=28, margin_end=28, margin_top=28)
        first = row(label("Create a virtual machine", "page-title"))
        first.pack_end(arrow, False, False, 0)
        for w in (first, row(label("Name"), name, spacing=12), wrong):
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
        rows.append(("other", "Another system", own, False))
        system = p.add_row(Options(rows))
        state = dict(auto="")

        def free_name():
            base = {"windows11": "win11", "windows10": "win10", "other": "vm"}.get(system.value, re.sub(r"[^a-z0-9.]+", "-", system.value))
            return next(n for n in (base, *(f"{base}-{i}" for i in range(2, 999))) if n not in names)

        def fill():
            if name.get_text() == state["auto"]:                    # not typed by the person
                state["auto"] = free_name()
                name.set_text(state["auto"])
                name.grab_focus()               # selected, so that typing replaces it

        def go_on(*_):
            wrong.set_text(self.name_problem(name.get_text().strip(), names))
            wrong.set_visible(bool(wrong.get_text()))
            if not wrong.get_text():
                self.new_vm(uri, system.value, name.get_text().strip())
        system.picked = fill
        name.connect("activate", go_on)
        arrow.connect("clicked", go_on)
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
        if uri == gpu.URI and (builder.can_build(system) or system in dict(MACS)):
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
        pools = [("", "Default storage", "", True)] + [(q["name"], q["name"], "", False) for q in self.data[uri]["pools"] if q["active"] and q["name"] != "default"]
        d = Draft(self, uri, f"create|{uri}", "Build a virtual machine", lambda: (self.drop_draft(uri), self.go(f"create|{uri}")))
        state = dict(last=None, xml={}, uuid=given.get("uuid") or str(uuids.uuid4()), editor=None, busy=False)
        forms = {}
        custom = Gtk.CheckButton(label="Do not start it yet. I want to change its hardware first.")
        more = []
        if uri == gpu.URI and builder.can_build(given.get("system", "")) and not given.get("foreign"):
            more.append(row(button("Install it for me instead", lambda: self.build_from(self.as_settings(given["system"], answers()), part=OVERVIEW))))

        def xml_tab(key):
            return lambda page: self.with_xml(d, key, page, state, lambda: answers(), lambda a, edits: edited_xml(h, a, edits))
        who = ai.SYSTEMS[given["system"]][0] if given.get("system", "other") != "other" and not given.get("foreign") else "The system on your disc"
        d.add_overview(f"This is your VM, filled in and ready. {who} has its own installer, which you click through once on the VM's screen. "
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
                                                ("import", "A disk image or hard drive that has a system on it", "", False), ("pxe", "The network (PXE)", "", False),
                                                ("manual", "Nothing yet", "saves the VM now, you add an installer later", False)])
        source = inst.path("source", "Disc file", given.get("source", ""), browse=h.local)
        found = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inst.attach(found, 1, 40, 1, 1)
        if given.get("site"):
            found.pack_start(row(button(f"Open the download page of {given['title']}", lambda: self.open_site(given["site"]))), False, False, 0)
        if h.local and not given.get("source"):
            self.discs_for(given.get("system", "other"), d, found, lambda p, asked: (asked or not source.entry.get_text()) and source.entry.set_text(p))
        inst.entry("kernel_args", "Installer options", "", "Optional kernel arguments.")
        drives = row(button("Hard drives of this computer…", lambda: self.pick_drive(source.entry.set_text)))        # shown for a system that is there already
        inst.attach(drives, 1, 41, 1, 1)
        found.pack_start(label("A disc, a floppy or an image for a USB stick. Virt Menu sees which one it is.", "dim-label"), False, False, 0)
        ram = part("memory", "media-flash-symbolic", "Memory", "How much memory should the VM get while it runs?" + (
            f" This computer has {memory} GiB." if h.local else "")).options("memory", "Memory", (), given.get("memory"), "GiB", 1024, 1, memory if h.local else 4096)
        vcpus = part("cpu", "application-x-firmware-symbolic", "Processor", "How much of the processor may the VM use?" + (
            f" This computer has {threads} threads." if h.local else "")).options("vcpus", "Threads", (), given.get("vcpus"), "threads", 1, 1, threads if h.local else 512)
        disk = part("disk", "drive-harddisk-symbolic", "Disk", "Where does the VM keep its files?")
        disk.options("disk", "Disk", [("new", "Create a new disk", "it starts small and grows when it is used", True), ("existing", "Use a disk image that is here already", "", False),
                                      *([("drive", "Use a hard drive of this computer", "the drive or partition itself, not a file on it. No snapshots", False)] if h.local else []),
                                      ("none", "No disk", "", False)], given.get("disk"))
        picker = disk.drive("drive", "Hard drive", DrivePicker(self, given.get("drive", ""), lambda: refresh(True))) if h.local else None
        bus = disk.options("bus", "Disk type", (), given.get("bus"))
        disc_tick = driver_tick(disk, given)
        size = disk.options("size", "Size", (), given.get("size"), "GiB", 1, 1, 65536)
        disk.options("pool", "Kept in", pools, given.get("pool"))
        disk.path("disk_path", "Disk image", "", browse=h.local)
        network = part("network", "network-wired-symbolic", "Network", "How is the VM connected?").options("network", "Network", (), given.get("network"))
        d.networks = networks.add_to(forms["network"], self, uri, network, nets, lambda: refresh(True))
        disp = part("display", "video-display-symbolic", "Screen", "How is the VM's screen shown in Virt Menu? A graphics card can be added after the VM is created.")
        disp.options("graphics", "Screen", [("both", "SPICE and VNC", "beside QEMU Screen, which every VM has. SPICE adds copy and paste and USB, VNC has a port of its own", True),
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
            d.add_part("card", "video-display-symbolic", "Graphics card and hardware", "Tick one, several or all. What the motherboard wires together always goes together. The system is "
                       f"installed on the virtual screen first. The last page then offers to pass the hardware through, because that also changes files of {HOST}.", hardware)
            usb = UsbPicker(given.get("usb") or (), held=held["usb"])
            d.add_part("usb", "media-removable-symbolic", "USB devices", "Tick what belongs to the VM while it runs.", usb)
        go = d.finish("Create this VM", lambda: make())

        def by_disc():
            """What the disc needs decides the kind of computer, until the person picks one."""
            path = source.entry.get_text().strip() if inst["method"] == "iso" else ""
            if h.local and state.get("looked") != path:
                state.update(looked=path, kind=discs.medium(path), starts=discs.starts_with(path) if path and os.path.isfile(path) else None,
                             holds=discs.osinfo(path) if path and os.path.isfile(path) else "")
                if state["holds"] == "win11":   # also when the person chose "Another system". The disc knows better what it asks for
                    chip.set_active(True)
            starts = state.get("starts")
            key = given.get("system")
            old = key if key in ai.OLD else "dos" if state.get("kind") == "floppy" else "older" if starts == {"bios"} else "current"
            era.suggest(old)
            now = era.value
            firm.suggest("bios" if now != "current" or starts == {"bios"} else "secure" if state.get("holds") == "win11" else given.get("firmware", self.cfg["firmware"]))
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
                     extra_iso=[a["drivers"]] if a["drivers"] else [],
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
            if a["firmware"] == "secure" and a["machine"] == "pc":
                out.append(("firmware", "Secure Boot works only with the Q35 chipset. Choose Q35, or another firmware."))
            out += [("extras", f"{a[k]} is not there.") for k in ("drivers", "floppy", "stick") if a[k] and h.local and not os.path.exists(a[k])]
            if a["method"] != "import" and a["disk"] == "existing" and a["disk_path"] and h.local and not os.path.exists(a["disk_path"]):
                out.append(("disk", "This disk image is not there."))
            if a["method"] != "import" and a["disk"] == "drive" and not (a["disk_path"] and os.path.exists(a["disk_path"])):
                out.append(("disk", "This hard drive is not there." if a["disk_path"] else "Choose the hard drive."))
            if a["method"] != "import" and a["disk"] == "existing" and not a["disk_path"]:
                out.append(("disk", "Choose the disk image."))
            return out

        def refresh(force=False):
            if not d.alive:
                return False
            by_disc()
            key = given.get("system") if given.get("system") in ai.SYSTEMS else next((k for k, s in ai.SYSTEMS.items() if s[1] and s[1] == sysf["os"]), "other")
            facts = dict(memory=memory if h.local else 128, threads=threads if h.local else 64, disk=65536, **self.free_now(uri))
            s = dict(system=key, title="" if key != "other" else "a system", source="disc", hardware=era.value, cards=[], size=size.value or 0, memory=ram.value or 0, vcpus=vcpus.value or 0)
            for k, _title, rows, _unit in possible.choices(s, facts, nets):
                dict(vcpus=vcpus, memory=ram, size=size, network=network)[k].fill(rows)
            holds = state.get("holds", "") if inst["method"] == "iso" else ""
            named = "" if given.get("foreign") or sysf["os"] == "Detect automatically" else sysf["os"]
            bus.fill(possible.disk_types("other" if given.get("foreign") else key, named or holds, era.value, h.local and bool(drivers.disc())))
            disc_tick.suggest(h.local and bus.value == "virtio")
            a = answers()
            now = {k: v for k, v in a.items() if k != "customize"}
            if now == state["last"] and not force:
                return True
            if state["last"] and now != state["last"]:
                self.settings_changed(d, state, {k for k, f in forms.items() if any(now[x] != state["last"][x] for x in f.fields)})
            state["last"] = now
            m = a["method"]
            inst.show_rows(m in ("iso", "url", "import"), "source")
            inst.rows["source"][0].set_text({"url": "Address", "import": "Disk image"}.get(m, "Disc file"))
            found.set_visible(m == "iso")
            inst.show_rows(m == "url", "kernel_args")
            disk.show_rows(m != "import", "disk")
            disk.show_rows(m != "import" and a["disk"] == "new", "size")
            disk.show_rows(m != "import" and a["disk"] == "new" and len(pools) > 1, "pool")
            disk.show_rows(m != "import" and a["disk"] == "existing", "disk_path")
            disk.show_rows(m != "import" and a["disk"] == "drive", "drive")
            drives.set_no_show_all(True)
            drives.set_visible(m == "import" and h.local)
            disk.show_rows(m == "import" or a["disk"] != "none", "bus")
            disk.show_rows(h.local, "driver_disc")
            wrong = problems(a)
            go.set_sensitive(not wrong)
            (d.next.get_style_context().add_class if wrong else d.next.get_style_context().remove_class)("suggested-action")
            d.set("system", a["name"] + (f": {given['title']}" if given.get("title") and a["os"] == given.get("os", "") else f": {a['os']}" if a["os"] else ""))
            d.set("disc", {"iso": os.path.basename(a["source"]), "url": a["source"], "import": os.path.basename(a["source"]), "pxe": "the network", "manual": "nothing yet"}[m])
            d.set("memory", f"{a['memory'] / 1024:.4g} GiB" if a["memory"] >= 1024 else f"{a['memory']} MB")
            d.set("cpu", thread_count(a["vcpus"]))
            d.set("disk", os.path.basename(a["source"]) if m == "import" else {"new": f"{a['size']} GiB, {made.BUSES[a['bus']]}", "existing": os.path.basename(a["disk_path"]), "drive": picker.about() if picker else "", "none": "none"}[a["disk"]])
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
            if m != "import" and a["disk"] == "drive":
                tips += picker.tips(f"part|{uri}|disk")
            if h.local and not os.path.exists("/dev/kvm"):
                tips.append(tip("bad", "Hardware virtualization is off, so VMs will be very slow. " + (gpu.NO_SVM if gpu.in_vm() else "Turn on VT-x or SVM in the BIOS setup.")))
            starts = state.get("starts") if m == "iso" else None
            if starts == set():
                tips.append(tip("caution", "No computer can start from this image, as far as Virt Menu can see. The VM is created all the same.", f"part|{uri}|disc", "Install from"))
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
                tips.append(tip("note", "The system is installed on the virtual screen first. After that you pass the hardware through."))
            if a["cards"]:
                tips += from_records(a["cards"], key)
            if hardware:
                tips += [tip("bad" if x.grave else "caution", x.text, f"part|{uri}|card" if x.addr else None, "Look at it") for x in d.warn_vital(devs, hardware.chosen(), a["usb"])]
            d.update(wrong, tips)
            self.keep_draft(d)
            return True

        def make():
            a, edits = answers(), dict(state["xml"])

            def work():
                return h.create_vm(a, ET.tostring(edited_xml(h, a, edits), encoding="unicode") if edits else None)

            def failed(e):
                go.set_sensitive(True)
                self.message("The VM was not created.", str(e))

            def done(new):
                self.sound_way_chosen(new, a["sound"])     # it was chosen in the form just now
                self.data[uri] = h.snapshot()
                self.forget_kept(state["uuid"])
                self.drop_draft(uri)
                self.rebuild_tree()
                # From here on it is all hardware to hand over, and the page for that tells graphics cards from the rest by itself
                self.wanted[new] = dict(a, cards=a["cards"] + a["devices"])
                self.go(f"made|{uri}|{new}")

            main = a["source"] if a["method"] == "import" else a["disk_path"] if a["disk"] in ("existing", "drive") else ""      # the disk, where it is there already

            def begin(may_start):
                a["customize"] = a["customize"] or not may_start        # this computer still uses its drive, so its first start would be refused
                go.set_sensitive(False)
                self.bg(work, done, f"Creating {a['name']}", failed)

            def ask():
                if h.local:
                    self.ask_drive(main, a["name"], begin)
                else:
                    begin(True)
            self.with_access(uri, [a["source"] if a["method"] in ("iso", "import") else "", a["disk_path"], a["drivers"], a["floppy"], a["stick"]], lambda: self.ask_second(uri, "", main, ask))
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
        p = Page(f"{v['name']} is created", "It was started, and its installer is on its screen." if v["state"] == "running" else "It is not started yet.")
        show = button("Show its screen", lambda: self.go(f"screen|{uri}|{uuid}"), "suggested-action") if v["state"] == "running" else self.power_row(uri, v)
        p.add_row(row(show, button("Its hardware", lambda: self.go(f"hw|{uri}|{uuid}|overview"))))
        self.made_rows(p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)), uri, uuid, self.wanted.get(uuid))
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
                line.pack_start(button("Look at it", lambda part=part: self.go(f"hw|{uri}|{uuid}|{part}")), False, False, 0)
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

    def page_overview(self, uri, uuid):
        """The VM's name, description and basic facts."""
        h, v = self.hosts[uri], self.vm(uri, uuid)
        root, d = h.xml(uuid), h.dom(uuid)
        p = Page(v["name"])
        f = p.add_row(Form())
        f.entry("name", "Name", v["real"], "" if v["state"] == "shut off" else "Shut the VM down to rename it.")
        f.rows["name"][1].set_sensitive(v["state"] == "shut off")
        f.entry("title", "Title", root.findtext("title"))
        f.entry("description", "Description", root.findtext("description"), width=60)
        t = root.find("os/type")
        info = ["ID: " + uuid, f"Chipset: {'Q35' if 'q35' in t.get('machine', '') else 'i440FX' if 'i440fx' in t.get('machine', '') else t.get('machine')}",
                f"Firmware: {firmware.NAMES[firmware.kind(root)]}", f"Architecture: {t.get('arch')}",
                f"Type: {'KVM (fast)' if root.get('type') == 'kvm' else root.get('type') + ' (software emulation)'}"]
        meta = next((e.get("id") for e in root.iter() if e.tag.endswith("}os") and e.get("id")), None)
        if meta:
            info.append(f"Operating system: {meta}")

        def save():
            a = f.answers()

            def work():
                x = h.xml(uuid)
                for tag in ("title", "description"):
                    el = x.find(tag)
                    if a[tag]:
                        if el is None:
                            el = ET.Element(tag)
                            x.insert(2, el)
                        el.text = a[tag]
                    elif el is not None:
                        x.remove(el)
                h.define(x)
                if a["name"] != v["real"]:
                    h.rename(uuid, a["name"])
            self.do("Saving", work, "reload")
        p.add_row(row(button("Save", save, "suggested-action")))
        # The tick boxes for this are in the list of all VMs, where one sees at once which VMs start together.
        p.add_row(row(button("Change it under All VMs", lambda: self.go(f"vms|{uri}")),
                      label("This VM starts with the computer." if d.autostart() else "This VM does not start with the computer."), spacing=14))
        p.heading("Details")
        lab = p.add_row(label("\n".join(info)))
        lab.set_selectable(True)
        return p

    def size_choices(self, uri, root):
        """{"vcpus" or "memory": the possible sizes for this VM on this computer, the best one marked}"""
        local = self.hosts[uri].local
        key, title = system_of(root)
        facts = dict(threads=(os.cpu_count() or 2) if local else 64, disk=65536,
                     memory=ai.memory_here() if local else 128)
        cards = [h for h in root.findall("devices/hostdev") if h.get("type") == "pci"]
        s = dict(system=key, title=title or "a system", source="disc", cards=cards, size=0, memory=mib(root), vcpus=int(root.findtext("vcpu")))
        return facts, {k: rows for k, _title, rows, _unit in possible.choices(s, facts)}

    def page_cpu(self, uri, uuid):
        """The VM's processor: how many threads, which model, and how they are divided."""
        h = self.hosts[uri]
        x = h.xml(uuid)
        facts, rows = self.size_choices(uri, x)
        p = Page("Processor", f"How much of the processor may the VM use? This computer has {facts['threads']} threads." if h.local else "")
        self.next_start_note(p, uri, uuid)
        f = p.add_row(Form())
        vc, cpu = x.find("vcpu"), x.find("cpu")
        most = int(vc.text)
        now = int(vc.get("current", most))
        f.options("now", "Processor threads", rows["vcpus"], now, "threads", 1, 1, max(facts["threads"], now))
        f.spin("max", "Most it can grow to", most, 1, 1024, hint="While it runs. It is never less than the number above.")
        cur = "" if cpu is None else cpu.get("mode") if cpu.get("mode") != "custom" else cpu.findtext("model") or ""
        box = f.combo("model", "Processor model", [("host-passthrough", "Same as this computer (fastest)"),
                                                   ("host-model", "Close match (easier to migrate)"), ("", "Hypervisor default")], cur)
        self.bg(lambda: h.open().getCPUModelNames("x86_64", 0),
                lambda names: box.get_parent() and [box.append(n, n) for n in names if n != cur], failed=lambda e: None)
        topo = cpu.find("topology") if cpu is not None else None
        f.check("topology", "Set sockets, cores and threads by hand", topo is not None,
                "Helps Windows Home, which only uses one socket.")
        for k in ("sockets", "cores", "threads"):
            f.spin(k, k.capitalize(), int(topo.get(k, 1)) if topo is not None else most if k == "cores" else 1, 1, 1024)

        def save():
            a = f.answers()
            if a["max"] == most and most == now:    # it could not grow before, so it follows the number that was chosen
                a["max"] = a["now"]
            a["max"] = max(a["max"], a["now"])
            if a["topology"]:
                product = a["sockets"] * a["cores"] * a["threads"]
                if product != a["max"] and a["now"] != now:
                    self.message("The numbers do not fit together.", f"{a['sockets']} sockets with {a['cores']} cores and {a['threads']} threads each make "
                                 f"{product}, not {a['now']}. Change them, or take the tick away.")
                    return
                a["max"] = product
                a["now"] = min(a["now"], a["max"]) if a["now"] != most else a["max"]

            def alter(r):
                e = r.find("vcpu")
                e.text = str(a["max"])
                e.attrib.pop("current", None)
                if a["now"] != a["max"]:
                    e.set("current", str(a["now"]))
                set_cpu(r, a, cur)
            self.approve_settings(uri, uuid, "Processor", alter)
        p.add_row(row(button("Save", save, "suggested-action")))
        return p

    def page_memory(self, uri, uuid):
        """The VM's memory. A limit that was the same as the memory stays the same, so that the VM does not get one it did not have."""
        h = self.hosts[uri]
        x = h.xml(uuid)
        facts, rows = self.size_choices(uri, x)
        p = Page("Memory", f"How much memory should the VM get while it runs? This computer has {facts['memory']} GiB." if h.local else "")
        self.next_start_note(p, uri, uuid)
        f = p.add_row(Form())
        now, most = mib(x, "currentMemory"), mib(x)
        listed = [q for q in rows["memory"] if q[0] % 1024 == 0]
        if now not in [q[0] for q in listed]:
            listed = sorted([*listed, (now, f"{now / 1024:g} GiB", "what it has now", False)])
        f.options("mem", "Memory", listed, now, "GiB", 1024, 1, max(facts["memory"], now // 1024))
        f.spin("memmax", "Most it can grow to (MiB)", most, 64, 16777216, 256, "While it runs. It is never less than the memory above.")
        back = x.find("memoryBacking")
        f.check("shared", "Share memory (needed for shared folders)",
                back is not None and back.find("access") is not None and back.find("access").get("mode") == "shared")

        def save():
            a = f.answers()
            if a["memmax"] == most and most == now:
                a["memmax"] = a["mem"]
            a["memmax"] = max(a["memmax"], a["mem"])

            def alter(r):
                for tag, val in (("memory", a["memmax"]), ("currentMemory", a["mem"])):
                    put_mib(r, tag, val)
                set_shared_memory(r, a["shared"])
            self.approve_settings(uri, uuid, "Memory", alter)
        p.add_row(row(button("Save", save, "suggested-action")))
        return p

    def page_boot(self, uri, uuid):
        """The order in which the VM tries its devices at the start."""
        h = self.hosts[uri]
        x = h.xml(uuid)
        devs = x.find("devices")
        p = Page("Boot options", "The VM starts from the ticked devices, and tries them from top to bottom. Tick as many as you like. Click a line to highlight it, then move it up or down.")
        self.next_start_note(p, uri, uuid)
        items = boot_items(x)
        lines = Lines(Gtk.SelectionMode.BROWSE, "Devices to start from")
        box = lines.list
        for i, on in items:
            tick, turn = Gtk.CheckButton(active=on), label("")
            turn.set_size_request(28, -1)
            name = core.device_label(devs[i])
            tick.get_accessible().set_name(f"Start from {name}")
            text = label(name)
            text.set_selectable(False)
            line = add_line(box, row(tick, turn, text, spacing=10), opens=True)      # only the box ticks, the rest of the line highlights it
            line.index, line.tick, line.turn = i, tick, turn
            tick.connect("toggled", lambda _w, line=line: (box.select_row(line), show_turns()))

        def show_turns():
            n, at, lines = 0, box.get_selected_row(), box.get_children()
            for line in lines:
                n += line.tick.get_active()
                line.turn.set_text(f"{n}." if line.tick.get_active() else "")
            up.set_sensitive(bool(at) and at.get_index() > 0)
            down.set_sensitive(bool(at) and at.get_index() < len(lines) - 1)

        def move(step):
            line = box.get_selected_row()
            at = line.get_index() + step
            box.unselect_row(line)      # GTK would go on calling a removed line selected, and never select it again
            box.remove(line)
            box.insert(line, at)
            box.select_row(line)
            show_turns()
        up, down = button("Move up", lambda: move(-1)), button("Move down", lambda: move(1))
        p.add_row(beside(lines, up, down))
        box.connect("row-selected", lambda *_: show_turns())
        box.select_row(box.get_row_at_index(0))
        show_turns()
        f = p.add_row(Form())
        osel = x.find("os")
        bm = osel.find("bootmenu")
        f.check("menu", "Show a boot menu when the VM starts", bm is not None and bm.get("enable") == "yes")
        for k, t in (("kernel", "Kernel file"), ("initrd", "Initrd file")):
            f.path(k, t, osel.findtext(k) or "", "Optional: start a kernel directly." if k == "kernel" else "", browse=h.local)
        f.entry("cmdline", "Kernel options", osel.findtext("cmdline") or "", width=50)

        def save():
            a = f.answers()
            order = [line.index for line in box.get_children() if line.tick.get_active()]
            self.approve_settings(uri, uuid, "Boot options", lambda r: set_boot(r, order, a))
        p.add_row(row(button("Save", save, "suggested-action")))
        return p

    # -- hardware --------------------------------------------------------

    def device_box(self, uri, uuid, devs, i, alone=True):
        """The settings of one device, with buttons to save and to remove it. alone: nothing else is on the page, so there is room for more."""
        h, d = self.hosts[uri], devs[i]
        slot = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        f = Form()
        slot.pack_start(f, False, False, 0)
        nic = self.nic_rows(f, uri, d) if d.tag == "interface" else None
        media = d.tag == "disk" and d.get("device") in ("cdrom", "floppy")
        # On this computer, a drive or a stick shows what is in it, with buttons to change that at once. The files of another computer can't be
        # shown here, so there the path is typed.
        medium = next((m for m in h.media(uuid) if m["target"] == d.find("target").get("dev")), None) if h.local and d.tag == "disk" else None
        if medium:
            slot.pack_start(self.medium_box(uri, uuid, medium), False, False, 0)
            slot.reorder_child(f, -1)
            media = False
        if media:
            src = d.find("source")
            f.path("media", "Disc or image", next(iter(src.attrib.values()), "") if src is not None else "",
                   "Changes at once, also while the VM is on. Empty means no disc.", browse=h.local)
        paths = []
        for text, path, choices in devices.FIELDS.get(d.tag, []):
            if d.tag == "hostdev" and d.get("type") != "pci":
                continue
            if d.tag == "controller":
                choices = [("", "Default")] + devices.CONTROLLERS.get(d.get("type"), [])
            value = devices.get(d, path)
            if d.tag == "graphics" and path == "@port" and d.get("autoport") == "yes":
                value = ""
            if path.endswith("?"):
                f.check(path, text, value)
            elif isinstance(choices, list):
                f.combo(path, text, choices, value)
            else:
                f.entry(path, text, value, secret=path == "@passwd")
            paths.append(path)

        def save(i, f, paths, nic, media):
            a = f.answers()
            old = devs[i]

            before = next(iter(old.find("source").attrib.values()), "") if media and old.find("source") is not None else ""

            def work():
                if media and a["media"] != before:              # like putting a disc into a drive
                    h.change_media(uuid, old.find("target").get("dev"), a["media"])
                fresh = h.xml(uuid).find("devices")
                d = copy.deepcopy(fresh[i])
                if d.tag != old.tag:
                    raise core.HostError("The hardware list changed in the meantime. Open this page again.")
                if nic:
                    nic(d, a)
                devices.edit(d, {k: a[k] for k in paths}, list(fresh)[:i] + list(fresh)[i + 1:])
                return fresh[i], d

            def got(x):
                if media and a["media"] != before and ET.tostring(x[0]) == ET.tostring(x[1]):
                    self.poll()
                    self.go(self.current)
                    return
                self.approve(core.device_label(old), *x, lambda new: h.update_device(uuid, i, new))
            self.with_access(uri, [a["media"]] if media and a["media"] != before else [], lambda: self.bg(work, got, "Working out the change"))

        def remove(i):
            d = devs[i]
            if self.ask(f"Remove {core.device_label(d)}?", "Disk files stay where they are. If the VM is on, the device is "
                        "unplugged now when possible.", "Remove", danger=True):
                self.do("Removing", lambda: h.remove_device(uuid, i, True), lambda _r: self.go(f"hw|{uri}|{uuid}|overview" if alone else self.current))

        save_b = button("Save", lambda: save(i, f, paths, nic, media), "suggested-action")
        # A stick has its own way out, which waits until the VM has let go of it.
        rm = [] if medium and medium["kind"] == "stick" else [button("Remove the drive" if medium else "Remove", lambda: remove(i), "destructive-action")]
        acts = [save_b] if paths or nic or media else []
        if d.tag in ("sound", "audio"):
            slot.pack_end(self.sound_box(uri, uuid, h.xml(uuid)), False, False, 0)
        if media and d.find("source") is not None:
            acts.append(button("Eject", lambda: self.do(f"Taking {os.path.basename(next(iter(d.find('source').attrib.values()), '')) or 'the disc'} out of {self.vm(uri, uuid)['name']}", lambda: h.change_media(uuid, d.find("target").get("dev"), ""), lambda _r: self.go(self.current))))
        if d.tag == "disk" and d.get("device", "disk") in ("disk", "lun") and (at := disk_use.source(d)):
            slot.pack_start(self.shared_note(uri, uuid, at), False, False, 0)
        if d.tag in ("graphics", "video") and alone:
            slot.pack_start(row(button("Turn the virtual screen on or off", lambda: self.go(f"virtual|{uri}|{uuid}"))), False, False, 0)
        if nic and alone:
            def use(choice):
                w = f.rows["nic_source"][1]
                if not w.set_active_id(choice):
                    w.append(choice, dict(self.network_choices(uri)).get(choice, choice))
                    w.set_active_id(choice)
                self.say("Chosen. Click Save to use it.")
            here = d.find("source")
            now = f"net:{here.get('network')}" if here is not None and here.get("network") else "br0" if here is not None and here.get("bridge") == "br0" else ""
            below = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12)
            below.pack_start(label("Networks on this computer" if h.local else "Networks on that computer", "section"), False, False, 0)
            self.network_panel = networks.NetworkPanel(self, uri, now, use)
            below.pack_start(self.network_panel, False, False, 0)
            GLib.idle_add(lambda: slot.pack_start(below, False, False, 0) or below.show_all() or False)
        slot.pack_start(row(*acts, *rm), False, False, 0)
        return slot

    def device_definer(self, uri, uuid, i, old):
        """A function that saves an edited device as number i, if the list is still the same."""
        h = self.hosts[uri]

        def define(text):
            new = ET.fromstring(text)
            if new.tag != old.tag:
                raise core.HostError(f"Keep the outer <{old.tag}> element. To swap it for another kind of device, remove it and add "
                                     "the new one.")
            fresh = h.xml(uuid).find("devices")
            if i >= len(fresh) or ET.tostring(fresh[i]) != ET.tostring(old):
                raise core.HostError("The hardware list changed in the meantime. Open this page again.")
            h.update_device(uuid, i, new)
        return define

    def nic_rows(self, f, uri, d):
        """Rows for where a network card plugs in. Returns fn(element, answers)."""
        cur, choices = "", [c for c in self.network_choices(uri) if c[0] not in ("none", "passt")] if uri in self.data else []
        src = d.find("source") if d is not None else None
        if src is not None:
            cur = {"network": f"network={src.get('network')}", "bridge": f"bridge={src.get('bridge')}",
                   "direct": f"type=direct,source={src.get('dev')},source.mode=bridge"}.get(d.get("type"), "")
            if cur and cur not in [c[0] for c in choices]:
                choices.append((cur, cur))
        f.combo("nic_source", "Connected to", choices or [("", "Unchanged")], cur or None)

        def store(el, a):
            s = a["nic_source"]
            if s and s != cur:
                kind, _, name = s.partition("=")
                if kind == "type":
                    kind, name = "direct", s.split("source=")[1].split(",")[0]
                devices.set_nic_source(el, kind, name)
        return store

    def page_add(self, uri, uuid, first="Disk"):
        """Add a device. The fields follow the chosen kind. first: the kind that is chosen when the page opens."""
        h = self.hosts[uri]
        best = possible.disk_type_for(h.xml(uuid), drivers.seen().get(uuid) if h.local else None)
        p = Page("Add hardware")
        top = p.add_row(Form())
        kind = top.combo("kind", "Type", [*list(devices.ADD)[:1], *devices.ELSEWHERE, *list(devices.ADD)[1:]], first)
        slot = p.add_row(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12))
        on = self.vm(uri, uuid)["state"] != "shut off"
        state = {}

        def show(*_):
            clear(slot)
            elsewhere = devices.ELSEWHERE.get(top["kind"])
            add_it.set_visible(not elsewhere)
            if elsewhere:
                node, text, why = elsewhere
                slot.pack_start(label(why), False, False, 0)
                slot.pack_start(row(button(text, lambda: self.go(node.format(at=f"{uri}|{uuid}")), "suggested-action")), False, False, 0)
                slot.show_all()
                return
            flag, spec, hint = devices.ADD[top["kind"]]
            f = state["form"] = Form()
            if hint:
                slot.pack_start(label(hint, "dim-label"), False, False, 0)
            slot.pack_start(f, False, False, 0)
            if flag == "disk":
                dev = f.combo("device", "Kind", [("disk", "Disk"), ("lun", "Physical disk (LUN)")])
                src = f.combo("source", "Storage", [("new", "Create a new disk"), ("path", "Use an existing image or device"),
                                                       *([("drive", "Use a hard drive of this computer")] if h.local else [])])
                f.combo("pool", "Pool", [q["name"] for q in self.data[uri]["pools"] if q["active"]] or [("", "Default")])
                f.spin("size", "Size (GiB)", 20, 1, 65536)
                f.path("path", "Path", "", browse=h.local)
                if h.local:
                    f.drive("drive", "Hard drive", DrivePicker(self))
                f.combo("bus", "Connection", [(b, made.BUSES[b] + (", the fastest that this VM is known to have a driver for" if b == best else ""))
                                              for b in dict.fromkeys([best, *(("ide", "virtio") if best == "ide" else ("virtio", "sata", "scsi", "usb"))])],
                        hint="" if best == "virtio" else "VirtIO is faster, but only for a system that has its driver. Windows gets it from the driver disc.")

                def swap(*_):
                    real = f["device"] == "disk"
                    f.show_rows(real, "source")
                    new = real and f["source"] == "new"
                    f.show_rows(new, "pool", "size")
                    f.show_rows(real and f["source"] == "drive", "drive")
                    f.show_rows(not real or f["source"] == "path", "path")
                dev.connect("changed", lambda *_: (f.rows["bus"][1].set_active_id("scsi" if f["device"] == "lun" else best), swap()))
                src.connect("changed", swap)
                state["after"] = swap
            elif flag == "network":
                f.combo("net", "Connected to", [c for c in self.network_choices(uri) if c[0] != "none"])
                f.combo("model", "Card model", devices.NIC_MODELS)
                f.entry("mac", "MAC address", "", "Leave empty for a random one.")
            elif spec == "pci":
                state["pci"] = self.add_pci_part(uri, uuid, slot)
            elif isinstance(spec, str):
                box = f.combo("dev", "Device", [("", "Loading…")])

                def loaded(found):
                    box.remove_all()
                    for val, text in found:
                        box.append(val, text)
                    if not found:
                        box.append("", "None found")
                    box.set_active(0)
                self.bg(lambda: h.node_devices(spec), loaded)
            else:
                for key, text, val in spec:
                    if isinstance(val, list):
                        f.combo(key, text, val)
                    else:
                        f.entry(key, text, val, secret=key == "password")
            slot.show_all()
            state.pop("after", lambda: None)()

        def add():
            flag, spec, _ = devices.ADD[top["kind"]]
            if spec == "pci":                   # it has questions of its own, see add_pci.py
                state["pci"]()
                return
            a = state["form"].answers()         # read here, because GTK belongs to this thread
            if flag == "disk" and a["device"] == "disk" and a["source"] == "drive":
                a["path"] = a["drive"]          # from here on it is a path like any other

            def work():
                made = None
                if flag == "disk":
                    o = dict(device=a["device"], bus=a["bus"])
                    if a["device"] == "disk" and a["source"] == "new":
                        pool = a["pool"] or h.pool_for_new_disks().name()
                        fmt = self.cfg["disk_format"]
                        name = h.dom(uuid).name()
                        have = {v.name() for v in h.open().storagePoolLookupByName(pool).listAllVolumes()}
                        fname = next(f"{name}-{i}.{fmt}" for i in range(1, 9999) if f"{name}-{i}.{fmt}" not in have)
                        made = h.create_volume(pool, fname, a["size"], fmt)
                        o["vol"] = f"{pool}/{fname}"
                    elif a["path"]:
                        o["path"] = a["path"]
                    else:
                        raise core.HostError("Choose the image or device first.")
                    value = core.opts(o)
                elif flag == "network":
                    value = a["net"] + "," + core.opts({"model": a["model"], "mac": a["mac"]})
                elif isinstance(spec, str):
                    if not a["dev"]:
                        raise core.HostError("Choose a device first.")
                    value = a["dev"]
                else:
                    if flag == "graphics" and a["type"] in {g.get("type") for g in h.xml(uuid).findall("devices/graphics")}:
                        raise core.HostError(f"This VM has a {a['type'].upper()} screen already. QEMU allows one of each kind, and does not start a VM with two. "
                                             "SPICE, VNC, RDP and Direct Access can all be there together.")
                    value = core.opts(a)
                if flag == "filesystem":
                    value += ",driver.type=virtiofs"
                    x = h.xml(uuid)
                    set_shared_memory(x, True)
                    h.define(x)
                if flag == "channel" and a["type"] == "unix":
                    value += ",target.type=virtio"
                try:
                    h.add_device(uuid, flag, value, on)
                except core.HostError as e:
                    if made is not None:
                        made.delete()
                    if not on:
                        raise
                    # Not everything can be plugged in while running.
                    if made is not None:
                        h.create_volume(pool, fname, a["size"], fmt)
                    h.add_device(uuid, flag, value, False)
                    return str(e) if isinstance(e, core.DiskHeld) else "later"
                return "now"

            def done(when):
                if when == "later":
                    self.message("Added for the next start.", "This device cannot be plugged into a running VM. Shut the VM "
                                 "down fully and start it again.", Gtk.MessageType.INFO)
                elif when != "now":             # why the running VM did not get it: another one has it
                    self.message("Added for the next start only.", when, Gtk.MessageType.INFO)
                # On to the page where the new device is, with its settings and not its XML.
                self.detail_xml, group = False, kind_of({"network": "interface"}.get(flag, flag))
                self.go(f"group|{uri}|{uuid}|{group}" if group else f"more|{uri}|{uuid}")
            # Another VM may have this disk already. Both can then never be on at once, so that is said before, not at a start weeks later
            self.ask_second(uri, uuid, a["path"] if flag == "disk" and not (a["device"] == "disk" and a["source"] == "new") else "", lambda: self.do("Adding hardware", work, done))
        kind.connect("changed", show)
        p.after_show = [show]
        add_it = button("Add", add, "suggested-action")
        p.add_row(row(add_it))
        return p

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

    def page_performance(self, uri, uuid):
        """Graphs of what the VM uses. They stop when the page is left."""
        p = Page("Performance", self.vm(uri, uuid)["name"])
        g = p.add_row(Graphs(VM_GRAPHS))
        sample = vm_sampler(self.hosts[uri], uuid)
        self.sample_into(g, sample)
        self.every(self.cfg["interval"], lambda: self.sample_into(g, sample))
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
        """The part for a copy. The copy gets a VNC port and a log file of its own, since two running VMs cannot share them."""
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
                    h.define(core.set_vnc(root, h.free_port(copy_)))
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

def set_cpu(root, a, before):
    """Put the processor from the form into the VM's XML. The part is only made anew when the model changed, so that details set by hand in the XML
    stay."""
    cpu = root.find("cpu")
    if a["model"] != before:
        if cpu is not None:
            root.remove(cpu)
        cpu = None
        if a["model"] in ("host-passthrough", "host-model"):
            cpu = ET.SubElement(root, "cpu", mode=a["model"], check="none" if a["model"] == "host-passthrough" else "partial")
        elif a["model"]:
            cpu = ET.SubElement(root, "cpu", mode="custom", match="exact")
            ET.SubElement(cpu, "model", fallback="allow").text = a["model"]
    if cpu is None and a["topology"]:
        cpu = ET.SubElement(root, "cpu")
    if cpu is not None:
        for t in cpu.findall("topology"):
            cpu.remove(t)
        if a["topology"]:
            ET.SubElement(cpu, "topology", {k: str(a[k]) for k in ("sockets", "cores", "threads")})


def set_shared_memory(root, on):
    """Let the VM share its memory with programs here, or not. Shared folders need it."""
    back = root.find("memoryBacking")
    if on:
        if back is None:
            back = ET.SubElement(root, "memoryBacking")
        if back.find("source") is None and back.find("hugepages") is None:
            ET.SubElement(back, "source", type="memfd")
        acc = back.find("access")
        (acc if acc is not None else ET.SubElement(back, "access")).set("mode", "shared")
    elif back is not None:
        for t in ("access", "source"):
            for e in back.findall(t):
                back.remove(e)
        if not len(back):
            root.remove(back)


def boot_items(root):
    """[(device index, ticked)] in boot order, from either style of definition."""
    devs = root.find("devices")
    can = [i for i, d in enumerate(devs) if d.tag in ("disk", "interface") or (d.tag == "hostdev" and d.get("type") != "mdev")
           or d.tag == "redirdev"]
    order = {i: int(devs[i].find("boot").get("order")) for i in can if devs[i].find("boot") is not None}
    if not order:
        kinds = [b.get("dev") for b in root.findall("os/boot")] or ["hd"]
        for i in can:
            d = devs[i]
            k = "network" if d.tag == "interface" else {"disk": "hd", "cdrom": "cdrom", "floppy": "fd"}.get(
                d.get("device", "disk")) if d.tag == "disk" else None
            if k in kinds:
                order[i] = kinds.index(k) * 1000 + i
    return [(i, i in order) for i in sorted(can, key=lambda i: (order.get(i, 10 ** 9), i))]


def set_boot(root, order, a):
    """Write the start order. order: places among the devices. The old way with <boot dev> goes away, because libvirt refuses both together."""
    osel, devs = root.find("os"), root.find("devices")
    for tag in ("boot", "bootmenu", "kernel", "initrd", "cmdline"):
        for e in osel.findall(tag):
            osel.remove(e)
    for d in devs:
        for e in d.findall("boot"):
            d.remove(e)
    for n, i in enumerate(order, 1):
        ET.SubElement(devs[i], "boot", order=str(n))
    if a["menu"]:
        ET.SubElement(osel, "bootmenu", enable="yes")
    for tag in ("kernel", "initrd", "cmdline"):
        if a[tag]:
            ET.SubElement(osel, tag).text = a[tag]
    return root


