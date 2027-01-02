"""What virt-manager's hardware screen knows and does, without its window: the list of a VM's parts with their names, the choices that each part has, and what a choice changes in the
VM's definition. The window is in vm_hardware_pages.py, and the window for adding a part in vm_hardware_add.py.

The person knows virt-manager by heart, so the names, the order and the choices are those of virt-manager 5.1. Nothing of virt-manager itself is loaded: it would take 60 MB, and an update of it
could change this screen. tests/test_vm_hardware.py holds what virt-manager makes of the same clicks.

Every change is a function set_…(root, dev, value). root is the whole definition, dev the device that the page is about, or None on a page about the VM itself. A page only calls those whose
fields the person has touched, so that everything else in the definition stays exactly as it is, also what this program doesn't know."""
import copy
import os
import re
import xml.etree.ElementTree as ET

from . import core
from .details import KINDS as GROUPS
from .details import device_keys, kind_of, pci_address, put_mib
from .devices import get, put

# ------------------------------------------------------------- the list

# The pages about the VM itself, which come first: (key, title, icon)
TOP = (("overview", "Overview", "computer-symbolic"), ("os", "OS information", "dialog-information-symbolic"), ("performance", "Performance", "power-profile-performance-symbolic"),
       ("cpu", "CPUs", "application-x-firmware-symbolic"), ("memory", "Memory", "media-flash-symbolic"), ("boot", "Boot Options", "system-run-symbolic"))
# The devices in virt-manager's order, with their icons. What is not here, such as the memory balloon, virt-manager doesn't list either. It is in the XML of the Overview.
KINDS = {"disk": "drive-harddisk-symbolic", "interface": "network-wired-symbolic", "input": "input-mouse-symbolic", "graphics": "video-display-symbolic", "sound": "audio-card-symbolic",
         "serial": "utilities-terminal-symbolic", "parallel": "printer-symbolic", "console": "utilities-terminal-symbolic", "channel": "network-transmit-receive-symbolic",
         "hostdev": "application-x-firmware-symbolic", "video": "video-x-generic-symbolic", "watchdog": "alarm-symbolic", "controller": "drive-multidisk-symbolic",
         "filesystem": "folder-symbolic", "smartcard": "auth-smartcard-symbolic", "redirdev": "media-removable-symbolic", "tpm": "channel-secure-symbolic", "rng": "system-run-symbolic",
         "panic": "dialog-warning-symbolic", "vsock": "network-wired-symbolic"}
BUSES = {"ide": "IDE", "sata": "SATA", "scsi": "SCSI", "sd": "SD", "usb": "USB", "virtio": "VirtIO", "xen": "Xen", "fdc": "Floppy"}
CHANNELS = {"com.redhat.spice.0": "spice", "org.qemu.guest_agent.0": "qemu-ga", "org.libguestfs.channel.0": "libguestfs", "org.spice-space.webdav.0": "spice-webdav"}
CHARS = {"pty": "Pseudo TTY", "file": "Output to a file", "tcp": "TCP net console", "udp": "UDP net console", "unix": "UNIX socket", "spicevmc": "Spice agent", "spiceport": "Spice port",
         "qemu-vdagent": "QEMU vdagent"}
CONTROLLERS = {"ide": "IDE", "fdc": "Floppy", "scsi": "SCSI", "sata": "SATA", "virtio-serial": "VirtIO Serial", "usb": "USB", "pci": "PCI", "ccid": "CCID", "xenbus": "xenbus"}
# Parts that come along with others and that nobody sets: the three helpers of a USB 2 controller, and the slots of a PCI Express board
HELPERS = ("ich9-uhci1", "ich9-uhci2", "ich9-uhci3", "pcie-root-port", "dmi-to-pci-bridge", "pci-bridge")


def screen_name(kind):
    """SPICE is "Spice" at virt-manager, and the others are written large."""
    return (kind or "").upper() if kind in ("vnc", "sdl", "rdp") else (kind or "").capitalize()


def video_name(model):
    return (model or "").upper() if model in ("qxl", "vmvga", "vga") else (model or "").capitalize()


def input_name(d):
    """The mouse, keyboard or tablet as the page about it says it."""
    kind, bus = d.get("type"), d.get("bus")
    if (kind, bus) == ("tablet", "usb"):
        return "EvTouch USB Graphics Tablet"
    return f"{dict(ps2='PS/2', usb='USB', virtio='VirtIO', xen='Xen').get(bus, bus or '')} {(kind or 'Input').capitalize()}".strip()


def twin_console(root):
    """The console that libvirt writes beside the first serial port. Both are the same thing, so only the serial port is listed, and both go together. None without one."""
    serial, console = root.find("devices/serial"), root.find("devices/console")
    if serial is None or console is None or get(console, "target/@type") not in ("", "serial") or console.get("type") != serial.get("type"):
        return None
    return console if get(console, "target/@port") in ("", get(serial, "target/@port") or "0") else None


