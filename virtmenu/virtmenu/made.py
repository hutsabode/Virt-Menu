"""Reads back what a finished VM really has, and compares it with what was chosen for it."""
import os
import re

from . import details, drivers, firmware, qemu_line, sound


def have(root, disks=()):
    """What the definition of a VM says, in the words of the choices. disks: Host.storage()."""
    devs = root.find("devices")
    osel = root.find("os")
    nets = []
    for n in devs.findall("interface"):
        s = n.find("source")
        s = s if s is not None else {}
        nets.append({"network": f"network={s.get('network')}", "bridge": f"bridge={s.get('bridge')}",
                     "direct": f"type=direct,source={s.get('dev')},source.mode=bridge", "user": "passt"}.get(n.get("type"), n.get("type")))
    paths = [s.get("file") or s.get("dev") or "" for d in devs.findall("disk") if d.get("device") in (None, "disk") for s in d.findall("source")]
    return dict(
        name=root.findtext("name"), memory=details.mib(root), vcpus=int(root.findtext("vcpu")),
        disks=paths, sizes={d["path"]: d["full"] for d in disks}, networks=nets,
        firmware=firmware.kind(root),
        machine="q35" if "q35" in osel.find("type").get("machine", "") else "pc", tpm=devs.find("tpm") is not None,
        bus=next((d.find("target").get("bus") for d in devs.findall("disk") if d.get("device", "disk") == "disk" and d.find("target") is not None), ""),
        discs=[s.get("file") or "" for d in devs.findall("disk") if d.get("device") == "cdrom" for s in d.findall("source")],
        graphics=[g.get("type") for g in devs.findall("graphics") if g.get("type") != qemu_line.GRAPHICS],      # virtual-virtman adds that one by itself
        cards=[details.pci_address(h) for h in devs.findall("hostdev") if h.get("type") == "pci"],
        usb=[(h.find("source/vendor").get("id")[2:], h.find("source/product").get("id")[2:]) for h in devs.findall("hostdev")
             if h.get("type") == "usb" and h.find("source/vendor") is not None])


BUSES = {"virtio": "VirtIO", "nvme": "NVMe", "sata": "SATA", "scsi": "SCSI", "ide": "IDE", "usb": "USB"}
FIRMWARE = firmware.NAMES


def compare(want, root, disks=(), names=None, networks=None):
    """[(what, what the VM has, whether that is what was chosen, the part of the VM that holds it)].
    want: the settings of the forms. names: PCI address -> name of the card. Choices that are not in want are left out."""
    now, names, networks, out = have(root, disks), names or {}, networks or {}, []

    def add(title, text, ok, part):
        out.append((title, text or "none", bool(ok), part))
    add("Name", now["name"], now["name"] == want["name"], "overview")
    add("Memory", f"{now['memory'] / 1024:g} GiB", now["memory"] == want["memory"], "memory")
    add("Processor", details.thread_count(now["vcpus"]), now["vcpus"] == want["vcpus"], "cpu")
    if want.get("method") == "vbox":
        paths = want.get("paths") or []
        add("Disks" if len(paths) > 1 else "Disk", ", ".join(now["disks"]), set(paths) <= set(now["disks"]), "overview")
    elif want.get("disk", "new") == "new" and want.get("method") != "import":
        path = next((p for p in now["disks"] if re.fullmatch(re.escape(want["name"]) + r"\.\w+", os.path.basename(p))), "")
        size = now["sizes"].get(path)
        folder = want.get("folder")
        add("Disk", path and path + (f", {size / 2 ** 30:g} GiB" if size else ""),
            path and (not size or size == want["size"] << 30) and (not folder or os.path.dirname(path) == folder), "overview")
    elif want.get("disk") in ("existing", "drive") or want.get("method") == "import":
        path = want["source"] if want.get("method") == "import" else want["disk_path"]
        add("Disk", ", ".join(now["disks"]), path in now["disks"], "overview")
    else:
        add("Disk", ", ".join(now["disks"]), not now["disks"], "overview")
    if want.get("bus") and now["bus"]:
        add("Disk type", BUSES.get(now["bus"], now["bus"]), now["bus"] == want["bus"], "overview")
    if want.get("driver_disc"):
        add("Driver disc", "in a CD drive" if drivers.disc() in now["discs"] else "", drivers.disc() in now["discs"], "overview")
    add("Network", ", ".join(networks.get(n, n) for n in now["networks"]), now["networks"] == ([] if want["network"] == "none" else [want["network"]]), "overview")
    add("Firmware", FIRMWARE[now["firmware"]], now["firmware"] == want["firmware"], "firmware")
    add("Chipset", {"q35": "Q35", "pc": "i440FX"}[now["machine"]], want["machine"] in ("default", now["machine"]), "overview")
    add("TPM 2.0", "yes" if now["tpm"] else "no", now["tpm"] == bool(want["tpm"]), "firmware")
    if not want.get("cards"):                   # passing a card through can take the virtual screen away
        add("Screen", ", ".join(g.upper() for g in now["graphics"]), set(now["graphics"]) == {"none": set(), "both": {"vnc", "spice"}}.get(want["graphics"], {want["graphics"]}), "overview")
    if want.get("sound"):
        add("Sound", sound.NAMES.get(sound.current(root), "other"), sound.current(root) == want["sound"], "sound")
    cards = want.get("cards") or []
    if cards or now["cards"]:
        add("Passed-through hardware", ", ".join(names.get(c, c) for c in now["cards"]) or "none passed through yet", set(cards) <= set(now["cards"]), "card")
    usb = [(u["vendor"], u["product"]) for u in want.get("usb") or ()]
    if usb or now["usb"]:
        add("USB devices", ", ".join(":".join(u) for u in now["usb"]), set(usb) == set(now["usb"]), "overview")
    return out
