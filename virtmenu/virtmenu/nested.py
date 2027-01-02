"""Nested virtualization, VMs inside a VM: what a VM needs so that it can run VMs of its own and hand its graphics card on to one of them."""
import copy
import json
import os
import re
import xml.etree.ElementTree as ET

from . import gpu, notes
from .distro import HOST

# KVM's shortcuts for Windows that get in the way of Hyper-V in the VM. evmcs and emsr_bitmap build on vapic, so they go with it.
SHORTCUTS = ("relaxed", "vapic", "tlbflush", "ipi", "evmcs", "emsr_bitmap")
# Linux allows 65535 pieces of memory for each card, and a VM with a virtual IOMMU can need more
LIMIT, PIECES = "/sys/module/vfio_iommu_type1/parameters/dma_entry_limit", 4000000
CONF = "/etc/modprobe.d/virtmenu-inside.conf"
TEXT = f"""# Written by virtual-virtman, for VMs that hand their graphics card on to a VM inside them.
options vfio_iommu_type1 dma_entry_limit={PIECES}
"""
ASK = re.compile(r"\bnest|(vm|machine)s?\b[^?.]{0,40}\b(in|inside|within)\b[^?.]{0,20}\b(vm|machine)|guest[^?.]{0,20}guest", re.I)
KNOWN = ("A VM can run VMs of its own and hand its passed-through graphics card on to one of them. On the real computer, in virtual-virtman, shut the VM down, select it and open "
         "Nested Virtualization. There, turn the virtual IOMMU on. It is a part of the VM's hardware, so nothing inside the VM can add it, not even virtual-virtman's helper. Then start the VM, "
         "install virtual-virtman inside it and set up passthrough there as usual. The VM needs the chipset Q35 and the processor setting host-passthrough, and gets them with the same step. The card's HDMI sound stays behind, because devices of one group cannot share a virtual IOMMU. Only one VM at a time can use the card. "
         "Windows VMs are different: they use Hyper-V for VMs of their own. For that, the same page has the choice Hyper-V in Windows, which needs no virtual IOMMU. It is not certain "
         "to work, so make a backup first. Home editions of Windows have no Hyper-V, and Hyper-V in Windows 10 and 11 cannot hand a graphics card on. "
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


def release(root, says=None):
    """(name, whether it has Hyper-V) of the Windows in a VM, or None for any other system. Hyper-V is Windows' own way to run VMs. Whether a Windows
    has it depends on the release and on the edition: True, False, or None when that is not known.

    says: what the VM's guest agent answered to guest-get-osinfo, now or the last time. Only that tells the edition. Without it the VM's definition
    has to do, and that knows no more than "Windows 11"."""
    if says and says.get("id"):
        if says["id"] != "mswindows":
            return None
        name, version = says.get("pretty-name") or "Windows", says.get("version-id") or ""
        if version == "11":
            name = name.replace("Windows 10", "Windows 11")     # Windows 11 still calls itself Windows 10 in its registry, where the agent looks
        if says.get("machine", "x86_64") == "x86":              # there is no Hyper-V to run VMs in any 32-bit Windows
            return f"{name} (32-bit)", False
        if says.get("variant-id") == "server":
            year = re.search(r"20\d\d", f"{name} {version}")
            return name, int(year[0]) >= 2008 if year else None
        if version not in ("8", "8.1", "10", "11"):
            return name, False
        if re.search(r"\b(Pro|Enterprise|Education)\b", name):
            return name, True
        # The plain edition of Windows 8 has no word for it in its name. For 10 and 11 it is Home.
        return name, False if version.startswith("8") or "Home" in name else None
    if not is_windows(root):
        return None
    found = next((m for e in root.iter() if e.tag.endswith("}os") and (m := re.search(r"microsoft\.com/win/([\w.]+)", e.get("id") or ""))), None)
    if not found:
        return "Windows", None
    short = found[1]                                            # as libosinfo names them: 11, 8.1, xp, 2k8r2, 2k22
    server = re.match(r"2k(\d+)", short)
    name = f"Windows Server 20{int(server[1]):02}{' R2' if short.endswith('r2') else ''}" if server else "Windows " + {"2k": "2000", "xp": "XP", "vista": "Vista"}.get(short, short)
    if root.find("os/type").get("arch") == "i686":
        return f"{name} (32-bit)", False
    return name, int(server[1]) >= 8 if server else None if short in ("8", "8.1", "10", "11") else False


def from_disk(root, seen):
    """What the last look into the VM's disk said (drivers.seen()), in the words of the guest agent for release(). None when nobody has looked."""
    if not (seen or {}).get("name"):
        return None
    if seen.get("system") != "windows":
        return {"id": seen.get("system") or "linux"}
    name = seen["name"]
    # The name on the disk can be that of Windows 10 for Windows 11, too. The VM's definition knows better, when it names one of them.
    told = release(root)
    eleven = "Windows 11" in name or told and told[0].startswith("Windows 11")
    number = re.search(r"Windows (\d+(?:\.\d)?|Server.*?20\d\d)", name)
    return {"id": "mswindows", "pretty-name": name, "version-id": "11" if eleven else number[1] if number else "", "variant-id": "server" if "Server" in name else "client"}


def windows_note(found):
    """[(level, text)] for the top of the page: the programs that run VMs in the system of this VM. found: from release(), so None is any other system.

    VirtualBox is named only as something to try. It brings its own hypervisor and needs just the real processor, but we found no report of it in a Windows
    VM on KVM, neither good nor bad. When Hyper-V runs in Windows, VirtualBox has to go through that, which its makers call slower and experimental."""
    if not found:
        return [("note", "A Linux VM runs VMs of its own with QEMU/KVM, for example in virtual-virtman. For that it needs the real processor, and to hand a card on also the virtual IOMMU.")]
    name, has = found
    box = " VirtualBox may work without Hyper-V, but that was not tried yet. It needs only the real processor, so leave Hyper-V in Windows on Off for it."
    if has is False:
        # Today's VirtualBox is only made for 64-bit Windows 10 and newer
        fits = re.match(r"Windows 1[01]\b", name) and "32-bit" not in name
        return [("bad", f"{name} does not support Hyper-V. This Windows release doesn't have it. Windows Pro does, and a Linux VM can use QEMU/KVM instead." + (box if fits else ""))]
    text = f"This VM runs {name}. For Hyper-V, choose On under Hyper-V in Windows before you turn Hyper-V on there." + box
    if "Server" not in name:
        text += " Hyper-V can't hand a graphics card on to a VM inside. Microsoft offers that only in Windows Server."
    if has is None:
        text += " A Home edition has no Hyper-V at all. virtual-virtman sees the edition while the VM runs with the guest agent in it."
    return [("caution", text)]


def hyperv(root):
    """Whether the VM is prepared for Hyper-V in Windows, see hyperv_on()."""
    cpu = root.find("cpu")
    return cpu is not None and cpu.get("mode") in ("host-passthrough", "maximum") and any(f.get("name") == "hypervisor" and f.get("policy") == "disable" for f in cpu.findall("feature"))


def hyperv_kept(root):
    """What the VM had before hyperv_on() changed it, or None. In the definition, for the same reason as kept()."""
    text = notes.read(root, notes.HYPERV)
    try:
        return json.loads(text) if text is not None else None
    except (ValueError, TypeError):
        return None


def _keep_hyperv(root, old):
    """Write what hyperv_off() needs into the definition. None takes it out."""
    notes.write(root, notes.HYPERV, None if old is None else json.dumps(old))


def _old_cpu(text, now):
    """The processor from before, for the definition. Its division into cores is the one that the VM has now, because the number of threads may have changed
    since, and libvirt refuses a division that doesn't fit it."""
    cpu = ET.fromstring(text)
    for t in cpu.findall("topology"):
        cpu.remove(t)
    if now is not None:
        cpu.extend(now.findall("topology"))
    return cpu


def hyperv_on(root):
    """Prepare the VM for Hyper-V in Windows.

    When Windows sees that it runs in a VM, its Hyper-V expects the services that Microsoft's own Hyper-V offers to it. KVM has only a part of them, and
    Windows then may crash while it starts. So the VM gets the real processor, and that no longer says that it is virtual: Hyper-V starts as on a real
    computer. KVM's name is hidden, too, and the shortcuts are off. One person wrote in March 2026 that a Ryzen 7700 ran without crashes when the processor
    did not say that it is virtual (Windows 10, https://forum.proxmox.com/threads/181469/). We have not tried it with a real Windows.
    Against it speaks one report of an AMD EPYC 7302P (https://forum.proxmox.com/threads/179856/): since the updates of January 2026, Windows hangs there
    while it starts, even without Hyper-V, when the real processor hides that it is virtual. That is why hyperv_warnings() names Off as the first way back:
    Windows does not get far enough for its repair screen. This needs neither a virtual IOMMU nor another connection for the disks."""
    if hyperv(root):
        return root
    old, cpu = dict(cpu=None, policies={}, hidden=None, had_features=root.find("features") is not None, had_kvm=False, shortcuts={}), root.find("cpu")
    if cpu is None or cpu.get("mode") not in ("host-passthrough", "maximum"):
        old["cpu"] = ET.tostring(cpu, encoding="unicode").strip() if cpu is not None else ""
        new = ET.Element("cpu", mode="host-passthrough", check="none", migratable="on")
        if cpu is not None:
            new.extend(cpu.findall("topology"))         # Windows can count the processors anew when this changes
            root.insert(list(root).index(cpu), new)
            root.remove(cpu)
        else:
            root.append(new)
        cpu = new

    def policy(name, value):
        """Set one ability of the processor, and note what was said about it before."""
        f = next((x for x in cpu.findall("feature") if x.get("name") == name), None)
        old["policies"][name] = f.get("policy") if f is not None else None
        if f is None:
            f = ET.SubElement(cpu, "feature", name=name)
        f.set("policy", value)
    policy("hypervisor", "disable")
    for name in ("svm", "vmx"):                         # AMD's and Intel's help for VMs. The real processor has it, unless somebody turned it off here
        if any(f.get("name") == name and f.get("policy") in ("disable", "forbid") for f in cpu.findall("feature")):
            policy(name, "require")
    features = root.find("features")
    if features is None:
        features = ET.SubElement(root, "features")
    kvm = features.find("kvm")
    old["had_kvm"] = kvm is not None
    if kvm is None:
        kvm = ET.SubElement(features, "kvm")
    hidden = kvm.find("hidden")
    old["hidden"] = hidden.get("state") if hidden is not None else None
    if hidden is None:
        hidden = ET.SubElement(kvm, "hidden")
    hidden.set("state", "on")
    helpers = features.find("hyperv")
    for tag in SHORTCUTS if helpers is not None else ():
        el = helpers.find(tag)
        if el is not None and el.get("state") == "on":
            old["shortcuts"][tag] = ET.tostring(el, encoding="unicode").strip()
            for kid in list(el):                        # the parts of a shortcut that is off
                el.remove(kid)
            el.set("state", "off")
    _keep_hyperv(root, old)
    return root


def hyperv_off(root):
    """Put back what hyperv_on() changed, and nothing else. When somebody else hid that the processor is virtual, only that is taken back."""
    old, cpu, features = hyperv_kept(root), root.find("cpu"), root.find("features")
    if old is None:
        for f in cpu.findall("feature") if cpu is not None else ():
            if f.get("name") == "hypervisor":
                cpu.remove(f)
        return root
    if old["cpu"] is not None:
        at = list(root).index(cpu) if cpu is not None else len(root)
        if cpu is not None:
            root.remove(cpu)
        if old["cpu"]:
            root.insert(at, _old_cpu(old["cpu"], cpu))
    elif cpu is not None:
        for name, before in old["policies"].items():
            for f in cpu.findall("feature"):
                if f.get("name") == name:
                    if before:
                        f.set("policy", before)
                    else:
                        cpu.remove(f)
    if features is not None:
        kvm, helpers = features.find("kvm"), features.find("hyperv")
        hidden = kvm.find("hidden") if kvm is not None else None
        if hidden is not None:
            if old["hidden"]:
                hidden.set("state", old["hidden"])
            else:
                kvm.remove(hidden)
            if not old["had_kvm"] and not len(kvm):
                features.remove(kvm)
        for tag, text in old["shortcuts"].items() if helpers is not None else ():
            el = helpers.find(tag)
            if el is not None:
                helpers.insert(list(helpers).index(el), ET.fromstring(text))
                helpers.remove(el)
        if not old["had_features"] and not len(features):
            root.remove(features)
    _keep_hyperv(root, None)
    return root


# First what always works, because it needs nothing from Windows. Then the way for when only Hyper-V itself fails.
RESCUE = ("If Windows no longer starts: shut the VM down and choose Off here. If it still fails: on its blue repair screen, open Troubleshoot, Advanced options, Command Prompt. Type  bcdedit /set {default} hypervisorlaunchtype off  "
          "and press Enter. Then close it and choose Continue. That keeps Hyper-V from starting and deletes nothing.")


def hyperv_warnings(root, on, found):
    """[(level, text)] about the choice "Hyper-V in Windows". found: from release(). "bad" is asked about before anything is saved."""
    out = []
    if not on:
        if hyperv(root):
            out.append(("caution", "If Windows still starts, turn Hyper-V off in it first, or it may not start afterwards. " + RESCUE))
        return out
    if found and found[1] is False:
        out.append(("bad", f"{found[0]} has no Hyper-V, so this brings it nothing."))
    elif not found:
        out.append(("note", "This is only for Windows. A Linux VM runs VMs of its own without it."))
    if allowed() is False:
        out.append(("bad", f"{HOST}'s KVM does not allow VMs inside VMs. Its option \"nested\" is off, so Hyper-V can't work."))
    if not hyperv(root):
        out.append(("bad", "Hyper-V in a VM is not certain to work. With some processors, Windows no longer starts once Hyper-V is turned on in it. "
                    "Windows 11 may also start its hypervisor by itself, for Memory integrity. "
                    "In December 2026, several Windows 11 VMs no longer started after choices on this page were turned on. Try it with one VM first. "
                    "On an AMD server, Windows stopped starting with this choice alone after the updates of January 2026. "
                    f"We know of no real Windows where it worked with virtual-virtman. Make a backup of the VM first. {RESCUE}"))
        out.append(("note", "Windows then takes the VM for a real computer. It can run a little slower, and may ask to be activated again."))
    return out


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
        notes.write(root, notes.INSIDE, json.dumps(old))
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
            out.append(("bad", "Its disk or disc drive is on SATA. Together with the virtual IOMMU that crashes the VM while it starts. " +
                        ("Choose Off below." if is_windows(root) else "Choose On and Move to VirtIO below.")))
    elif root.find("devices/iommu") is not None:
        out.append(("caution", "It has a virtual IOMMU of another kind, which can't hand a card on here. On replaces it."))
    else:
        out.append(("caution", "It has no virtual IOMMU yet, so it can't hand a card on to a VM inside it."))
    return out


def on_sata(root):
    """Whether the VM has disks or drives that are on SATA once the virtual IOMMU is there. What is on IDE now goes there with the new chipset."""
    return bool(sata(root)) or old_chipset(root) and any(d.find("target").get("bus") == "ide" for d in root.findall("devices/disk"))


def warnings(root, on, move, to_sata=True):
    """[(level, text)] about what is chosen on the page: on, whether the VM gets the virtual IOMMU, and move, whether its disks leave SATA. to_sata: see
    change().
    What is "bad" can keep the VM from starting. The person is asked about that, and decides."""
    out = []
    if not on:
        if root.find("devices/iommu") is not None:
            out.append(("note", "The VM loses its virtual IOMMU. A VM inside it that has the card won't start any more." +
                        ("" if kept(root) is not None else " What the VM had before is not known, so only the IOMMU goes. The other settings stay as they are."
                         if not left_behind(root) else "")))
        if left_behind(root):
            out.append(("note", "The disks go back to SATA, from where Windows can always start. Nothing on them changes." if to_sata else
                        "The disks stay on VirtIO. If Windows then stops with INACCESSIBLE BOOT DEVICE, open Disks and choose the connection sata for them."))
        return out
    windows = is_windows(root)
    if windows and not iommu(root):
        out.append(("bad", "A Windows VM gains nothing from this. Hyper-V needs no virtual IOMMU, and Windows 10 and 11 can't hand a card on to a VM inside. "
                    "For Hyper-V, use only the choice Hyper-V in Windows."))
    if old_chipset(root):
        out.append(("bad", "The chipset changes from i440FX to Q35, which is like a new motherboard. " +
                    ("Windows may stop with a blue screen, find its devices anew and ask to be activated again." if windows else
                     "Linux mostly starts as before. Its network card can get another name, and then a fixed network setting in the VM no longer fits.") +
                    " Make a backup first. Off puts the old chipset back."))
    if on_sata(root):
        if move and windows:
            out.append(("bad", "Windows can only start from VirtIO when it has the driver for it. Otherwise it stops with a blue screen that says INACCESSIBLE BOOT DEVICE. "
                        "Having the driver on the disk is not enough, Windows must have used it once: put it in under Windows drivers, add a small second disk with the connection SCSI, "
                        "start Windows and shut it down. Then move the disks. If Windows does not start, don't let it repair or reset itself. Off puts the disk back where it was."))
        elif move:
            out.append(("note", "The disks and disc drives move to VirtIO, which is also faster."))
        else:
            out.append(("bad", "With QEMU 10.2.1, a disk on SATA crashes a VM that has a virtual IOMMU, mostly while the system starts. A crash can damage files on the disk."))
    if kept(root) is None and not iommu(root):
        out.append(("note", "The card's HDMI sound leaves the VM if it shares a group with the picture. Off brings it back."))
    return out


def left_behind(root):
    """The disks and discs of a Windows VM that virtual-virtman may have moved to VirtIO without a way back, or [].

    Up to 1.69.0, the note about what a VM had before could get lost (see notes.py). Off then took out only the IOMMU and left the disks on VirtIO, and
    Windows stops there with INACCESSIBLE BOOT DEVICE when it has not used that driver before. Such a VM can be told by the setting "ioapic qemu", which
    turn_on() makes and which nothing else in virtual-virtman does. Linux has the driver, so its disks may stay."""
    ioapic = root.find("features/ioapic")
    if kept(root) is not None or not is_windows(root) or ioapic is None or ioapic.get("driver") != "qemu":
        return []
    ours = {c.get("index", "0") for c in root.findall("devices/controller") if c.get("type") == "scsi" and c.get("model") == "virtio-scsi"}
    found = [d for d in root.findall("devices/disk") if d.find("target").get("bus") == "scsi" and (d.find("address") is None or d.find("address").get("controller", "0") in ours)]
    return found if any(d.get("device", "disk") == "disk" for d in found) else []


def bring_back(root, to_sata=True):
    """Repair what left_behind() finds. to_sata=False leaves the disks where they are, for a Windows that starts from there. Both take out the setting by
    which such a VM is told, so that nobody is asked twice. libvirt gives the disks their new places."""
    found = left_behind(root)
    for d in found if to_sata else ():
        d.find("target").set("bus", "sata")
        if d.find("address") is not None:
            d.remove(d.find("address"))
    if found:
        features = root.find("features")
        features.remove(features.find("ioapic"))        # only a virtual IOMMU needs it
    return root


def change(root, devs, on, move=True, to_sata=True):
    """What the page does after the approval. on: with a virtual IOMMU or without. move: take the disks off SATA. to_sata: with Off, bring disks back
    to SATA that an older version left on VirtIO."""
    if not on:
        return turn_off(root) if kept(root) is not None else bring_back(remove(root), to_sata)
    if iommu(root):                             # also one that somebody else added: only the disks can be missing
        return to_virtio(root) if move else root
    return turn_on(root, devs, move)


def remove(root):
    """Take out a virtual IOMMU that virtual-virtman did not add. What the VM had before it is not known, so nothing else changes."""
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
    text = notes.read(root, notes.INSIDE)
    try:
        return json.loads(text) if text is not None else None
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
    notes.write(root, notes.INSIDE, json.dumps(old))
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
    also = hyperv_kept(root)
    if old["cpu"] is not None and also is not None:
        # Hyper-V in Windows still needs the real processor. It gets the earlier one to put back later, if it does not have one itself.
        if also["cpu"] is None:
            also["cpu"] = old["cpu"]
            _keep_hyperv(root, also)
    elif old["cpu"] is not None:
        for c in root.findall("cpu"):
            at = list(root).index(c)
            root.remove(c)
            if old["cpu"]:
                root.insert(at, _old_cpu(old["cpu"], c))
    if old.get("chipset"):                      # last, when all devices are there again
        from_q35(root, old["chipset"])
    notes.write(root, notes.INSIDE, None)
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
    if left_behind(root) and not iommu(root):
        return [("bad", "An older version of virtual-virtman moved this VM's disks to VirtIO and did not bring them back. If Windows stops with INACCESSIBLE BOOT DEVICE, that is why.",
                 f"inside|{at}", "Fix it")]
    if iommu(root) and sata(root):
        return [("bad", "This VM has a virtual IOMMU and a disk or disc drive on SATA. QEMU crashes with that, mostly while the system starts. " +
                 ("Turn the virtual IOMMU off." if is_windows(root) else "Move them to VirtIO first."), f"inside|{at}", "Fix it")]
    if iommu(root) or not cards or not re.search(r"ubuntu|debian|fedora|linux|arch|suse", ET.tostring(root, encoding="unicode"), re.I):
        return []
    return [("note", "This VM can also run VMs of its own and hand its card on to one of them, after a change to its definition.", f"inside|{at}", "Show how")]