def part_name(d, number):
    """What a device is called in the list. number: which one of its sort it is, from 1."""
    t, kind, model = d.tag, d.get("type") or "", get(d, "model/@type") or d.get("model") or ""
    if t == "disk":
        what = d.get("device", "disk")
        return f"Floppy {number}" if what == "floppy" else f"{BUSES.get(get(d, 'target/@bus'), get(d, 'target/@bus'))} {dict(cdrom='CDROM', disk='Disk').get(what, what.capitalize())} {number}"
    if t == "hostdev":
        ids = [get(d, f"source/{x}/@id").removeprefix("0x") for x in ("vendor", "product")]
        if kind == "pci" or not all(ids):
            at = d.find("source/address")
            where = pci_address(d) if kind == "pci" else f"{int(at.get('bus') or 0):03d}:{int(at.get('device') or 0):03d}" if kind == "usb" and at is not None else \
                get(d, "source/address/@uuid") or get(d, "source/adapter/@name")
            return f"{kind.upper()} {where}".strip()
        return f"{kind.upper()} {':'.join(ids)}"
    if t in ("serial", "parallel", "console"):
        return f"{t.capitalize()} {int(get(d, 'target/@port') or 0) + 1}"
    if t == "channel":
        name = CHANNELS.get(get(d, "target/@name"))
        return f"Channel ({name})" if name and kind != "qemu-vdagent" else f"Channel {CHARS.get(kind, kind)}"
    if t == "controller":
        name = {("scsi", "virtio-scsi"): "VirtIO SCSI", ("pci", "pcie-root"): "PCIe"}.get((kind, d.get("model")), CONTROLLERS.get(kind, kind))
        return f"Controller {name} {d.get('index', '')}".rstrip()
    if t == "tpm":
        path = get(d, "backend/device/@path")
        return f"TPM {path}" if path else f"TPM v{get(d, 'backend/@version') or '2.0'}"
    return {"interface": lambda: f"NIC {get(d, 'mac/@address')[-9:]}", "input": lambda: kind.capitalize() or "Input", "graphics": lambda: f"Display {screen_name(kind)}",
            "sound": lambda: f"Sound {model}", "video": lambda: f"Video {video_name(model)}", "watchdog": lambda: "Watchdog", "filesystem": lambda: f"Filesystem {get(d, 'target/@dir')[:8]}",
            "smartcard": lambda: "Smartcard", "redirdev": lambda: f"{BUSES.get(d.get('bus'), '')} Redirector {number}".strip(), "rng": lambda: f"RNG {(get(d, 'backend/#') or '').strip()}".strip(),
            "panic": lambda: "Panic Notifier", "vsock": lambda: "VirtIO VSOCK"}.get(t, lambda: core.device_label(d))()


def rows(root):
    """[(key, name, icon)] for the list at the left, as virt-manager has it. The keys are those of details.device_keys(), which stay the same when other devices come and go."""
    out, count, devs, twin = list(TOP), {}, list(root.find("devices")), twin_console(root)
    order = {t: i for i, t in enumerate(KINDS)}
    keyed = [(k, d) for k, d in zip(device_keys(devs), devs, strict=True) if d.tag in order and d is not twin and not (d.tag == "controller" and d.get("model") in HELPERS)]
    for key, d in sorted(keyed, key=lambda x: order[x[1].tag]):
        sort = (d.tag, d.get("device"), get(d, "target/@bus")) if d.tag == "disk" else d.tag
        count[sort] = count.get(sort, 0) + 1
        icon = {"cdrom": "media-optical-symbolic", "floppy": "media-floppy-symbolic"}.get(d.get("device")) or ("input-keyboard-symbolic" if d.tag == "input" and d.get("type") == "keyboard" else
                                                                                                             "media-removable-symbolic" if d.tag == "hostdev" and d.get("type") == "usb" else KINDS[d.tag])
        out.append((key, part_name(d, count[sort]), icon))
    # virt-manager says nothing about some other kinds. Here they come last, so that everything in the VM can be found. The balloon is on the page Memory. An <audio> says how a sound card
    # is heard, and is on that card's page. libvirt also writes one with the type none, which is nothing.
    silent = {"emulator", "memballoon", *(["audio"] if root.find("devices/sound") is not None else [])}
    for key, d in zip(device_keys(devs), devs, strict=True):
        if d.tag not in order and d.tag not in silent and not (d.tag == "audio" and d.get("type") == "none"):
            out.append((key, OTHERS.get(d.tag, d.tag), "emblem-system-symbolic"))
    return out


OTHERS = {"audio": "Sound output", "shmem": "Shared memory", "iommu": "Virtual IOMMU", "memory": "Memory module", "hub": "USB hub", "nvram": "NVRAM", "pstore": "Crash log memory", "crypto": "Crypto device"}


# Where a link leads that names no certain part, for a VM that has nothing of the kind: the kind of Add Hardware
WITHOUT = {**{k: x[3] for k, x in GROUPS.items()}, "sound": "sound", "disc": "storage"}


def place(root, want):
    """The part that a link means. want: a key of rows(), or only a kind: one of details.KINDS, "sound", or "disc" for a drive whose disc can be changed.
    Returns "" when the VM has no such part."""
    keys, devs = [k for k, _t, _i in rows(root)], list(root.find("devices"))
    if want in keys:
        return want
    if want == "firmware":                              # as in virt-manager, it is chosen on the first page
        return "overview"
    if want == "sound":                                 # a VM without a sound card can still have an <audio>, whose page has the same choice of how it is heard
        return next((k for t in ("sound-", "audio-") for k in keys if k.startswith(t)), "")
    if want == "disc":
        drives = [k for k, d in zip(device_keys(devs), devs, strict=True) if d.tag == "disk" and d.get("device") in ("cdrom", "floppy")]
        return next((k for k in keys if k in drives), "")
    return next((k for k in keys if want and kind_of(k) == want), "")


def networks(h):
    """[(name, "Virtual network 'default': NAT", its port groups, whether it is on)] of that computer. For the background."""
    out = []
    for n in h.open().listAllNetworks():
        x = ET.fromstring(n.XMLDesc(0))
        way = get(x, "forward/@mode") or ("nat" if x.find("forward") is not None else "")
        words = {"": "Isolated network", "nat": "NAT", "route": "Routed network", "open": "Open network", "bridge": "Bridge network"}.get(way, way)
        out.append((n.name(), f"Virtual network '{n.name()}': {words}" + ("" if n.isActive() else " (Inactive)"), [g.get("name") for g in x.findall("portgroup")], bool(n.isActive())))
    return sorted(out)


def systems():
    """[(short name, full name, id)] of all systems that libosinfo knows, read from its files. For the background: there are 900 of them."""
    out = []
    for top in ("/usr/share/osinfo/os", "/usr/local/share/osinfo/os", "/etc/osinfo/os"):
        for folder, _dirs, names in os.walk(top):
            for name in (n for n in names if n.endswith(".xml")):
                try:
                    x = ET.parse(os.path.join(folder, name)).getroot().find("os")
                except (OSError, ET.ParseError):
                    continue
                if x is not None and x.get("id"):
                    out.append((x.findtext("short-id") or "", next((n.text for n in x.findall("name") if not n.keys()), "") or "", x.get("id")))
    return sorted(set(out), key=lambda s: s[1].lower())


def find(root, key):
    """The device with this key, or None for a page about the VM itself and for a device that is gone."""
    devs = list(root.find("devices"))
    return dict(zip(device_keys(devs), devs, strict=True)).get(key)


