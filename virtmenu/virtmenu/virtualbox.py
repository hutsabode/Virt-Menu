"""Reads virtual machines that were made with VirtualBox, without VirtualBox.

What the person can choose:

- a machine: its .vbox file, which names the disks and has all settings
- an exported machine: one .ova file, or an .ovf file with its disks beside it. Other programs, such as VMware, write these, too. A .box of Vagrant is the same
- a single disk image: .vdi, .vmdk, .vhd, .vhdx and what else QEMU can read

read() says what is in it as plain data, which the pages for a new VM fill their fields with. Nothing is written here, and nothing is ever written to
these files. image_layers.py reads the disks themselves.

Such files are often downloaded from strangers, and they can name other files. So a disk is only taken from where a disk of this machine can be, see
inside(). Otherwise a prepared file could bring any file of the person into a VM.

No GTK and no libvirt here."""
import glob
import os
import re
import tarfile
import urllib.parse
import xml.etree.ElementTree as ET

from . import discs, image_layers
from .image_layers import Unreadable

ENDINGS = (".vbox", ".ova", ".ovf", ".box", ".vdi", ".vmdk", ".vhd", ".vhdx")
MOST_TEXT = 16 << 20                            # a definition is far smaller. Whatever is larger is something else
# VirtualBox's names for the drive controllers -> how a disk is connected in our VMs. For the last ones QEMU has no controller that the system in the disk
# has a driver for, so they get SATA, and the person is told.
BUSES = {"PIIX3": "ide", "PIIX4": "ide", "ICH6": "ide", "AHCI": "sata", "NVMe": "nvme", "USB": "usb", "VirtioSCSI": "scsi", "LsiLogic": "", "LsiLogicSas": "", "BusLogic": ""}
FIRST = ("ide", "sata", "scsi", "nvme", "usb")          # in this order VirtualBox's BIOS looks for a disk to start from
# Network chips that both programs have, so that the system goes on with the driver that it uses now
CHIPS = {"82540EM": "e1000", "82545EM": "e1000", "82543GC": "e1000", "Am79C970A": "pcnet", "Am79C973": "pcnet", "Am79C960": "pcnet", "virtio": "virtio", "E1000": "e1000", "PCNet32": "pcnet"}
# What VirtualBox calls a system -> its short name in libosinfo's list, which virt-install uses
WINDOWS = {"Windows11": "win11", "Windows10": "win10", "Windows81": "win8.1", "Windows8": "win8", "Windows7": "win7", "WindowsVista": "winvista", "Windows2008": "win2k8", "Windows2012": "win2k12",
           "Windows2016": "win2k16", "Windows2019": "win2k19", "Windows2022": "win2k22", "Windows2025": "win2k25"}
DOS = ("DOS", "Windows31", "Windows95", "Windows98", "WindowsMe", "OS2")          # they need an IDE disk, a Cirrus graphics card and a processor of the 1990s
OLDER = ("WindowsNT", "Windows2000", "WindowsXP", "Windows2003", "ReactOS", "Linux22", "Linux24", "Netware")


SOUNDS = {"AC97": "ac97", "HDA": "ich6", "SB16": "sb16"}               # VirtualBox's sound cards -> QEMU's. An old system has a driver only for the one that it was installed with


def local(tag):
    """The name of an element without its namespace. VirtualBox and the OVF standard have changed theirs several times."""
    return tag.rpartition("}")[2]


def child(el, *names):
    """The element at the end of this path of plain names, or None."""
    for n in names:
        el = next((x for x in el if local(x.tag) == n), None) if el is not None else None
    return el


def children(el, name):
    return [x for x in el if local(x.tag) == name] if el is not None else []


def attr(el, name, otherwise=""):
    """An attribute by its plain name."""
    return next((v for k, v in el.attrib.items() if local(k) == name), otherwise) if el is not None else otherwise


def number(text, otherwise=0):
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return otherwise


def plain(uuid):
    return (uuid or "").strip("{}").lower()


def parse(text, name):
    try:
        return ET.fromstring(text)
    except ET.ParseError as e:
        raise Unreadable(f"{name} is damaged: {e}.") from None


# -- which system it is -------------------------------------------------------

