"""Two VMs that have something in common may take turns, but never run at the same time. This finds out what is in common, and who has it now.

THIS IS A FIRM REFUSAL, AND THAT IS ON PURPOSE. Everywhere else virtual-virtman only warns and lets the person decide. Here it does not: the owner of this program lost the boot drive of a computer because two systems wrote to it at once, and decided on December 27, 2026 that there must be no way around this check, for disks
and for every other piece of hardware. The same goes for a real drive that this computer itself is using. So please don't add an "anyway" button, a setting or an
exception for disks marked as shareable. What stays allowed: the same thing in the settings of several VMs, because they take turns, and what nobody writes to,
such as a CD or a common base image.

Why it can't be left to QEMU and libvirt (all of this was tried with QEMU 8.2 and libvirt 10.0):

- An image file: QEMU puts a lock on it and refuses the second VM. But its words name no VM, and the person can't tell a hard disk from a CD.
- A raw image that is marked as shared between VMs: QEMU lets both have it.
- A real drive: libvirt gives each VM a /dev of its own, so each QEMU puts its lock on another device node and none sees the other's. Both VMs start.
- A drive in one VM, and the controller or the USB device that it hangs on in another: these look like different things to both of them.

It is checked in two places. Host.begin() asks libvirt, for every start from this program, and can offer ways on. The hook, see gate(), is run by libvirt itself before every
start, also by virsh, virt-manager and at boot, and can only refuse.

A saved VM, or one that is off and builds on the image, does not run. There the person is warned and decides, see words()."""
import contextlib
import dataclasses
import fcntl
import glob
import json
import os
import re
import stat
import subprocess
import time
import xml.etree.ElementTree as ET

import libvirt

from . import gpu
from .distro import HOST

LOCKED = re.compile(r"Failed to get (?:shared )?\"[\w ]+\" lock\s+Is another process using the image \[(.+?)\]\?", re.S)     # QEMU's words
KINDS = {"cdrom": "CD", "floppy": "floppy disk"}


@dataclasses.dataclass
class Use:
    """One thing of the VM that somebody else has."""
    path: str                                   # the file or drive, or the address of the hardware
    what: str                                   # "hard disk", "CD", "floppy disk", "USB stick", "USB device", "PCI device", or "base image": the one that a hard disk builds on
    how: str                                    # "runs": a VM that is on. "host": this computer itself. "program". These three keep the VM from starting, always.
    #                                             "saved": a VM that will go on where it was. "based": one that is off and builds on it. There the person decides
    uuid: str = ""                              # of the other VM
    name: str = ""
    pids: tuple = ()                            # of the programs, as far as their command lines say it
    ids: tuple = ()                             # (vendor, product) of a USB device, so that the VM can start without it
    drives: dict | None = None                  # for "host": what usb.drives_in() says
    planned: bool = False                       # for "host": behind a PCI device that goes to the VM

    @property
    def firm(self):
        return self.how in ("runs", "host", "program")


def _try(fn, default=None):
    """One VM or image that can't be looked at, or that went away this moment, is no reason to know nothing about the others."""
    try:
        return fn()
    except (libvirt.libvirtError, OSError, ET.ParseError):
        return default


def _text(path):
    """What is in a file of /sys, or "" when it is not there."""
    return _try(lambda: open(path, encoding="ascii", errors="replace").read().strip(), "")          # noqa: SIM115  closed as soon as it was read


def key(path):
    """What stays the same however a file or drive is called: /dev/sda and /dev/disk/by-id/… are one drive. A file that can't be looked at, or one on another
    computer, is known by its path only."""
    try:
        st = os.stat(path)
    except OSError:
        return "path", os.path.realpath(path)
    return ("drive", st.st_rdev) if stat.S_ISBLK(st.st_mode) else ("device", st.st_rdev) if stat.S_ISCHR(st.st_mode) else ("file", st.st_dev, st.st_ino)


def keys(path, local=True):
    """[key()], and after that the keys of everything that this drive is a part of or is made of, see same(): the drive of a partition, the drives below an LVM volume or a RAID,
    the USB device and the controller that they hang on."""
    if not local:                               # a file of the same name here is another one
        return [("path", path)]
    k = key(path)
    return [k, *above(f"/sys/dev/block/{os.major(k[1])}:{os.minor(k[1])}")] if k[0] == "drive" else [k]