# ------------------------------------------------------------- what this computer can do

class Caps:
    """What QEMU on that computer offers to such a VM. libvirt calls it the domain capabilities. Everything is empty when it doesn't say, and then the usual choices are offered."""

    def __init__(self, text="<domainCapabilities/>", security=(), cpus=0, memory=0):
        """security: the CPU features that protect against flaws. cpus: threads of that computer. memory: its size in MiB."""
        self.root, self.security, self.cpus, self.memory = ET.fromstring(text), list(security), cpus, memory

    def values(self, path, name):
        """The possible values of a setting, or [] when libvirt doesn't say. path: under the root, such as "devices/tpm"."""
        el = self.root.find(path)
        return [v.text for v in el.findall(f"enum[@name='{name}']/value")] if el is not None else []

    def models(self):
        """The processors that a VM can get."""
        return [m.text for m in self.root.findall("cpu/mode[@name='custom']/model")]

    def loaders(self):
        """The firmware files for UEFI."""
        return [v.text for v in self.root.findall("os/loader/value")]


SECURITY = ("spec-ctrl", "ssbd", "ibpb", "virt-ssbd", "md-clear")


def ask_caps(h, root):
    """Ask libvirt for the Caps of this VM's kind of machine. It takes up to a second, so it is for the background. The answer is kept, because it only changes with an update of QEMU."""
    kept = h.__dict__.setdefault("hardware_caps", {})
    t = root.find("os/type")
    about = (root.findtext("devices/emulator"), t.get("arch"), t.get("machine"), root.get("type"))
    if about in kept:
        return kept[about]
    c = h.open()
    info = c.getInfo()
    try:
        text = c.getDomainCapabilities(*about, 0)
    except core.libvirt.libvirtError:                   # the emulator is missing, or libvirt can't say it for this kind of VM. The person can still set everything
        text = "<domainCapabilities/>"
    security = []
    host = ET.fromstring(text).find("cpu/mode[@name='host-model'][@supported='yes']")
    if host is not None:
        cpu = ET.Element("cpu", mode="custom", match="exact")
        cpu.extend(copy.deepcopy(e) for e in host if e.tag in ("model", "vendor", "feature"))
        try:                                            # the short form names a model. Only the long one has every feature that the model brings along
            full = c.baselineHypervisorCPU(*about, [ET.tostring(cpu, encoding="unicode")], core.libvirt.VIR_CONNECT_BASELINE_CPU_EXPAND_FEATURES)
        except core.libvirt.libvirtError:
            full = ET.tostring(cpu, encoding="unicode")
        security = [f.get("name") for f in ET.fromstring(full).findall("feature") if f.get("name") in SECURITY and f.get("policy", "require") == "require"]
    kept[about] = Caps(text, security, info[2], info[1])
    return kept[about]


# ------------------------------------------------------------- changing the VM itself

def set_words(tag):
    """For the title and the description."""
    def change(root, _dev, text):
        for old in root.findall(tag):
            root.remove(old)
        if text:
            el = ET.Element(tag)
            el.text = text
            root.insert(1 + max([i for i, e in enumerate(root) if e.tag in ("name", "uuid", "genid", "title")], default=-1), el)
    return change


def chipset(root):
    machine = root.find("os/type").get("machine") or ""
    return "q35" if "q35" in machine else "pc" if "i440fx" in machine or machine == "pc" else machine


def set_chipset(root, _dev, want):
    """Another motherboard. virt-manager offers this only while a VM is made, when nothing has its place yet. Here everything has one, so the places go, and libvirt gives out new ones. A Q35
    board has no IDE and the older one no PCI Express, so the drives and the controllers change with it."""
    root.find("os/type").set("machine", want)
    devs = root.find("devices")
    for d in list(devs):
        if d.tag == "controller" and d.get("type") in ("pci", "ide", "sata"):
            devs.remove(d)
            continue
        at = d.find("address")
        if at is not None and at.get("type") == "pci":
            d.remove(at)
    here, gone = ("sata", "ide") if want == "q35" else ("ide", "sata")
    for d in devs.findall("disk"):
        if get(d, "target/@bus") == gone:
            set_bus(root, d, here)


def drop_loader(root):
    """Take everything about UEFI out of the definition."""
    osel = root.find("os")
    osel.attrib.pop("firmware", None)
    for el in [e for e in osel if e.tag in ("firmware", "loader", "nvram")]:
        osel.remove(el)
    return osel


def set_loader(root, _dev, path):
    """UEFI from a certain file, as virt-manager writes it."""
    osel = drop_loader(root)
    el = ET.Element("loader", readonly="yes", type="pflash")
    el.text = path
    osel.insert(list(osel).index(osel.find("type")) + 1, el)
    if "secboot" in path and root.find("os/type").get("arch") in ("x86_64", "i686"):       # that build refuses to start without these
        el.set("secure", "yes")
        features = root.find("features")
        put(features if features is not None else ET.SubElement(root, "features"), "smm/@state", "on")


# gpu.py tells ET the short name of it, or the person would read ns0 in the XML.
OSINFO = "http://libosinfo.org/xmlns/libvirt/domain/1.0"


def system_id(root):
    """The libosinfo id of the system, such as "http://ubuntu.com/ubuntu/26.04", or ""."""
    return next((e.get("id") or "" for e in root.iter() if e.tag.endswith("}os")), "")


def set_system(root, _dev, ident):
    """ident: the libosinfo id. "" takes the note about the system out."""
    meta = root.find("metadata")
    if meta is None:
        meta = ET.Element("metadata")
        root.insert(1 + max([i for i, e in enumerate(root) if e.tag in ("name", "uuid", "genid", "title", "description")], default=-1), meta)
    for el in [e for e in meta if e.tag == f"{{{OSINFO}}}libosinfo"]:
        meta.remove(el)
    if ident:
        ET.SubElement(ET.SubElement(meta, f"{{{OSINFO}}}libosinfo"), f"{{{OSINFO}}}os", id=ident)
    if not len(meta):
        root.remove(meta)


def set_vcpus(root, _dev, value):
    """value: (how many it starts with, the most that it can grow to while it runs)."""
    now, most = value
    el = root.find("vcpu")
    el.text = str(max(now, most))
    el.attrib.pop("current", None)
    if now < most:
        el.set("current", str(now))
    for each in root.findall("vcpus"):                  # a list of every single one, which no longer fits
        root.remove(each)


