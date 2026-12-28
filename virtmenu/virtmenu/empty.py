"""Whether anything was ever written to the start of a VM's disk. Without that no system is installed, and nothing can be put into it.

It takes a moment only and works while the VM runs, because only a few bytes of the image file are read. libguestfs would start a small VM of
its own for this. Runs as root, because the images belong to root. libvirt could read them for us, but only those of type raw."""
import struct
import xml.etree.ElementTree as ET

START = 1 << 16         # a partition table, a file system and an encrypted disk all begin within the first 64 KB


def blank(kind, read):
    """Is the start of this disk blank? kind: "raw" or "qcow2", read(at, size): bytes of the image file. False also when that is not certain, so
    that nobody is told that a disk is empty when it is not."""
    if kind == "raw":
        return not any(read(0, START))
    if kind != "qcow2":
        return False
    # A qcow2 file says in two steps, "L1" and "L2", where the first piece of the disk is kept. No place means that it was never written.
    # The numbers are from QEMU's docs/interop/qcow2.txt.
    head = read(0, 104)
    magic, version, backing, _size, bits = struct.unpack_from(">4sIQII", head)
    crypt, _l1_size, l1_at = struct.unpack_from(">IIQ", head, 32)
    other = struct.unpack_from(">Q", head, 72)[0] if version >= 3 else 0
    if magic != b"QFI\xfb" or backing or crypt or other & 4:            # a snapshot's base, encryption, or the data in another file
        return False
    place = (1 << 56) - (1 << 9)
    l2_at = struct.unpack(">Q", read(l1_at, 8))[0] & place
    if not l2_at:
        return True
    entry = struct.unpack(">Q", read(l2_at, 8))[0]
    if entry >> 62 & 1:                         # compressed, so there is something
        return False
    if entry & 1 and not other & 16 or not entry & place:
        return True
    return not any(read(entry & place, min(START, 1 << bits)))


def reader(path):
    """A function that gives bytes of this file. It is opened anew each time, for reading only."""
    def read(at, size):
        with open(path, "rb") as f:
            f.seek(at)
            return f.read(size)
    return read


def no_system(xml, storage=False):
    """True when all disks of the VM are blank. xml: its definition. storage: it has a real drive or controller of its own, where a system can be as well."""
    found = 0
    for disk in ET.fromstring(xml).findall("devices/disk"):
        source, driver = disk.find("source"), disk.find("driver")
        if disk.get("device", "disk") != "disk" or disk.find("target").get("bus") == "usb":
            continue
        path = (source.get("file") or source.get("dev")) if source is not None else None
        if not path:                            # in a storage pool or on the network: not looked at
            return False
        try:
            if not blank(driver.get("type", "raw") if driver is not None else "raw", reader(path)):
                return False
        except (OSError, struct.error):         # it can't be read, or is no such image
            return False
        found += 1
    return bool(found) and not storage
