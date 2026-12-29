"""The hard drives of this computer and their partitions, under every name that Linux has for them, so that a VM can get one instead of a disk image.

Linux knows one drive under several names, and the person picks which kind is written into the VM:

- sda: the order in which Linux found the drives. After a restart, or with one more drive plugged in, it can be another drive.
- UUID and label: these belong to a file system and not to a drive. So mostly partitions have them, and they change when the partition is formatted.
- by-id: maker, model and serial number. It stays the same whatever happens to the drive, so it is what the list starts with.

What the list shows is exactly what is saved. The names are read from /dev/disk, because a name that has no link there would not work in a VM's settings either.

This file only finds things out, and write() puts an image on a drive. The list on the page is in pick_drive.py. Whether a VM may start with a drive is decided
in disk_use.py, for every start, whatever was chosen here."""
import dataclasses
import json
import os
import re
import subprocess

from . import core, debug, disk_use, gpu, usb
from .distro import HOST

BY = {"uuid": "/dev/disk/by-uuid", "label": "/dev/disk/by-label", "id": "/dev/disk/by-id"}      # where the links of each kind are. "dev" is /dev itself
KINDS = [("dev", "sda"), ("uuid", "UUID"), ("label", "by-label"), ("id", "by-id")]              # the buttons above the list, in this order
COLUMNS = "NAME,PATH,TYPE,SIZE,MODEL,TRAN,FSTYPE,LABEL,PARTLABEL,PARTTYPENAME,PTTYPE"
BUSES = {"nvme": "NVMe", "sata": "SATA", "ata": "ATA", "usb": "USB", "sas": "SAS", "mmc": "memory card", "virtio": "VirtIO"}
NO_DRIVES = re.compile(r"(loop|ram|zram|nbd|sr|fd|dm-|md)\d")       # to the kernel these are drives, too, but nobody can hold them in the hand


@dataclasses.dataclass
class Place:
    """A whole drive or one partition."""
    path: str                                   # /dev/sda or /dev/sda1
    size: int                                   # bytes
    drive: str                                  # the drive in words, such as "Samsung SSD 870 EVO". The partitions have it, too
    bus: str = ""                               # how it is connected, in words
    whole: bool = True
    holds: str = ""                             # what is on it, in words. Empty when nothing is known to be there
    parts: list = dataclasses.field(default_factory=list)           # of a whole drive: its partitions
    names: dict = dataclasses.field(default_factory=dict)           # {"uuid" | "label" | "id": path of the link}
    use: dict = dataclasses.field(default_factory=lambda: dict(names=[], mounted=[], deep=False, swap=False))      # what usb.drives_in() says

    @property
    def short(self):
        """sda or sda1"""
        return os.path.basename(self.path)

    @property
    def used(self):
        """Whether this computer itself uses it now. disk_use.py then refuses every start of a VM that has it."""
        return bool(self.use["mounted"] or self.use["swap"])

    @property
    def used_as(self):
        """What for, in words, or "". """
        folders = list(dict.fromkeys(f for _part, f in self.use["mounted"]))
        # A drive with many small mounts, such as those of Btrfs or snap, would fill the page. The first ones say enough
        text = ", ".join(folders[:3]) + (f" and {len(folders) - 3} more" if len(folders) > 3 else "")
        return text or ("swap space" if self.use["swap"] else "")


# -- finding them --------------------------------------------------------------

def read():
    """What lsblk knows. It asks udev, so that it can tell what is on a drive without administrator rights."""
    return json.loads(core.tool(["lsblk", "--json", "--bytes", "-o", COLUMNS], timeout=20))["blockdevices"]


def links(by=None):
    """{name in /dev: {"uuid" | "label" | "id": the link to it}}"""
    out = {}
    for kind, folder in (by or BY).items():
        for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
            out.setdefault(os.path.basename(os.path.realpath(f"{folder}/{name}")), {}).setdefault(kind, []).append(f"{folder}/{name}")
    return {dev: {kind: min(found, key=plainest) for kind, found in kinds.items()} for dev, kinds in out.items()}


def plainest(link):
    """For sorting: a drive has several links in by-id. One with maker and serial number says more to a person than a bare number does."""
    name = os.path.basename(link)
    return bool(re.match(r"wwn-|nvme-(eui|nvme|uuid)\.|scsi-[0-9]|lvm-pv-uuid-|md-|dm-", name)), len(name), name