def _cpu(root):
    el = root.find("cpu")
    return el if el is not None else ET.SubElement(root, "cpu")


def set_topology(root, _dev, shape):
    """shape: (sockets, cores, threads), or None to let QEMU decide."""
    cpu = _cpu(root)
    for el in cpu.findall("topology"):
        cpu.remove(el)
    if shape:
        ET.SubElement(cpu, "topology", dict(zip(("sockets", "cores", "threads"), map(str, shape), strict=True)))
    if not cpu.attrib and not len(cpu):
        root.remove(cpu)


CPU_MODES = ("host-model", "host-passthrough", "maximum")


def cpu_now(root):
    """The processor as its field shows it: a mode, the name of a model, or "" for what QEMU takes by itself."""
    cpu = root.find("cpu")
    return "" if cpu is None else (cpu.findtext("model") or "").strip() if cpu.get("mode", "custom") == "custom" else cpu.get("mode")


def is_secure(root, security):
    """Whether the VM's processor has all the features against flaws that this computer has."""
    cpu = root.find("cpu")
    if cpu is None or not security:
        return False
    has = {f.get("name") for f in cpu.findall("feature") if f.get("policy") == "require"}
    has |= {"IBRS": {"spec-ctrl"}, "IBPB": {"ibpb"}}.get(cpu_now(root)[-4:], set())
    return set(security) <= has


def set_cpu(root, _dev, want):
    """want: (what cpu_now() gives, whether to add the features against flaws, their names)."""
    model, secure, security = want
    cpu = _cpu(root)
    if model in CPU_MODES or not model:
        # Everything that described the old processor goes. The division into sockets and cores stays, because it has a field of its own
        for el in [e for e in cpu if e.tag in ("model", "vendor", "feature")]:
            cpu.remove(el)
        for a in ("mode", "match", "check", "migratable"):
            cpu.attrib.pop(a, None)
        if model:
            cpu.set("mode", model)
        elif not len(cpu):
            root.remove(cpu)
        return
    cpu.attrib.pop("migratable", None)
    cpu.set("mode", "custom")
    cpu.set("match", cpu.get("match") or "exact")
    have = {f.get("name"): f for f in cpu.findall("feature")}
    for name in security:
        if secure and name not in have:
            ET.SubElement(cpu, "feature", policy="require", name=name)
        elif not secure and name in have and have[name].get("policy") == "require":
            cpu.remove(have[name])
    el = cpu.find("model")
    if el is None:
        el = ET.Element("model")
        cpu.insert(0, el)
    el.attrib.pop("vendor_id", None)
    el.text = model


def set_memory(root, _dev, mebibytes):
    """What the VM has when it starts."""
    put_mib(root, "currentMemory", mebibytes)


def set_most_memory(root, _dev, mebibytes):
    """What it can grow to."""
    put_mib(root, "memory", mebibytes)


def set_balloon(root, _dev, model):
    """The balloon that takes memory from a running VM and gives it back. libvirt puts one in unless the definition says none."""
    dev = root.find("devices/memballoon")
    if dev is None:
        dev = ET.SubElement(root.find("devices"), "memballoon")
    if dev.get("model") != model:
        lose_place(dev)
        for kid in list(dev):
            dev.remove(kid)
        dev.set("model", model)


def shares_memory(root):
    return get(root, "memoryBacking/access/@mode") == "shared"


def set_shared(root, _dev, on):
    """Let programs on this computer into the VM's memory, which virtiofs needs. virt-manager always writes memfd. With huge pages libvirt refuses that, so such a VM keeps them."""
    put(root, "memoryBacking/access/@mode", "shared" if on else "")
    if not on or root.find("memoryBacking/hugepages") is None:
        put(root, "memoryBacking/source/@type", "memfd" if on else "")


# -- the start

BOOTS = ("disk", "interface", "hostdev", "redirdev")


def boot_order(root):
    """[(key, name, icon, ticked)]: everything that the VM could start from, what it does start from first."""
    names, devs = {k: (t, i) for k, t, i in rows(root)}, list(root.find("devices"))
    can = {k: d for tag in BOOTS for k, d in zip(device_keys(devs), devs, strict=True) if d.tag == tag}
    order = sorted((k for k, d in can.items() if d.find("boot") is not None), key=lambda k: int(can[k].find("boot").get("order")))
    if not order:                                       # the old way names kinds. The first device of each kind counts
        for want in (b.get("dev") for b in root.findall("os/boot")):
            tag, device = {"network": ("interface", ()), "hd": ("disk", ("disk", "lun")), "cdrom": ("disk", ("cdrom",)), "fd": ("disk", ("floppy",))}.get(want, ("", ()))
            order += [k for k, d in can.items() if d.tag == tag and (not device or d.get("device", "disk") in device) and k not in order][:1]
    return [(k, *names.get(k, (core.device_label(can[k]), "")), k in order) for k in [*order, *(k for k in can if k not in order)]]


def set_boot_order(root, _dev, keys):
    """Every device gets its number. The old way with kinds goes, because libvirt refuses both together."""
    osel, devs = root.find("os"), list(root.find("devices"))
    for el in osel.findall("boot"):
        osel.remove(el)
    named = dict(zip(device_keys(devs), devs, strict=True))         # before anything changes, although no name depends on it
    for d in devs:
        for el in d.findall("boot"):
            d.remove(el)
    for n, key in enumerate(keys, 1):
        if key not in named:
            raise core.HostError("The hardware list changed in the meantime. Open this page again.")
        ET.SubElement(named[key], "boot", order=str(n))


def set_boot_menu(root, _dev, on):
    put(root, "os/bootmenu/@enable", "yes" if on else "no")


def set_os(tag):
    """For the kernel, its initrd, its arguments and the device tree."""
    def change(root, _dev, text):
        put(root, f"os/{tag}/#", text)
    return change


# ------------------------------------------------------------- changing a device

def set_at(path, on="", off=""):
    """The plain case: one value at one place, see devices.FIELDS. on, off: what a tick box writes there."""
    def change(_root, dev, value):
        put(dev, path, (on if value else off) if on else value)
    return change