def above(place):
    """The keys of everything that a device in /sys hangs on: [key]."""
    out, todo, seen = [], [os.path.realpath(gpu.P(place))], set()
    while todo:
        at = todo.pop()
        if at in seen or not os.path.isdir(at):
            continue
        seen.add(at)
        todo += [os.path.realpath(x) for x in glob.glob(at + "/slaves/*")]     # what an LVM volume, a RAID or an encrypted drive is made of
        while at.startswith(gpu.P("/sys/devices/")):
            name, bus, dev, number = os.path.basename(at), _text(at + "/busnum"), _text(at + "/devnum"), _text(at + "/dev")
            if bus and dev:
                out.append(("usb", int(bus), int(dev)))
            elif gpu.ADDR_RE.match(name):
                out.append(("pci", name))
            elif os.path.exists(at + "/subsystem") and os.path.basename(os.path.realpath(at + "/subsystem")) == "block" and ":" in number:
                out.append(("drive", os.makedev(*map(int, number.split(":")))))
                todo += [os.path.realpath(x) for x in glob.glob(at + "/slaves/*")]
            at = os.path.dirname(at)
    return list(dict.fromkeys(out))


def same(a, b):
    """Whether two results of keys() are one thing, or one is a part of the other: who writes to the drive writes to the partition. Two partitions of one drive have the drive in
    common, but nothing that both write to. PCI devices of one IOMMU group only go to a VM together, so there the group counts."""
    return a[0] in b or b[0] in a or any(k[0] == "group" and k in b for k in a)


def source(el):
    """The path in a <disk>, a <backingStore> or a <mirror>, or "". A volume of a pool is written pool/volume there and is looked up in disks()."""
    src = el.find("source") if el is not None else None
    return (src.get("file") or src.get("dev") or "") if src is not None else ""


def disks(root, conn):
    """[dict(path, what, writes, shared, drive, bases)] of a definition. bases: the images that this one builds on. The VM only reads those."""
    out = []
    for d in root.findall("devices/disk"):
        path, src = source(d), d.find("source")
        if not path and src is not None and src.get("pool"):
            path = _try(lambda src=src: conn.storagePoolLookupByName(src.get("pool")).storageVolLookupByName(src.get("volume")).path(), "") if conn else in_pool(src)
        if not path:                            # an empty drive, or a disk on the network
            continue
        kind, bus = d.get("device", "disk"), d.find("target").get("bus") if d.find("target") is not None else ""
        bases, at = [], d.find("backingStore")
        while at is not None and source(at):    # libvirt writes this down for a VM that runs
            bases.append(source(at))
            at = at.find("backingStore")
        form = d.find("driver").get("type", "raw") if d.find("driver") is not None else "raw"
        out.append(dict(path=path, what=KINDS.get(kind) or ("USB stick" if bus == "usb" else "hard disk"), writes=kind != "cdrom" and d.find("readonly") is None,
                        drive=d.get("type") == "block" or path.startswith("/dev/"), bases=bases or below(conn, path, form)))
        # While libvirt copies a disk to another file, the VM writes to that one, too
        if d.find("mirror") is not None and source(d.find("mirror")):
            out.append(dict(out[-1], path=source(d.find("mirror")), bases=[]))
    return out


def in_pool(src, folders=("/run/libvirt/storage", "/etc/libvirt/storage")):
    """The path of a volume that is named by its pool, for the hook, which must not ask libvirt."""
    for f in folders:
        root = _try(lambda f=f: ET.parse(gpu.P(f"{f}/{src.get('pool')}.xml")).getroot())
        at = root.findtext(".//target/path") if root is not None else ""
        if at:
            return f"{at}/{src.get('volume')}"
    return ""


def below(conn, path, form="qcow2"):
    """The images that this image builds on, the nearest first, as libvirt reads them from the files. It may read what belongs to root. Without a connection, in the hook,
    qemu-img reads them. form: the kind of the image as its VM knows it. It is never guessed, because a VM can write anything to the beginning of a raw disk."""
    out = []
    if conn is None:
        if form in ("raw", "") or path.startswith("/dev/"):
            return out
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            p = subprocess.run(["qemu-img", "info", "-U", "--backing-chain", "-f", form, "--output=json", path], capture_output=True, text=True, timeout=20)
            out = [x["filename"] for x in json.loads(p.stdout or "[]")[1:]]
        return out
    while len(out) < 50:                        # two images that name each other would never end
        vol = _try(lambda path=path: conn.storageVolLookupByPath(path))
        text = _try(vol.XMLDesc) if vol is not None else None
        path = ET.fromstring(text).findtext("backingStore/path") if text else ""
        if not path or path in out:
            break
        out.append(path)
    return out


# -- other hardware ----------------------------------------------------------

