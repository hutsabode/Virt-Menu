"""The full story behind the files that control drivers: what they are for, whether this computer reads them, and what each line does.

Whether a file is read is found out by looking at this computer, not by the version of Ubuntu.
First seen on Ubuntu 26.04 with kernel 7.0, dracut 110 and driverctl 0.115-2build1.
"""
import os
import re

from . import distro, gpu, intent
from .distro import HOST
from .gpu import P

IMAGE = distro.IMAGE_TOOL[distro.family()]             # what makes the startup image on this computer
EARLY = "In the startup image, before the disk is there, and once more afterwards."


def dracut():
    return intent.uses_dracut()


def _modules_read():
    links = [d + "/modules.conf" for d in ("/etc/modules-load.d", "/usr/lib/modules-load.d", "/lib/modules-load.d")]
    return any(os.path.realpath(P(f)) == os.path.realpath(P("/etc/modules")) for f in links if os.path.lexists(P(f)))


def _hooks_read():
    return True, "libvirt runs these each time a VM starts and stops."


KINDS = [
    # kind, files, what it is for, when it is read, whether it is read here and how that is known
    ("grub", ["/etc/default/grub", "/etc/default/grub.d/*.cfg"], "Options for the kernel, such as vfio_pci.ids and iommu=pt.",
     "Only when update-grub runs. That writes the options into the boot menu, and the next start uses them." if distro.family() == "debian" else
     f"GRUB reads the first one when its menu is made. The options that count are in the boot entries, and {distro.OPTIONS_TOOL[distro.family()]} writes them there. The next start uses them.",
     lambda: (os.path.exists(P("/etc/default/grub")), "GRUB is the boot menu here." if os.path.exists(P("/etc/default/grub")) else "GRUB is not used here.")),
    ("modprobe", ["/etc/modprobe.d/*.conf"], "Rules for loading drivers: options, their order (softdep), and drivers that must not load by themselves (blacklist).",
     EARLY + f" The startup image has a copy, so {IMAGE} has to run after a change.",
     lambda: (True, "Everything that loads a driver reads these.")),
    ("modules", ["/etc/modules"], "Names of drivers to load at every start, one on each line. It cannot say which driver gets which hardware, or in what order.",
     "Early in the startup, by systemd-modules-load. Drivers for hardware that was found already can be faster.",
     lambda: (_modules_read(), "systemd reads it through a link in modules-load.d." if _modules_read() else "No link in modules-load.d leads to it, so nothing reads it.")),
    ("dracut", ["/etc/dracut.conf.d/*.conf", "/etc/dracut.conf"], "What goes into the startup image.",
     f"Only when the startup image is made, by {IMAGE}.",
     lambda: (dracut(), "dracut makes the startup image here." if dracut() else "initramfs-tools makes the startup image here, and it does not read this.")),
    ("initramfs", [intent.MODULES], "Names of drivers for the startup image, when initramfs-tools makes it. Older versions of Ubuntu do that.",
     "Only when the startup image is made, by update-initramfs -u.",
     lambda: (not dracut(), "dracut makes the startup image here, and it does not read this. Many guides on the internet still name this file." if dracut() else
              "initramfs-tools makes the startup image here.")),
    ("driverctl", [gpu.DRIVERCTL + "/*"], "What the program driverctl was told: this device gets that driver.",
     "At every start, by a rule that comes with driverctl. That is after the startup image, so a graphics driver can be faster.",
     lambda: (gpu.driverctl_works(), "driverctl's startup rule is in place." if gpu.driverctl_works() else
              f"Your settings are saved, but {HOST} is not reading them: driverctl's startup rule is not in a folder that udev looks into.")),
    ("udev", [gpu.UDEV_RULE], f"virtual-virtman's own rule: {HOST} leaves the graphics cards at these places alone, so that any VM can take them.",
     "The moment the kernel finds a device, already in the startup image. That is before any driver can take it.",
     lambda: (True, "udev reads every file in this folder.")),
    ("hook", ["/etc/libvirt/hooks/qemu", "/etc/libvirt/hooks/qemu.d/**/*"], "Programs that run when a VM starts or stops, for example to hand over a graphics card.",
     "When a VM starts and after it stops. virtual-virtman's own hook takes the hardware for the VM and gives it back.", _hooks_read),
]


def kind_of(path):
    """Which kind of file this is, for the text that explains it, or "". The patterns are simple: a path, a folder with a star, or a star with an
    ending."""
    if path == gpu.INITRAMFS_HOOK:
        return "inithook"
    for kind, patterns, *_ in KINDS:
        for p in patterns:
            if path == p or p.endswith("*") and path.startswith(p.split("*")[0]) or "/*." in p and os.path.dirname(path) == os.path.dirname(p) and path.endswith(p.split("*")[-1]):
                return kind
    return ""


def _module(name):
    known = {"vfio": "the base of handing hardware to VMs", "vfio_pci": "holds PCI devices for VMs", "vfio_iommu_type1": "keeps a VM's hardware inside the VM's own memory",
             "vfio_virqfd": "part of vfio since kernel 6.2, so it is not needed any more"}
    return known.get(name.replace("-", "_"), "")