def lose_place(dev):
    """The old slot may not suit another model or bus. libvirt gives it a new one."""
    for el in dev.findall("address"):
        dev.remove(el)


def set_model(path):
    """Another model of a device."""
    def change(_root, dev, value):
        if get(dev, path) != value:
            lose_place(dev)
        put(dev, path, value)
    return change


def target_prefix(d):
    """How the names of such disks begin."""
    bus = get(d, "target/@bus")
    return "vd" if bus == "virtio" else "hd" if bus == "ide" else "fd" if bus == "fdc" or d.get("device") == "floppy" else "xvd" if bus == "xen" else "mmcblk" if bus == "sd" else "sd"


def free_target(root, prefix, but=None):
    """A name for a disk that no other one has: sda to sdz, then sdaa and so on."""
    used = {get(d, "target/@dev") for d in root.findall("devices/disk") if d is not but}
    if prefix == "mmcblk":
        return next(f"{prefix}{n}" for n in range(1000) if f"{prefix}{n}" not in used)
    abc = "abcdefghijklmnopqrstuvwxyz"
    return next(prefix + a + b for a in ["", *abc] for b in abc if prefix + a + b not in used)


def set_bus(root, dev, bus):
    if get(dev, "target/@bus") == bus:
        return
    before = target_prefix(dev)
    put(dev, "target/@bus", bus)
    lose_place(dev)
    if bus != "usb":                                    # libvirt refuses it on any other bus
        put(dev, "target/@removable", "")
    if target_prefix(dev) != before:
        dev.find("target").set("dev", free_target(root, target_prefix(dev), dev))


def set_nic_source(_root, dev, want):
    """want: (type, name, port group). The old source goes completely, because every type has other attributes. The card itself stays, with its address."""
    kind, name, group = want
    for tag in ("source", "virtualport", "target"):     # the last is libvirt's name for the plug on this side. It makes a new one
        for el in dev.findall(tag):
            dev.remove(el)
    dev.set("type", kind)
    if name:
        what = {"network": dict(network=name), "bridge": dict(bridge=name), "direct": dict(dev=name, mode="bridge"), "vdpa": dict(dev=name)}.get(kind, {})
        el = ET.Element("source", {**what, **({"portgroup": group} if group else {})})
        dev.insert(1 if dev.find("mac") is not None else 0, el)


def set_link(_root, dev, on):
    put(dev, "link/@state", "up" if on else "down")


def set_screen(_root, dev, kind):
    """Another type of display. What only SPICE has goes."""
    if kind != dev.get("type"):
        for el in [e for e in dev if e.tag not in ("listen",) and not (e.tag == "gl" and kind == "spice")]:
            dev.remove(el)
        dev.attrib.pop("tlsPort", None)
        dev.set("type", kind)


def listens(dev):
    """"none", or "address"."""
    first = dev.find("listen")
    return "none" if first is not None and first.get("type") == "none" else "address"


def set_listen(_root, dev, address):
    """address: "none" for no port at all, "" for what QEMU does by itself, or an address."""
    for el in dev.findall("listen"):
        dev.remove(el)
    for a in ("listen", "socket", *(("port", "tlsPort", "autoport") if address == "none" else ())):
        dev.attrib.pop(a, None)
    if address == "none":
        ET.SubElement(dev, "listen", type="none")
        return
    if address:
        dev.set("listen", address)
    if dev.get("type") in ("spice", "vnc") and not dev.get("port") and not dev.get("tlsPort"):       # a SPICE display without any port goes back to "none" in libvirt, which says nothing
        dev.set("port", "-1")
        dev.set("autoport", "yes")


def set_port(_root, dev, port):
    """port: its number, or 0 for whatever is free when the VM starts."""
    if dev.get("tlsPort") == "-1" and port:
        del dev.attrib["tlsPort"]
    dev.set("port", str(port or -1))
    dev.set("autoport", "no" if port else "yes")


def set_gl(_root, dev, want):
    """want: (on, the graphics card that draws, or "" for any)."""
    on, node = want
    for el in dev.findall("gl"):
        dev.remove(el)
    if on or dev.get("type") == "spice":
        ET.SubElement(dev, "gl", {"enable": "yes" if on else "no", **({"rendernode": node} if on and node else {})})


def set_video(_root, dev, model):
    """The sizes of its memory belong to the old model, so they go."""
    if get(dev, "model/@type") == model:
        return
    lose_place(dev)
    put(dev, "model/@type", model)
    el = dev.find("model")
    for a in ("ram", "vram", "vram64", "vgamem", "heads"):
        el.attrib.pop(a, None)
    for old in el.findall("acceleration"):
        el.remove(old)


def usb_controllers(model):
    """The controllers that make up one choice of USB, with the settings that virt-manager gives them."""
    if model == "usb3":
        return [ET.Element("controller", type="usb", model="qemu-xhci", ports="15")]
    if model != "ich9-ehci1":
        return [ET.Element("controller", {"type": "usb", **({"model": model} if model else {})})]
    out = [ET.Element("controller", type="usb", model=model)]
    for n in (1, 2, 3):
        out.append(ET.Element("controller", type="usb", model=f"ich9-uhci{n}"))
        ET.SubElement(out[-1], "master", startport=str(2 * n - 2))
    return out


def controller_model(d):
    """The choice that fits a controller. QEMU's own for USB 3 is virt-manager's "USB 3"."""
    return "usb3" if d.get("model") == "qemu-xhci" else d.get("model") or ""


def set_controller(root, dev, model):
    """All USB controllers go together, because those of USB 2 are four that belong together."""
    if dev.get("type") != "usb":
        return set_model("@model")(root, dev, model)
    devs = root.find("devices")
    at = list(devs).index(next(d for d in devs.findall("controller") if d.get("type") == "usb"))
    for d in devs.findall("controller"):
        if d.get("type") == "usb":
            devs.remove(d)
    for i, d in enumerate(usb_controllers(model)):
        if model == "ich9-ehci1":
            d.set("index", "0")                         # or libvirt would count them as four
        devs.insert(at + i, d)
    for d in devs:                                      # the plugs of the old controllers. libvirt finds new ones
        at_usb = d.find("address")
        if at_usb is not None and at_usb.get("type") == "usb":
            d.remove(at_usb)


