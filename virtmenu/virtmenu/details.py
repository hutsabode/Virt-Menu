"""A VM's hardware like in virt-manager: the parts in a list, the settings and the XML of the chosen part beside it.
Also the menu that a right click on a VM opens."""
import copy
import os
import re
import xml.etree.ElementTree as ET

from gi.repository import Gtk

from . import assistant as ai
from . import compare, core, firmware, gpu, qemu_line, vm_order
from .gpu_pages import usb_devices
from .here import HERE
from .ui import Facts, Page, XmlEditor, XmlPage, button, label, make_menu, open_menu, pretty, row

COMPUTERS = ("vm", "here", "mesh", "later", "dos")     # rows of the list of all VMs that a click only chooses, see Menu.point()

ICONS = dict(disk="drive-harddisk-symbolic", interface="network-wired-symbolic", graphics="video-display-symbolic", video="video-x-generic-symbolic",
             sound="audio-card-symbolic", audio="audio-card-symbolic", input="input-keyboard-symbolic", hostdev="video-display-symbolic",
             tpm="channel-secure-symbolic", filesystem="folder-remote-symbolic", redirdev="media-removable-symbolic", controller="drive-multidisk-symbolic",
             watchdog="alarm-symbolic", serial="utilities-terminal-symbolic", parallel="printer-symbolic", console="utilities-terminal-symbolic",
             channel="network-transmit-receive-symbolic", smartcard="auth-smartcard-symbolic", memballoon="media-flash-symbolic")
ORDER = ("disk", "interface", "hostdev", "graphics", "video", "sound", "audio", "tpm", "input", "filesystem", "redirdev", "serial", "parallel", "console",
         "channel", "smartcard", "watchdog", "rng", "panic", "vsock", "shmem", "iommu", "memballoon", "controller")
TECHNICAL = ("input", "audio") + ORDER[ORDER.index("redirdev"):]
# parts of the definition that are no devices: key -> (title, icon, the elements that belong to it)
PARTS = {"cpu": ("Processor", "application-x-firmware-symbolic", ("vcpu", "vcpus", "iothreads", "cputune", "numatune", "cpu")),
         "memory": ("Memory", "media-flash-symbolic", ("memory", "maxMemory", "currentMemory", "memoryBacking", "memtune")),
         "firmware": ("Firmware and TPM", "channel-secure-symbolic", ("os",)),
         "boot": ("Boot options", "system-run-symbolic", ("os", "on_poweroff", "on_reboot", "on_crash"))}
PART_DEVICES = {"firmware": ("tpm",)}         # the devices that belong to such a part as well, for its XML

# the devices by kind, as groups in the menu: key -> (title, icon, the elements that belong to it, what the page says)
KINDS = {"disks": ("Disks", "drive-harddisk-symbolic", ("disk",), "Every disk, and what is in each CD drive, floppy drive and USB stick. You can change what is in them while the VM runs."),
         "network": ("Network", "network-wired-symbolic", ("interface",), "Every network card, and the network that it is plugged into."),
         "cards": ("Cards and USB", "video-display-symbolic", ("hostdev",), "Real hardware of this computer that belongs to the VM: graphics cards, their sound, and USB devices."),
         "look": ("Display and sound", "audio-card-symbolic", ("graphics", "video", "sound"), "The emulated screen and sound card. SPICE shows that screen. So does VNC, unless the VM has a graphics card of its own: then it changes to the main screen."),
         "other": ("Other devices", "emblem-system-symbolic", ("tpm", "filesystem"), "What else the VM has, such as a TPM or a shared folder.")}


def kind_of(key):
    """The group that a part of the hardware list belongs to, or "" for the technical ones."""
    tag = key.split("-")[0]
    return "" if tag in TECHNICAL else next((k for k, x in KINDS.items() if tag in x[2]), "other")


def group_xml(root, kinds):
    """The devices of these kinds, in a <devices> of their own."""
    out = ET.Element("devices")
    out.extend(copy.deepcopy(e) for e in root.find("devices") if e.tag in kinds)
    return out


