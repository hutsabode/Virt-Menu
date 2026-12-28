"""VMs inside a VM: what a VM needs so that it can run VMs of its own and hand its graphics card on to one of them."""
import copy
import json
import os
import re
import xml.etree.ElementTree as ET

from . import gpu
from .distro import HOST

NS = "https://virtmenu.invalid/screen"               # as in virtual_screen.py
KEPT = f"{{{NS}}}inside"
ET.register_namespace("virtmenu", NS)
# Linux allows 65535 pieces of memory for each card, and a VM with a virtual IOMMU can need more
LIMIT, PIECES = "/sys/module/vfio_iommu_type1/parameters/dma_entry_limit", 4000000
CONF = "/etc/modprobe.d/virtmenu-inside.conf"
TEXT = f"""# Written by Virt Menu, for VMs that hand their graphics card on to a VM inside them.
options vfio_iommu_type1 dma_entry_limit={PIECES}
"""
ASK = re.compile(r"\bnest|(vm|machine)s?\b[^?.]{0,40}\b(in|inside|within)\b[^?.]{0,20}\b(vm|machine)|guest[^?.]{0,20}guest", re.I)
KNOWN = ("A VM can run VMs of its own and hand its passed-through graphics card on to one of them. On the real computer, in Virt Menu, shut the VM down, select it and open "
         "VMs inside this VM. There, turn the virtual IOMMU on. It is a part of the VM's hardware, so nothing inside the VM can add it, not even Virt Menu's helper. Then start the VM, "
         "install Virt Menu inside it and set up passthrough there as usual. The VM needs the chipset Q35 and the processor setting host-passthrough, and gets them with the same step. The card's HDMI sound stays behind, because devices of one group cannot share a virtual IOMMU. Only one VM at a time can use the card. "
         "This worked with a real Radeon card on a Ryzen 9 7900X with Ubuntu 26.04 and QEMU 10.2.1. It was not tried with an NVIDIA card yet.")


def allowed():
    """Whether the kernel lets VMs run VMs. None when it does not say."""
    said = gpu.read("/sys/module/kvm_amd/parameters/nested") or gpu.read("/sys/module/kvm_intel/parameters/nested")
    return said in ("1", "Y") if said else None


def iommu(root):
    """Whether the definition has a virtual IOMMU that can hand devices on."""
    d = root.find("devices/iommu/driver")
    return d is not None and root.find("devices/iommu").get("model") == "intel" and d.get("caching_mode") == d.get("intremap") == "on"


def sata(root):
    """The disks and discs on SATA. QEMU's simulated SATA controller crashes the VM when it has a virtual IOMMU."""
    return [d for d in root.findall("devices/disk") if d.find("target").get("bus") == "sata"]


def old_chipset(root):
    """Whether the VM has the i440FX. libvirt and QEMU offer an IOMMU only with Q35, so this one has to change first."""
    return "q35" not in root.find("os/type").get("machine", "")


def is_windows(root):
    """As far as the definition says. Without a named system, Hyper-V's helpers are a sign; Linux VMs can have them too, to hide KVM from a driver."""
    named = [e.get("id") or "" for e in root.iter() if e.tag.endswith("}os")]
    return any("microsoft.com" in n for n in named) if named else root.find("features/hyperv") is not None


def to_virtio(root):
    """Move everything on SATA to VirtIO's SCSI controller. The names of the disks and the boot order stay."""
    devices, found = root.find("devices"), sata(root)
    if not found:
        return root
    old = kept(root)
    scsi = [c for c in devices.findall("controller") if c.get("type") == "scsi"]
    index = next((c.get("index", "0") for c in scsi if c.get("model") == "virtio-scsi"), None)
    if index is None:
        index = str(max((int(c.get("index", 0)) for c in scsi), default=-1) + 1)
        ET.SubElement(devices, "controller", type="scsi", index=index, model="virtio-scsi")
        if old is not None:
            old["scsi"] = index
    taken = {d.find("address").get("unit") for d in devices.findall("disk") if d.find("target").get("bus") == "scsi" and d.find("address") is not None
             and d.find("address").get("controller") == index}
    for d in found:
        place = d.find("address")
        if old is not None:
            old.setdefault("sata", {})[d.find("target").get("dev")] = ET.tostring(place, encoding="unicode").strip() if place is not None else ""
        if place is not None:
            d.remove(place)
        unit = next(str(n) for n in range(256) if str(n) not in taken)
        taken.add(unit)
        d.find("target").set("bus", "scsi")
        ET.SubElement(d, "address", type="drive", controller=index, bus="0", target="0", unit=unit)
    if old is not None:
        root.find(f"metadata/{KEPT}").text = json.dumps(old)
    return root


