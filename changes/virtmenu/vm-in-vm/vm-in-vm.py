#!/usr/bin/env python3
"""Lets a virtual machine pass its own graphics card on to a virtual machine inside it.

  sudo python3 vm-in-vm.py look           what each VM has now (changes nothing)
  sudo python3 vm-in-vm.py on  "VM name"  give the VM a pretend IOMMU (asks first, keeps a copy)
  sudo python3 vm-in-vm.py back "VM name" put the VM back as it was before "on"

Run it on the real computer, not inside the VM. Only the definition of that one VM and one small file of its own change.
"""
import difflib
import glob
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

ROOT = os.environ.get("VMINVM_ROOT", "")                    # for tests
KEEP = ROOT + "/var/lib/vm-in-vm"
LIMIT = ROOT + "/sys/module/vfio_iommu_type1/parameters/dma_entry_limit"
CONF = ROOT + "/etc/modprobe.d/vm-in-vm.conf"
ENTRIES = 4000000                                           # Linux allows 65535 pieces of memory per card, too few when memory is in small pieces
for prefix, uri in (("qemu", "http://libvirt.org/schemas/domain/qemu/1.0"), ("libosinfo", "http://libosinfo.org/xmlns/libvirt/domain/1.0")):
    ET.register_namespace(prefix, uri)


def stop(text):
    sys.exit("\n" + text)


def virsh(*args):
    r = subprocess.run(["virsh", "-c", "qemu:///system", *args], capture_output=True, text=True, env={**os.environ, "LC_ALL": "C"})
    if r.returncode:
        stop(f"libvirt said no to 'virsh {args[0]}':\n{r.stderr.strip()}")
    return r.stdout.strip()