def put_group(root, kinds, old, new):
    """Replace the devices of these kinds by those in new. old is what they were when the person began."""
    def plain(x):
        return ET.canonicalize(ET.tostring(x, encoding="unicode"), strip_text=True)
    if new.tag != "devices":
        raise core.HostError("Keep the outer <devices> element.")
    if plain(group_xml(root, kinds)) != plain(old):
        raise core.HostError("The hardware list changed in the meantime. Open this page again.")
    outer = ET.Element("domain")
    outer.append(copy.deepcopy(new))
    return put_part(root, (), outer, kinds)


def take_part(root, tags, kinds=()):
    """The elements with these names and the devices of these kinds, in a <domain> of their own."""
    out = ET.Element("domain")
    out.extend(copy.deepcopy(e) for e in root if e.tag in tags)
    if kinds:
        ET.SubElement(out, "devices").extend(copy.deepcopy(e) for e in root.find("devices") if e.tag in kinds)
    return out


def exchange(parent, tags, new):
    """Take the elements with these names out of parent and put copies of those in new where the first of them was, or at the end."""
    old = [e for e in parent if e.tag in tags]
    at = list(parent).index(old[0]) if old else len(parent)
    for e in old:
        parent.remove(e)
    for i, e in enumerate(new):
        parent.insert(at + i, copy.deepcopy(e))


def put_part(root, tags, new, kinds=()):
    """Replace the elements with these names, and the devices of these kinds, by those in new."""
    if kinds and new.tag == "domain" and new.find("devices") is not None:
        devs, inner = root.find("devices"), new.find("devices")
        if any(e.tag not in kinds for e in inner):
            raise core.HostError("Only these devices belong here: " + ", ".join(kinds) + ".")
        exchange(devs, kinds, inner)
        new = copy.deepcopy(new)
        new.remove(new.find("devices"))
    if new.tag != "domain" or any(e.tag not in tags for e in new):
        raise core.HostError("Only these elements belong here: " + ", ".join(tags) + ". The others are in the whole definition, under Overview.")
    exchange(root, tags, new)
    return root


def thread_count(n):
    return f"{n} thread" + ("" if int(n or 0) == 1 else "s")


def mib(root, tag="memory"):
    """The memory of a VM in MiB."""
    e = root.find(tag) if root.find(tag) is not None else root.find("memory")
    if e is None:
        return 0
    return int(e.text) * {"b": 1, "bytes": 1, "KB": 1000, "MB": 10 ** 6, "M": 1 << 20, "MiB": 1 << 20, "G": 1 << 30, "GiB": 1 << 30}.get(e.get("unit", "KiB"), 1 << 10) >> 20


def put_mib(root, tag, mebibytes):
    """Set one of the two sizes of a VM's memory. One that has this size already stays as it is written, or it would show as a change of its unit."""
    e = root.find(tag)
    if e is None:
        e = ET.SubElement(root, tag)
    if e.text is None or mib(root, tag) != mebibytes:
        e.set("unit", "MiB")
        e.text = str(mebibytes)


def system_of(root):
    """(key of assistant.SYSTEMS, title) of what runs in a VM, as far as its definition says."""
    ids = [e.get("id") or "" for e in root.iter() if e.tag.endswith("}os")]
    name = ids[0].rstrip("/").split("/")[-2:] if ids else []
    key = {"win/11": "windows11", "win/10": "windows10", "ubuntu/26.04": "ubuntu26.04", "ubuntu/24.04": "ubuntu24.04"}.get("/".join(name), "")
    key = key or (name[0] if name and name[0] in ai.SYSTEMS else "other")
    return key, ai.SYSTEMS[key][0] if key != "other" else " ".join(name).capitalize()