def system_of(ostype):
    """(system, kind of computer, name for virt-install) for VirtualBox's name of a system, such as Windows10_64. The first two are the words of the pages for a new VM. The name is ""
    when VirtualBox's own does not say which version it is."""
    word = re.sub(r"_(64|arm64|x64)$", "", ostype or "")
    if word.startswith(DOS):
        return "dos", "dos", {"Windows31": "win3.1", "Windows95": "win95", "Windows98": "win98", "WindowsMe": "winme"}.get(word, "" if word.startswith("OS2") else "msdos6.22")
    if word.startswith(OLDER):
        return "older", "older", {"WindowsNT4": "winnt4.0", "Windows2000": "win2k", "WindowsXP": "winxp", "Windows2003": "win2k3"}.get(word, "")
    for k in sorted(WINDOWS, key=len, reverse=True):        # Windows81 before Windows8
        if word.startswith(k):
            return {"Windows11": "windows11", "Windows10": "windows10"}.get(k, "other"), "current", WINDOWS[k]
    if m := re.match(r"Ubuntu(\d\d)", word):                # such as Ubuntu24_LTS and Ubuntu23_10
        v = m[1] + ("." + n[1] if (n := re.search(r"_(04|10)", word)) else ".04")
        return (f"ubuntu{v}" if v in ("24.04", "26.04") else "other"), "current", f"ubuntu{v}"
    if m := re.match(r"Debian(\d+)", word):
        return "debian", "current", f"debian{m[1]}"
    known = {"Debian": "debian", "Fedora": "fedora", "ArchLinux": "arch"}
    return known.get(word, "other"), "current", {"ArchLinux": "archlinux"}.get(word, "")


def old_ways(ostype, off=False):
    """What systems need that stumble over newer computers, as dict(acpi, processor). off: whether ACPI was off in VirtualBox. processor: QEMU's name of one, "" for the usual one.

    OS/2 is known to work under QEMU with an IDE disk, Cirrus graphics, a processor up to the Pentium III and without ACPI. With ACPI its disk manager can fail at the start.
    Windows NT 4 stops with an error on processors that report more than it knows."""
    os2, nt4 = ostype.startswith("OS2"), ostype == "WindowsNT4"
    return dict(acpi=not off and not os2, processor="pentium3" if os2 or nt4 else "")


# -- a machine's own settings --------------------------------------------------

def hardware(machine):
    """What a <Machine> of VirtualBox says about the hardware. In a file with snapshots each of those has a <Hardware> of its own. This takes the present one, right below the machine."""
    hw = child(machine, "Hardware")
    if hw is None:
        raise Unreadable("This file does not say what hardware the machine has.")
    ostype = attr(machine, "OSType")
    system, era, name = system_of(ostype)
    tpm = attr(child(hw, "TrustedPlatformModule"), "type", "None")
    # Up to VirtualBox 7.0 this was called BIOS. There it has a Secure Boot switch inside of the memory of the firmware
    secure = [x for x in hw.iter() if local(x.tag) in ("SecureBoot", "UefiSecureBoot") and attr(x, "enabled").lower() in ("true", "1")]
    efi = attr(child(hw, "Firmware") if child(hw, "Firmware") is not None else child(hw, "Platform", "Firmware"), "type", "BIOS").upper().startswith("EFI")
    nets = [a for a in children(child(hw, "Network"), "Adapter") if attr(a, "enabled").lower() in ("true", "1")]
    nets.sort(key=lambda a: number(attr(a, "slot")))
    mac = re.sub(r"[^0-9A-Fa-f]", "", attr(nets[0], "MACAddress")) if nets else ""
    off = any(attr(x, "enabled").lower() in ("false", "0") for x in hw.iter() if local(x.tag) == "ACPI")
    drives = []
    # In early versions the controllers stand beside the hardware, in later ones inside
    place = child(hw, "StorageControllers")
    for c in children(place if place is not None else child(machine, "StorageControllers"), "StorageController"):
        for d in children(c, "AttachedDevice"):
            image = child(d, "Image")
            if attr(d, "type") == "HardDisk" and image is not None:
                kind = attr(c, "type")
                drives.append(dict(uuid=plain(attr(image, "uuid")), bus=BUSES.get(kind, ""), controller=kind, at=(number(attr(d, "port")), number(attr(d, "device")))))
    return dict(name=attr(machine, "name"), ostype=ostype, system=system, hardware=era, os=name, memory=number(attr(child(hw, "Memory"), "RAMSize")), vcpus=number(attr(child(hw, "CPU"), "count"), 1),
                firmware=("secure" if secure else "uefi") if efi else "bios", tpm=tpm not in ("None", ""), nic=CHIPS.get(attr(nets[0], "type"), "") if nets else "",
                mac=":".join(mac[i:i + 2] for i in range(0, 12, 2)).lower() if len(mac) == 12 else "", nets=len(nets), saved=bool(attr(machine, "stateFile")),
                sound=SOUNDS.get(attr(child(hw, "AudioAdapter"), "controller", "AC97"), ""), screen=attr(child(hw, "Display"), "controller", "VBoxVGA"), drives=drives, **old_ways(ostype, off), offset="utc" if attr(child(hw, "RTC"), "localOrUTC", "local").upper() == "UTC" else "localtime", uuid=plain(attr(machine, "uuid")))