def key(device):
    """A device's definition without its place, to find the same device again later."""
    bare = copy.deepcopy(device)
    for a in bare.findall("address"):
        bare.remove(a)
    return ET.canonicalize(ET.tostring(bare, encoding="unicode"), strip_text=True)


def strip_places(devices):
    """Take the PCI places from all devices, because each chipset has slots of its own. libvirt gives out new ones. Returns [[key, place]].
    Only the place in the VM is meant: the address of a real card, in <source>, is a different element and stays."""
    out = []
    for d in devices:
        a = d.find("address")
        if a is not None and a.get("type") == "pci":
            out.append([key(d), ET.tostring(a, encoding="unicode").strip()])
            d.remove(a)
    return out


def to_q35(root):
    """Change the chipset from i440FX to Q35. Returns all that from_q35() needs to undo it.

    The disks keep their names and the boot order. Q35 has no IDE, so what is on IDE goes to SATA, from where to_virtio() can move it on.
    The name "q35" lets libvirt take the newest version, because not every old version of i440FX has a Q35 with the same number."""
    kind, devices = root.find("os/type"), root.find("devices")
    old = dict(machine=kind.get("machine", ""), ide={}, controllers=[], had_sata=devices.find("controller[@type='sata']") is not None)
    kind.set("machine", "q35")
    # The PCI and IDE controllers are parts of the old chipset. libvirt adds those of the new one by itself.
    for c in devices.findall("controller"):
        if c.get("type") in ("pci", "ide"):
            old["controllers"].append(ET.tostring(c, encoding="unicode").strip())
            devices.remove(c)
    for d in devices.findall("disk"):
        if d.find("target").get("bus") == "ide":
            place = d.find("address")
            old["ide"][d.find("target").get("dev")] = ET.tostring(place, encoding="unicode").strip() if place is not None else ""
            if place is not None:
                d.remove(place)
            d.find("target").set("bus", "sata")
    old["places"] = strip_places(devices)
    return old


def from_q35(root, old):
    """Go back to the i440FX, see to_q35(). A device that was added or edited since then gets its place from libvirt."""
    devices = root.find("devices")
    root.find("os/type").set("machine", old["machine"])
    for c in devices.findall("controller"):
        # libvirt adds a SATA controller together with Q35. It goes, too, unless somebody has put a disk on it since then.
        idle = all(d.find("target").get("bus") != "sata" or d.find("target").get("dev") in old["ide"] for d in devices.findall("disk"))
        if c.get("type") == "pci" or c.get("type") == "sata" and idle and not old["had_sata"]:
            devices.remove(c)
    for w in devices.findall("watchdog[@model='itco']"):       # a part of Q35, which libvirt adds as well. With i440FX it refuses the whole definition
        devices.remove(w)
    strip_places(devices)
    devices.extend(ET.fromstring(c) for c in old["controllers"])
    for d in devices.findall("disk"):
        t = d.find("target")
        if t.get("dev") in old["ide"] and t.get("bus") == "sata":
            if d.find("address") is not None:
                d.remove(d.find("address"))
            t.set("bus", "ide")
            if old["ide"][t.get("dev")]:
                d.append(ET.fromstring(old["ide"][t.get("dev")]))
    places = [list(x) for x in old["places"]]
    for d in devices:
        # Two devices can look the same without their places. Each place is given only once.
        mine = next((x for x in places if x[0] == key(d)), None)
        if mine and d.find("address") is None:
            places.remove(mine)
            d.append(ET.fromstring(mine[1]))


def look(root):
    """What the VM has and lacks: [(level, text)]. Nothing here keeps anybody from turning the virtual IOMMU on: see warnings()."""
    out = []
    if allowed() is False:
        out.append(("bad", f"{HOST}'s KVM does not allow VMs inside VMs. Its option \"nested\" is off."))
    cpu = root.find("cpu")
    if cpu is not None and cpu.get("mode") in ("host-passthrough", "maximum", "host-model"):
        out.append(("good", "The VM has the real processor with its help for VMs."))
    else:
        out.append(("caution", "The VM has a simulated processor, so VMs inside it would be very slow. It gets the real one."))
    out.append(("caution", "It has the old chipset i440FX. A virtual IOMMU needs Q35.") if old_chipset(root) else ("good", "It has the chipset Q35."))
    if iommu(root):
        out.append(("good", "It has a virtual IOMMU, so it can hand its card on."))
        if sata(root):
            out.append(("bad", "Its disk or disc drive is on SATA. Together with the virtual IOMMU that crashes the VM while it starts. Choose On and Move to VirtIO below."))
    elif root.find("devices/iommu") is not None:
        out.append(("caution", "It has a virtual IOMMU of another kind, which can't hand a card on here. On replaces it."))
    else:
        out.append(("caution", "It has no virtual IOMMU yet, so it can't hand a card on to a VM inside it."))
    return out


