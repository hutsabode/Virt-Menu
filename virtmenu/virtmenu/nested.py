"""VMs inside a VM: what a VM needs so that it can run VMs of its own and hand its graphics card on to one of them."""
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
         "VMs inside this VM. There it gets a virtual IOMMU. Then start it, install Virt Menu inside it and set up passthrough there as usual. The VM needs the chipset Q35 and the "
         "processor setting host-passthrough. The card's HDMI sound stays behind, because devices of one group cannot share a virtual IOMMU. Only one VM at a time can use the card. "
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


def look(root):
    """What the VM has and lacks: [(level, text)], and whether turn_on() can do the rest."""
    out, can = [], True
    if allowed() is False:
        out.append(("bad", f"{HOST}'s KVM does not allow VMs inside VMs. Its option \"nested\" is off."))
    cpu = root.find("cpu")
    if cpu is not None and cpu.get("mode") in ("host-passthrough", "maximum", "host-model"):
        out.append(("good", "The VM has the real processor with its help for VMs."))
    else:
        out.append(("caution", "The VM has a simulated processor, so VMs inside it would be very slow. It gets the real one."))
    if "q35" not in root.find("os/type").get("machine", ""):
        can = False
        out.append(("bad", "The VM has the old chipset i440FX. A virtual IOMMU needs Q35, which can only be chosen when a VM is created."))
    if sata(root):
        if is_windows(root):
            can = False
            out.append(("bad", "Its disk or disc drive is on SATA. With a virtual IOMMU, QEMU's SATA controller crashes the VM. Windows needs its VirtIO driver before the disk can move: "
                        "see Windows drivers, then choose SCSI as the connection of the disks."))
        elif iommu(root):
            out.append(("bad", "Its disk or disc drive is on SATA. Together with the virtual IOMMU that crashes the VM while it starts. It has to move to VirtIO."))
        else:
            out.append(("caution", "Its disk or disc drive is on SATA, which crashes a VM with a virtual IOMMU. It moves to VirtIO, which is also faster."))
    if iommu(root):
        out.append(("good", "It has a virtual IOMMU, so it can hand its card on."))
    elif can:
        out.append(("caution", "It has no virtual IOMMU yet, so it can't hand a card on to a VM inside it."))
    return out, can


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


def turn_on(root, devs):
    """Give the VM what it needs, and keep what was there in the definition."""
    before = kept(root)
    old = before or dict(cpu=None, ioapic=None, had_features=root.find("features") is not None, iommu=[], hostdev=[])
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
    return to_virtio(root)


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