def line(kind, text):
    """What one line does, or "" when there is nothing to say about it."""
    t = text.strip()
    if not t or t.startswith("#"):
        return ""
    m = re.match(r"softdep\s+(\S+)\s+pre:\s*(.+)", t)
    if m and kind == "modprobe":
        return f"Before the driver {m[1]} loads, {m[2]} loads. So {m[2]} can take its hardware first."
    if m and kind in ("modules", "initramfs"):
        return "This line does nothing here. The file only takes names of drivers. A softdep belongs into a file in /etc/modprobe.d."
    if kind in ("modules", "initramfs"):
        name = t.split()[0]
        return f"Loads the driver {name}" + (f": {_module(name)}." if _module(name) else ".")
    if kind == "modprobe":
        if m := re.match(r"options\s+vfio[-_]pci\s.*\bids=(\S+)", t):
            return f"vfio-pci takes every device of these models: {m[1]}. That goes by model, so of two equal cards it takes both."
        if m := re.match(r"options\s+(\S+)\s+(.+)", t):
            return f"The driver {m[1]} gets the option {m[2]}."
        if m := re.match(r"blacklist\s+(\S+)", t):
            return f"The driver {m[1]} does not load by itself. This counts for all hardware that uses it."
        if m := re.match(r"install\s+(\S+)\s+(.+)", t):
            return f"In place of the driver {m[1]}, this runs: {m[2]}."
    if kind == "dracut" and (m := re.match(r"(add_drivers|force_drivers|omit_drivers|install_items)\s*\+?=\s*[\"']?(.*?)[\"']?\s*$", t)):
        return {"add_drivers": "Puts these drivers into the startup image:", "force_drivers": "Puts these drivers into the startup image and loads them first:",
                "omit_drivers": "Leaves these drivers out of the startup image:", "install_items": "Puts these files into the startup image:"}[m[1]] + " " + " ".join(m[2].split())
    if kind == "driverctl":
        return f"This device gets the driver {t}."
    if kind == "udev":
        if m := re.search(r'KERNEL=="([0-9a-f:.]+)".*driver_override\}="vfio-pci"', t):
            spare = f" It is skipped when no other graphics card is there, so that {HOST} keeps a screen." if "spare" in t else ""
            return f"The device at {m[1]} may only be used by vfio-pci, as long as it is still the same model.{spare}"
        if "virtmenu_off" in t and "IMPORT" in t:
            return "The word virtmenu_off among the kernel options skips all of this for one start, in case something goes wrong."
        if "kmod load" in t:
            return "Loads vfio-pci and gives it the devices above."
    if kind == "hook":
        if re.match(r"(sudo\s+)?systemctl\s+stop\s+(gdm|display-manager|sddm|lightdm)", t):
            return "Closes the desktop."
        if re.match(r"(sudo\s+)?systemctl\s+start\s+(gdm|display-manager|sddm|lightdm)", t):
            return "Opens the desktop again."
        if "vtconsole" in t:
            return "Takes the text console off the graphics card, or puts it back."
        if "efi-framebuffer" in t:
            return "Takes the start screen off the graphics card. Current kernels mostly have nothing to release here."
        if m := re.match(r"modprobe\s+-r\s+(\S+)", t):
            return f"Unloads the driver {m[1]}. This fails while any other card uses it."
        if m := re.match(r"virsh\s+nodedev-(detach|reattach)\s+(\S+)", t):
            return ("Gives the device to VMs" if m[1] == "detach" else f"Gives the device back to {HOST}") + ". libvirt warns against calling virsh inside a hook, because it can freeze."
    return ""


def _grub_lines(text):
    """[(line, what it does)] for the lines with options for the kernel, each option explained."""
    out = []
    for row in text.splitlines():
        if re.match(r"\s*GRUB_CMDLINE_LINUX", row):
            out.append((row.strip(), "\n".join(t for _l, t in gpu.explain_options(re.sub(r"[\"'=]", " ", row.split("=", 1)[1], count=1).strip("\"' "))) or
                        "Options for the kernel. None of them has to do with passthrough."))
    return out


def explained(path, text):
    """[(line, what it does)] for the lines of a file that count."""
    kind = kind_of(path)
    if kind == "grub":
        return _grub_lines(text)
    return [(x.strip(), line(kind, x)) for x in text.splitlines() if x.strip() and not x.strip().startswith("#") and (line(kind, x) or kind not in ("udev", "hook"))]


def story(path, text=None):
    """Everything about one file, for people. text: what it will say, in place of what it says now."""
    if path == gpu.INITRAMFS_HOOK:
        return "What it is for: puts virtual-virtman's rule for the VMs' cards into the startup image, when initramfs-tools makes it.\nWhen it is read: when update-initramfs -u runs."
    found = next((k for k in KINDS if k[0] == kind_of(path)), None)
    if not found:
        return ""
    _kind, _files, what, when, here = found
    yes, why = here()
    out = [f"What it is for: {what}", f"When it is read: {when}", f"On this computer: {'read' if yes else 'NOT read'}. {why}"]
    rows = explained(path, (gpu.current_text(path) or "") if text is None else text)
    if rows:
        out += ["Line by line:"] + [f"•  {a}\n    {b}" if b else f"•  {a}" for a, b in rows]
    return "\n".join(out)


def table():
    """For the page: [(files, what, when, read here, why, [(path, its lines)])]."""
    out = []
    for _kind, patterns, what, when, here in KINDS:
        yes, why = here()
        paths = list(dict.fromkeys(f for p in patterns for f in intent.files(p)))
        out.append((", ".join(patterns), what, when, yes, why, [(f, explained(f, gpu.current_text(f) or "")) for f in paths]))
    return out