def hardware(root, local=True):
    """[dict(path, what, ids, places)] of everything in a definition that only one VM can have, besides disks. places: for each device that this can mean, its keys(). There are several
    when the settings only name a model of USB device, and two of that model are plugged in. None: it isn't plugged in, so nobody has it."""
    out = []
    for h in [*root.findall("devices/hostdev"), *root.findall("devices/interface[@type='hostdev']")]:
        kind = h.get("type") if h.tag == "hostdev" else h.find("source/address").get("type", "pci") if h.find("source/address") is not None else ""
        a = h.find("source/address")
        if kind in ("pci", "hostdev") and a is not None:
            addr = "%04x:%02x:%02x.%x" % tuple(int(a.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function"))
            group = os.path.basename(os.path.realpath(gpu.P(f"/sys/bus/pci/devices/{addr}/iommu_group"))) if local else ""
            out.append(dict(path=addr, what="PCI device", ids=(), places=[[("pci", addr), *([("group", group)] if group.isdigit() else [])]]))
        elif kind == "usb":
            v, p = (e.get("id", "")[2:].lower() if (e := h.find("source/" + t)) is not None else "" for t in ("vendor", "product"))
            at = (int(a.get("bus") or 0), int(a.get("device") or 0)) if a is not None else (0, 0)
            # On another computer nobody can look, so there the model alone decides
            places = usb_places(v, p, *at) if local else [[("usb", *at) if at[1] else ("model", v, p), ("model", v, p)]]
            out.append(dict(path=f"{v}:{p}" if v else "%d-%d" % at, what="USB device", ids=(v, p), places=places))
        elif kind == "mdev" and a is not None:
            out.append(dict(path=a.get("uuid", ""), what="part of a graphics card", ids=(), places=[[("mdev", a.get("uuid", "").lower())]]))
        elif kind == "scsi" and a is not None and h.find("source/adapter") is not None:
            place = f"{h.find('source/adapter').get('name', '')[len('scsi_host'):]}:{a.get('bus', '0')}:{a.get('target', '0')}:{a.get('unit', '0')}"
            found = glob.glob(gpu.P(f"/sys/class/scsi_device/{place}/device/block/*")) if local else []
            out.append(dict(path="SCSI " + place, what="hard disk", ids=(), places=[[("scsi", place), *(k for f in found for k in above(f[len(gpu.ROOT):]))]]))
    # A real serial or parallel port, and this computer's TPM. A port that libvirt makes up, or a file, is no hardware
    for d in [x.find("source") for t in ("serial", "parallel", "console") for x in root.findall(f"devices/{t}[@type='dev']")] + root.findall("devices/tpm/backend[@type='passthrough']/device"):
        if d is not None and d.get("path"):
            what = "TPM" if "tpm" in d.get("path") else "port"
            if d.get("path") not in [x["path"] for x in out]:                   # libvirt writes the first serial port down twice, as a console, too
                out.append(dict(path=d.get("path"), what=what, ids=(), places=[keys(d.get("path"), local)]))
    return out


def usb_places(vendor, product, bus, dev):
    """keys() of every USB device that is plugged in and fits: the address decides, because two devices can be the same model."""
    out = []
    for at in glob.glob(gpu.P("/sys/bus/usb/devices/*")):
        v, p, b, d = (_text(f"{at}/{n}") for n in ("idVendor", "idProduct", "busnum", "devnum"))
        if b and d and ((int(b), int(d)) == (bus, dev) if dev else (v, p) == (vendor, product)):
            out.append(above(at[len(gpu.ROOT):]) or [("usb", int(b), int(d))])
    return out


# -- who has it ----------------------------------------------------------------

def look(h, uuid, root=None):
    """[Use] of what this VM needs at its start, and somebody else has. h: core.Host. root: what it starts with, when that is not its definition. Only looks, and changes nothing."""
    conn, dom = h.open(), h.dom(uuid)
    if dom.isActive():
        return []
    return find(definition(h, uuid) if root is None else root, uuid, conn, [o for d in conn.listAllDomains() if (o := _try(lambda d=d: other(d, uuid, conn, h.local)))], h.local)


def definition(h, uuid):
    """What the VM starts with. One that was saved goes on with the hardware that it had then, whatever its settings say by now."""
    return _try(lambda: ET.fromstring(h.dom(uuid).managedSaveGetXMLDesc(0))) if h.dom(uuid).hasManagedSaveImage(0) else h.xml(uuid)


def find(root, uuid, conn, others, local):
    """look(), for whoever knows the other VMs already. others: [(name, uuid, how, disks, hardware)]. uuid: the VM that is to start, or "" """
    out = []
    for disk in disks(root, conn):
        # Reading what another one writes to goes wrong just as well, so the images below count, too
        for path, what, writes in [(disk["path"], disk["what"], disk["writes"]), *((b, "base image", False) for b in disk["bases"])]:
            found = [u for o in others if (u := clash(path, what, writes, o, local))]
            if not any(u.firm for u in found) and local and (disk["drive"] or is_locked(path, writes)):
                who = [x for x in programs(path) if x[2] or not disk["drive"]]      # a drive that a program reads is not in the way. Its lock is what counts for a file
                if who or not disk["drive"]:
                    found = [Use(path, what, "program", name=" and ".join(x[1] for x in who), pids=tuple(x[0] for x in who))]
            if local and writes and disk["drive"] and not any(u.firm for u in found):
                found += ubuntus(path, what, conn is None)
            out += found
    for x in hardware(root, local):
        out += device_clash(x, others, local)
        if local and not any(u.path == x["path"] and u.firm for u in out):
            out += behind(x, conn is None)
    return out


def device_clash(x, others, local):
    """[Use] for a device that is no disk. The VM can have it as long as one that fits is left."""
    has = [(o, [k for k in x["places"] if any(same(k, t) for t in taken(o, local))]) for o in others if o[2] == "runs"]
    if not x["places"] or any(all(k not in theirs for _o, theirs in has) for k in x["places"]):
        return []
    return [Use(x["path"], x["what"], "runs", o[1], o[0], ids=x["ids"]) for o, theirs in has if theirs]


def taken(o, local):
    """keys() of everything that a running VM has and that a device could be: its hardware, and the drives that it uses as disks. How a device is written in the VM that runs has an
    address, so it means one device only. Without one, all that fit count as taken."""
    return [k for x in o[4] for k in x["places"]] + [keys(d["path"], local) for d in o[3] if d["drive"]]


def other(dom, uuid, conn, local=True):
    """(name, uuid, how, its disks, its hardware) of another VM. how: like Use.how, before it is known whether it has anything to do with this VM at all."""
    from . import core                          # not at the top: core needs this file
    if dom.UUIDString() == uuid or dom.name().startswith(core.OWN_HELPERS):     # the helper of a backup is no VM of the person. is_locked() sees its lock
        return None
    on = bool(dom.isActive())
    how = "runs" if on else "saved" if dom.hasManagedSaveImage(0) else "based"
    text = dom.managedSaveGetXMLDesc(0) if how == "saved" else dom.XMLDesc(0 if on else libvirt.VIR_DOMAIN_XML_INACTIVE)
    root = ET.fromstring(text)
    return dom.name(), dom.UUIDString(), how, disks(root, conn), hardware(root, local) if on else []


def clash(path, what, writes, o, local):
    """The Use when another VM and this file or drive get in each other's way, else None. Two that only read never do. Nor does it matter that a disk is marked as
    shareable: see the top of this file."""
    name, uuid, how, theirs, _hardware = o
    here = keys(path, local)
    if how == "runs" and here[0][0] == "drive" and any(same(here, k) for x in o[4] for k in x["places"]):
        return Use(path, what, how, uuid, name)         # that VM has the whole controller or USB device that this drive hangs on
    for t in theirs:
        direct, base = same(here, keys(t["path"], local)), any(same(here, keys(b, local)) for b in t["bases"])
        if not (direct and (writes or t["writes"]) or base and writes):
            continue
        if how == "based" and not base or how == "saved" and not writes:
            continue                            # off, and with the same disk: they take turns, which is fine. Reading does a saved VM no harm
        return Use(path, what, how, uuid, name)
    return None


# -- this computer itself --------------------------------------------------------

def ubuntus(path, what, hook=False):
    """[Use] when this computer itself uses this drive or a partition on it: something on it is mounted or is swap, directly or in a RAID, an LVM or an encrypted volume.

    A volume that is only open, with nothing in it in use, is another matter: Linux opens the LVM of a system on a drive by itself, for example that of a Proxmox that only runs as a VM.
    Nobody needs it here. But it must be closed before the VM gets the drive, because Linux could still write its own old notes about the volume. That takes root, so the hook does it."""
    from . import usb                           # not at the top: it needs core
    name = os.path.basename(os.path.realpath(path))
    drives = usb.drives_in(gpu.P("/sys/class/block/" + name), gpu.P("/sys/class/block"), "/proc/self/mounts", "/proc/swaps")
    if not (drives["mounted"] or drives["swap"]) and not (hook and claimed(path) and not close_idle(name) and claimed(path)):
        return []
    return [Use(path, what, "host", drives=drives)]


def close_idle(name):
    """Close the volumes on top of this drive and its partitions that nobody uses, the topmost first. The kernel refuses that for every volume that is in use. Nothing in them changes,
    and Linux opens them again when it needs them. Returns None."""
    for part in [name, *(os.path.basename(os.path.dirname(x)) for x in glob.glob(gpu.P(f"/sys/class/block/{name}/*/partition")))]:
        for h in map(os.path.basename, glob.glob(gpu.P(f"/sys/class/block/{part}/holders/*"))):
            close_idle(h)
            mapped = _text(gpu.P(f"/sys/class/block/{h}/dm/name"))
            if mapped or h.startswith("md"):
                code, out = gpu.run(*(["dmsetup", "remove", mapped] if mapped else ["mdadm", "--stop", "/dev/" + h]))
                gpu.log(f"{mapped or h} on {part} is still in use here: {out}" if code else f"Closed {mapped or h} on {part}, which nobody used here, because the drive goes to a VM.")


def claimed(path):
    """Whether the kernel keeps this drive for somebody. It knows every use, also those that no list shows, such as ZFS and the second drive of a Btrfs. Only root may ask."""
    try:
        os.close(os.open(path, os.O_RDONLY | os.O_EXCL | os.O_NONBLOCK))
    except OSError as e:
        return e.errno == 16                    # EBUSY
    return False


def behind(x, hook=False):
    """[Use] for the drives that hang on a PCI or USB device that goes to the VM, when this computer uses them."""
    own, out = [k[0] for k in x["places"] or ()], []
    if len(own) != 1 or own[0][0] not in ("pci", "usb"):        # of two equal USB devices, nobody knows which one libvirt takes
        return out
    for at in glob.glob(gpu.P("/sys/class/block/*")):
        if os.path.exists(at + "/partition") or own[0] not in above(at[len(gpu.ROOT):]) or not os.path.exists(at + "/device"):
            continue
        for u in ubuntus("/dev/" + os.path.basename(at), "hard disk", hook):
            out.append(dataclasses.replace(u, path=x["path"], what=x["what"], ids=x["ids"], planned=own[0][0] == "pci"))
    return out[:1]


def can_unmount(use):
    """Whether this computer could let go of the drive: only folders of the person are on it, nothing that the system needs."""
    return bool(use.how == "host" and use.drives["mounted"] and not use.drives["swap"] and not any(f in KEEP or f.startswith("/boot") for _p, f in use.drives["mounted"]))


KEEP = ("/", "/usr", "/var", "/home")           # what a running system can't do without


def is_locked(path, writes, locks="/proc/locks"):
    """Whether a program has QEMU's lock on this file, so that the start would be refused. Everybody may read that list, but it does not say who it is.

    QEMU locks single bytes, see raw_apply_lock_bytes() in its block/file-posix.c: 100 + n says "I use right n", 200 + n "nobody else may have right n".
    Right 1 is writing. Btrfs shows other numbers here than it gives to stat, so nothing is found there, and the start itself then tells."""
    want = 201 if writes else 101
    try:
        st = os.stat(path)
        at = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
        with open(locks, encoding="ascii") as f:
            for line in f:                      # 1: OFDLCK ADVISORY  READ -1 fe:00:753970 100 101
                p = line.split()
                if at in p and p[1] == "OFDLCK" and int(p[-2]) <= want and (p[-1] == "EOF" or want <= int(p[-1])):
                    return True
    except (OSError, ValueError, IndexError):
        pass
    return False


def programs(path, proc="/proc"):
    """[(process number, name, whether it is a VM)] of the programs that have this file or drive. As root it finds every one by its open files. Without root it can only go by the
    command lines, where QEMU and qemu-img name their images. The VMs that libvirt knows were looked at before, so a VM here is one that nobody has in a list."""
    from . import core
    here, out = keys(path), []
    for pid in sorted((p for p in os.listdir(proc) if p.isdigit() and int(p) != os.getpid()), key=int):
        try:
            with open(f"{proc}/{pid}/cmdline", encoding="utf-8", errors="replace") as f:
                args = f.read().split("\0")
        except OSError:                         # it ended this moment
            continue
        tool = os.path.basename(args[0])
        opened = any((k := _try(lambda fd=fd: key(f"{proc}/{pid}/fd/{fd}"))) and k[0] != "path" and k == here[0] for fd in _try(lambda: os.listdir(f"{proc}/{pid}/fd"), []))
        # "filename":"/a.img" as libvirt writes it, file=/a.img as people do, and the plain path of qemu-img
        images = [f for a in args[1:] for f in ([a] if a.startswith("/") else re.findall(r'"filename":"(/[^"]+)"|(?:file|filename)=(/[^,]+)', a))] if tool.startswith("qemu") else []
        named = any(same(here, keys(f)) for f in dict.fromkeys(f if isinstance(f, str) else f[0] or f[1] for f in images))
        if opened or named:
            vm = re.sub(r"^guest=|,.*", "", args[args.index("-name") + 1]) if "-name" in args[:-1] else ""
            out.append((int(pid), f"a backup that virtual-virtman makes (process {pid})" if vm.startswith(core.OWN_HELPERS) else f"the VM {vm} (process {pid})" if vm else f"{tool or 'a program'} (process {pid})",
                        tool.startswith("qemu-system") and not vm.startswith("guestfs-")))
    return out


def refused(error):
    """The path in QEMU's message that a disk is in use, or "" for every other error."""
    m = LOCKED.search(str(error))
    return m[1] if m else ""


def plain(uses, me):
    """What is in the way, a sentence for each: [str]. me: the name of the VM that is to start. What keeps it from starting comes first. VMs that are off or saved and have the same thing share
    a sentence, because dozens of them can build on one image."""
    out, devs = [], gpu.scan() if any(u.what == "PCI device" for u in uses) else {}
    alike = {}                      # {(how, path): [name]}
    for u in uses:
        if not u.firm and u.name not in alike.setdefault((u.how, u.path), []):
            alike[u.how, u.path].append(u.name)
    for u in sorted(uses, key=lambda u: not u.firm):
        names = alike.get((u.how, u.path), [u.name])
        who, many = " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names), len(names) > 1
        file = os.path.basename(u.path) if u.path.startswith("/") and not u.path.startswith("/dev/") else u.path
        if u.what == "PCI device" and u.path in devs:
            file = devs[u.path].name
        its = f"{me}'s {u.what}, {file}" if u.what != "base image" else f"{file}, the image that {me}'s hard disk builds on"
        folders = [f for _p, f in u.drives["mounted"]] if u.drives else []
        out.append({"runs": f"{u.name} is running and has {its}.",
                    "saved": f"{who} {'are saved, and will go on where they were. They use' if many else 'is saved, and will go on where it was. It uses'} {its}, too.",
                    "based": f"{who} {'are off, and their disks build' if many else 'is off, and its disk builds'} on {its}.",
                    "host": f"{HOST} itself is using {its}" + (f", as {' and '.join(folders)}." if folders else ", as swap." if u.drives and u.drives["swap"] else ", as a part of a combined, encrypted or other special volume."),
                    "program": f"{u.name[:1].upper() + u.name[1:] if u.name else 'A program that is not in the list of running VMs'} {'use' if len(u.pids) > 1 else 'uses'} {its}."}[u.how])
    return list(dict.fromkeys(out))


NEVER = "Two systems that have the same disk or hardware at the same time can destroy everything on it, so virtual-virtman never lets them run together."


def words(me, uses):
    """(question, explanation). uses: what look() found, never empty. What keeps the VM from starting comes before what the person may decide."""
    firm = [u for u in uses if u.firm]
    text = "\n".join(plain(firm or uses, me)) + "\n\n"
    names = " and ".join(dict.fromkeys(u.name for u in uses if u.how == "runs"))
    if any(u.how == "host" for u in firm):
        return f"{me} can't start while {HOST} uses its drive", text + "If both wrote to it, that would destroy the files on it, so virtual-virtman never lets that happen."
    if names:
        return f"Shut down {names} and start {me}?", text + f"{NEVER} They can take turns. Save your work in {names} first. {me} starts as soon as it is off."
    if firm:
        return (f"{me}'s {uses[0].what if uses[0].what != 'base image' else 'hard disk'} is in use", text + f"{me} can't start while that is so. It can be a VM that is left over from an "
                "earlier run or that another program started, or a tool that copies or reads the disk." + ("" if any(u.pids for u in uses) else " Finding out which one needs your password."))
    saved = [u for u in uses if u.how == "saved"]
    names = list(dict.fromkeys(u.name for u in saved or uses))
    many = len(names) > 1           # their names are in the first lines. Here they would make the question hard to read
    who = f"{len(names)} VMs" if many else names[0]
    if saved:
        return f"Start {me} although {who} {'are' if many else 'is'} saved?", text + (
            f"A saved VM remembers what was on the disk. If {me} changes it, {'those VMs go' if many else f'{who} goes'} on with a wrong picture of it, and that can destroy files on it.\n\n"
            f"To be safe, start {'each of them' if many else who} and shut it down normally first, or discard {'their saved states' if many else 'its saved state'}.")
    return f"Start {me} although {who} {'build' if many else 'builds'} on its disk?", text + (
        f"{'Their disks hold' if many else f'The disk of {who} holds'} only what is different from that image. As soon as {me} writes to the image, the two no longer fit together, and "
        f"{'those VMs' if many else who} may lose {'their' if many else 'its'} files or not start any more.")


# -- the hook: every start, whoever asks for it -------------------------------------

CLAIMS = "/run/virtmenu-starts"              # a folder of its own, because everything in gpu.RUN_DIR is about hardware that was handed over


def gate(root):
    """Before libvirt starts a VM: raise GpuError when it has something in common with one that runs, or with this computer. Runs as root, in libvirt's hook, so this also stops virsh,
    virt-manager, the start with the computer, and restoring. A hook must not ask libvirt, which waits for it. So it reads what libvirt keeps about its running VMs in /run.

    A VM that is starting right now is in no list yet. So each one leaves a note with what it needs before it goes on, and only one at a time gets past the lock."""
    from . import core
    me, uuid = root.findtext("title") or root.findtext("name", ""), root.findtext("uuid", "")
    if root.findtext("name", "").startswith(core.OWN_HELPERS):          # a backup, which only reads
        return
    with one_at_a_time():
        plans = gpu.load_plans().get(uuid) or {}
        # Behind a card or controller that virtual-virtman hands over, close_disks() unmounts what the person uses, and refuses where it can't
        try:
            uses = [u for u in find(root, uuid, None, running(uuid), True) if u.firm and not (u.planned and u.path in plans.get("devices", ()) and can_unmount(u))]
        except OSError as e:                    # only the look at a real drive ends like this. Not knowing is no reason to risk what is on it
            raise gpu.GpuError(f"{me} has a real drive, and virtual-virtman could not find out whether something else uses it: {e}. Two users at once would destroy the files on it, so the VM does not start. "
                               "Try again, and restart the computer if that doesn't help.") from e
        if uses:
            raise gpu.GpuError(" ".join([*plain(uses, me), NEVER if any(u.how == "runs" for u in uses) else "Both together would destroy the files on it, so the VM does not start."]))
        slim = ET.fromstring(ET.tostring(root))
        for tag in ("graphics", "secret"):      # no passwords in a note
            for el in slim.findall(f"devices/{tag}"):
                slim.find("devices").remove(el)
        note = {"pid": os.getpid(), "xml": ET.tostring(slim, encoding="unicode")}
        try:
            with open(gpu.P(f"{CLAIMS}/{uuid}.json"), "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as f:
                json.dump(note, f)
        except OSError as e:
            gpu.log(f"No note about the start of {me}: {e}")


@contextlib.contextmanager
def one_at_a_time():
    """Hold the lock of gate(). A folder or lock that can't be made, for example because /run is full, keeps no healthy VM from starting: the check goes on without it. Then only two VMs that
    start in the same moment could miss each other, and QEMU has a lock of its own on their images."""
    with contextlib.ExitStack() as held:
        try:
            os.makedirs(gpu.P(CLAIMS), mode=0o700, exist_ok=True)
            lock = held.enter_context(open(gpu.P(CLAIMS + "/lock"), "w", encoding="ascii"))
            fcntl.flock(lock, fcntl.LOCK_EX)
        except OSError as e:
            gpu.log(f"The check for shared disks goes on without its lock: {e}")
        yield


def passed(uuid, off=False):
    """The hook of this VM is done, and QEMU comes next. off: it did not start, or it has stopped."""
    with contextlib.suppress(OSError):
        (os.unlink if off else os.utime)(gpu.P(f"{CLAIMS}/{uuid}.json"))


def running(but, now=None):
    """[(name, uuid, "runs", disks, hardware)] of all VMs that run or are starting, for gate(). but: the uuid of the one that wants to start."""
    from . import core
    alive, roots = {u for _pid, u, _n, _c in gpu.qemu_processes() if u}, {}
    for path in glob.glob(gpu.P(CLAIMS + "/*.json")):
        with contextlib.suppress(OSError, ValueError, ET.ParseError):
            with open(path, encoding="utf-8") as f:
                note = json.load(f)
            uuid = os.path.basename(path)[:-len(".json")]
            # Its hook still works, or has just ended and QEMU comes in a moment, or QEMU is there. Any other note was left by a computer that crashed
            if uuid in alive or os.path.exists(f"/proc/{note['pid']}") or (now or time.time()) - os.stat(path).st_mtime < 30:
                roots[uuid] = ET.fromstring(note["xml"])
    for path in glob.glob(gpu.P("/run/libvirt/qemu/*.xml")):    # newer than the note, because hardware can come and go while a VM runs
        with contextlib.suppress(OSError, ET.ParseError):
            root = ET.parse(path).getroot()
            dom = root if root.tag == "domain" else root.find("domain")
            if dom is not None and dom.findtext("uuid", "") in alive:
                roots[dom.findtext("uuid", "")] = dom
    return [(r.findtext("title") or r.findtext("name", ""), u, "runs", disks(r, None), hardware(r)) for u, r in roots.items()
            if u != but and not r.findtext("name", "").startswith(core.OWN_HELPERS)]


def copy(h, uuid, path, name):
    """Give a VM a disk of its own: a full copy of the image, which its definition then uses. Returns the path of the copy.

    libvirt makes the copy, because the images belong to root. An image that builds on another one becomes a whole one. The definition changes last, so
    after a failure everything is as it was."""
    vol = h.volume_for(path)
    pool, root = vol.storagePoolLookupByVolume(), ET.fromstring(vol.XMLDesc(0))
    new = ET.Element("volume")
    ET.SubElement(new, "name").text = name
    ET.SubElement(new, "capacity").text = root.findtext("capacity")
    ET.SubElement(new, "allocation").text = "0"
    ET.SubElement(ET.SubElement(new, "target"), "format", type=root.find("target/format").get("type"))
    made = pool.createXMLFrom(ET.tostring(new, encoding="unicode"), vol, 0)
    try:
        x = h.xml(uuid)
        for d in x.findall("devices/disk"):
            if d.get("device", "disk") == "disk" and key(source(d) or "/") == key(path):
                for old in d.findall("backingStore") + d.findall("source"):
                    d.remove(old)
                d.set("type", "file")
                ET.SubElement(d, "source", file=made.path())
        for mac in same_cards(h, uuid, x):      # libvirt gives a card without an address a new one
            mac[0].remove(mac[1])
        h.define(x)
        if h.dom(uuid).hasManagedSaveImage(0):  # it would go on with the old disk, whatever the settings say. The person agreed, see ask_copy()
            h.dom(uuid).managedSaveRemove(0)
    except BaseException:
        _try(lambda: made.delete(0))
        raise
    return made.path()


def same_cards(h, uuid, root):
    """[(network card, its <mac>)] of this definition that another VM has with the same address. Together in one network, neither would work well."""
    theirs = {m.get("address") for d in h.open().listAllDomains() if d.UUIDString() != uuid
              for m in ET.fromstring(_try(lambda d=d: d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE), "<x/>")).iterfind("devices/interface/mac")}
    return [(i, i.find("mac")) for i in root.findall("devices/interface") if i.find("mac") is not None and i.find("mac").get("address") in theirs]


def copy_facts(h, uuid, path):
    """What the person should know before the copy: dict(name, needs, free, snapshots), sizes in bytes. None when libvirt can't copy it, such as a real drive."""
    vol = _try(lambda: h.volume_for(path))
    pool = _try(vol.storagePoolLookupByVolume) if vol is not None else None
    if pool is None or path.startswith("/dev/"):
        return None
    stem, end = os.path.splitext(h.dom(uuid).name() + (os.path.splitext(path)[1] or ".img"))
    have = {v.name() for v in pool.listAllVolumes()} | {os.path.basename(path)}
    name = next(n for n in (f"{stem}{i}{end}" for i in ("", *(f"-{x}" for x in range(1, 9999)))) if n not in have)
    needs = vol.info()[2] + sum(b.info()[2] for p in below(h.open(), path) if (b := _try(lambda p=p: h.open().storageVolLookupByPath(p))) is not None)
    return dict(name=name, needs=needs, free=pool.info()[3], snapshots=h.dom(uuid).snapshotNum(0), saved=bool(h.dom(uuid).hasManagedSaveImage(0)))


def sharers(h, uuid, path):
    """{uuid: name} of the other VMs that use this file or drive, or build on it, whether they are on or off."""
    conn, here, out = h.open(), keys(path, h.local), {}
    for d in conn.listAllDomains():
        o = _try(lambda d=d: other(d, uuid, conn, h.local))
        if o and any(same(here, keys(p, h.local)) for t in o[3] for p in (t["path"], *t["bases"])):
            out[o[1]] = o[0]
    return out


def shared_words(_path=""):
    """What it means that two VMs have one disk."""
    return "They take turns: virtual-virtman never lets both run at the same time. What one changes on the disk, the other one finds there at its next start."


def list_users(path):
    """For virtmenu-gpu disk-users, which runs as root and so sees the open files of every program."""
    if not os.path.isabs(path) or not os.path.exists(path):
        raise gpu.GpuError(f"{path} is not there.")
    return "\n".join(f"{name[:1].upper() + name[1:]}" for _pid, name, _vm in programs(path)) or "Nothing has it open now."
