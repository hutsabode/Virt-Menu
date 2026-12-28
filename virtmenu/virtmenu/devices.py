"""What can be edited on, and added to, a VM. Pure data plus XML helpers."""
import re
import xml.etree.ElementTree as ET

NIC_MODELS = ["virtio", "e1000e", "e1000", "rtl8139"]
DISK_BUS = ["virtio", "sata", "scsi", "usb", "ide", "fdc"]
CACHE = [("", "Default"), "none", "writeback", "writethrough", "directsync", "unsafe"]
SOUND = ["ich9", "ich6", "ac97", "usb", "virtio", "es1370"]
VIDEO = ["virtio", "qxl", "vga", "bochs", "ramfb", "cirrus", "none"]
CONTROLLERS = {"usb": ["qemu-xhci", "nec-xhci", "ich9-ehci1", "piix3-uhci"],
               "scsi": ["virtio-scsi", "lsilogic", "lsisas1068", "megasas"]}

# element: [(label, path, choices)]. Paths: a/@b attribute, a/? present or not, a/# text.
FIELDS = {
    "disk": [("Connection", "target/@bus", DISK_BUS), ("Cache", "driver/@cache", CACHE),
             ("Discard (TRIM)", "driver/@discard", [("", "Default"), "unmap", "ignore"]),
             ("I/O method", "driver/@io", [("", "Default"), "native", "threads", "io_uring"]),
             ("Read only", "readonly/?", None),
             ("Serial number", "serial/#", "")],
    "interface": [("Card model", "model/@type", NIC_MODELS), ("MAC address", "mac/@address", ""),
                  ("Cable", "link/@state", [("", "Connected"), ("down", "Unplugged")])],
    "graphics": [("Type", "@type", ["spice", "vnc"]),
                 ("Listen on", "@listen", [("127.0.0.1", "This computer only"), ("0.0.0.0", "All networks")]),
                 ("Port", "@port", ""), ("Password", "@passwd", ""),
                 ("Keyboard layout", "@keymap", [("", "Automatic"), "en-us", "en-gb", "de", "fr", "es", "it", "ja"])],
    "video": [("Model", "model/@type", VIDEO), ("Video memory (KiB)", "model/@vram", ""),
              ("Screens", "model/@heads", ""), ("3D acceleration", "model/acceleration/@accel3d", [("", "Off"), ("yes", "On")])],
    "sound": [("Model", "@model", SOUND)],
    "watchdog": [("Model", "@model", ["itco", "i6300esb", "ib700"]),
                 ("Action", "@action", ["reset", "poweroff", "shutdown", "pause", "none", "dump", "inject-nmi"])],
    "tpm": [("Model", "@model", ["tpm-crb", "tpm-tis"]), ("Version", "backend/@version", ["2.0", "1.2"])],
    "filesystem": [("Folder on this computer", "source/@dir", ""), ("Name inside the VM", "target/@dir", ""),
                   ("Read only", "readonly/?", None)],
    "controller": [("Model", "@model", None)],
    "hostdev": [("Video BIOS file", "rom/@file", ""), ("Use the card's own BIOS", "rom/@bar", [("", "Default"), "on", "off"])],
    "rng": [("Source", "backend/#", "")],
    "memballoon": [("Model", "@model", ["virtio", "none"])],
}

# What is added on a page of its own, where it is also changed and removed. Add hardware names it, because people look for it there, and leads to that
# page. label: (the page, the text of the button to it, what is there)
ELSEWHERE = {
    "CD, DVD or floppy drive": ("group|{at}|disks", "Open Disks", "Drives and USB sticks from an image are added at the end of the page Disks. A CD alone needs no drive first: "
                                "press Put in a CD below the VM's screen."),
    "USB device of this computer": ("screen|{at}", "Open the VM's screen", "All USB devices are in the list below the VM's screen. Choose one there and press Add."),
    "TPM": ("hw|{at}|firmware", "Open Firmware and TPM", "The TPM belongs to the firmware: Windows 11 asks for Secure Boot and a TPM 2.0 together, and both are chosen there."),
    "Virtual IOMMU": ("inside|{at}", "Open Nested Virtualization", "With a virtual IOMMU, the VM can hand its graphics card on to a VM inside it. It is turned on and off there, "
                      "together with the other settings that it needs."),
}

