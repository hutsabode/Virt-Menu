"""Which display driver a new VM gets: virtio, except for systems that have no driver for it.

The emulated graphics chip in the XML is <video><model type="virtio"/></video>. As a VM's only chip QEMU makes it a "virtio-vga", which is an
ordinary VGA card until the system loads its virtio driver. So the firmware, the installer and Windows before it has Red Hat's driver all have a
picture. That is why virtio is also right for a system that nobody recognised, and only the known exceptions are listed here.
"""
import re
import xml.etree.ElementTree as ET

VIRTIO = "virtio"
FALLBACK = "vga"                                # works with every system, but only as a plain picture

# Red Hat's virtio display driver (viogpudo) begins with Windows 8 and Server 2012. These are all the Windows before that, by the short names of
# virt-install (win7, win2k8r2) and by their full ones (Microsoft Windows Server 2008 R2).
OLD_WINDOWS = re.compile(r"\bwin(dows)? ?(nt )?(server )?(1\.0|2\.\d+|3\.\d+|95|98|me|millennium|nt ?(server )?\d[\d.]*|2k|2000|2k3|2003|xp|vista|2k8|2008|7)( ?r2)?\b")

# No version of these has a driver, as far as it is known. The last few are Linux systems that ended before the driver was written.
NEVER = re.compile(r"\b(ms-?dos|freedos|dos|mac ?os ?x?|solaris|opensolaris|openindiana|omnios|smartos|netware|dragonfly ?bsd|hurd)(?![a-z])|\bhaiku|\bomnios|\b(rhl|red hat linux|mandrake|mandriva|mes)( linux| enterprise server)? ?\d")

# The first version with a driver in its kernel. Linux has it since 4.2, but each distribution turned it on at a time of its own. The dates come from
# libosinfo's database, from Ubuntu's and Debian's kernels, and for the BSDs from the manual pages virtio_gpu(4) and viogpu(4).
SINCE = [(re.compile(rf"\b(?:{names})(?: enterprise)?(?: linux)?(?: server)?(?: core)?[ -]?(\d+(?:\.\d+)?)"), first) for names, first in (
    ("ubuntu", 16.04), ("debian(?: gnu/linux)?", 9), ("fedora", 24), ("mageia", 6), ("slackware", 14.2), ("altlinux|alt linux", 8), ("freebsd", 14), ("openbsd", 7.4),
    ("rhel(?:-atomic)?|red hat enterprise|centos|scientific|scientificlinux|ol|oel|oracle|asianux", 8))]
# SUSE's numbers went 13.2, 42.1, 42.2, 15.0, so they cannot be compared like the others
OLD_SUSE = re.compile(r"\bopensuse(?: leap)? ?(1[0-3]\.\d|42\.1)|\b(?:sle[sd]|suse linux enterprise (?:server|desktop)) ?(?:9|10|11|12(?!\.[2-9]| ?sp ?[2-9]|-unknown))(?!\d)")


# NetBSD has a driver since version 11, but only for its text console: viogpu(4) says so, and in a test its desktop stayed black on virtio. On VMware's chip its desktop offers every size, and on
# plain VGA it shows as well, with UEFI only at 1024x768.
TEXT_ONLY = re.compile(r"\bnetbsd")
VMWARE = "vmvga"


def plain(name):
    """A system's name in one form. libvirt's XML has an address such as http://ubuntu.com/ubuntu/24.04, of which the last two parts count."""
    name = (name or "").strip().lower()
    return " ".join(name.rstrip("/").split("/")[-2:]) if "://" in name else name


def supports_virtio(name):
    """Whether this system has a driver for the virtio display. name: as in virt-install, in libvirt's XML or in words. An unknown one counts as
    yes, because the chip then still works as plain VGA."""
    name = plain(name)
    if OLD_WINDOWS.search(name) or TEXT_ONLY.search(name) or NEVER.search(name) or OLD_SUSE.search(name):
        return False
    return not any((m := pattern.search(name)) and float(m[1]) < first for pattern, first in SINCE)


def text_only(names):
    """Whether one of these names is a system that shows its desktop only without the virtio display."""
    return any(TEXT_ONLY.search(plain(n)) for n in names)


def for_text_only(capabilities):
    """The chip for such a system. VMware's only when this QEMU is known to have it, or the VM would not start."""
    return VMWARE if capabilities and VMWARE in [v.text for v in ET.fromstring(capabilities).findall("devices/video/enum[@name='modelType']/value")] else FALLBACK


def offered(capabilities):
    """Whether this QEMU can make a virtio display, from libvirt's description of what it can do. When that says nothing about it, yes."""
    models = [v.text for v in ET.fromstring(capabilities).findall("devices/video/enum[@name='modelType']/value")]
    return not models or VIRTIO in models


def of_vm(root):
    """The chip for a VM that exists and needs a new one, by the system that its definition names."""
    ids = [e.get("id") or "" for e in root.iter() if e.tag.startswith("{http://libosinfo.org/") and e.tag.endswith("}os")]
    kind = root.find("os/type")
    old = kind is not None and "i440fx" in kind.get("machine", "") or any(d.get("bus") == "ide" for d in root.findall("devices/disk/target"))
    return VIRTIO if all(map(supports_virtio, ids)) and (ids or not old) else FALLBACK