def registry(machine_or_all):
    """{uuid: (place, uuid of the image that it builds on or "", whether it is encrypted)} from a <MediaRegistry>. A snapshot's image is written inside of the one that it builds on."""
    out = {}

    def walk(el, parent, locked):
        for d in children(el, "HardDisk"):
            mine = locked or any(attr(p, "name").startswith("CRYPT/") for p in children(d, "Property"))
            out[plain(attr(d, "uuid"))] = (attr(d, "location"), parent, mine)
            walk(d, plain(attr(d, "uuid")), mine)
    walk(child(machine_or_all, "MediaRegistry", "HardDisks"), "", False)
    return out


def homes():
    """The folders where VirtualBox can keep the list of its machines."""
    return [os.path.expanduser(p) for p in (os.environ.get("VBOX_USER_HOME") or "~/.config/VirtualBox", "~/.config/VirtualBox", "~/.VirtualBox")]


def whole_list():
    """[<VirtualBox>] of the program's own lists on this computer, without those that can't be read."""
    out = []
    for f in dict.fromkeys(os.path.join(h, "VirtualBox.xml") for h in homes()):
        try:
            root = parse(_text(f), f)
        except (OSError, Unreadable):
            continue
        out.append(child(root, "Global"))
    return [x for x in out if x is not None]


def machines_here():
    """[(name, .vbox file)] of the machines on this computer: those in VirtualBox's list, and those in the folder where it makes new ones."""
    found = [attr(m, "src") for g in whole_list() for m in children(child(g, "MachineRegistry"), "MachineEntry")]
    found = [f if os.path.isabs(f) else os.path.join(h, f) for f in found for h in homes()[:1]]
    found += glob.glob(os.path.expanduser("~/VirtualBox VMs/*/*.vbox"))
    out = {}
    for f in found:
        if os.path.isfile(f):
            out.setdefault(os.path.realpath(f), os.path.splitext(os.path.basename(f))[0])
    return sorted(((n, f) for f, n in out.items()), key=lambda x: x[0].lower())


def _text(path):
    """A file with a definition. It is limited, because anything can be chosen."""
    with open(path, "rb") as f:
        text = f.read(MOST_TEXT + 1)
    if len(text) > MOST_TEXT:
        raise Unreadable(f"{os.path.basename(path)} is too large for the settings of a machine.")
    return text


def find_file(place, folder):
    """Where a disk is that a .vbox file names, or "". The file may have come from another computer, even from one with Windows, and then only the last part of the path is still right."""
    way = place.replace("\\", "/")
    parts = [p for p in way.split("/") if p]
    for p in (place if os.path.isabs(place) else os.path.join(folder, way), *(os.path.join(folder, *parts[-n:]) for n in (2, 1) if parts)):
        if os.path.isfile(p):
            return os.path.realpath(p)
    return ""


def inside(path, folder):
    """Whether a file is in this folder, also after links are followed."""
    return os.path.commonpath((os.path.realpath(path), os.path.realpath(folder))) == os.path.realpath(folder)


# -- the three kinds of files ---------------------------------------------------