def pci_address(d):
    a = d.find("source/address")
    return "{:04x}:{:02x}:{:02x}.{:x}".format(*(int(a.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function"))) if a is not None else ""


def device_name(d, local):
    """What a device is called in the list. A passed-through card gets its real name."""
    if d.tag == "hostdev" and d.get("type") == "pci" and local:
        dev = gpu.scan().get(pci_address(d))
        if dev:
            return f"{dev.name} ({dev.addr[5:]})"
    return core.device_label(d)


def short_names(devs, local):
    """The parts of a passed-through graphics card by what they do, such as "Graphics Card: NVIDIA". Two of the
    same kind also get their address. {address: name}"""
    there = gpu.scan() if local else {}
    parts = [there[a] for a in map(pci_address, (d for d in devs if d.tag == "hostdev" and d.get("type") == "pci")) if a in there]
    out = {d.addr: f"{'Graphics' if d.is_gpu else 'Sound'} Card: {gpu.VENDORS[d.vendor]}" for d in parts if (d.is_gpu or d.cls == 0x0403) and d.vendor in gpu.VENDORS}
    return {a: n if list(out.values()).count(n) == 1 else f"{n} ({a[5:]})" for a, n in out.items()}


def device_keys(devs):
    """A name for each device that stays the same when others come and go."""
    out, seen = [], {}
    for d in devs:
        mac, target = d.find("mac"), d.find("target")
        mark = target.get("dev") if d.tag == "disk" and target is not None else mac.get("address") if mac is not None else \
            pci_address(d) if d.tag == "hostdev" and d.get("type") == "pci" else ""
        if not mark:
            mark = seen[d.tag] = seen.get(d.tag, 0) + 1
        out.append(f"{d.tag}-{mark}")
    return out


def first_of(kind, keys):
    """The page for a kind of device, such as "sound", when the caller does not know which ones the VM has: the first of them. A VM without a sound
    card can still have an <audio>, whose page has the same choice of how its sound is heard. Without any, the overview."""
    kinds = (kind, "audio") if kind == "sound" else (kind,)
    return next((k for x in kinds for k in keys if k.startswith(x + "-")), "overview")


def technical(key):
    """Whether a part is one that hardly anyone changes. These are listed under More hardware."""
    return key.split("-")[0] in TECHNICAL


def hardware(root, local):
    """[(key, title, icon)] of a VM in virt-manager's order. Controllers come last."""
    out = [("overview", "Overview", "computer-symbolic"), *((k, t, i) for k, (t, i, _tags) in PARTS.items())]
    devs, kinds = list(root.find("devices")), {t: i for i, t in enumerate(ORDER)}
    short = short_names(devs, local)
    for key, d in sorted(zip(device_keys(devs), devs, strict=True), key=lambda x: kinds.get(x[1].tag, 99)):
        if d.tag != "emulator":
            icon = "media-optical-symbolic" if d.get("device") == "cdrom" else "media-removable-symbolic" if d.tag == "hostdev" and d.get("type") == "usb" \
                else ICONS.get(d.tag, "emblem-system-symbolic")
            name = short.get(pci_address(d)) if d.tag == "hostdev" and d.get("type") == "pci" else ""
            out.append((key, name or device_name(d, local), "audio-card-symbolic" if name and name.startswith("Sound") else icon))
    return out


def plain_name(name, addr):
    """The name that is printed on the box of a card, from the long one in Ubuntu's list, for a place with little room.

    "NVIDIA Corporation GA106 [Geforce RTX 3050]" is the maker, the chip and, in brackets, what people know it as. One chip can be sold
    under several names, "Radeon RX 6800/6800 XT / 6900 XT". The list cannot tell which one it is, so all of them stay."""
    known = re.search(r"\[([^\]]+)\]\s*$", name)
    text = known[1] if known else re.sub(r"\b(Corporation|Corp\.?|Inc\.?|Co\.,?|Ltd\.?|Semiconductor|Technology)(?=[ ,]|$),?", "", name)
    return re.sub(r"\s+", " ", re.sub(r"(?i)\bgeforce\b ", "", text)).strip(" ,") or addr


def real_hardware(devs, local):
    """[(key, name, icon)] of the hardware of this computer that the VM gets, graphics cards first.

    A graphics card brings its sound along as a second device. Both are one thing to the person, so only the card is listed, and its page
    leads to the rest. A card that is not in the computer any more is listed as well, since the VM cannot start with it."""
    there, usb = gpu.scan() if local else {}, {(u["vendor"], u["product"]): u["name"] for u in usb_devices()} if local else {}
    keyed = [(k, d) for k, d in zip(device_keys(devs), devs, strict=True) if d.tag == "hostdev"]
    slots = {there[a].slot for _k, d in keyed if d.get("type") == "pci" and (a := pci_address(d)) in there and there[a].is_gpu}
    cards, others = [], []
    for key, d in keyed:
        if d.get("type") == "pci":
            addr = pci_address(d)
            dev = there.get(addr)
            if not dev and addr[-1] != "0" and any(pci_address(o) == addr[:-1] + "0" for _k, o in keyed if o.get("type") == "pci"):
                continue                        # the sound of a missing card, which is listed itself
            if not dev:
                cards.append((key, f"Card {addr.removeprefix('0000:')}" + (", not in this computer" if local else ""), "video-display-symbolic"))
            elif dev.is_gpu:
                cards.append((key, f"{gpu.VENDORS.get(dev.vendor, '')} {plain_name(dev.name, addr)}".strip(), "video-display-symbolic"))
            elif dev.slot not in slots:
                others.append((key, plain_name(dev.name, addr), "audio-card-symbolic" if dev.cls >> 8 == 0x04 else "application-x-firmware-symbolic"))
        elif d.get("type") == "usb":
            ids = tuple((d.find(f"source/{x}").get("id") if d.find(f"source/{x}") is not None else "").removeprefix("0x") for x in ("vendor", "product"))
            others.append((key, usb.get(ids) or core.device_label(d).removeprefix("Host "), "media-removable-symbolic"))
        else:
            others.append((key, core.device_label(d), "emblem-system-symbolic"))
    return cards + others


def short_list(root, local):
    """[(page, what it is, [what the VM has of it], icon)] for the list between the VMs and the display.

    It answers which VM has which hardware, so it names the real things, and those of this computer come first. The kinds are the same
    for every VM and in the same order, also when it has nothing of a kind, so that two VMs can be compared by looking at the same place."""
    devs = list(root.find("devices"))
    keyed = list(zip(device_keys(devs), devs, strict=True))

    def disk(d):
        source = d.find("source")
        name = os.path.basename(next(iter(source.attrib.values()), "") if source is not None else "")
        return name or ("empty drive" if d.get("device") in ("cdrom", "floppy") else "")

    def nic(d):
        source = d.find("source")
        return next((source.get(k) for k in ("network", "bridge", "dev") if source is not None and source.get(k)), d.get("type"))

    def look(d):
        if d.tag == "graphics":
            # libvirt calls the screen of QEMU itself "dbus". Everywhere else in the program it has the name of its button
            return qemu_line.NAME if d.get("type") == qemu_line.GRAPHICS else (d.get("type") or "").upper()
        model = d.find("model")
        return (model.get("type") if model is not None else d.get("model")) or ""
    real = real_hardware(devs, local)
    out = [(f"hw|{k}", name, [], icon) for k, name, icon in real] or [("group|cards", "No passed-through hardware", [], KINDS["cards"][1])]
    cpus, size = root.findtext("vcpu") or "", int(root.findtext("memory") or 0)         # libvirt always tells the memory in KiB
    out += [("hw|overview", "Overview and XML", [], "computer-symbolic"), ("hw|cpu", "Processor", [f"{cpus} thread{'' if str(cpus) == '1' else 's'}"] if cpus else [], PARTS["cpu"][1]),
            ("hw|memory", "Memory", [f"{round(size / 2 ** 20, 1):g} GiB"] if size else [], PARTS["memory"][1]),
            ("hw|firmware", PARTS["firmware"][0], [firmware.NAMES[firmware.kind(root)]] + (["TPM"] if firmware.tpm(root) != firmware.NONE else []), PARTS["firmware"][1]), ("hw|boot", PARTS["boot"][0], [], PARTS["boot"][1])]
    for kind, name in (("disks", disk), ("network", nic), ("look", look), ("other", core.device_label)):
        title, icon, *_rest = KINDS[kind]
        out.append((f"group|{kind}", title, list(dict.fromkeys(x for k, d in keyed if kind_of(k) == kind and d.tag != "emulator" and (x := name(d)))) or ["none"], icon))
    return out


# So that the menu gets both lists together with the names and states.
core.Host.describe = staticmethod(lambda root, local: (hardware(root, local), short_list(root, local)))


class DetailPages:
    """The parts of a VM as pages, and the menu of a right click."""
    def page_more(self, uri, uuid):
        """The parts that a VM needs inside, which are kept out of the way."""
        p = Page("More hardware", "Technical parts, such as channels and controllers. They were chosen for this VM, and there is rarely a reason to change them.")
        p.add_row(Facts([(text, "", lambda k=k: self.go(f"hw|{uri}|{uuid}|{k}"), False) for k, text, _i in self.vm(uri, uuid).get("hw") or () if technical(k)]))
        return p

    detail_xml = False                          # settings or XML: stays while going through the parts

    editor = None                               # the XML editor on the current page

    def page_hw(self, uri, uuid, key="overview"):
        """The settings and the XML of one part of a VM's hardware."""
        h = self.hosts[uri]
        root = h.xml(uuid)
        devs = list(root.find("devices"))
        keys = device_keys(devs)
        if key not in PARTS and key not in keys:
            key = first_of(key, keys)
        self.current = f"hw|{uri}|{uuid}|{key}"
        if key == "overview":
            page, title, xml = self.page_overview(uri, uuid), "The whole definition", root
            note = "The VM's full definition, for settings the other parts do not cover."

            def define(text):
                if ET.fromstring(text).findtext("uuid") != uuid:
                    raise core.HostError("Keep the uuid line as it is. Changing it would create a second VM.")
                h.define(text)
        elif key in PARTS:
            (title, _icon, tags), kinds = PARTS[key], PART_DEVICES.get(key, ())
            page, xml, note = getattr(self, "page_" + key)(uri, uuid), take_part(root, tags, kinds), "Only this part of the definition. The whole one is under Overview."

            def define(text):
                h.define(put_part(h.xml(uuid), tags, ET.fromstring(text), kinds))
        else:
            i = keys.index(key)
            old = devs[i]
            title, xml, note, page = core.device_label(old), old, "Only this device. The whole definition is under Overview.", Page(device_name(old, h.local))
            self.next_start_note(page, uri, uuid)
            page.add_row(self.device_box(uri, uuid, devs, i))
            define = self.device_definer(uri, uuid, i, old)
        return self.two_views(uri, uuid, page, xml, title, define, note)

    def group_page(self, uri, uuid, key):
        """All parts of one kind together: their settings, or their XML."""
        h = self.hosts[uri]
        title, _icon, kinds, why = KINDS[key]
        root = h.xml(uuid)
        devs = list(root.find("devices"))
        mine = [i for i, d in enumerate(devs) if d.tag in kinds]
        page, old = Page(title, why), group_xml(root, kinds)
        self.next_start_note(page, uri, uuid)
        for i in mine:
            page.heading(device_name(devs[i], h.local))
            page.add_row(self.device_box(uri, uuid, devs, i, alone=False))
        if not mine:
            page.add_row(label("This VM has none.", "dim-label"))
        if key == "disks":
            self.disc_adders(page, uri, uuid)
        more = {"network": ("Networks on this computer", f"nets|{uri}"), "look": ("Turn the virtual screen on or off", f"virtual|{uri}|{uuid}"),
                "cards": ("Hardware passthrough", f"gpu|{uri}|{uuid}") if h.local else None}.get(key)
        page.add_row(row(button("Add hardware…", lambda: self.go(f"add|{uri}|{uuid}")), *([button(more[0], lambda: self.go(more[1]))] if more else [])))

        def define(text):
            h.define(put_group(h.xml(uuid), kinds, old, ET.fromstring(text)))
        return self.two_views(uri, uuid, page, old, title, define, "Only the parts of this group. The whole definition is under Overview.")

    def two_views(self, uri, uuid, page, xml, title, define, note):
        """The settings and the XML of the same thing, with two buttons to change between them."""
        stack = Gtk.Stack(hexpand=True, vexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER, margin_top=6), False, False, 0)
        box.pack_start(stack, True, True, 0)
        stack.add_titled(page, "settings", "Settings")
        self.editor = self.approved_editor(ET.tostring(xml, encoding="unicode"), title, define,
                                           [(note + " You see your changes side by side before they are saved.", "dim-label"), *self.next_start_text(uri, uuid)])
        stack.add_titled(XmlPage(self.editor), "xml", "XML")

        def shown():
            stack.set_visible_child_name("xml" if self.detail_xml else "settings")
            stack.connect("notify::visible-child-name", lambda s, _p: setattr(self, "detail_xml", s.get_visible_child_name() == "xml"))
        box.after_show = [shown]
        return box

    def may_leave(self):
        """Whether the page can be left. Asks when its XML has changes that are not saved."""
        if self.loses_typing() and not self.ask("Leave without saving?", "What you typed on this page is lost.", "Leave"):
            return False
        self.typed = False
        ed, self.editor = self.editor, None
        if ed is None or ed.text == ed.original or self.ask("Leave without saving?", f"Your changes to {getattr(ed, 'what', 'the XML')} are lost.", "Leave"):
            return True
        self.editor = ed
        return False

    def approve(self, title, before, after, define, then="reload"):
        """Show a change of settings side by side, and save it when the person agrees."""
        old, new = (pretty(ET.tostring(x, encoding="unicode")) for x in (before, after))
        if old == new:
            self.say("Nothing was changed.")
            return
        change = compare.Change(title, old, new, lambda t: "", "xml", "The VM's definition in libvirt.")
        if compare.review(self, "Save these changes?", "“Now” is what the VM has. “After your approval” is what it gets, and you can still edit it.", [change],
                          "Approve and save"):
            self.do("Saving", lambda: define(ET.fromstring(change.text)), then)

    def approve_settings(self, uri, uuid, title, alter, then="reload"):
        """The same for the whole definition. alter(root) makes the change, in the background."""
        h = self.hosts[uri]

        def work():
            old = h.xml(uuid)
            new = copy.deepcopy(old)
            alter(new)
            return old, new
        self.bg(work, lambda x: self.approve(title, *x, h.define, then), "Working out the change")

    def approved_editor(self, xml, title, define, notes):
        """An XML editor that shows the changes side by side before it saves them."""
        def save(text):
            def wrong(t):
                try:
                    ET.fromstring(t)
                except ET.ParseError as e:
                    return f"This is not valid XML: {e}"
                return ""
            change = compare.Change(title, ed.original, pretty(text), wrong, "xml", "The VM's definition in libvirt.")
            if pretty(text) == ed.original:
                self.say("Nothing was changed.")
                return
            if not compare.review(self, "Save these changes?", "“Now” is what the VM has. “After your approval” is what it gets, and you can still edit it.",
                                  [change], "Approve and save"):
                return
            node = self.current

            def saved(_result):
                ed.original = ed.text           # no longer an unsaved change
                if self.current == node:
                    self.go(node)
            self.do("Saving the XML", lambda: define(change.text), saved)
        ed = XmlEditor(xml, save, notes)
        return ed

    # -- the menu on a VM ------------------------------------------------

    def vm_menu_items(self, uri, v):
        """[(text, function, fits the VM's state now)], None for a line."""
        s, uuid = v["state"], v["uuid"]
        off, on = s in ("shut off", "crashed", "no state"), s == "running"
        order = [x["uuid"] for x in self.data[uri]["vms"]]

        def act(a):
            return lambda: self.power(uri, v, a)
        return [("Launch", lambda: self.launch_vm(uri, uuid), True), None, ("Run", act("start"), off), ("Suspend", act("pause"), on), ("Resume", act("resume"), s == "paused"), None,
                ("Shut down", act("shutdown"), on), ("Restart", act("reboot"), on),
                ("Start into BIOS setup", lambda: self.start_into_bios(uri, uuid), on or off), ("Save and stop", act("save"), on),
                ("Reset now", act("reset"), on), ("Force off", act("off"), not off), None,
                ("Open without starting", lambda: self.go(f"screen|{uri}|{uuid}"), True), ("Edit title", lambda: self.title_from_menu(uri, uuid), True),
                ("Notes…", lambda: self.go(f"notes|{uri}|{uuid}"), True), ("Backups…", lambda: self.go(f"backups|{uri}|{uuid}"), True), ("Clone…", lambda: self.go(f"clone|{uri}|{uuid}"), off), ("Move…", lambda: self.go(f"move|{uri}|{uuid}"), True),
                ("Higher in the list", lambda: self.shift_vm(uri, uuid, -1), uuid != order[0]), ("Lower in the list", lambda: self.shift_vm(uri, uuid, 1), uuid != order[-1]),
                # the same as the box in the list of VMs, also for whoever works with the keyboard or is in another list
                ("Don't start at boot" if v.get("boot") else "Start at boot", lambda: self.boot_with(uri, [v], not v.get("boot")), True),
                ("Delete…", lambda: self.ask_delete(uri, v), True), None,
                ("Terminal", lambda: self.go(f"terminal|{uri}|{uuid}"), on), ("Edit XML", lambda: self.go(f"xml|{uri}|{uuid}"), True)]

    def title_from_menu(self, uri, uuid):
        """Edit the title in the list of VMs. Where the menu shows something else, the page with the title opens instead."""
        node = f"vm|{uri}|{uuid}"
        if node in self.nodes:
            self.edit_in_menu(node)
        else:
            self.go(f"hw|{uri}|{uuid}|overview")

    def shift_vm(self, uri, uuid, step):
        """Move a VM up or down in all lists. The menu shows it at once, without waiting for the next look at the computer."""
        d = self.data[uri]
        vm_order.shift(uri, [x["uuid"] for x in d["vms"]], uuid, step)
        self.take(uri, dict(d, vms=vm_order.in_order(uri, d["vms"], lambda _new: {})))

    def vm_menu(self, uri, v, event=None, widget=None, rect=None):
        """Show the menu of a VM, at the mouse, or at rect when it was opened with the keyboard. What does not fit the VM's state is grey instead
        of missing, so that every entry is always in the same place."""
        m = make_menu(self.vm_menu_items(uri, v), widget or self)
        m.connect("selection-done", lambda *_: self._mark_quietly())
        open_menu(m, event, widget, rect)
        if event is None:                       # opened with the keyboard, which goes on from the first entry
            m.select_first(True)
        self.open_menu = m
        return m

    def _mark_quietly(self, node=None):
        self._quiet = True
        self._mark(node if node in self.nodes else self.current)
        self._quiet = False

    def tree_vm(self, path):
        """(uri, VM) of the tree row at path, also for the rows below a VM."""
        kind, *args = self.store[path][0].split("|")
        v = self.vm(*args[:2]) if len(args) >= 2 and not kind.startswith(("net", "pool")) else None
        return (args[0], v) if v else None

    def tree_clicked(self, tree, ev):
        """A click in the menu. The left button brings up the screen of a VM that runs. The right button opens the VM's own menu, and the row lights
        up so that it is clear which VM is meant."""
        if ev.button not in (1, 3) or ev.type.value_nick != "button-press":
            return False
        at = tree.get_path_at_pos(int(ev.x), int(ev.y)) if ev.window == tree.get_bin_window() else None     # else it is a heading of the list
        node = self.store[at[0]][0] if at else ""
        if ev.button == 1:
            # The list only reports a line that was not chosen before, but a click counts on the chosen one, too. So every click is noted here.
            self.clicked_vm(node)
            return False
        if node.split("|")[0] in COMPUTERS:
            self.point(node)                    # the cursor goes there, as with the other button, and the column beside the list with it
            self._mark_quietly()
        if node.startswith("later|"):
            self.kept_menu(node.split("|")[1], ev, tree)
            return True
        if node.startswith("dos|"):
            self.dos_menu(node.split("|")[1], ev, tree)
            return True
        if node == HERE:                        # this computer, which has a menu of its own
            self.here_menu(event=ev, widget=tree)
            return True
        found = self.tree_vm(at[0]) if at else None
        if not found:
            return False
        self._quiet = True                      # show which VM is meant, without opening it
        self.tree.get_selection().select_path(at[0])
        self._quiet = False
        self.vm_menu(*found, event=ev, widget=tree)
        return True

    def tree_menu_key(self, tree):
        """The menu key, or Shift and F10, on the chosen row."""
        model, it = tree.get_selection().get_selected()
        if it and model[it][0] == HERE:
            self.here_menu(widget=tree, rect=tree.get_cell_area(model.get_path(it), tree.names))
            return True
        if it and model[it][0].startswith("dos|"):
            self.dos_menu(model[it][0].split("|")[1], widget=tree, rect=tree.get_cell_area(model.get_path(it), tree.names))
            return True
        found = self.tree_vm(model.get_path(it)) if it else None
        if not found:
            return False
        self.vm_menu(*found, widget=tree, rect=tree.get_cell_area(model.get_path(it), tree.names))
        return True
