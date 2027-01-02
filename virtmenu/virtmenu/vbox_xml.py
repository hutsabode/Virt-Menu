"""Turns a machine of VirtualBox into virt XML, the definition that libvirt keeps of a VM, as a file of its own. No VM is made.

The page for taking a machine over asks the person about every part. A file has nobody to ask, so answers() fills in what that page would suggest: what the machine had in VirtualBox, and the
usual choice where its file says nothing. The XML then comes from the same Host.preview() as that of a new VM, so that both ways lead to the same machine."""
import os
import uuid
import xml.etree.ElementTree as ET

from . import assistant as ai
from . import convert, image_layers, possible, virtualbox
from .core import HostError

COPY, ITSELF = "copy", "itself"                 # what the XML names as its disks: copies that are made beside it, or the files of VirtualBox


def os_name(m, known):
    """The name that libosinfo has for the system of this machine, "" when it has none. OS/2 counts as an old system, and is no MS-DOS."""
    return m["os"] if m["os"] in known else ai.os_name(m["system"], known) if m["system"] in ai.SYSTEMS and m["system"] not in ai.OLD else ""


def answers(m, name, cfg, facts, networks, known):
    """The settings for Host.preview(). m: from virtualbox.read(). name: of the VM. facts, networks: as for possible.choices(). known: the systems that libosinfo knows."""
    era, first = m["hardware"], m["disks"][0]
    system = m["system"] if m["system"] in ai.SYSTEMS else "other"
    asked = dict(system=system, title="a system" if system == "other" else "", source="disc", hardware=era, cards=[], size=0, memory=0, vcpus=0)
    best = {key: next((r[0] for r in rows if r[3]), rows[0][0] if rows else "") for key, _title, rows, _unit in possible.choices(asked, facts, networks)}
    bus = first["bus"] if first["known"] else "ide" if era != "current" else "sata"
    return dict(name=name, memory=m["memory"] or best["memory"], vcpus=m["vcpus"] or best["vcpus"], network=best.get("network") or "none", os=os_name(m, known), hardware=era,
                firmware=m["firmware"] if era == "current" else "bios", machine="pc" if era != "current" or bus == "ide" else "q35", tpm=m["tpm"] and era == "current", bus=bus,
                method="vbox", source=m["path"], machine_of=m, take=COPY, pool="", disk="new", format="qcow2", virt="auto", cpu=cfg["cpu"], graphics=cfg["screens"], uuid=str(uuid.uuid4()))


def point_at(root, files):
    """Let the disks of this definition be these files: [(path, format)], in the order of the machine's disks. Whatever preview() put there is replaced, also a volume of a storage pool."""
    disks = [d for d in root.findall("devices/disk") if d.get("device", "disk") == "disk"]
    if len(disks) != len(files):
        raise HostError(f"The definition has {len(disks)} disks, but the machine has {len(files)}.")        # never write a file that leaves one out
    for d, (path, form) in zip(disks, files):
        d.set("type", "file")
        for old in d.findall("source"):
            d.remove(old)
        d.insert(0, ET.Element("source", file=path))
        driver = d.find("driver")
        if driver is None:
            driver = ET.Element("driver", name="qemu")
            d.insert(0, driver)
        driver.set("type", form)


def plain_bios(root):
    """Take everything about UEFI out of the definition. Older versions of virt-install read "uefi=off" as a wish for UEFI, and a system that was installed for BIOS does not start with that."""
    osel = root.find("os")
    if osel is not None:
        osel.attrib.pop("firmware", None)
        for tag in ("firmware", "loader", "nvram"):
            for e in osel.findall(tag):
                osel.remove(e)


def write(h, path, take, name, make, folder="", pool="", check=True, told=lambda what, percent: None, stopped=lambda: False):
    """Write the machine at path as virt XML into a folder or storage pool. take: see COPY. name: of the new file. make(m): the settings, see answers(). The rest is as in convert.convert().
    Returns [the XML file, its disks]."""
    m = virtualbox.read(path)
    if take == ITSELF and not m["direct"]:
        raise HostError("VirtualBox's own disks can't be used directly here, because they are inside of an export or have snapshots. Choose the way that copies the disks.")
    if any(d["locked"] for d in m["disks"]):
        raise HostError("A disk of this machine is encrypted by VirtualBox. Only VirtualBox can read it, so remove the encryption there first.")
    if folder and os.path.lexists(os.path.join(folder, name)):
        raise HostError(f"{name} is there already. Choose another name.")
    a = make(m)
    root = h.preview(a)                         # before the copy, which can take an hour, so that a mistake shows at once
    if a["firmware"] == "bios":
        plain_bios(root)
    there = set(os.listdir(folder) if folder else h.open().storagePoolLookupByName(pool).listVolumes())
    base = os.path.splitext(name)[0]
    # A disk that was converted before keeps its name, and whether it still has the same contents is not known. So this one gets the next free name
    stem = next(s for s in (base, *(f"{base}-{i}" for i in range(2, 9999))) if not any(f == s + ".qcow2" or f.startswith(s + " disk ") for f in there))
    if take == ITSELF:
        files = [(f, image_layers.kind_of(f)) for f in (d["layers"][0]["file"] for d in m["disks"])]
    else:
        files = [(f, "qcow2") for f in convert.machine(h, path, "qcow2", next(iter(convert.FORMATS["qcow2"][3])), stem + ".qcow2", folder, pool, check, told, stopped)]
    point_at(root, files)
    ET.indent(root)
    text = ET.tostring(root, encoding="unicode") + "\n"
    if folder:
        target = os.path.join(folder, name)
        with open(target, "x") as f:
            f.write(text)
    else:
        with convert.workshop() as work:
            middle = os.path.join(work, name)
            with open(middle, "x") as f:
                f.write(text)
            target = convert._send(h.open(), h.open().storagePoolLookupByName(pool), name, middle, told, stopped)
    return [target, *(f for f, _form in files)]