def read_vbox(path):
    """A machine where VirtualBox keeps it."""
    root = parse(_text(path), os.path.basename(path))
    machine = child(root, "Machine")
    if machine is None:
        raise Unreadable("This .vbox file has no machine in it. If the machine is encrypted, decrypt it in VirtualBox first.")
    m, folder = hardware(machine), os.path.dirname(os.path.abspath(path))
    known = registry(machine)
    for g in whole_list():                      # disks that several machines share, and those of old versions, are only in the program's own list
        known = {**registry(g), **known}
    disks = []
    for d in m.pop("drives"):
        chain, at, locked = [], d["uuid"], False
        while at:                               # from the newest layer down to the first image
            if at not in known or at in [u for u, _f in chain]:
                raise Unreadable(f"VirtualBox's files do not say where a part of a disk is. Its number is {at}.")
            place, below, mine = known[at]
            file = find_file(place, folder)
            if not file:
                raise Unreadable(f"A disk of this machine is missing: {place}\n\nPut it back there, or into the folder of the .vbox file, {folder}.")
            chain.append((at, file))
            locked, at = locked or mine, below
        disks.append(dict(d, name=os.path.basename(chain[-1][1]), locked=locked, layers=[dict(file=f) for _u, f in chain]))
    m["disks"] = disks
    return m


def read_ovf(path):
    """An exported machine. In an .ova all files are in one archive, one after the other and not compressed. So each disk is read right where it is, without unpacking it."""
    archive = {}
    folder = os.path.dirname(os.path.abspath(path))
    if path.lower().endswith((".ova", ".box")):
        try:
            with tarfile.open(path, "r:") as tar:
                text = None
                for t in tar:
                    if not t.isreg() or t.issparse():
                        continue
                    archive[t.name.removeprefix("./")] = dict(file=os.path.realpath(path), at=t.offset_data, size=t.size)
                    if text is None and t.name.lower().endswith(".ovf") and t.size <= MOST_TEXT:
                        text = tar.extractfile(t).read()
        except (tarfile.TarError, EOFError) as e:
            raise Unreadable(f"{os.path.basename(path)} is damaged, or it is no exported machine: {e}.") from None
        if text is None:
            raise Unreadable(f"{os.path.basename(path)} has no description of a machine in it.")
    else:
        text = _text(path)
    root = parse(text, os.path.basename(path))
    systems = [x for x in root.iter() if local(x.tag) == "VirtualSystem"]
    if not systems:
        raise Unreadable(f"{os.path.basename(path)} has no machine in it.")
    vs = systems[0]
    files = {attr(f, "id"): f for f in children(child(root, "References"), "File")}
    section = child(root, "DiskSection")
    disks = {attr(d, "diskId"): d for d in children(section if section is not None else child(root, "Section"), "Disk")}

    def layer(disk):
        """Where the image of a <Disk> is."""
        f = files.get(attr(disk, "fileRef"))
        if f is None:
            raise Unreadable("The description names a disk without a file. A disk that is empty in the export has to be made in the new VM.")
        if attr(f, "compression", "identity") not in ("", "identity") or attr(f, "chunkSize"):
            raise Unreadable(f"The disk {attr(f, 'href')} is packed or in several parts, which virtual-virtman can't read. Export the machine again without that.")
        names = list(dict.fromkeys((attr(f, "href"), urllib.parse.unquote(attr(f, "href")))))
        for n in names:
            if archive:
                if n.removeprefix("./") in archive:
                    return dict(archive[n.removeprefix("./")])
            elif os.path.isfile(there := os.path.join(folder, n)) and inside(there, folder):
                return dict(file=os.path.realpath(there))
        raise Unreadable(f"The disk {names[0]} is not {'in the file' if archive else 'beside the .ovf file'}. It may not be completely downloaded.")
    own = child(vs, "Machine")
    found = []
    if own is not None:                         # written by VirtualBox: all its settings are in there as well
        m = hardware(own)
        by_uuid = {plain(attr(d, "uuid")): d for d in disks.values()}
        for d in m.pop("drives"):
            if d["uuid"] in by_uuid:
                found.append((d, by_uuid[d["uuid"]]))
    else:
        m, drives = _by_standard(vs)
        found = [(d, disks[d["disk"]]) for d in drives if d["disk"] in disks]
    if not found:                               # nothing says how they are connected
        found = [(dict(bus="", controller="", at=(i, 0)), d) for i, d in enumerate(disks.values()) if attr(d, "fileRef")]
    m["disks"] = [dict(d, name=attr(files.get(attr(x, "fileRef")), "href") or f"disk {i}", locked=False, layers=[layer(x)]) for i, (d, x) in enumerate(found, 1)]
    m["name"] = m["name"] or attr(vs, "id")
    m["more"] = len(systems) - 1
    return m


