"""The line in a VM's definition with which QEMU hands the VM's screen straight to virtual-virtman: <graphics type="dbus" p2p="yes"/>. See qemu_screen.py for what is done with it.

"p2p" means that QEMU talks to the one program that libvirt introduces to it. It opens no port, and it doesn't use the bus of the system or of the desktop."""
import xml.etree.ElementTree as ET

KIND, NAME, GRAPHICS = "qemu", "QEMU Screen", "dbus"       # virtual-virtman's name for this display, what people read, and libvirt's name for the line


def has_line(root):
    """Whether this definition, of a VM that runs or of its next start, has the line."""
    return any(g.get("type") == GRAPHICS and g.get("p2p") == "yes" for g in root.findall("devices/graphics"))


def add_line(root):
    """Give a VM the line. A VM can have one, so a D-Bus display of another kind, which only programs on the system's bus could use, makes way."""
    if not has_line(root):
        drop_line(root)
        ET.SubElement(root.find("devices"), "graphics", type=GRAPHICS, p2p="yes")
    return root


def drop_line(root):
    """Take it out again. The screen then still comes as single pictures."""
    devices = root.find("devices")
    for g in [g for g in devices.findall("graphics") if g.get("type") == GRAPHICS]:
        devices.remove(g)
    return root


def draws_3d(root):
    """Whether the VM's screen is drawn by a graphics card of this computer. QEMU then has no pixels to hand over, and wouldn't start with the line."""
    return any(e.get("enable") == "yes" for e in root.findall("devices/graphics/gl")) or \
        any(e.get("accel3d") == "yes" for e in root.findall("devices/video/model/acceleration"))


def offered(capabilities):
    """Whether this libvirt and QEMU have the line. capabilities: the text of getDomainCapabilities()."""
    try:
        return any(v.text == GRAPHICS for v in ET.fromstring(capabilities).findall("devices/graphics/enum[@name='type']/value"))
    except ET.ParseError:
        return False