# label: (virt-xml option, [(key, label, choices or default)], hint)
ADD = {
    "Disk": ("disk", None, ""),
    "Network card": ("network", None, ""),
    "Host PCI device": ("hostdev", "pci", "One tick takes everything that the motherboard wires together. The VM gets it when it starts, and "
                        "this computer gets it back when the VM stops. More choices for graphics cards are under Hardware passthrough."),
    "Screen (SPICE or VNC)": ("graphics", [("type", "Type", ["spice", "vnc"]),
                                            ("listen", "Listen on", [("127.0.0.1", "This computer only"), ("0.0.0.0", "All networks")]),
                                            ("password", "Password", "")], ""),
    "Video card": ("video", [("model.type", "Model", VIDEO)], ""),
    "Sound card": ("sound", [("model", "Model", SOUND)], ""),
    "Input": ("input", [("type", "Type", ["tablet", "mouse", "keyboard"]), ("bus", "Connection", ["usb", "virtio"])], ""),
    "Shared folder": ("filesystem", [("source.dir", "Folder on this computer", ""), ("target.dir", "Name inside the VM", "shared")],
                      "Uses virtiofs. Linux: sudo mount -t virtiofs shared /mnt"),
    "Controller": ("controller", [("type", "Type", ["scsi", "usb", "virtio-serial", "sata"]),
                                  ("model", "Model", [("", "Default"), "virtio-scsi", "qemu-xhci"])], ""),
    "Serial port": ("serial", [("type", "Type", ["pty", "file", "tcp", "unix"]), ("source.path", "Path (file or unix)", "")], ""),
    "Parallel port": ("parallel", [("type", "Type", ["pty", "file"]), ("source.path", "Path (file)", "")], ""),
    "Text console": ("console", [("type", "Type", ["pty"]), ("target.type", "Port", ["virtio", "serial"])], ""),
    "Channel (guest agent and more)": ("channel", [("type", "Type", ["unix", "spicevmc", "pty"]),
                                                   ("target.name", "Name", ["org.qemu.guest_agent.0", "com.redhat.spice.0"])], ""),
    "USB redirection": ("redirdev", [("bus", "Connection", ["usb"]), ("type", "Type", ["spicevmc"])],
                        "Lets the SPICE screen lend USB devices to the VM."),
    "Smartcard": ("smartcard", [("mode", "Mode", ["passthrough", "host"]), ("type", "Type", ["spicevmc", ("", "None")])], ""),
    "Watchdog": ("watchdog", [("model", "Model", ["i6300esb", "itco"]), ("action", "Action", ["reset", "poweroff", "pause", "none"])], ""),
    "Random number generator": ("rng", [("device", "Source", "/dev/urandom")], ""),
    "Panic notifier": ("panic", [("model", "Model", ["pvpanic", "isa"])], ""),
    "VirtIO socket (vsock)": ("vsock", [("model", "Model", ["virtio"]), ("cid.auto", "Address", [("yes", "Automatic")])], ""),
    "Mediated device (vGPU)": ("hostdev", "mdev", ""),
}


def _split(path):
    head, _, last = path.rpartition("/")
    return head, last


def get(el, path):
    """The value at a path, see FIELDS. What is missing in the XML gives "", or False for a/?, because for libvirt it means the default."""
    head, last = _split(path)
    node = el.find(head) if head else el
    if last == "?":
        return node is not None
    if node is None:
        return ""
    return (node.text or "") if last == "#" else node.get(last[1:], "")


def put(el, path, value):
    """Write a value to a path, see FIELDS. Elements on the way are made when they are needed. An empty value takes the entry out, and with it the
    elements that are empty then, so that switching something on and off again leaves the XML as it was."""
    head, last = _split(path)
    node, chain = el, []
    for tag in filter(None, head.split("/")):
        kid = node.find(tag)
        if kid is None:
            if value in ("", False):
                return
            kid = ET.SubElement(node, tag)
        chain.append((node, kid))
        node = kid
    if last == "?":
        if not value:
            chain[-1][0].remove(node)
        return
    if last == "#":
        node.text = value or None
    elif value == "":
        node.attrib.pop(last[1:], None)
    else:
        node.set(last[1:], value)
    for parent, kid in reversed(chain):          # leave no empty shells behind
        if not kid.attrib and not len(kid) and not kid.text:
            parent.remove(kid)


def edit(dev, changes, siblings=()):
    """Apply {path: value} to a device element and fix what depends on it."""
    before = {p: get(dev, p) for p in changes}
    for p, v in changes.items():
        if v != before[p]:
            put(dev, p, v)
    changed = {p for p in changes if changes[p] != before[p]}
    addr = dev.find("address")
    if addr is not None and changed & {"target/@bus", "model/@type", "@model"}:
        dev.remove(addr)                        # the old slot may not suit the new model
    if dev.tag == "disk" and "target/@bus" in changed:
        prefix = {"virtio": "vd", "ide": "hd", "fdc": "fd"}.get(changes["target/@bus"], "sd")
        used = {get(s, "target/@dev") for s in siblings if s is not dev and s.tag == "disk"}
        put(dev, "target/@dev", next(prefix + c for c in "abcdefghijklmnopqrstuvwxyz" if prefix + c not in used))
    if dev.tag == "graphics":
        for kid in dev.findall("listen"):
            if changed & {"@listen", "@type"}:
                dev.remove(kid)
        if "@type" in changed:
            for kid in list(dev):
                dev.remove(kid)
            dev.attrib.pop("tlsPort", None)
        if "@port" in changed:
            port = changes["@port"]
            dev.set("autoport", "no" if re.match(r"^\d+\Z", port) else "yes")
    if dev.tag == "video" and "model/@type" in changed:
        m = dev.find("model")
        kind = m.get("type")
        m.attrib.clear()
        m.set("type", kind)
        for kid in list(m):
            m.remove(kid)
    if dev.tag == "interface":
        for kid in dev.findall("target"):       # created again by libvirt
            dev.remove(kid)
    return dev


def set_nic_source(dev, kind, name):
    """Plug a network card in somewhere else. The old source goes completely, because each kind has other attributes, and libvirt refuses a
    mixture. The rest of the card, such as its MAC address, stays, so that the VM still knows it."""
    for tag in ("source", "virtualport"):
        for el in dev.findall(tag):
            dev.remove(el)
    dev.set("type", kind)
    if kind == "direct":
        ET.SubElement(dev, "source", dev=name, mode="bridge")
    elif kind in ("network", "bridge"):
        ET.SubElement(dev, "source", {kind: name})