def on_sata(root):
    """Whether the VM has disks or drives that are on SATA once the virtual IOMMU is there. What is on IDE now goes there with the new chipset."""
    return bool(sata(root)) or old_chipset(root) and any(d.find("target").get("bus") == "ide" for d in root.findall("devices/disk"))


def warnings(root, on, move):
    """[(level, text)] about what is chosen on the page: on, whether the VM gets the virtual IOMMU, and move, whether its disks leave SATA.
    What is "bad" can keep the VM from starting. The person is asked about that, and decides."""
    out = []
    if not on:
        if root.find("devices/iommu") is not None:
            out.append(("note", "The VM loses its virtual IOMMU. A VM inside it that has the card won't start any more." +
                        ("" if kept(root) is not None else " Virt Menu did not add this one, so only the IOMMU goes. The other settings stay as they are.")))
        return out
    windows = is_windows(root)
    if old_chipset(root):
        out.append(("bad", "The chipset changes from i440FX to Q35, which is like a new motherboard. " +
                    ("Windows may stop with a blue screen, find its devices anew and ask to be activated again." if windows else
                     "Linux mostly starts as before. Its network card can get another name, and then a fixed network setting in the VM no longer fits.") +
                    " Make a backup first. Off puts the old chipset back."))
    if on_sata(root):
        if move and windows:
            out.append(("bad", "Windows can only start from VirtIO when it has the driver for it. Otherwise it stops with a blue screen that says INACCESSIBLE BOOT DEVICE. "
                        "Put the driver in first, under Windows drivers. Nothing on the disk is lost: Off puts the disk back where it was."))
        elif move:
            out.append(("note", "The disks and disc drives move to VirtIO, which is also faster."))
        else:
            out.append(("bad", "With QEMU 10.2.1, a disk on SATA crashes a VM that has a virtual IOMMU, mostly while the system starts. A crash can damage files on the disk."))
    if kept(root) is None and not iommu(root):
        out.append(("note", "The card's HDMI sound leaves the VM if it shares a group with the picture. Off brings it back."))
    return out


def change(root, devs, on, move=True):
    """What the page does after the approval. on: with a virtual IOMMU or without. move: take the disks off SATA."""
    if not on:
        return turn_off(root) if kept(root) is not None else remove(root)
    if iommu(root):                             # also one that somebody else added: only the disks can be missing
        return to_virtio(root) if move else root
    return turn_on(root, devs, move)


def remove(root):
    """Take out a virtual IOMMU that Virt Menu did not add. What the VM had before it is not known, so nothing else changes."""
    for i in root.findall("devices/iommu"):
        root.find("devices").remove(i)
    return root


def one_of_each_group(root, devs):
    """Take out devices that share a group with another one, and return them. With a virtual IOMMU each has memory of its own, which Linux refuses within a group.
    The graphics part stays, its sound goes."""
    devices, groups = root.find("devices"), {}
    for h in devices.findall("hostdev"):
        a = gpu._hostdev_addr(h)
        if a in devs and devs[a].group:
            groups.setdefault(devs[a].group, []).append((not devs[a].is_gpu, a, h))
    out = [h for some in groups.values() for _g, _a, h in sorted(some, key=lambda x: x[:2])[1:]]
    for h in out:
        devices.remove(h)
    return out


def kept(root):
    """What the VM had before turn_on() changed it, or None when it is not turned on. It is in the VM's own definition, so that it goes along when
    the VM is cloned or moved."""
    el = root.find(f"metadata/{KEPT}")
    try:
        return json.loads(el.text) if el is not None else None
    except (ValueError, TypeError):
        return None