def find(rows=None, named=None, used=None):
    """[Place] of every drive of this computer, each one followed by its partitions. The arguments are for the tests: read(), links(), and what tells the use of a device."""
    rows, named = read() if rows is None else rows, links() if named is None else named
    used = used or (lambda name: usb.drives_in("/sys/class/block/" + name))
    out = []
    for r in rows:
        # An empty card reader is a drive without a size
        if r["type"] != "disk" or not int(r["size"] or 0) or NO_DRIVES.match(r["name"]):
            continue
        words = dict(drive=(r["model"] or "").strip() or "Drive without a name", bus=BUSES.get(r["tran"], (r["tran"] or "").upper()))
        # The kernel names the partitions after the drive, so everything about them is found the same way
        place = lambda x, words=words: Place(x["path"], int(x["size"] or 0), names=named.get(os.path.basename(x["path"]), {}), holds=contents(x), use=used(os.path.basename(x["path"])), **words)
        whole = place(r)
        whole.parts = [dataclasses.replace(place(c), whole=False) for c in r.get("children") or () if c["type"] == "part"]
        out += [whole, *whole.parts]
    return out


def contents(r):
    """What is on a drive or partition, in a few words: its own name first, then the kind of file system or the purpose."""
    name = r["label"] or r["partlabel"] or ""
    kind = {"crypto_LUKS": "encrypted", "LVM2_member": "part of an LVM volume", "linux_raid_member": "part of a RAID", "zfs_member": "part of a ZFS pool", "ntfs": "NTFS",
            "BitLocker": "encrypted with BitLocker", "vfat": "FAT", "exfat": "exFAT"}.get(r["fstype"], r["fstype"] or (r["parttypename"] or "" if not r["pttype"] else ""))
    return ", ".join(dict.fromkeys(filter(None, (name, kind))))


def at(places, path):
    """The Place that a path means, under whatever name, or None. A link that leads nowhere means nothing."""
    if not path:
        return None
    real = os.path.realpath(path)
    return next((p for p in places if path == p.path or path in p.names.values() or real == p.path), None)


def kind_of(path):
    """Which of KINDS a path is written in."""
    return next((k for k, folder in BY.items() if path.startswith(folder + "/")), "dev" if path.startswith("/dev/") and not path.startswith("/dev/disk/") else "id")


def name_in(place, kind):
    """The path that is saved for a place when the list shows this kind of name. One that has no such name goes by its by-id, and without that by its /dev name."""
    return place.path if kind == "dev" else place.names.get(kind) or place.names.get("id") or place.path


def is_drive(path):
    """Whether this path is a real drive and no file."""
    return path.startswith("/dev/")


# -- in words ------------------------------------------------------------------

def plain(link):
    """The name in a link as the person wrote it. udev writes a blank as \\x20."""
    raw = re.sub(rb"\\x([0-9a-fA-F]{2})", lambda m: bytes([int(m[1], 16)]), os.path.basename(link).encode())
    return raw.decode("utf-8", "replace")


def title(place, kind):
    """The first line for a place in the list: its name of this kind."""
    if kind == "dev":
        return place.short
    if kind in place.names:
        return ("UUID=" if kind == "uuid" else "") + plain(place.names[kind])
    return f"{place.short} has no " + {"uuid": "UUID", "label": "label", "id": "by-id name"}[kind]


def facts(place):
    """The second line, the same under every kind of name, so that a drive is recognized whatever the first line says."""
    what = ["whole drive", place.drive, place.bus] if place.whole else ["partition", place.holds or "nothing known on it"]
    if place.whole and not place.parts:
        what.append(place.holds or "no partitions")
    return ", ".join(filter(None, [place.short, *what, core.human(place.size)])) + (f". {HOST} uses it: {place.used_as}" if place.used else "")


def inside(place):
    """What would be lost if a VM wrote over all of this, in words, or "". """
    if place.whole and place.parts:
        return ", ".join(p.short + (f" ({p.holds})" if p.holds else "") for p in place.parts)
    return place.holds


def warnings(place, kind):
    """[(style, text)] about the chosen place. They only show for the one that is chosen, or nobody would read them."""
    out, has = [], inside(place)
    if place.used:
        out.append(("bad", f"{HOST} itself uses this {'drive' if place.whole else 'partition'} now, as {place.used_as}. The VM can have it in its settings, but can't start as long as that is so, "
                    "because two systems that write to one drive destroy what is on it."))
    if place.whole:
        out.append(("caution", "The VM gets the whole drive" + (f" with everything on it: {has}" if has else "") + ". Installing a system there erases all of it."))
    else:
        out.append(("caution", f"The VM gets only this partition, and sees it as a whole drive. Installing a system there erases what is on it{f': {has}' if has else ''}. "
                    "A system that is installed in it already usually doesn't start in the VM, because that needs the whole drive."))
    if name_in(place, kind) == place.path:
        out.append(("caution", f"{place.short} only says in which order {HOST} found the drives. After a restart it can be another drive, and the VM would then write to that one. "
                    + ("by-id always means this one." if "id" in place.names else "This one has no by-id name that would be safer.")))
    elif kind in ("uuid", "label"):
        word = {"uuid": "UUID", "label": "label"}[kind]
        out.append(("caution", f"The {word} belongs to the file system. When the VM formats {'the drive' if place.whole else 'the partition'}, for example while a system is installed, the {word} is "
                    "gone, and the VM can't start until you choose the drive again. by-id stays the same.") if kind in place.names else
                   ("dim-label", f"{'A drive with partitions has no ' + word + ' of its own' if place.whole and place.parts else 'It has no ' + word}, so its by-id name is saved: "
                    f"{os.path.basename(place.names['id'])}."))
    return out