def _by_standard(vs):
    """(settings, disks) of a machine that another program has exported, from the words of the OVF standard."""
    items = [{local(x.tag): (x.text or "").strip() for x in i} for s in vs if local(s.tag) in ("VirtualHardwareSection", "Section") for i in s if local(i.tag) in ("Item", "StorageItem", "EthernetPortItem")]

    def of(*kinds):
        return [i for i in items if i.get("ResourceType") in kinds]
    memory = next(iter(of("4")), {})
    units = memory.get("AllocationUnits", "").lower().replace(" ", "")
    factor = 1024 if "2^30" in units or "giga" in units or units == "gb" else 1 / 1024 if "2^10" in units or "kilo" in units else 1 if units not in ("byte", "bytes") else 1 / 2 ** 20
    controllers = {i.get("InstanceID"): {"5": "ide", "20": "nvme" if "nvme" in i.get("ResourceSubType", "").lower() else "sata"}.get(i["ResourceType"], "") for i in of("5", "6", "20")}
    drives = [dict(disk=i.get("HostResource", "").rpartition("/")[2], bus=controllers.get(i.get("Parent"), ""), controller="SCSI" if i.get("Parent") in controllers else "",
                   at=(number(i.get("Parent")), number(i.get("AddressOnParent")))) for i in of("17")]
    net = of("10")
    words = " ".join((x.text or "") for x in vs.iter() if local(x.tag) in ("Description", "OSType") and x.text) + " " + " ".join(
        attr(x, "osType") for x in vs.iter() if local(x.tag) == "OperatingSystemSection")
    # VMware writes windows9_64Guest for Windows 10 and later. The rest is recognised by the words that people read
    name = next((n for p, n in ((r"windows ?11|windows11", "Windows11"), (r"windows ?10|windows9", "Windows10"), (r"windows ?8", "Windows8"), (r"windows ?7|windows7", "Windows7"), (r"windows ?xp|winxp", "WindowsXP"),
                                (r"debian", "Debian"), (r"fedora", "Fedora")) if re.search(p, words, re.I)), "")
    system, era, osid = system_of(name)
    keys = {attr(x, "key").lower(): attr(x, "value").lower() for x in vs.iter() if local(x.tag) in ("Config", "ExtraConfig")}
    efi = keys.get("firmware") == "efi"
    return dict(name=(getattr(child(vs, "Name"), "text", "") or "").strip(), ostype=name, offset="", **old_ways(name), system=system, hardware=era, os=osid, memory=int(number(memory.get("VirtualQuantity")) * factor),
                vcpus=sum(number(i.get("VirtualQuantity"), 1) for i in of("3")) or 1, firmware=("secure" if keys.get("bootoptions.efisecurebootenabled") == "true" else "uefi") if efi else "bios",
                tpm=False, nic=CHIPS.get(net[0].get("ResourceSubType", ""), "") if net else "", mac="", nets=len(net), saved=False, sound="", screen="", uuid=""), drives


def guess(image):
    """What a disk without any settings beside it was made for: "OS2", "DOS", "WindowsXP" for that and Windows 2000, "ReactOS", "Linux24" for others of that age, in VirtualBox's words, or "" for a system that is fine with today's hardware.

    Every partition has a number for its kind, and the first sector of a partition from Microsoft or IBM says which program starts there. Only the partition that the computer starts from
    counts. image: an open image_layers.Disk."""
    head = image.read(0, 512)
    if head[510:512] != b"\x55\xaa":
        return ""
    entries = [head[446 + 16 * i:462 + 16 * i] for i in range(4)]
    if any(e[4] == 0xee for e in entries):      # GPT, which came long after all of these
        return ""
    if any(e[4] in (0x0a, 0x35) for e in entries):          # OS/2's boot manager, and its later kind of volumes
        return "OS2"
    if any(e[4] in (0x39, 0x80, 0x81) for e in entries):    # Plan 9 and MINIX, which know only the old disk controllers
        return "Linux24"
    for e in entries:
        if e[0] != 0x80 or e[4] not in (0x01, 0x04, 0x06, 0x07, 0x0b, 0x0c, 0x0e):
            continue
        first = image.read(int.from_bytes(e[8:12], "little") * 512, 8192)
        if b"OS2BOOT" in first or first[3:6] == b"IBM" and e[4] == 0x07 or b"OS/2" in first:
            return "OS2"
        if b"BOOTMGR" in first or b"B\0O\0O\0T\0M\0G\0R" in first:             # Windows Vista and later
            return ""
        if b"FREELDR" in first.upper():
            return "ReactOS"
        if b"NTLDR" in first or b"N\0T\0L\0D\0R" in first:       # Windows NT to XP
            return "WindowsXP"
        return "DOS" if e[4] != 0x07 else ""
    return ""