def read(path):
    try:
        with open(ROOT + path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write(path, text):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def address(h):
    a = h.find("source/address")
    if h.get("type") != "pci" or a is None:
        return ""
    return "%04x:%02x:%02x.%x" % tuple(int(a.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function"))


def group(addr):
    link = f"{ROOT}/sys/bus/pci/devices/{addr}/iommu_group"
    return os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""


def is_card(addr):
    return read(f"/sys/bus/pci/devices/{addr}/class").startswith("0x03")


def change(xml):
    """(new definition, what changes in plain words)"""
    root, said = ET.fromstring(xml), []
    machine = root.find("os/type").get("machine", "")
    if "q35" not in machine:
        stop(f"This VM has the chipset {machine}. The pretend IOMMU needs Q35, and that can only be chosen when a VM is created.")
    devices = root.find("devices")
    passed = {address(h): h for h in devices.findall("hostdev") if address(h)}
    if not any(is_card(a) for a in passed):
        stop("This VM has no graphics card passed through. Give it one first.")
    features = root.find("features")
    if features is None:
        features = ET.SubElement(root, "features")
    ioapic = features.find("ioapic")
    if ioapic is None:
        ioapic = ET.SubElement(features, "ioapic")
    if ioapic.get("driver") != "qemu":
        ioapic.set("driver", "qemu")
        said.append("Interrupts go through QEMU, which the pretend IOMMU needs.")
    old = devices.findall("iommu")
    driver = old[0].find("driver") if len(old) == 1 and old[0].get("model") == "intel" else None
    if driver is None or driver.get("intremap") != "on" or driver.get("caching_mode") != "on":
        for i in old:
            devices.remove(i)
        ET.SubElement(ET.SubElement(devices, "iommu", model="intel"), "driver", intremap="on", caching_mode="on")
        said.append("The VM gets a pretend IOMMU of the Intel kind. That is right for your AMD processor, too.")
    # With a pretend IOMMU every device of the VM has memory of its own, and Linux refuses that for devices of one group
    groups = {}
    for a in passed:
        groups.setdefault(group(a) or a, []).append(a)
    for some in groups.values():
        if len(some) > 1:
            keep = next((a for a in sorted(some) if is_card(a)), sorted(some)[0])
            for a in sorted(some):
                if a != keep:
                    devices.remove(passed[a])
                    said.append(f"{a} leaves the VM, because it shares a group with {keep}. For a graphics card this is its HDMI sound.")
    said += leave_sata(root, devices)
    return ET.tostring(root, encoding="unicode"), said


def leave_sata(root, devices):
    """QEMU 10.2.1's simulated SATA controller crashes the VM when it has a pretend IOMMU. The SCSI kind of VirtIO doesn't."""
    disks = devices.findall("disk")
    sata = [d for d in disks if d.find("target") is not None and d.find("target").get("bus") == "sata"]
    if not sata:
        return []
    if "microsoft.com/" in ET.tostring(root, encoding="unicode"):
        stop("This VM has Windows on a SATA disk. A SATA disk crashes a VM that has a pretend IOMMU, and Windows may not start "
             "from another kind of disk without the right driver. So this program leaves the VM alone.")
    first = [c for c in devices.findall("controller") if c.get("type") == "scsi" and c.get("index", "0") == "0"]
    if first and first[0].get("model") != "virtio-scsi":
        stop(f"This VM has a SCSI controller of the kind {first[0].get('model')}, and its SATA disks need one of the kind virtio-scsi. Nothing was changed.")
    if not first:
        ET.SubElement(devices, "controller", type="scsi", index="0", model="virtio-scsi")
    others = any(d.find("target") is not None and d.find("target").get("bus") == "scsi" for d in disks) or any(
        h.get("type") == "scsi" for h in devices.findall("hostdev"))
    for d in sata:
        d.find("target").set("bus", "scsi")
        a = d.find("address")
        if a is not None and (others or a.get("controller", "0") != "0"):       # the place may be taken, so libvirt finds a free one
            d.remove(a)
    return ["These move from SATA to VirtIO, because SATA crashes a VM that has a pretend IOMMU: " +
            ", ".join(f"{'CD drive' if d.get('device') == 'cdrom' else 'disk'} {d.find('target').get('dev')}" for d in sata) + "."]


def pretty(xml):
    root = ET.fromstring(xml)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode").splitlines()


def yes(question):
    try:
        return input(f"\n{question} Type yes: ").strip().lower() == "yes"
    except EOFError:
        return False


def define(xml):
    with tempfile.NamedTemporaryFile("w", suffix=".xml", encoding="utf-8") as f:
        f.write(xml)
        f.flush()
        virsh("define", "--validate", f.name)


def off(name):
    if virsh("domstate", name) != "shut off":
        stop(f"{name} is not shut down. Shut it down fully first, then run this again.")


def look():
    nested = read("/sys/module/kvm_amd/parameters/nested") or read("/sys/module/kvm_intel/parameters/nested")
    print("VMs inside VMs:", "allowed" if nested in ("1", "Y") else "not allowed, or the kvm module is not loaded")
    for name in filter(None, virsh("list", "--all", "--name").splitlines()):
        root = ET.fromstring(virsh("dumpxml", "--inactive", name))
        cards = [a for a in map(address, root.findall("devices/hostdev")) if a]
        iommu = root.find("devices/iommu")
        print(f"\n{name}\n  passed through: {', '.join(f'{a} (group {group(a)})' for a in cards) or 'nothing'}\n"
              f"  pretend IOMMU: {iommu.get('model') if iommu is not None else 'none'}")


def on(name):
    off(name)
    xml = virsh("dumpxml", "--inactive", "--security-info", name)
    new, said = change(xml)
    if not said:
        print("This VM already has everything it needs.")
    else:
        print("What changes:\n" + "\n".join("  - " + s for s in said) + "\n")
        print("\n".join(d for d in difflib.unified_diff(pretty(xml), pretty(new), "now", "after", lineterm="", n=1) if "passwd=" not in d))
        if not yes(f"Change {name}?"):
            stop("Nothing was changed.")
        copy = f"{KEEP}/{virsh('domuuid', name)}.xml"
        if not os.path.exists(copy):
            write(copy, xml)
        define(new)
    if read(LIMIT[len(ROOT):]).isdigit() and int(read(LIMIT[len(ROOT):])) < ENTRIES:
        with open(LIMIT, "w", encoding="utf-8") as f:
            f.write(str(ENTRIES))
    with open(CONF, "w", encoding="utf-8") as f:
        f.write(f"# Written by vm-in-vm.py\noptions vfio_iommu_type1 dma_entry_limit={ENTRIES}\n")
    print(f"\nDone. Start {name}, and run this inside it:\n\n  ls /sys/kernel/iommu_groups | wc -l\n\nIt should show more than 0.")


def back(name):
    off(name)
    copy = f"{KEEP}/{virsh('domuuid', name)}.xml"
    if not os.path.exists(copy):
        stop(f"There is no copy for {name}, so this program did not change it.")
    now = virsh("dumpxml", "--inactive", "--security-info", name)
    with open(copy, encoding="utf-8") as f:
        old = f.read()
    print("\n".join(d for d in difflib.unified_diff(pretty(now), pretty(old), "now", "after", lineterm="", n=1) if "passwd=" not in d))
    if not yes(f"Put {name} back as it was? Other changes you made to it since then go away, too."):
        stop("Nothing was changed.")
    write(f"{copy}.{int(time.time())}", now)
    define(old)
    os.remove(copy)
    if not glob.glob(KEEP + "/*.xml") and os.path.exists(CONF):
        os.remove(CONF)
        if os.path.exists(LIMIT):
            with open(LIMIT, "w", encoding="utf-8") as f:
                f.write("65535")
    print(f"\nDone. {name} is as it was.")


if __name__ == "__main__":
    todo = sys.argv[1:]
    if len(todo) not in (1, 2) or todo[0] not in ("look", "on", "back") or (todo[0] == "look") != (len(todo) == 1):
        stop(__doc__)
    if os.geteuid():
        stop("Put sudo in front of the command.")
    if todo[0] == "look":
        look()
    else:
        {"on": on, "back": back}[todo[0]](todo[1])