# -- writing to one --------------------------------------------------------------

def refuse_used(path, others=(), hook=True):
    """Raises HostError when this computer or a VM that runs has the drive, by the same rules as for a start: see the top of disk_use.py. others: disk_use.other() of the VMs."""
    uses = disk_use.ubuntus(path, "hard disk", hook) + [u for o in others if (u := disk_use.clash(path, "hard disk", True, o, True)) and u.firm]
    if uses:
        raise core.HostError(" ".join(disk_use.plain(uses, "The new VM")) + " So nothing was written to it.")


def mark(path, by=None, sys="/sys/class/block", boot="/proc/sys/kernel/random/boot_id"):
    """What tells later whether a path still means the same physical drive. The person approves that one drive is erased, but the build can wait for hours
    or go on after a restart, and /dev/sda can be another drive by then.

    The by-id name has the serial number, so it is enough. A drive without one is known only until it is unplugged or this computer restarts: the kernel
    counts every drive that it finds (diskseq), and starts anew with each boot."""
    name = os.path.basename(os.path.realpath(path))
    link = links(by).get(name, {}).get("id", "")
    seq = ""
    for folder in ("", "/.."):                  # a partition has no number of its own, but its drive has
        seq = seq or gpu.read(f"{os.path.realpath(f'{sys}/{name}')}{folder}/diskseq").strip()
    return dict(id=link, name=name, seq=seq, boot=gpu.read(boot).strip())


def same_drive(path, approved, **places):
    """Whether path still means the drive that mark() saw. When that can't be told, the answer is no: what is erased can't be brought back."""
    if not approved or not os.path.exists(path):
        return False
    if approved["id"]:
        return os.path.realpath(approved["id"]) == os.path.realpath(path)
    now = mark(path, **places)
    return bool(now["seq"] and now["boot"]) and all(now[k] == approved[k] for k in ("name", "seq", "boot"))


def refuse_other(path, approved):
    """Raises HostError when the path is not the drive any more that the person approved."""
    if not same_drive(path, approved):
        raise core.HostError(f"{path} may be another drive now than the one you chose, because {HOST} was restarted or a drive was plugged in or out. Nothing was written to it. "
                             "Delete this unfinished VM and create it again, best with the by-id name of the drive.")


def lasting(place, path):
    """The name to save when everything on the drive is about to be erased. A UUID or label is erased, too, and the VM would then look for a drive that is gone."""
    return path if kind_of(path) not in ("uuid", "label") else place.names.get("id") or place.path


def write(image, path, conn, approved):
    """Put a system's image on a drive, in place of everything that is there. Runs as root, in the part of a build that the person approved, see builder.serve().
    approved: the mark() of the drive that the question named."""
    if not is_drive(path) or disk_use.key(path)[0] != "drive":
        raise gpu.GpuError(f"{path} is not a drive of this computer, or it was unplugged. Nothing was written.")
    refuse_other(path, approved)
    # Looked at again here, right before the writing: between the approval and now, somebody may have mounted it
    refuse_used(path, [o for d in conn.listAllDomains() if (o := disk_use._try(lambda d=d: disk_use.other(d, "", conn)))])
    if disk_use.claimed(path):
        raise core.HostError(f"{HOST} is using {path} for something, for example for ZFS or a RAID. Nothing was written to it.")
    needs = json.loads(core.tool(["qemu-img", "info", "-f", "qcow2", "--output=json", image]))["virtual-size"]
    with open(path, "rb") as f:
        room = f.seek(0, os.SEEK_END)
    if room < needs:
        raise core.HostError(f"{path} has {core.human(room)}, and the system needs {core.human(needs)}. Nothing was written.")
    debug.log.info("Writing %s to %s (%s)", image, path, os.path.realpath(path))
    # -n: the target is there already. The places that are empty in the image are cleared, too, so nothing of an old system is found there later
    p = subprocess.run(["qemu-img", "convert", "-n", "-f", "qcow2", "-O", "raw", image, path], capture_output=True, text=True)
    if p.returncode:
        raise core.HostError(f"The system could not be written to {path}: {p.stderr.strip()}")