def turn_on(root, devs, move=True):
    """Give the VM what it needs, and keep what was there in the definition. move=False leaves disks on SATA, see warnings()."""
    before = kept(root)
    old = before or dict(cpu=None, ioapic=None, had_features=root.find("features") is not None, iommu=[], hostdev=[])
    if old_chipset(root):                       # first, because it takes the places from all devices
        old["chipset"] = to_q35(root)
    cpu = root.find("cpu")
    if cpu is None or cpu.get("mode") not in ("host-passthrough", "maximum", "host-model"):
        old["cpu"] = ET.tostring(cpu, encoding="unicode") if cpu is not None else ""
        new = ET.Element("cpu", mode="host-passthrough", check="none", migratable="on")
        if cpu is not None:
            new.extend(cpu.findall("topology"))
            root.insert(list(root).index(cpu), new)
            root.remove(cpu)
        else:
            root.append(new)
    features = root.find("features")
    if features is None:
        features = ET.SubElement(root, "features")
    ioapic = features.find("ioapic")
    if before is None:
        old["ioapic"] = ioapic.get("driver") if ioapic is not None else None
    if ioapic is None:
        ioapic = ET.SubElement(features, "ioapic")
    ioapic.set("driver", "qemu")
    devices = root.find("devices")
    if not iommu(root):
        for i in devices.findall("iommu"):
            old["iommu"].append(ET.tostring(i, encoding="unicode"))
            devices.remove(i)
        # the Intel kind also for AMD processors: QEMU 10.2.1 has a fault in the AMD kind
        ET.SubElement(ET.SubElement(devices, "iommu", model="intel"), "driver", intremap="on", caching_mode="on")
    old["hostdev"] += [ET.tostring(h, encoding="unicode").strip() for h in one_of_each_group(root, devs)]
    meta = root.find("metadata")
    if meta is None:
        meta = ET.Element("metadata")
        root.insert(0, meta)
    for el in meta.findall(KEPT):
        meta.remove(el)
    ET.SubElement(meta, KEPT).text = json.dumps(old)
    return to_virtio(root) if move else root


def turn_off(root):
    """Put back what turn_on() changed. Only those parts are touched, so that everything else that was changed since then stays."""
    old, devices = kept(root), root.find("devices")
    if old is None:
        return root
    for i in devices.findall("iommu"):
        devices.remove(i)
    devices.extend(ET.fromstring(x) for x in old["iommu"])
    for d in devices.findall("disk"):
        t = d.find("target")
        if t.get("dev") in old.get("sata", {}) and t.get("bus") == "scsi":
            t.set("bus", "sata")
            if d.find("address") is not None:
                d.remove(d.find("address"))
            if old["sata"][t.get("dev")]:
                d.append(ET.fromstring(old["sata"][t.get("dev")]))
    for c in devices.findall("controller"):
        if c.get("type") == "scsi" and c.get("index") == old.get("scsi") and not any(d.find("target").get("bus") == "scsi" for d in devices.findall("disk")):
            devices.remove(c)
    there = {gpu._hostdev_addr(h) for h in devices.findall("hostdev")}
    for x in old["hostdev"]:
        h = ET.fromstring(x)
        # The person may have given it to the VM again meanwhile.
        if gpu._hostdev_addr(h) in there:
            continue
        devices.append(gpu.without_place(h))
    features = root.find("features")
    if features is not None and features.find("ioapic") is not None:
        if old["ioapic"]:
            features.find("ioapic").set("driver", old["ioapic"])
        else:
            features.remove(features.find("ioapic"))
        if not old["had_features"] and not len(features):
            root.remove(features)
    if old["cpu"] is not None:
        for c in root.findall("cpu"):
            at = list(root).index(c)
            root.remove(c)
            if old["cpu"]:
                root.insert(at, ET.fromstring(old["cpu"]))
    if old.get("chipset"):                      # last, when all devices are there again
        from_q35(root, old["chipset"])
    meta = root.find("metadata")
    meta.remove(meta.find(KEPT))
    if not len(meta):
        root.remove(meta)
    return root


def limit(on):
    """Root: let a card use more pieces of memory, now and after a restart."""
    old = gpu.put_files({CONF: (TEXT if on else None, 0o644)})
    if os.path.exists(gpu.P(LIMIT)) and (on or old):
        gpu.sysfs(LIMIT, str(PIECES if on else 65535))
    if old:
        gpu.rebuild_boot(old)


def advice(root, at, cards):
    """[(level, text, page, button)] for a VM on this computer."""
    if iommu(root) and sata(root):
        return [("bad", "This VM has a virtual IOMMU and a disk or disc drive on SATA. QEMU crashes with that, mostly while the system starts. Move them to VirtIO first.", f"inside|{at}", "Fix it")]
    if iommu(root) or not cards or not re.search(r"ubuntu|debian|fedora|linux|arch|suse", ET.tostring(root, encoding="unicode"), re.I):
        return []
    return [("note", "This VM can also run VMs of its own and hand its card on to one of them, after a change to its definition.", f"inside|{at}", "Show how")]