def on_controller(root, ctrl):
    """["SATA Disk 1 on 0:0:0:0"]: what is connected to a controller."""
    kind, number, names, out = ctrl.get("type"), ctrl.get("index") or "0", {k: t for k, t, _i in rows(root)}, []
    devs = list(root.find("devices"))
    for key, d in zip(device_keys(devs), devs, strict=True):
        a = d.find("address")
        if a is None or key not in names or d is ctrl:
            continue
        if a.get("type") == "drive" and a.get("controller", "0") == number and get(d, "target/@bus") == kind:
            out.append(f"{names[key]} on {':'.join(a.get(x, '0') for x in ('controller', 'bus', 'target', 'unit'))}")
        elif a.get("type") == kind and kind == "usb" and a.get("bus", "0") == number:
            out.append(f"{names[key]} on {a.get('bus', '0')}:{a.get('port', '')}")
        elif a.get("type") == kind == "virtio-serial" and a.get("controller", "0") == number or a.get("type") == kind == "ccid" and a.get("controller", "0") == number:
            out.append(f"{names[key]} on {number}:{a.get('bus') or '0'}:{a.get('port') or a.get('slot') or '0'}")
    return out


def folder_at(dev):
    """Where the definition keeps the folder that is shared. It is "dir", except for the rarer types, which name an image, a drive or a template instead."""
    s = dev.find("source")
    return "source/@" + next((a for a in (s.attrib if s is not None else {}) if a in ("dir", "file", "dev", "name", "usage")), "dir")


def set_folder(_root, dev, path):
    put(dev, folder_at(dev), path)


def set_folder_driver(_root, dev, kind):
    """kind: "virtiofs", or "" for the older virtio-9p. Only the older one has a way of keeping the owners of files."""
    for el in dev.findall("driver"):
        dev.remove(el)
    for el in dev.findall("binary"):                    # the settings of the program behind virtiofs
        dev.remove(el)
    dev.attrib.pop("accessmode", None)
    if kind:
        dev.insert(0, ET.Element("driver", type=kind))
    else:
        dev.set("accessmode", "mapped")


def set_card_reader(_root, dev, mode):
    dev.set("mode", mode)
    dev.attrib.pop("type", None)
    for el in list(dev):
        if el.tag != "address":
            dev.remove(el)
    if mode == "passthrough":
        dev.set("type", "spicevmc")


def set_tpm_type(_root, dev, kind):
    """The VM's own chip, kept in a file, or the real one of this computer."""
    back = dev.find("backend")
    if back is None:
        back = ET.SubElement(dev, "backend")
    if back.get("type") != kind:
        back.attrib.clear()
        for el in list(back):
            back.remove(el)
        back.set("type", kind)


def set_cid(_root, dev, number):
    """The VM's number for vsock. 0: libvirt finds a free one."""
    for el in dev.findall("cid"):
        dev.remove(el)
    dev.insert(0, ET.Element("cid", auto="no", address=str(number)) if number else ET.Element("cid", auto="yes"))


# ------------------------------------------------------------- saving

MOVED = "The hardware list changed in the meantime. Open this page again."


def same(a, b):
    """Whether two devices are described alike, whatever the spaces between their parts."""
    return ET.canonicalize(ET.tostring(a, encoding="unicode"), strip_text=True) == ET.canonicalize(ET.tostring(b, encoding="unicode"), strip_text=True)


def change(root, key, was, edits):
    """Put the edits into a definition. was: the device as the page showed it, or None. edits: [(set_… function, value), …]"""
    dev = find(root, key) if was is not None else None
    if was is not None and (dev is None or not same(dev, was)):
        raise core.HostError(MOVED)
    for fn, value in edits:
        fn(root, dev, value)
    core.drop_spice_extras(root.find("devices"))
    return dev