def read_disk(path):
    """A single disk image. It says nothing about the machine around it, so that is left to the usual choices."""
    return dict(name=os.path.splitext(os.path.basename(path))[0], ostype="", offset="", acpi=True, processor="", system="other", hardware="current", os="", memory=0, vcpus=0, firmware="", tpm=False, nic="", mac="", nets=0, saved=False, sound="", screen="", uuid="",
                disks=[dict(name=os.path.basename(path), bus="", controller="", at=(0, 0), locked=False, layers=[dict(file=os.path.realpath(path))])])


def runs_now(uuid):
    """Whether VirtualBox has this machine open now. Its programs for a machine have the machine's number on their command line."""
    for f in glob.glob("/proc/[0-9]*/cmdline") if uuid else ():
        try:
            with open(f, "rb") as g:
                words = g.read(4096).lower().split(b"\0")
        except OSError:
            continue
        if b"virtualbox" in words[0] or b"vbox" in words[0]:
            if uuid.encode() in b" ".join(words):
                return True
    return False


def read(path):
    """Everything about the machine in this file, as plain data that also fits into a JSON file:

    path, name, ostype, uuid; system, hardware, os: see system_of(); memory (MiB) and vcpus, 0 when the file does not say; firmware: "bios", "uefi", "secure", "" for unknown; tpm;
    nic and mac: of the first network card; acpi and processor: see old_ways(); offset: "localtime" or "utc", what the hardware clock shows, "" for unknown; catchup: whether the clock may make up for lost ticks at once; sound and screen: the sound card in QEMU's words and the graphics card in VirtualBox's, "" when unknown; disks: [dict(name, bus, full, used, layers)], the one that it starts from first, known: whether its bus is from the file; bare: whether there was only a disk; direct: whether QEMU could use the files themselves;
    notes: [(level, text)], what the person should know. Raises Unreadable, with words for the person."""
    kind = os.path.splitext(path)[1].lower()
    if os.path.isdir(path) or not os.path.exists(path):
        raise Unreadable("This is a folder. Choose the .vbox file in it." if os.path.isdir(path) else "This file is not there.")
    try:
        m = read_vbox(path) if kind == ".vbox" else read_ovf(path) if kind in (".ova", ".box", ".ovf") else read_disk(path)
        m["path"], notes = os.path.realpath(path), []
        if not m["disks"]:
            raise Unreadable("This machine has no hard disk, so there is nothing to start.")
        m["disks"].sort(key=lambda d: (FIRST.index(d["bus"]) if d["bus"] in FIRST else 2, d["at"]))
        home = None if kind == ".vbox" else os.path.dirname(m["path"])
        outside = []
        for d in m["disks"]:
            with image_layers.Disk(d["layers"]) as image:
                d.update(full=image.size, used=image.used())
                for layer in image.layers:
                    if kind in (".vbox", ".ova", ".box", ".ovf") and getattr(layer, "kind", "vdi") == "raw":    # such a file never names a plain one, but a prepared file could
                        raise Unreadable(f"{layer.file} is no disk image of VirtualBox.")
                    outside += [f for f in layer.files if not inside(f, home or os.path.dirname(layer.file))]
                if d is m["disks"][0]:
                    head = image.read(0, 65536)
                    old = guess(image)
                    m["catchup"] = old != "ReactOS"         # VirtualBox calls it Windows XP, too, so only the disk can tell
                    old = "" if m["ostype"] or m["memory"] else old
            d.pop("uuid", None)
            d.pop("disk", None)
            d["at"] = list(d["at"])
    except OSError as e:
        raise Unreadable(f"{e.filename or path} can't be read: {e.strerror or e}.") from None
    if outside and kind in (".ova", ".box", ".ovf"):    # a stranger decides what is in there, and it has no reason to name anything else
        raise Unreadable(f"A disk in this file wants to read {outside[0]}, which does not belong to it. virtual-virtman does not open it.")
    if outside:
        notes.append(("caution", f"A disk of this machine takes its contents from {', '.join(dict.fromkeys(outside))}. They come along into the VM. Go on only if you know why."))
    if not m["firmware"]:
        # A disk with a start program for both kinds of firmware may still have been set up for one of them, and the old kind is VirtualBox's usual one
        starts = discs._starts_disk(head) or set()
        m["firmware"] = "uefi" if "uefi" in starts and "bios" not in starts else "bios"
        if old:
            notes.append(("note", f"This file has no settings beside its disk. By what is on it, this is {dict(OS2='OS/2', DOS='DOS or an early Windows', WindowsXP='Windows XP or 2000', ReactOS='ReactOS', Linux24='MINIX or Plan 9')[old]}, "
                                  "so the VM gets hardware from that time. If that is wrong, choose another kind of computer under Firmware and chipset."))
        elif not m["ostype"] and not m["memory"] and starts:
            notes.append(("note", "This file has no settings beside its disk, so the VM gets today's usual ones. If the system in it is old and does not find its disk, "
                                  "choose “An older one” as the kind of computer under Firmware and chipset."))
        if not starts:
            notes.append(("caution", "No system that can start was found on this disk. It may only have files on it, or it is encrypted."))
    if old:
        m["system"], m["hardware"], _name = system_of(old)
        m.update(old_ways(old), offset="" if old == "Linux24" else "localtime", memory=dict(DOS=64, OS2=256, WindowsXP=1024, ReactOS=1024, Linux24=512)[old], vcpus=1)
    unknown = [d for d in m["disks"] if not d["bus"]]
    foreign = sorted({d["controller"] for d in unknown} - {""})
    m["bare"] = not m["ostype"] and not m["vcpus"] or bool(old)          # only a disk, so that all else is a guess and not "as in VirtualBox"
    for d in m["disks"]:
        d["known"] = bool(d["bus"])
    for d in unknown:
        d["bus"] = "ide" if m["hardware"] != "current" else "sata"
    if foreign:
        notes.append(("caution", f"QEMU has no {' or '.join(foreign)} controller like VirtualBox or VMware, so the disk is connected another way. Linux finds it by itself. "
                                 "If Windows stops with INACCESSIBLE_BOOT_DEVICE, connect the disk to a SATA controller in the old program once, start it there, and take it over again."))
    if m["saved"]:
        notes.append(("caution", "This machine is saved in VirtualBox and not shut down. Its saved state can't come along, so the VM starts as if the power had failed. "
                                 "To avoid that, start it in VirtualBox once more and shut it down."))
    if any(d["locked"] for d in m["disks"]):
        notes.append(("bad", "A disk of this machine is encrypted by VirtualBox. Only VirtualBox can read it, so the VM will not start. Remove the encryption there first."))
    if any(len(d["layers"]) > 1 for d in m["disks"]):
        notes.append(("note", "It has snapshots in VirtualBox. The VM gets the present state in one piece. The snapshots stay in VirtualBox."))
    if m["nets"] > 1:
        notes.append(("note", f"It had {m['nets']} network cards. The VM gets the first one. Others can be added to its hardware afterwards."))
    if m.get("more"):
        notes.append(("note", f"There are {m['more'] + 1} machines in this file. This is the first one, {m['name']}."))
    if m["tpm"]:
        notes.append(("caution", "What its TPM remembers does not come along. Windows then asks for a new PIN. If the disk is encrypted with BitLocker, have the recovery key ready, "
                                 "or turn BitLocker off before."))
    if m["ostype"].startswith("Windows"):
        notes.append(("note", "Windows sees another computer, so it may ask to be activated again."))
    if (m["ostype"] or old).startswith("OS2"):
        # Every report of OS/2 under QEMU that was found is one where QEMU emulated the processor, so it is said how to do that
        notes.append(("note", "The VM gets what OS/2 is known to need: an IDE disk, a Pentium III and no ACPI. Shut it down inside OS/2, because it does not hear the button here. "
                              "If it stops while it starts, open the XML and change type='kvm' to type='qemu' in the first line. That is slower and works like an older computer."))
    if m["ostype"].startswith("MacOS"):
        notes.append(("caution", "macOS needs more than its disk to start in QEMU. This VM will probably not start as it is."))
    m["direct"] = all(len(d["layers"]) == 1 and "at" not in d["layers"][0] for d in m["disks"]) and not outside
    m["notes"] = [list(n) for n in notes]
    return m