def save(h, uuid, key, was, edits, live=None):
    """Save the edits, and give them to the VM at once if it runs, as virt-manager does. live(dom): what to do with a running VM on a page that is not about one device.

    Returns "" when nothing is left to do, or why the VM gets this only when it starts the next time."""
    root = h.xml(uuid)
    change(root, key, was, edits)
    h.define(root)
    d = h.dom(uuid)
    if not d.isActive():
        return ""
    try:
        if was is None:
            return live(d) or "" if live else "A running VM keeps this until it is off."
        running = ET.fromstring(d.XMLDesc(core.libvirt.VIR_DOMAIN_XML_SECURE))
        mine = next((x for x in running.find("devices").findall(was.tag) if core.same_device(x, was)), None)
        if mine is None:
            return "The running VM does not have this part yet."
        for fn, value in edits:
            fn(running, mine, value)
        # Without refuse_plugging(): the VM has this device already, so nothing new is plugged in, and its own disk would count as taken.
        d.updateDeviceFlags(ET.tostring(mine, encoding="unicode"), core.libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except (core.libvirt.libvirtError, core.HostError) as e:
        return str(e)
    return ""


def live_memory(now, most):
    """For the page Memory. now, most: MiB. The upper limit of a running VM can't change with QEMU, and then libvirt says so."""
    def go(d):
        limit, has = d.info()[1] // 1024, d.info()[2] // 1024
        if now != has:
            d.setMemoryFlags(min(now, limit) * 1024, core.libvirt.VIR_DOMAIN_AFFECT_LIVE)
        return "The most that a running VM can get stays as it was when it started." if most != limit else ""
    return go


def live_words(title, description):
    """For the title and the description, which libvirt changes at any time. None: untouched."""
    def go(d):
        for kind, text in ((core.libvirt.VIR_DOMAIN_METADATA_TITLE, title), (core.libvirt.VIR_DOMAIN_METADATA_DESCRIPTION, description)):
            if text is not None:
                d.setMetadata(kind, text or None, None, None, core.libvirt.VIR_DOMAIN_AFFECT_LIVE)
    return go


def partners(root, dev):
    """What has to go together with a device: the twin of a serial port, and the helpers of a USB 2 controller."""
    devs = root.find("devices")
    if dev.tag == "serial" and dev is devs.find("serial") and twin_console(root) is not None:
        return [twin_console(root)]
    if dev.tag == "controller" and dev.get("model") == "ich9-ehci1":
        return [d for d in devs.findall("controller") if d.get("model") in HELPERS[:3] and d.get("index") == dev.get("index")]
    return []


def remove(h, uuid, key, was):
    """Take a device out, first of the running VM if it can lose it now, and then of the definition. Returns "" or why the running VM still has it."""
    root, d, left = h.xml(uuid), h.dom(uuid), ""
    dev = find(root, key)
    if dev is None or not same(dev, was):
        raise core.HostError(MOVED)
    if d.isActive():
        mine = next((x for x in ET.fromstring(d.XMLDesc(0)).find("devices").findall(dev.tag) if core.same_device(x, dev)), None)
        try:
            if mine is not None:
                d.detachDeviceFlags(ET.tostring(mine, encoding="unicode"), core.libvirt.VIR_DOMAIN_AFFECT_LIVE)
        except core.libvirt.libvirtError as e:
            left = str(e)
    for el in [*partners(root, dev), dev]:
        root.find("devices").remove(el)
    core.drop_spice_extras(root.find("devices"))
    h.define(root)
    return left


# ------------------------------------------------------------- new devices

def tree(tag, attrs=(), *kids):
    """An element with its attributes and children. Attributes without a value are left out, because for libvirt that means: its own choice."""
    el = ET.Element(tag, {k: str(v) for k, v in dict(attrs).items() if v not in ("", None)})
    el.extend(kids)
    return el


def new_disk(root, device, bus, path, kind, more=(), fresh=False):
    """kind: the format, such as "qcow2", or "" when the disk is empty. more: {path in the XML: value} from the advanced options. fresh: the file was just made and takes only the room that
    is in use, so what the VM deletes is given back."""
    block = path.startswith("/dev/")
    d = tree("disk", dict(type="block" if block else "file", device=device), tree("driver", dict(name="qemu", type=kind or "raw")))
    if path:
        ET.SubElement(d, "source", {"dev" if block else "file": path})
    ET.SubElement(d, "target", bus=bus)
    d.find("target").set("dev", free_target(root, target_prefix(d)))
    if device == "cdrom":
        ET.SubElement(d, "readonly")
    if device == "disk" and (fresh or block):
        put(d, "driver/@discard", "unmap")
        if block:                                       # a real drive has its own cache, and going through that of this computer would keep everything twice
            put(d, "driver/@cache", "none")
            put(d, "driver/@io", "native")
    for p, value in dict(more).items():
        if value not in ("", False):
            put(d, p, value)
    if get(d, "driver/@cache") not in ("none", "directsync"):       # QEMU refuses this way of writing without them
        put(d, "driver/@io", "")
    return d


def new_scsi(root):
    """The controller that a SCSI disk needs, or [] when the VM has one. Without it libvirt would take one from 2003 that Windows has no driver for."""
    return [] if any(c.get("type") == "scsi" for c in root.findall("devices/controller")) else [tree("controller", dict(type="scsi", model="virtio-scsi"))]


def new_nic(source, model, mac):
    """source: as for set_nic_source()."""
    d = tree("interface", {}, tree("mac", dict(address=mac)), *([tree("model", dict(type=model))] if model else []))
    set_nic_source(None, d, source)
    return d


def new_screen(kind, listen, port, password, gl):
    d = tree("graphics", dict(type=kind))
    if listen == "none":
        set_listen(None, d, "none")
    else:
        set_port(None, d, port)
        set_listen(None, d, listen)
    if password is not None:
        d.set("passwd", password)
    if kind == "spice" and gl[0]:
        set_gl(None, d, gl)
    if kind == "spice":
        ET.SubElement(d, "image", compression="off")    # between two programs on one computer, packing the picture only costs time
    return d


def new_char(tag, kind, path="", name="", channel="", clipboard=False, tcp=("", 0, True), target="virtio"):
    """A serial or parallel port, a console or a channel. tcp: (address, port, whether the VM waits there). target: what a console is connected to."""
    d = tree(tag, dict(type=kind))
    if kind == "file" or kind == "unix":
        s = tree("source", dict(path=path))
        if kind == "unix":
            s.set("mode", "bind")
        if s.attrib:
            d.append(s)
    elif kind == "tcp":
        d.extend([tree("source", dict(mode="bind" if tcp[2] else "connect", host=tcp[0], service=str(tcp[1]))), tree("protocol", dict(type="raw"))])
    elif kind == "spiceport":
        d.append(tree("source", dict(channel=channel)))
    elif kind == "qemu-vdagent":
        d.append(tree("source", {}, tree("clipboard", dict(copypaste="yes" if clipboard else "no"))))
    if tag == "channel":
        d.append(tree("target", dict(type="virtio", name=name)))
    elif tag == "console":
        d.append(tree("target", dict(type=target)))
    return d


def new_hostdev(cap, twins=0, policy=""):
    """Real hardware for the VM. cap: the <capability> that libvirt has of it. twins: how many such USB devices are plugged in. With more than one, only the socket tells which is meant."""
    kind = {"usb_device": "usb"}.get(cap.get("type"), cap.get("type"))
    d = tree("hostdev", dict(mode="subsystem", type=kind, managed="yes"))
    source = ET.SubElement(d, "source")
    if kind == "usb":
        for x in ("vendor", "product"):
            ET.SubElement(source, x, id=cap.find(x).get("id"))
        if twins > 1:
            ET.SubElement(source, "address", bus=cap.findtext("bus"), device=cap.findtext("device"))
        if policy:
            source.set("startupPolicy", policy)
    elif kind == "pci":
        n = [int(cap.findtext(x) or 0) for x in ("domain", "bus", "slot", "function")]
        ET.SubElement(source, "address", domain=f"0x{n[0]:04x}", bus=f"0x{n[1]:02x}", slot=f"0x{n[2]:02x}", function=f"0x{n[3]:x}")
    else:
        kind_id = cap.find("type").get("id") if cap.find("type") is not None else ""
        models = {"vfio_ccw-io": "vfio-ccw", "vfio_ap-passthrough": "vfio-ap"}
        d.set("model", models.get(kind_id, "vfio-pci"))
        if kind_id in models:
            d.set("managed", "no")
        ET.SubElement(source, "address", uuid=cap.findtext("uuid") or "")
    return d


def host_parts(h, kind):
    """[(name, text, <capability>, how many are the same)] of the hardware of that computer: "usb_device", "pci" or "mdev". For the background."""
    found, cards, parents = [], {}, {}
    for nd in h.open().listAllDevices():
        try:
            root = ET.fromstring(nd.XMLDesc(0))
        except core.libvirt.libvirtError:               # unplugged since the list was made
            continue
        cap, name = root.find("capability"), root.findtext("name")
        if cap is None:
            continue
        maker, product = (re.sub(r"\s+", " ", cap.findtext(x) or "").strip() for x in ("vendor", "product"))
        text = f"{maker} {product}".strip()
        parents[name] = text
        if cap.get("type") == "net":
            cards[root.findtext("parent")] = cap.findtext("interface")
        if cap.get("type") != kind:
            continue
        if kind == "usb_device":
            v, p = cap.find("vendor").get("id"), cap.find("product").get("id")
            if v == "0x1d6b" and p in ("0x0001", "0x0002", "0x0003"):       # the sockets of this computer itself
                continue
            text = f"{int(cap.findtext('bus')):03d}:{int(cap.findtext('device')):03d} {maker or v} {product or p}"
        elif kind == "pci":
            if any(c.get("type") == "pci-bridge" for c in cap.findall("capability")):
                continue
            text = "{:04X}:{:02X}:{:02X}:{:X} ".format(*(int(cap.findtext(x) or 0) for x in ("domain", "bus", "slot", "function"))) + text
        else:
            if not cap.findtext("uuid"):                # older versions of libvirt have it only in the name: mdev_4b20d080_1b54_4048_85b3_a6a62d165c01, and sometimes the parent behind that
                ET.SubElement(cap, "uuid").text = name.removeprefix("mdev_")[:36].replace("_", "-")
            text = f"{root.findtext('parent')} {cap.findtext('uuid')}"
        found.append((name, text, cap))
    ids = [ET.tostring(c.find("vendor")).split(b">")[0] + ET.tostring(c.find("product")).split(b">")[0] if kind == "usb_device" else i for i, (_n, _t, c) in enumerate(found)]
    return sorted(((n, t + (f" (Interface {cards[n]})" if n in cards else ""), c, ids.count(i)) for (n, t, c), i in zip(found, ids, strict=True)), key=lambda x: x[1])


def addresses(h, uuid, mac):
    """The IP addresses of one network card, as far as libvirt can learn them."""
    d, out = h.dom(uuid), []
    if not d.isActive():
        return out
    for way in (core.libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE, core.libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_AGENT, core.libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_ARP):
        for nic in (core._try(lambda w=way: d.interfaceAddresses(w), {}) or {}).values():
            if (nic.get("hwaddr") or "").lower() == mac.lower():
                out += [a["addr"] for a in nic.get("addrs") or () if a["addr"] not in out and not a["addr"].startswith("fe80")]
    return out


def users_of(h, uuid, dev):
    """The names of other VMs that have this piece of hardware."""
    def plain(d):
        s = d.find("source")
        return d.get("type"), tuple(sorted((e.tag, tuple(sorted((k, v.lower()) for k, v in e.attrib.items() if k != "type"))) for e in s)) if s is not None else ()
    out = []
    for d in h.open().listAllDomains():
        if d.UUIDString() != uuid and any(plain(x) == plain(dev) for x in ET.fromstring(d.XMLDesc(core.libvirt.VIR_DOMAIN_XML_INACTIVE)).findall("devices/hostdev")):
            out.append(d.name())
    return out


def add(h, uuid, devs, later=False):
    """Add these devices. A running VM gets them first. If it can't, nothing is changed and the reason is raised, so that the person can choose: later=True is for the next start only."""
    d = h.dom(uuid)
    if d.isActive() and not later:
        there = []
        try:
            for el in devs:
                text = ET.tostring(el, encoding="unicode")
                h.refuse_plugging(uuid, text)
                d.attachDeviceFlags(text, core.libvirt.VIR_DOMAIN_AFFECT_LIVE)
                there.append(text)
        except (core.libvirt.libvirtError, core.HostError) as e:
            for text in reversed(there):                # half of it is no use
                core._try(lambda text=text: d.detachDeviceFlags(text, core.libvirt.VIR_DOMAIN_AFFECT_LIVE))
            raise NotNow(str(e)) from e
    root = h.xml(uuid)
    root.find("devices").extend(copy.deepcopy(x) for x in devs)
    if any(x.tag == "filesystem" and get(x, "driver/@type") == "virtiofs" for x in devs) and not shares_memory(root):
        set_shared(root, None, True)            # libvirt refuses such a folder without it
    h.define(root)


class NotNow(core.HostError):
    """The running VM can't get this device. It could have it when it starts the next time."""


def disk_size(h, uuid, dev, path):
    """How large a disk is for the VM, in bytes, or 0 when nobody can say. A running VM is asked itself, then the storage pools, and last the file."""
    ways = [lambda: h.dom(uuid).blockInfo(get(dev, "target/@dev"))[0], lambda: h.open().storageVolLookupByPath(path).info()[1],
            lambda: h.open().storagePoolLookupByName(get(dev, "source/@pool")).storageVolLookupByName(path).info()[1], lambda: os.path.getsize(path) if h.local else 0]
    for ask in ways:
        try:
            if size := ask():
                return size
        except (core.libvirt.libvirtError, OSError):
            continue
    return 0


def disk_format(path, h):
    """The format of an image: as libvirt has it in a storage pool, or by its first bytes, or raw."""
    if not path or path.startswith("/dev/"):
        return "raw"
    vol = core._try(lambda: h.open().storageVolLookupByPath(path))
    said = core._try(lambda: get(ET.fromstring(vol.XMLDesc(0)), "target/format/@type")) if vol is not None else ""
    if said:
        return "raw" if said in ("iso", "unknown") else said
    try:
        with open(path, "rb") as f:
            start = f.read(4)
    except OSError:
        return {".qcow2": "qcow2", ".vmdk": "vmdk", ".vdi": "vdi"}.get(os.path.splitext(path)[1].lower(), "raw")
    return "qcow2" if start == b"QFI\xfb" else "vmdk" if start == b"KDMV" else "raw"
