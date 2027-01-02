"""Hardware passthrough engine: scanning, planning, applying, undoing.

Only the standard library is used at import time, because this code also runs
as root from the libvirt hook, where a missing desktop library must not matter.

A VM takes its hardware when it starts and gives it back when it stops. No
hardware belongs to a VM that is off, so any number of VMs can have the same.

A graphics card needs one thing more. Taking it from a running desktop closes
that desktop. So where Ubuntu has another card for its screen, it leaves the
VMs' cards alone from power-on (vfio-pci claims them in the initramfs, see
idle_cards()). They wait there for whichever VM starts first. With a single
card Ubuntu and the VM take turns, and the desktop closes while the VM runs.

The "mode" of a setup is "switch" for this, or "keep" for a VM whose hardware
was set up elsewhere and of which only the picture is shown here. Older versions
also had "boot", hardware reserved for one VM. load_plans() reads it as
"switch", so old setups go on without anyone doing anything.
"""
import functools
import glob
import grp
import hashlib
import json
import os
import re
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET

from . import distro, own_files
from .distro import HOST

ROOT = os.environ.get("VIRTMENU_ROOT", "").rstrip("/")   # tests point this at a fake tree
ADDR_RE = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{2}:[0-1][0-9a-f]\.[0-7]\Z")
UUID_RE = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")

PLANS = "/etc/virtmenu/plans.json"
SHARES = "/etc/virtmenu/share.json"                # VMs that have a card on the private network for the mouse and keyboard: {uuid: number}
RESERVED = "/etc/virtmenu/reserved.json"      # cards kept for VMs in general, made by older versions. Nothing new is written
UDEV_RULE = "/etc/udev/rules.d/10-virtmenu-vfio.rules"
DRACUT_CONF = "/etc/dracut.conf.d/90-virtmenu-vfio.conf"
INITRAMFS_HOOK = "/etc/initramfs-tools/hooks/virtmenu-vfio"
GRUB_CFG = "/etc/default/grub.d/90-virtmenu.cfg"
INSIDE_CONF = "/etc/modprobe.d/virtmenu-inside.conf"
DRIVERCTL = "/etc/driverctl.d"
AWAKE_CONF = "/etc/modprobe.d/virtmenu-awake.conf"
AWAKE_TEXT = """# Written by virtual-virtman. Linux puts a card that waits for a VM into deep sleep while no VM uses it,
# and some cards do not wake up again. This keeps them awake. They use a little more power.
options vfio-pci disable_idle_d3=1
"""
OWN_HOOKS = "/etc/libvirt/hooks/qemu.d/"
LIBVIRT_HOOK = "/etc/libvirt/hooks/qemu.d/virtmenu"
BIND_HELPER = "/usr/lib/virtmenu/vfio-bind"
ROM_DIR = "/usr/share/vgabios"
RUN_DIR = "/run/virtmenu"
LOG = "/var/log/virtmenu-gpu.log"
TOOL = "/usr/sbin/virtmenu-gpu"
URI = "qemu:///system"

# The picture of a VM's GPU: the VM copies its screen into memory that the window reads (picture.py).
HELPER_DISC = "/var/lib/libvirt/images/virtmenu-helper.iso"     # always this version's helper, the driver disc can have an older one
FORK_DISC = "/var/lib/libvirt/images/virtmenu-fork-helper.iso"  # that of the package virtual-virtman-fork, which this one replaces. A VM's drive can still hold it, see debian/postinst
KVMFR_CONF = "/etc/modprobe.d/virtmenu-kvmfr.conf"
QEMU_CONF = "/etc/libvirt/qemu.conf"
APPARMOR_LOCAL = "/etc/apparmor.d/local/abstractions/libvirt-qemu"
MARK = ("# virtmenu begin", "# virtmenu end")
SIZES = [(1920, 1080), (1920, 1200), (2560, 1440), (3440, 1440), (3840, 2160), (5120, 1440), (5120, 2880), (7680, 4320)]
QEMU_NS = "http://libvirt.org/schemas/domain/qemu/1.0"
ET.register_namespace("qemu", QEMU_NS)
ET.register_namespace("libosinfo", "http://libosinfo.org/xmlns/libvirt/domain/1.0")


class GpuError(Exception):
    pass


class Risk(str):
    """A warning about something that probably goes wrong. The window asks "Do it anyway?" and then does it, because the person decides and not the program.
    That goes for hardware that Ubuntu itself needs, too, see vital.py. Only what does not exist, such as a device that is not there, is an error."""





def P(path):
    return ROOT + path


def read(path, default=""):
    """The text of a file without space around it, or default when it cannot be read."""
    try:
        with open(P(path), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def write(path, text, mode=None):
    """Write a file so that it is there completely or not at all, also when the power fails. The start of the computer can depend on it."""
    own_files.write_text(P(path), text, mode, sync=True, aside=".tmp")


def log(msg):
    """Tell the caller and the log file. A log that cannot be written never stops the work."""
    line = time.strftime("%F %T ") + msg
    print(msg, flush=True)
    try:
        os.makedirs(os.path.dirname(P(LOG)), exist_ok=True)
        with open(P(LOG), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def run(*cmd, timeout=60):
    """Run a command, returning (exit code, combined output). Never raises."""
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip()
    except FileNotFoundError:
        return 127, f"{cmd[0]} is not installed"
    except OSError as e:                        # such as a folder in PATH that this person may not open. Without this, the window did not even start then
        return 126, f"{cmd[0]} could not be started: {e.strerror}"
    except subprocess.TimeoutExpired:
        return 124, f"{cmd[0]} did not finish within {timeout} seconds"


# ---------------------------------------------------------------- scanning

CLASS_NAMES = {
    0x01: "Storage", 0x02: "Network", 0x03: "Graphics", 0x04: "Audio/media",
    0x05: "Memory", 0x06: "Bridge", 0x07: "Communication", 0x08: "System",
    0x09: "Input", 0x0b: "Processor", 0x0c: "Bus controller", 0x0d: "Wireless",
    0x10: "Encryption", 0x11: "Signal processing", 0x12: "Accelerator",
}
VENDORS = {"10de": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "Intel"}


class Dev:
    """One PCI device and what matters for passing it on."""
    def __init__(self, addr):
        """Read what the kernel knows about the device at this address."""
        base = f"/sys/bus/pci/devices/{addr}"
        self.addr, self.base = addr, base
        self.vendor = read(base + "/vendor", "0x0000")[2:]
        self.device = read(base + "/device", "0x0000")[2:]
        self.cls = int(read(base + "/class", "0") or "0", 16) >> 8
        self.boot_vga = read(base + "/boot_vga") == "1"
        grp = P(base + "/iommu_group")
        self.group = os.path.basename(os.path.realpath(grp)) if os.path.exists(grp) else None
        self.is_vf = os.path.exists(P(base + "/physfn"))
        self.name = f"{VENDORS.get(self.vendor, 'vendor ' + self.vendor)} device {self.device}"
        self.integrated = False

    @functools.cached_property
    def critical(self):
        """What Ubuntu needs it for, or "". It can go to a VM all the same, when the person has agreed, see vital.py. This looks through every mounted disk, and most of those who ask for the devices never want to
        know it, so it is worked out on the first question."""
        return why_critical(self)

    @property
    def chipset(self):
        """Whether it is one of the small parts of the motherboard that everything else relies on. A plain bridge is none, because it never goes to a VM."""
        return self.cls >> 8 == 0x06 and not self.is_bridge or self.cls in (0x0c05, 0x0580, 0x0500)

    @property
    def slot(self):
        return self.addr.rsplit(".", 1)[0]

    @property
    def driver(self):
        return current_driver(self.addr)

    @property
    def is_gpu(self):
        return self.cls >> 8 == 0x03 and not self.is_vf

    @property
    def is_bridge(self):                       # these never need passing
        return self.cls in (0x0600, 0x0604, 0x0609)

    @property
    def kind(self):
        """What it is, in a word."""
        if self.cls == 0x0c03:
            return "USB controller"
        if self.cls == 0x0403:
            return "Audio"
        return CLASS_NAMES.get(self.cls >> 8, "Other")

    @property
    def displays(self):
        """Names of monitor sockets that have something plugged in."""
        out = []
        for st in glob.glob(P(self.base + "/drm/card*/card*-*/status")):
            with open(st, encoding="utf-8") as f:
                if f.read().strip() == "connected":
                    out.append(os.path.basename(os.path.dirname(st)).split("-", 1)[1])
        return sorted(out)

    def to_dict(self):
        return dict(addr=self.addr, name=self.name, kind=self.kind, driver=self.driver,
                    group=self.group, ids=f"{self.vendor}:{self.device}", gpu=self.is_gpu,
                    integrated=self.integrated, boot_vga=self.boot_vga,
                    displays=self.displays, critical=self.critical)


def current_driver(addr):
    link = P(f"/sys/bus/pci/devices/{addr}/driver")
    return os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""


# Fedora and openSUSE keep the list in a folder of its own
PCI_IDS = next((f for f in ("/usr/share/misc/pci.ids", "/usr/share/hwdata/pci.ids") if os.path.exists(f)), "/usr/share/misc/pci.ids")


@functools.lru_cache(4)
def pci_names(wanted):
    """({maker's number: name}, {(maker, model): name}) for these devices, from the list that Ubuntu has on the disk."""
    makers, models, now, need = {}, {}, "", {v for v, _d in wanted}
    try:
        with open(PCI_IDS, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line[0] in "#\n":
                    continue
                if line[0] == "C":              # kinds of devices follow
                    break
                if line[0] != "\t":
                    now = line[:4]
                    if now in need:
                        makers[now] = line[4:].strip()
                elif now in need and line[1] != "\t" and (now, line[1:5]) in wanted:
                    models[now, line[1:5]] = line[5:].strip()
    except OSError:
        pass
    return makers, models


def scan():
    """Every PCI device on this machine, keyed by address."""
    root = P("/sys/bus/pci/devices")
    devs = {a: Dev(a) for a in sorted(os.listdir(root))} if os.path.isdir(root) else {}
    if not ROOT:
        # Not with lspci: it reads from the devices themselves, which wakes sleeping cards. One that does not wake up holds it for a minute
        makers, models = pci_names(tuple(sorted({(d.vendor, d.device) for d in devs.values()})))
        for d in devs.values():
            maker, model = makers.get(d.vendor), models.get((d.vendor, d.device))
            if maker:
                d.name = f"{maker} {model or 'Device ' + d.device}"
    else:
        for d in devs.values():
            d.name = read(d.base + "/label") or d.name
    for d in devs.values():
        if d.is_gpu:
            # Intel's built-in graphics is always 00:02.0. An AMD APU shares its
            # slot with the CPU's own (vendor 1022) functions; a card never does.
            d.integrated = (d.vendor == "8086" and d.slot == "0000:00:02") or (
                d.vendor == "1002" and any(o.vendor == "1022" and o.slot == d.slot
                                           for o in devs.values()))
    return devs


class _Kept:
    """What the last scan() found, for the window's thread, see known()."""

    def __init__(self):
        self.devs, self.at, self.job, self.lock = None, 0.0, None, threading.Lock()

    def look(self):
        """One scan, in a thread of its own. When it fails, what was known stays."""
        try:
            self.devs = scan()
            self.at = time.monotonic()
        except OSError:                         # a device went away at this moment. The next question looks again
            pass

    def ask(self):
        """Start a scan unless one is under way. Returns its thread."""
        with self.lock:
            if not self.job or not self.job.is_alive():
                self.job = threading.Thread(target=self.look, daemon=True, name="devices")
                self.job.start()
            return self.job


kept = _Kept()
OLD = 5                                         # seconds after which known() has the devices looked at again


def known():
    """The devices as of a few seconds ago, without waiting. The window's thread asks this way for what it draws again and again.

    scan() reads several files for each device. That took about a second on a computer with VMs at work, for each VM on the page. And once the window stood
    still here for 33 seconds, most likely because a disk of this computer didn't answer. No card was asked: these files hold what the kernel remembers. Which devices there are hardly ever changes while the computer runs, so an answer that is a few seconds old is as good.
    Whoever changes something or decides about hardware uses scan(). Only the very first question waits, because no answer would mean that there is no card."""
    if ROOT:                                    # a made-up computer of the tests, which can change between two questions
        return scan()
    if kept.devs is None:
        kept.ask().join()
        return scan() if kept.devs is None else kept.devs       # and that one says what is wrong
    if time.monotonic() - kept.at > OLD:
        kept.ask()
    return kept.devs


def why_critical(d):
    """What the host needs this device for, in a few words, or an empty string."""
    if d.chipset:
        return "it is part of the motherboard chipset"
    if d.cls >> 8 in (0x01, 0x0c):
        used = mounted_disk(d.addr)
        if used:
            return f"the disk {used} on it is in use by {HOST}"
    return ""


# When a disk with one of these goes away, Ubuntu cannot go on. Everything else can be closed first, such as a disk with films or the folder /boot.
SYSTEM_PLACES = ("/", "/usr", "/var", "swap")


def disk_use(addr):
    """What Ubuntu uses the disks behind this PCI device for: (name of the disk, [folders, or "swap"]). ("", []) when it uses none.
    The list is empty when only ZFS is known to be in use: it does not tell which disks it is spread over."""
    in_use, zfs = {}, False                     # what the kernel calls it -> where it is used

    def note(name, place):
        in_use.setdefault(name, []).append(place)
    for line in read("/proc/self/mountinfo").splitlines():
        left, _, right = line.partition(" - ")
        # A space in the name of a folder is written as \040
        folder = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), left.split()[4])
        note(left.split()[2], folder)
        f = right.split()
        if len(f) > 1:
            note(f[1], folder)
            zfs = zfs or f[0] == "zfs"
    for line in read("/proc/swaps").splitlines()[1:]:
        note(line.split()[0], "swap")

    def places(name, seen):
        """Where this disk, its partitions and what is built on top of them, such as an encrypted drive, are in use."""
        if name in seen:
            return []
        seen.add(name)
        base = f"/sys/class/block/{name}"
        dm = read(base + "/dm/name")
        out = [p for n in (read(base + "/dev") or "-", f"/dev/{name}", f"/dev/mapper/{dm}") for p in in_use.get(n, ())]
        kids = [os.path.basename(p) for p in glob.glob(P(base + "/holders/*"))]
        kids += [os.path.basename(os.path.dirname(p)) for p in glob.glob(P(base + "/*/partition"))]
        return out + [p for k in kids for p in places(k, seen)]

    first, found = "", []
    for disk in sorted(glob.glob(P("/sys/block/*"))):           # one controller can have several disks
        name = os.path.basename(disk)
        if f"/{addr}/" in os.path.realpath(disk) + "/" and ((at := places(name, set())) or zfs):
            first, found = first or name, found + at
    return first, sorted(set(found))


def mounted_disk(addr):
    """Name of an in-use disk behind this PCI device, or an empty string."""
    return disk_use(addr)[0]


def gpus(devs):
    return [d for d in devs.values() if d.is_gpu]


def companions(devs, d):
    """The card's other functions: HDMI audio, USB-C controller and so on."""
    return [o for o in devs.values()
            if o.slot == d.slot and o.addr != d.addr and o.vendor == d.vendor and not o.is_bridge]


def expand(devs, addrs):
    """Add what has to travel with the chosen devices.

    Returns (addresses, errors). The IOMMU isolates whole groups, so everything
    in a group moves together or not at all. That one of them is vital to Ubuntu is no error, see vital.py.
    """
    want, errors = set(addrs), []
    for a in addrs:
        if a not in devs:
            errors.append(f"There is no device at {a}.")
            want.discard(a)
        elif devs[a].is_gpu:
            want |= {c.addr for c in companions(devs, devs[a])}
    for a in sorted(want):
        g = devs[a].group
        if g is not None:
            want |= {o.addr for o in devs.values() if o.group == g and not o.is_bridge}
    errors += [f"{devs[a].name} ({a}) is a bridge and cannot be passed through." for a in sorted(want) if devs[a].is_bridge]
    return sorted(want), errors


def along(devs, addrs):
    """(sentence on what goes along with the chosen devices or '', reasons why it cannot work), in plain words."""
    whole, errors = expand(devs, addrs)
    extra = [devs[a].name for a in whole if a not in addrs and a in devs]
    return ("Goes along, because the motherboard wires it together with your choice: " + ", ".join(dict.fromkeys(extra)) + ".") if extra else "", errors


def others(devs):
    """The hardware besides graphics cards that a person may want to give to a VM, such as drives, network cards and USB controllers. The parts of a
    graphics card are not among them, because they go with it anyway, and neither are the small parts of the motherboard."""
    slots = {(d.slot, d.vendor) for d in gpus(devs)}
    return [d for d in devs.values() if not d.is_gpu and not d.is_bridge and not d.is_vf and (d.slot, d.vendor) not in slots
            and d.cls >> 8 not in (0x05, 0x06, 0x08, 0x10, 0x11) and d.cls != 0x0c05]


def together(devs, addrs):
    """What else goes to the VM with the chosen devices and why, in plain words: [sentence]. One for each IOMMU group with more than one device in it,
    and one for the parts of a graphics card that have groups of their own."""
    whole, groups, out = expand(devs, addrs)[0], {}, []
    for a in whole:
        groups.setdefault(devs[a].group, []).append(a)
    alone = groups.pop(None, [])                # no groups are known while the IOMMU is off
    for g, members in sorted(groups.items(), key=lambda x: int(x[0])):
        if len(members) > 1:
            out.append(f"Group {g} goes to the VM as a whole, because the motherboard wires it together: " + ", ".join(f"{devs[a].name} ({a})" for a in members) + ".")
    shown = {a for m in groups.values() if len(m) > 1 for a in m}
    parts = [a for a in whole if a not in shown and a not in addrs]
    if parts:
        out.append("Goes along as a part of the same card: " + ", ".join(f"{devs[a].name} ({a})" for a in parts) + ".")
    if alone:
        out.append("The IOMMU is off, so this computer does not show yet which devices are wired together. Look again when it is on: more devices may have to go along.")
    return out


def vital_now(devs, addrs):
    """Those of the devices that Ubuntu is using now for itself. A setup names the ones that the person has agreed to under "vital"."""
    return [a for a in addrs if a in devs and devs[a].critical]


def pick_host_gpu(devs):
    """Which GPU Ubuntu should keep when there are several."""
    found = gpus(devs)
    return min(found, key=lambda d: (not d.integrated, not d.boot_vga, not d.displays, d.addr),
               default=None)


VIRTUAL = ("1af4", "1b36", "1234", "1013", "15ad")       # makers of simulated graphics cards


def desktop_cards(devs):
    """In a VM with a virtual screen and several cards of its own: the cards with a monitor, since the desktop may run on them although the virtual
    screen comes first. Such a VM often keeps one card for itself and hands the other one on."""
    real = [d for d in gpus(devs) if d.vendor not in VIRTUAL]
    host = pick_host_gpu(devs)
    if not in_vm() or len(real) < 2 or host is None or host.vendor not in VIRTUAL:
        return []
    return [d for d in real if d.displays and d.driver != "vfio-pci"]


def is_laptop():
    return read("/sys/class/dmi/id/chassis_type") in ("8", "9", "10", "14", "31", "32")


def snap_kernel():
    """TPM-encrypted installs boot a sealed kernel that we must not alter."""
    return "snapd_recovery_mode" in read("/proc/cmdline")


def in_vm():
    """Whether this computer is itself a VM. Then there is no BIOS setup to send anyone to."""
    return bool(re.search(r"^flags\s*:.*\bhypervisor\b", read("/proc/cpuinfo"), re.M))


OUTSIDE = "This computer is a VM itself, so there is nothing to change in a BIOS. "
NO_SVM = (OUTSIDE + "The computer outside has to give it the real processor. In virtual-virtman there, shut this VM down, select it and open Nested Virtualization.")
NO_IOMMU = (OUTSIDE + "The computer outside has to give it a virtual IOMMU. In virtual-virtman there, shut this VM down, select it and open Nested Virtualization.")


def intel_iommu():
    """Whether the IOMMU here is of Intel's kind. In a VM that says nothing about the processor."""
    return not is_amd() or os.path.exists(P("/sys/firmware/acpi/tables/DMAR"))


def iommu_state():
    """(working, explanation, can we fix it with a kernel option)"""
    if glob.glob(P("/sys/kernel/iommu_groups/*")):
        return True, "The IOMMU is on.", False
    if in_vm():
        if os.path.exists(P("/sys/firmware/acpi/tables/DMAR")):
            return False, f"This VM has a virtual IOMMU, but {HOST} is not using it.", True
        return False, NO_IOMMU, False
    intel = "GenuineIntel" in read("/proc/cpuinfo")
    table = "/sys/firmware/acpi/tables/" + ("DMAR" if intel else "IVRS")
    if os.path.exists(P(table)):
        if intel:
            return False, f"The BIOS offers VT-d but {HOST} is not using it.", True
        return False, f"The BIOS offers the IOMMU but {HOST} is not using it. Remove any " \
                      "amd_iommu=off option from the kernel command line.", False
    opt = "VT-d (Intel Virtualization Technology for Directed I/O)" if intel else "IOMMU (and SVM Mode)"
    return False, f"Turn on {opt} in the BIOS setup, then start this computer again.", False


def checks():
    """Readiness list: (level, title, detail) with level ok, warn or fail."""
    out = []
    flags = read("/proc/cpuinfo")
    virt = re.search(r"\b(vmx|svm)\b", flags)
    out.append(("ok" if virt else "fail", "Processor virtualization",
                "On." if virt else NO_SVM if in_vm() else "Turn on Intel VT-x or AMD SVM in the BIOS setup."))
    ok, why, fix = iommu_state()
    out.append(("ok" if ok else "warn" if fix else "fail", "IOMMU", why +
                (" Setup turns it on for you." if fix else "")))
    n = len(gpus(scan()))
    out.append(("ok" if n else "fail", "Graphics cards", f"{n} found."))
    hook = os.access(P(LIBVIRT_HOOK), os.X_OK)
    folder = os.path.dirname(os.path.dirname(OWN_HOOKS.rstrip("/")))          # /etc/libvirt, which Fedora closes to everybody but root
    shut = folder if os.path.isdir(P(folder)) and not os.access(P(folder), os.X_OK) else ""
    out.append(("warn", "VM start/stop hook", f"Your account may not look into {shut} yet. Log out and back in once, so that you belong to the group libvirt. "
                "If this stays, run: sudo virtmenu-gpu open-folders") if shut else ("ok" if hook else "fail", "VM start/stop hook",
                "Installed." if hook else "Missing. Reinstall the virtmenu package."))
    if distro.hooks_blocked():
        out.append(("fail", "SELinux", f"It keeps libvirt from running the hook, so no VM can take hardware. Run: sudo semodule -X 200 -i {distro.SELINUX_RULE}"))
    ovmf = any(os.path.isdir(P(d)) for d in ("/usr/share/OVMF", "/usr/share/edk2/ovmf")) or bool(glob.glob(P("/usr/share/qemu/ovmf-x86_64*")))
    out.append(("ok" if ovmf else "fail", "UEFI firmware for VMs",
                "Installed." if ovmf else "Run: " + distro.how_to_install("ovmf")))
    out += held(load_plans(), scan())
    saved = driverctl_saved()
    if saved:
        out.append(("note", "driverctl", "It has saved settings for " + ", ".join(f"{a} ({d})" for a, (_p, d) in saved.items()) + ". " + (
            "They are used at every startup, too." if driverctl_works() else
            f"They are saved, but {HOST} is not reading them: its package puts driverctl's startup rule into the wrong folder.")))
    if is_laptop():
        out.append(("warn", "Laptop", "Many laptops wire the screen through the built-in graphics, "
                    "so a passed-through GPU may have no screen to draw on."))
    if snap_kernel():
        out.append(("warn", "TPM-sealed kernel", f"{HOST} uses every graphics card here from the start, because this install can't be told to leave one alone. "
                    "A VM still gets its card when it starts, but the desktop may close then."))
    return out


# ---------------------------------------------------------------- planning

def load_plans():
    """The setups of all VMs: {uuid: plan}. Hardware that an older version reserved for a VM is taken at the start of the VM now, like all other."""
    try:
        plans = json.loads(read(PLANS, "{}") or "{}")
    except ValueError as e:
        raise GpuError(f"{PLANS} is damaged: {e}") from e
    return {uid: {**p, "mode": "switch"} if p.get("mode") == "boot" else p for uid, p in plans.items()}


def load_reserved():
    """Cards that an older version kept for VMs in general, in the form of a plan. {} when there are none. They stay as they are until the person
    gives them back under Undo passthrough."""
    try:
        return json.loads(read(RESERVED, "{}") or "{}")
    except ValueError as e:
        raise GpuError(f"{RESERVED} is damaged: {e}") from e


def identity(d):
    return dict(ids=f"{d.vendor}:{d.device}", name=d.name)


def in_place(plan, devs):
    """The addresses of a plan that still hold the device that was chosen.

    An address is only a slot number. Swapping cards, or just adding one, can put
    something else there. Plans from version 1.0 did not record what they chose.
    """
    known = plan.get("known", {})
    return [a for a in plan["devices"] if a in devs and
            (a not in known or known[a]["ids"] == identity(devs[a])["ids"])]


def follow(plan, devs):
    """Match a plan to the hardware that is here now. Returns (updated plan, what changed)."""
    here, known, notes = in_place(plan, devs), plan.get("known", {}), []
    moved, lost = {}, [a for a in plan["devices"] if a not in here]
    for a in lost:
        what = known.get(a, {})
        now = [d for d in devs.values() if identity(d)["ids"] == what.get("ids") and d.addr not in here]
        twins = [b for b in lost if known.get(b, {}).get("ids") == what.get("ids")]
        if len(now) == 1 and len(twins) == 1:
            moved[a] = now[0].addr
            notes.append(f"{what['name']} moved from {a} to {now[0].addr}.")
        else:
            notes.append(f"{what.get('name', 'The device at ' + a)} is no longer at {a}.")
    addrs = here + list(moved.values())
    joined = [a for a in expand(devs, addrs)[0] if a not in addrs]
    notes += [f"{devs[a].name} ({a}) now shares an IOMMU group with this VM's hardware." for a in joined]
    rom = {moved.get(a, a): r for a, r in plan.get("rom", {}).items() if a in here or a in moved}
    return {**plan, "devices": sorted(addrs + joined), "rom": rom}, notes


def lent():
    """The hardware that running VMs took from Ubuntu's drivers and give back afterwards. Such a card shows no monitor while the VM has it, although
    Ubuntu's screen may be on it, so nothing can be concluded from that."""
    out = set()
    for path in glob.glob(P(RUN_DIR + "/*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                out |= {a for a, drv in json.load(f).get("drivers", {}).items() if drv not in ("", "vfio-pci")}
        except (OSError, ValueError):           # it was given back this moment
            continue
    return out


def idle_cards(plans, devs, reserved=None):
    """The graphics cards of all VMs that Ubuntu leaves alone from the start of the computer, with the other parts of each card, such as its sound.
    They belong to no VM: whichever starts first takes them. Without this, Ubuntu's desktop would open them, and would have to close for every VM.
    reserved: in place of load_reserved().

    A card that Ubuntu needs for its own screen is not among them. It changes hands when the VM starts. Other hardware, such as a drive or a USB
    controller, isn't either: Ubuntu lets go of it at any time, so it can use it as long as no VM does."""
    if snap_kernel():                           # the startup image is sealed, so nothing can be told to it
        return []
    kept = {a for p in [*plans.values(), load_reserved() if reserved is None else reserved] if p for a in in_place(p, devs)}
    kept -= lent()
    cards = [d for d in gpus(devs) if d.addr in kept]
    left = [d for d in gpus(devs) if d.addr not in kept]
    if not left and cards:                      # the VMs have every card between them, so one takes turns with Ubuntu
        host = pick_host_gpu(devs)
        left, cards = [host], [d for d in cards if d is not host]
    if not any(d.displays for d in left):       # all monitors are on cards of VMs: those cards have to show Ubuntu's desktop until then
        cards = [d for d in cards if not d.displays]
    slots = {(d.slot, d.vendor) for d in cards}
    return sorted(a for a in kept if (devs[a].slot, devs[a].vendor) in slots)


def recommend(devs):
    """Automatic choice: (addresses, host GPU or None, explanation)."""
    found = gpus(devs)
    if not found:
        raise GpuError("No graphics card was found.")
    if len(found) == 1:
        return [found[0].addr], None, (
            f"This computer has one GPU, so {HOST} and the VM take turns. The desktop closes "
            "when the VM starts and comes back when the VM shuts down.")
    host, own = pick_host_gpu(devs), desktop_cards(devs)
    guests = [d.addr for d in found if d is not host and d not in own]
    if own and not guests:
        return [], host, (f"{' and '.join(d.name for d in own)} each have a monitor, and the desktop of this VM may run on one of them. "
                                "Tick only the card that the VM inside gets. The desktop keeps the other one.")
    if own:
        return guests, own[0], (f"The desktop here keeps {' and '.join(d.name for d in own)}, which has a monitor. The VM gets {' and '.join(devs[a].name for a in guests)}, "
                                 "when it starts.")
    return guests, host, (
        f"{HOST} keeps {host.name}. The VM gets the other {len(guests)} "
        f"GPU{'s' if len(guests) > 1 else ''} when it starts.")


def fixed_memory(addrs):
    """Those of the devices for which the BIOS keeps memory of its own. The kernel does not pass them on. Empty when it cannot be found out."""
    from . import boards
    boards.ROOT = ROOT
    try:
        return boards.fixed_memory(addrs)
    except OSError:
        return []


def split_state(devs, card):
    """A card's parts can have different drivers, such as the picture with Ubuntu and the sound with a VM. A sentence, or ''."""
    parts = [d for d in devs.values() if d.slot == card.slot and d.vendor == card.vendor]
    held = [d for d in parts if d.driver == "vfio-pci"]
    if not held or len(held) == len(parts):
        return ""
    return (f"{card.name} is split now: {', '.join(d.kind.lower() for d in held)} is free for VMs, and "
            f"{', '.join(d.kind.lower() for d in parts if d not in held)} is with {HOST}. The setup moves all of its parts together.")


def review(plan, devs=None, plans=None, users=None):
    """Check a plan. Returns (complete address list, errors, warnings).
    users: {address: {uuid: name}} of the VMs that have hardware by their definition, which also finds those that were set up outside virtual-virtman."""
    devs = scan() if devs is None else devs
    plans = load_plans() if plans is None else plans
    addrs, errors = expand(devs, plan["devices"])
    warn = []
    chosen = [devs[a] for a in addrs if a in devs]
    chosen_gpus = [d for d in chosen if d.is_gpu]
    # what Ubuntu will leave alone once this setup is there, for this VM and for the others
    idle = set(idle_cards({**plans, plan.get("uuid"): {**plan, "devices": addrs, "known": {}}}, devs))
    left = [d for d in gpus(devs) if d.addr not in addrs and d.addr not in idle]
    live = [d for d in chosen_gpus if d.driver not in ("", "vfio-pci")]        # Ubuntu's driver runs these now
    ok, why, fix = iommu_state()
    if not ok and addrs:
        warn.append(why if fix else Risk(why + " Until then, a VM with this hardware does not start."))
    for a in fixed_memory(addrs):
        name = devs[a].name if a in devs else a
        warn.append(Risk(f"This computer's BIOS ties {name} to fixed memory, and Linux refuses to give such a device to a VM, so the VM will probably not start with it. "
                         "A newer or older BIOS version can change that. See Your motherboard."))
    # Another VM with the same hardware is no reason to refuse. The person only has to know what it means.
    same = {uid: other["vm"] for uid, other in plans.items() if set(in_place(other, devs)) & set(addrs)}
    for a in addrs:
        same.update((users or {}).get(a, {}))
    same.pop(plan.get("uuid"), None)
    if same:
        names = " and ".join(sorted(same.values()))
        warn.append(f"{names} {'has' if len(same) == 1 else 'have'} the same hardware and {'keeps' if len(same) == 1 else 'keep'} it. It goes to the VM that starts, so only one "
                    "of these can run at a time. When you start one while another is running, virtual-virtman offers to shut that one down first.")
    extra = [devs[a] for a in addrs if a not in plan["devices"] and a in devs]
    if extra:
        slots = {a.rpartition(".")[0] for a in plan["devices"]}
        for why, some in (("These go along because they are parts of the same card: ", [d for d in extra if d.addr.rpartition(".")[0] in slots]),
                          ("These go along because the motherboard wires them together with your choice (one IOMMU group): ",
                           [d for d in extra if d.addr.rpartition(".")[0] not in slots])):
            if some:
                warn.append(why + "; ".join(f"{d.name} ({d.addr})" for d in some) + ".")
    warn += filter(None, (split_state(devs, d) for d in chosen_gpus))
    if live:                                    # a card that already waits for a VM can't be handed over twice
        from . import intent
        for path, what in intent.hooks_for(plan.get("vm") or "\0", devs, addrs).items():
            if what == "mention":
                warn.append(Risk(f"Your own hook {path} hands over the same hardware, and it is one script for all VMs, so virtual-virtman does not touch it. Two hand-overs at "
                                 "once can get in each other's way, and the VM may not start or the desktop may not come back. To avoid that, take this VM out of that script."))
    if chosen_gpus and not left:
        warn.append("Starting the VM closes your desktop and every open program. Save your work first. The desktop comes back when the VM stops.")
        if not plan.get("usb") and not any(d.cls == 0x0c03 for d in chosen if not any(d.slot == g.slot for g in chosen_gpus)):
            warn.append("No keyboard or mouse is selected, so you could not control the VM once "
                        "your desktop closes. Add them in the list below the VM's screen.")
    elif live:
        warn.append("If your desktop uses this card, starting the VM closes the desktop and every open program for a moment. It then opens again on the other card. " + (
            f"After the next restart of this computer, {HOST} leaves the card alone, and nothing has to close any more." if all(d.addr in idle for d in live) else ""))
    if chosen_gpus and left:
        host = min(left, key=lambda d: (not d.integrated, d.addr))
        dark = [d.name for d in chosen_gpus if d.displays and d.addr in idle]
        if dark:                                # a monitor on such a card shows the VM from then on
            warn.append(f"{' and '.join(dark)} has a monitor now. It shows only VMs after the next restart, and {HOST}'s desktop stays on {host.name}.")
        if not any(d.displays for d in left):
            warn.append(f"Plug a monitor into {host.name} before you continue. Nothing is "
                        f"connected to it, and it is the GPU that {HOST} will use.")
    if plan.get("window"):
        if not chosen_gpus:
            warn.append(Risk("No graphics card is ticked for the VM, so there will be no card's picture to show in this window."))
        elif not left:
            warn.append(Risk(f"The picture will not show in this window, because no graphics card is left for {HOST} to draw the window with. It shows on the monitor on the "
                             "VM's card. A second GPU, such as built-in graphics, changes that."))
        else:
            warn.append("The VM's card needs a monitor or an HDMI/DisplayPort dummy plug, or it draws nothing.")
    for d in chosen_gpus:
        if d.integrated:
            warn.append(f"{d.name} is built into the processor. Passing it through often needs a "
                        "matching video BIOS file and may not work.")
    # What Ubuntu needs itself. The screen is not repeated: what happens to the desktop is said above, with what to do about it.
    from . import vital
    lost = [x for x in vital.losses(devs, addrs, plan.get("usb") or ()) if x.key != "screen"]
    warn += [Risk(x.text) if x.grave else x.text for x in lost]
    if any(x.grave and x.addr and x.addr not in plan["devices"] for x in lost):
        warn.append("Some of that is not your choice, but shares an IOMMU group with it. Moving the card to another motherboard slot, or turning on ACS in the BIOS, "
                    "usually gives it a group of its own.")
    for d in chosen:
        if d.cls >> 8 == 0x02 and not any(x.key == "network" for x in lost):
            warn.append(f"{HOST} cannot use {d.name} while the VM runs.")
        if d.cls == 0x0c03 and not any(d.slot == g.slot for g in chosen_gpus):
            warn.append(f"Everything plugged into {d.name} goes to the VM.")
    return addrs, errors, warn


# ------------------------------------------------------------- the VM's XML

def _addr_attrs(addr):
    dom, bus, rest = addr.split(":")
    slot, fn = rest.split(".")
    return dict(domain="0x" + dom, bus="0x" + bus, slot="0x" + slot, function="0x" + fn)


def _hostdev_addr(h):
    """The PCI address in this part of a VM's XML, or None for anything else, such as USB."""
    a = h.find("source/address")
    if h.get("type") != "pci" or a is None:
        return None
    n = [int(a.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function")]
    return "%04x:%02x:%02x.%x" % tuple(n)


def _child(parent, tag):
    el = parent.find(tag)
    return ET.SubElement(parent, tag) if el is None else el


def without_place(device):
    """A device that goes back into a definition, without the address that it had there: another device may have that by now. libvirt gives it a new one."""
    for a in device.findall("address"):
        device.remove(a)
    return device


def slots_of(device):
    """The place that one device has in the VM, as {(domain, bus, slot)}, or an empty set. Without the function, because the parts of one card share a slot."""
    return {tuple(int(a.get(k, "0"), 0) for k in ("domain", "bus", "slot")) for a in device.findall("address") if a.get("type") == "pci"}


def usb_model(h):
    """(vendor, product) of a USB device in a VM's XML, or None for anything else."""
    v, p = h.find("source/vendor"), h.find("source/product")
    return (v.get("id")[2:], p.get("id")[2:]) if h.get("type") == "usb" and v is not None and p is not None else None


def usb_models(devices):
    """All of them in the devices of a VM."""
    return {m for m in map(usb_model, devices.findall("hostdev")) if m}


def without_removed(plan, xml):
    """The plan as it fits the VM now, for when a setup is made again without asking: USB devices that the person took out since then stay out."""
    there = usb_models(ET.fromstring(xml).find("devices"))
    return dict(plan, usb=[u for u in plan.get("usb", []) if (u["vendor"], u["product"]) in there])


def strip_domain(xml, plan, places=True):
    """Take a plan's changes back out of a VM definition. places: whether what comes back may have the place in the VM that it had before. Otherwise libvirt chooses."""
    root = ET.fromstring(xml)
    devices = root.find("devices")
    usb, there = {(u["vendor"], u["product"]) for u in plan.get("usb", [])}, usb_models(devices)
    for h in list(devices.findall("hostdev")):
        if _hostdev_addr(h) in plan["devices"] or usb_model(h) in usb:
            devices.remove(h)
    saved = plan.get("saved", {})
    if plan.get("window"):
        remove_window(root, devices, plan, saved)
    # Two things can have happened since the setup, and libvirt refuses the whole definition in both cases with "double use of PCI address": another device has got the
    # place that one of these had in the VM, or the device itself is there again, because a person or an earlier try put it back.
    taken = set().union(*map(slots_of, devices))
    present = {a for a in map(_hostdev_addr, devices.findall("hostdev")) if a}
    for text in saved.get("hostdev", []):       # the VM had these before we came
        h = ET.fromstring(text)
        if _hostdev_addr(h) in present:
            continue
        if not places or slots_of(h) & taken:
            without_place(h)                    # all parts of a card lose it together, since "taken" has whole slots
        # A USB device that is not in the VM any more was taken out by the person since then, below the VM's screen. It must not come back.
        if usb_model(h) is None or usb_model(h) in there:
            devices.append(h)
    if "video" in saved:
        for v in devices.findall("video"):
            devices.remove(v)
        for v in saved["video"]:
            devices.append(without_place(ET.fromstring(v)))
    if saved.get("hidden"):
        feats = root.find("features")
        for group, setting in (("kvm", "hidden"), ("hyperv", "vendor_id")):
            of = feats.find(group) if feats is not None else None
            if of is not None and of.find(setting) is not None:
                of.remove(of.find(setting))
                if not len(of):                 # nothing else is in it, so it goes, too
                    feats.remove(of)
    return ET.tostring(root, encoding="unicode")


def change_domain(xml, plan):
    """Put a plan into a VM definition. Returns (xml, what undo must restore)."""
    root = ET.fromstring(xml)
    devices, saved = root.find("devices"), {}
    usb = {(u["vendor"], u["product"]) for u in plan.get("usb", [])}
    for h in list(devices.findall("hostdev")):
        # The person may have added the same USB device below the VM's screen. A VM that has one twice does not start.
        if _hostdev_addr(h) in plan["devices"] or usb_model(h) in usb:
            saved.setdefault("hostdev", []).append(ET.tostring(h, encoding="unicode"))
            devices.remove(h)
    for addr in plan["devices"]:
        h = ET.SubElement(devices, "hostdev", mode="subsystem", type="pci", managed="no")
        ET.SubElement(ET.SubElement(h, "source"), "address", _addr_attrs(addr))
        if plan.get("rom", {}).get(addr):
            ET.SubElement(h, "rom", file=plan["rom"][addr])
    for u in plan.get("usb", []):
        h = ET.SubElement(devices, "hostdev", mode="subsystem", type="usb", managed="yes")
        src = ET.SubElement(h, "source", startupPolicy="optional")
        ET.SubElement(src, "vendor", id="0x" + u["vendor"])
        ET.SubElement(src, "product", id="0x" + u["product"])
    if devices.find("iommu") is not None:           # a VM that runs VMs itself: see nested.py
        from . import nested
        nested.one_of_each_group(root, scan())
    if plan.get("no_video"):
        old = devices.findall("video")
        saved["video"] = [ET.tostring(v, encoding="unicode") for v in old]
        for v in old:
            devices.remove(v)
        ET.SubElement(ET.SubElement(devices, "video"), "model", type="none")
    if plan.get("window"):
        add_window(root, devices, plan)
    if plan.get("hide_kvm"):
        feats = _child(root, "features")
        _child(_child(feats, "kvm"), "hidden").set("state", "on")
        vid = _child(_child(feats, "hyperv"), "vendor_id")
        vid.set("state", "on")
        vid.set("value", "virtmenu")
        saved["hidden"] = True
    return ET.tostring(root, encoding="unicode"), saved


def frame_mib(width, height):
    """Shared memory for a resolution: three pictures, so that the VM and the window never wait for each other, or two for each of
    three monitors that show at the same time. That is not for the very largest, where it would take a gigabyte."""
    one = width * height * 4 + 4096
    size, enough = 32, 0x20000 + 3 * one
    while size << 20 < max(enough, 3 * (0x20000 + 2 * one)) and (size < 512 or size << 20 < enough):
        size *= 2
    return size


def own_gpus(root, devs):
    """Graphics cards that a VM's definition already passes through, whoever set that up."""
    return [devs[a] for a in map(_hostdev_addr, root.findall("devices/hostdev")) if a in devs and devs[a].is_gpu]


def own_memory(root):
    """Picture memory that a VM already has from an earlier Looking Glass setup: (path, MiB) or ("", 0)."""
    for sh in root.findall("devices/shmem"):
        size, model = sh.find("size"), sh.find("model")
        if model is not None and model.get("type") == "ivshmem-plain" and sh.find("server") is None:
            scale = {"K": 1 / 1024, "KiB": 1 / 1024, "M": 1, "MiB": 1, "G": 1024, "GiB": 1024}
            unit = size.get("unit", "B") if size is not None else "M"
            return "/dev/shm/" + sh.get("name"), int(int(size.text) * scale.get(unit, 2 ** -20)) if size is not None else 4
    for a in root.findall(f"{{{QEMU_NS}}}commandline/{{{QEMU_NS}}}arg"):
        m = re.search(r"""mem-path['"]?\s*[:=]\s*['"]?(/dev/(?:shm/[\w.-]+|kvmfr\d+))""", a.get("value", ""))
        n = re.search(r"""size['"]?\s*[:=]\s*['"]?(\d+)([MG]?)""", a.get("value", ""))
        if m:
            return m[1], int(n[1]) * {"M": 1, "G": 1024}[n[2]] if n and n[2] else int(n[1]) >> 20 if n else 32
    return "", 0


def frame_path(plan):
    """Where the picture of a VM's GPU can be read, or an empty string."""
    w = plan.get("window")
    if not w:
        return ""
    if w.get("path"):
        return w["path"]
    return f"/dev/shm/virtmenu-lg-{plan['uuid'][:8]}"


def add_link(root, devices, number, way=None, virtio=False):
    """Give a VM its card on the private network, unless it has it already. Returns the card."""
    mac = link_mac(number, way)
    for nic in devices.findall("interface"):
        if nic.find("mac") is not None and nic.find("mac").get("address", "").lower() == mac:
            return nic
    models = {m.get("type") for m in devices.findall("interface/model")}
    os_type = root.find("os/type")
    machine = (os_type.get("machine") or "") if os_type is not None else ""
    nic = ET.SubElement(devices, "interface", type="network")
    ET.SubElement(nic, "mac", address=mac)
    ET.SubElement(nic, "source", network=LINK_NET)
    # The VM has a driver for virtio if it uses it already. Every Windows and Linux has one for the others.
    ET.SubElement(nic, "model", type="virtio" if "virtio" in models or virtio else "e1000e" if "q35" in machine else "e1000")
    ET.SubElement(nic, "port", isolated="yes")
    ET.SubElement(nic, "rom", enabled="no")
    return nic


def slow_link(root):
    """(hardware address, model) of the VM's card on the private network when that is an imitation of a real card, or None. Pictures for a monitor at the VM go through it, see lend.py. With
    such a card, a film got there about 10 times a second. A VirtIO card is made for VMs and is many times quicker, but Windows needs a driver for it, so add_link() can't simply take it."""
    for nic in root.findall("devices/interface"):
        mac, model = nic.find("mac"), nic.find("model")
        if mac is not None and LINK_CARD.fullmatch(mac.get("address", "").lower()):
            kind = "" if model is None else model.get("type") or ""
            return None if kind.startswith("virtio") else (mac.get("address"), kind or "rtl8139")       # what libvirt takes when nothing is said
    return None


def silent_card(root):
    """What the person should know when a VM's picture doesn't come for long, or "". root: the VM as it runs now. A Windows VM whose private card became virtio has no way to this computer
    while the driver for it is missing or doesn't work, and an empty screen said nothing about that."""
    from . import nested
    cards = [n for n in root.findall("devices/interface") if n.find("mac") is not None and LINK_CARD.fullmatch(n.find("mac").get("address", "").lower())]
    if not cards or slow_link(root) or not nested.is_windows(root):
        return ""
    return (f"The picture comes over the VM's network card on {LINK_NET}, and that one is virtio. Windows needs a working driver for it, NetKVM. In Windows, the Device Manager shows whether it works. "
            "To do without it, set the model of this card to e1000e in the VM's hardware, shut the VM down fully and start it again. That is slower for films, but Windows has a driver for it.")


def add_window(root, devices, plan):
    """What carries the picture: shared memory, and a private network card for systems without a driver for it, such as
    Windows 11 (helper/link.c). Nothing else about the VM changes."""
    window = plan["window"]
    if not window.get("path"):
        sh = ET.SubElement(devices, "shmem", name=os.path.basename(frame_path(plan)))
        ET.SubElement(sh, "model", type="ivshmem-plain")
        ET.SubElement(sh, "size", unit="M").text = str(window["mib"])
    if window.get("link"):
        add_link(root, devices, window["link"], window.get("way"), plan.get("drivers"))


LINK_NET, LINK_BRIDGE = "virtmenu-picture", "virbr-vmpic"
LINK_WAYS = {"6d": "10.213.77.", "6e": "10.213.79."}     # end of the cards' hardware address, and the network. helper/link.c looks for these
LINK_CARD = re.compile("52:54:00:76:6[de]:([0-9a-f]{2})")


def link_way():
    """Which of the two addresses the private network gets here. In a VM that is on such a network itself, the other one: both would be
    the same place otherwise, and libvirt refuses to start the second."""
    cards = [read(p[len(ROOT):]) for p in glob.glob(P("/sys/class/net/*/address"))]
    return "6e" if any(c.startswith("52:54:00:76:6d:") for c in cards) else "6d"


def wired(xml, window):
    """Whether this definition has everything that carries the picture: the shared memory, and the card on the private network if the VM uses one.

    window: that part of the plan. The definition of a running VM can lack it although it was set up, because new hardware comes with the next
    start. Only then does the VM have to be shut down for the picture."""
    root = ET.fromstring(xml)
    cards = [m.get("address", "").lower() for m in root.findall("devices/interface/mac")]
    return bool(window and own_memory(root)[0]) and (not window.get("link") or any(LINK_CARD.match(c) for c in cards))


def link_mac(number, way=None):
    return f"52:54:00:76:{way or '6d'}:{number:02x}"


def link_end(window):
    """(number, address here) of the private network for LinkMemory, or None."""
    return (window["link"], LINK_WAYS[window.get("way") or "6d"] + "1") if window.get("link") else None


def take_link(window, plans, previous, conn, dom):
    """Give this VM's picture a place on the private network."""
    way = link_way()
    if way != "6d":
        if no_link(dom.XMLDesc(0)):
            raise GpuError(INNER_WINDOWS)
        window["way"] = way
    window["link"] = load_shares().get(dom.UUIDString()) or link_number(plans, previous, link_guests(conn, dom.UUIDString()))


def no_link(xml):
    """Why this VM's picture cannot use the private network, or ""."""
    from . import nested
    return INNER_WINDOWS if link_way() != "6d" and nested.is_windows(ET.fromstring(xml)) else ""


INNER_WINDOWS = ("The picture of a Windows VM inside a VM cannot come here: the helper for Windows only knows the private network of the computer outside. "
                 "Go without the private network. The card's monitor, RDP, SPICE and VNC work.")
# What the network card is that a VM gets for virtual-virtman. Said before it is made, wherever that happens
CARD_WORDS = (f"It gets a second network card, on a private network called {LINK_NET}. It ends inside this computer: it has no internet, your home network cannot see it, and the VMs on it "
              "cannot reach each other. The shared mouse and Move Programs use it.")
INNER_SHARE = ("A Windows VM inside a VM cannot share the mouse: the helper for Windows only knows the private network of the computer outside.")


def link_number(plans, previous=None, taken=()):
    """A number for a VM on the private network: the end of its addresses. All Shot may have given out some, too."""
    old = ((previous or {}).get("window") or {}).get("link")
    used = {(p.get("window") or {}).get("link") for p in plans.values()} | set(load_shares().values()) | set(taken)
    return old or next(n for n in range(2, 250) if n not in used)


def load_shares():
    try:
        return {u: n for u, n in json.loads(read(SHARES, "{}") or "{}").items() if isinstance(n, int) and 1 < n < 250}
    except (ValueError, AttributeError) as e:
        raise GpuError(f"{SHARES} is damaged: {e}") from e


def share_link(uuid, conn):
    """Give a VM a card on the private network, over which its helper gets the mouse and keyboard. A card that it has already is used.
    Returns whether a VM that is on needs to be off once for it."""
    dom, plans = conn.lookupByUUIDString(uuid), load_plans()
    way = link_way()
    if way != "6d" and no_link(dom.XMLDesc(0)):
        raise GpuError(INNER_SHARE)
    there = {d.UUIDString() for d in conn.listAllDomains()}
    shares = {u: n for u, n in load_shares().items() if u in there}         # VMs that were deleted drop out
    root = ET.fromstring(dom.XMLDesc(3))
    have = [int(n, 16) for n in LINK_CARD.findall(ET.tostring(root, encoding="unicode").lower())]
    number = (have or [None])[0] or shares.get(uuid) or link_number(plans, plans.get(uuid), link_guests(conn, uuid))
    if not have or number == ((plans.get(uuid) or {}).get("window") or {}).get("link"):     # one that All Shot made stays its own
        shares[uuid] = number
    # The network first: a VM whose network is missing does not start.
    link_network(conn, plans, shares)
    write(SHARES, json.dumps(shares, indent=1) + "\n", 0o644)
    nic = add_link(root, root.find("devices"), number, way)
    if not have:
        conn.defineXML(ET.tostring(root, encoding="unicode"))
        log(f"{dom.name()} has a card on the private network now, for the mouse and keyboard.")
    if not dom.isActive() or link_mac(number, way) in dom.XMLDesc(0).lower():
        return False
    try:
        dom.attachDeviceFlags(ET.tostring(nic, encoding="unicode"), 1)      # 1: the VM that runs now
    except Exception as e:
        log(f"The card cannot be added while the VM is on: {e}")
        return True
    return False


def share_unlink(uuid, conn):
    """Take the card out again, if it was only for the mouse and keyboard."""
    shares, plans = load_shares(), load_plans()
    number = shares.pop(uuid, None)
    if number is None:
        raise GpuError("The network card was not made for the mouse and keyboard, so it stays.")
    dom = conn.lookupByUUIDString(uuid)
    if ((plans.get(uuid) or {}).get("window") or {}).get("link") != number:
        root = ET.fromstring(dom.XMLDesc(3))
        devices = root.find("devices")
        for nic in devices.findall("interface"):
            mac = nic.find("mac")
            if mac is not None and mac.get("address", "").lower() in {link_mac(number, w) for w in LINK_WAYS}:
                devices.remove(nic)
                if dom.isActive():
                    try:
                        dom.detachDeviceFlags(ET.tostring(nic, encoding="unicode"), 1)
                    except Exception as e:
                        log(f"The card goes when the VM is off: {e}")
        conn.defineXML(ET.tostring(root, encoding="unicode"))
        log(f"The card on the private network is gone from {dom.name()}.")
    write(SHARES, json.dumps(shares, indent=1) + "\n", 0o644)
    if not dom.isActive():
        link_network(conn, plans, shares)


def share_port(on, port=24800, proto="tcp"):
    """Let Deskflow and Barrier, or whatever else uses this port, through this computer's own firewall, from home networks and VMs only."""
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"):
        if distro.firewalld():
            # Computers of the home network come in through the usual zone, VMs through the one that libvirt made for them
            for zone in ("", "libvirt"):
                wrong = distro.firewall_rule(on, port, net, zone, proto)
                if wrong and not zone:
                    raise GpuError(f"The firewall did not take the rule: {wrong}")
            continue
        code, out = run("ufw", *([] if on else ["delete"]), "allow", "from", net, "to", "any", "port", str(port), "proto", proto)[:2]
        if code and on:
            raise GpuError(f"The firewall did not take the rule: {out}")


def link_guests(conn, but=""):
    """The numbers of the VMs that have a card on the private network, whoever gave it to them."""
    found = set()
    for dom in conn.listAllDomains():
        if dom.UUIDString() != but:
            found |= {int(n, 16) for n in LINK_CARD.findall(dom.XMLDesc(0).lower())}
    return found


def needs_link(xml):
    """Why the picture of this VM cannot use memory that it shares with the window, or "". Then it needs the private network."""
    if re.search(r"microsoft\.com/win|<hyperv", xml):
        return "Windows no longer accepts the driver for the direct way, memory that the VM shares with this window."
    if re.search(r"<loader[^>]*secure=['\"]yes|<feature[^>]*(enabled=['\"]yes['\"][^>]*name=['\"]secure-boot|name=['\"]secure-boot['\"][^>]*enabled=['\"]yes)", xml):
        return "This VM starts with Secure Boot, which closes the direct way, memory that the VM shares with this window."
    return ""


def link_network(conn, plans, shares=None):
    """Create, update or remove the private network, so that it fits the plans. It has no way out of this computer."""
    import libvirt
    before = set(load_shares().values())
    wanted = sorted({p["window"]["link"] for p in plans.values() if (p.get("window") or {}).get("link")} | (before if shares is None else set(shares.values())))
    try:
        net = conn.networkLookupByName(LINK_NET)
    except libvirt.libvirtError:
        net = None
    if not wanted:
        ours = {(p.get("window") or {}).get("link") for p in load_plans().values()} | before
        if net and not link_guests(conn) - ours:            # a VM of All Shot may use it
            if net.isActive():
                net.destroy()
            net.undefine()
            link_firewall(False)
        return
    way = link_way()
    base = LINK_WAYS[way]
    if net is not None and not net.isActive() and f"{base}1" not in net.XMLDesc(0):     # made before this computer was on such a network itself
        net.undefine()
        net = None
    if net is None:
        net = conn.networkDefineXML(
            f"<network><name>{LINK_NET}</name><bridge name='{LINK_BRIDGE}' stp='off' delay='0'/><dns enable='no'/>"
            f"<ip address='{base}1' netmask='255.255.255.0'><dhcp><range start='{base}251' end='{base}254'/></dhcp></ip>"
            "</network>")
        net.setAutostart(1)
        log("Made a private network for the picture. It ends inside this computer.")
    if not net.isActive():
        net.create()
    have = {h.get("mac") for h in ET.fromstring(net.XMLDesc(0)).findall("ip/dhcp/host")}
    for n in wanted:
        if link_mac(n, way) not in have:
            net.update(libvirt.VIR_NETWORK_UPDATE_COMMAND_ADD_LAST, libvirt.VIR_NETWORK_SECTION_IP_DHCP_HOST, -1,
                       f"<host mac='{link_mac(n, way)}' ip='{base}{n}'/>",
                       libvirt.VIR_NETWORK_UPDATE_AFFECT_LIVE | libvirt.VIR_NETWORK_UPDATE_AFFECT_CONFIG)
    link_firewall(True)


def link_firewall(on):
    """This computer's own firewall, if it is on, would keep the VM from reaching the window and from getting an address."""
    if distro.firewalld():
        # libvirt puts its networks into a zone of its own. That lets VMs get an address, but keeps them from every other service here.
        for base in LINK_WAYS.values():
            wrong = distro.firewall_rule(on, "47800-48055", f"{base}0/24", "libvirt")
            if wrong:
                log(f"The firewall did not take the rule for the picture: {wrong}")
        return
    if "Status: active" not in run("ufw", "status")[1]:
        return
    for port, proto in (("47800:48055", "tcp"), ("67", "udp")):
        run("ufw", *([] if on else ["delete"]), "allow", "in", "on", LINK_BRIDGE, "to", "any", "port", port, "proto", proto)


def link_still_open(xml):
    """Root, before a VM starts: see that this computer's firewall still lets its card on the private network through.

    link_firewall() can only add its rules to a firewall that is on. When the person turns ufw on later, or resets it, the rules are missing. With libvirt's nftables firewall the VM
    then gets no address, waits a minute for one while it starts, and its picture and the shared mouse don't come. Rules that are there are not touched."""
    if not LINK_CARD.search(xml.lower()):
        return
    if distro.firewalld():
        there = "47800-48055" in run("firewall-cmd", "--zone=libvirt", "--list-rich-rules")[1]
    else:
        said = run("ufw", "status")[1]
        there = "Status: active" not in said or all(re.search(rf"^{port}\S* on {LINK_BRIDGE}\s+ALLOW", said, re.M) for port in ("47800:48055", "67"))
    if not there:
        link_firewall(True)
        log("This computer's firewall was turned on or reset since the private network was made. It lets that network through again.")


def remove_window(root, devices, plan, saved):
    """Take Direct Access out of a VM's definition and put back what had to go for it. The network card stays when the shared mouse and
    keyboard still use it."""
    for sh in devices.findall("shmem"):
        if sh.get("name") == f"virtmenu-lg-{plan['uuid'][:8]}":
            devices.remove(sh)
    shared = load_shares().get(plan["uuid"])    # its mouse and keyboard still need the card
    for nic in devices.findall("interface"):
        mac = nic.find("mac")
        card = LINK_CARD.match(mac.get("address", "").lower()) if mac is not None else None
        if card and int(card[1], 16) != shared:
            devices.remove(nic)
    for cl in root.findall(f"{{{QEMU_NS}}}commandline"):
        args, i = list(cl), 0
        while i < len(args) - 1:                # options come in pairs: name, value
            if "virtmenu-lg" in args[i + 1].get("value", ""):
                cl.remove(args[i])
                cl.remove(args[i + 1])
                i += 1
            i += 1
        if not len(cl):
            root.remove(cl)
    if "memballoon" in saved:                   # 1.1.0 took it out
        for b in devices.findall("memballoon"):
            devices.remove(b)
    for text in saved.get("tablet", []) + saved.get("memballoon", []):
        devices.append(without_place(ET.fromstring(text)))
    if saved.get("spice_added"):
        for g in devices.findall("graphics"):
            if g.get("type") == "spice":
                devices.remove(g)
                break


def vm_advice(xml):
    """What about this VM makes passthrough difficult. The chipset is chosen at its creation, the firmware later as well."""
    root = ET.fromstring(xml)
    out = []
    machine = root.find("os/type").get("machine", "")
    if "q35" not in machine:
        out.append("This VM uses the old i440FX chipset. GPUs work best with Q35. It is chosen when a VM "
                   "is created, or comes together with a virtual IOMMU on the page Nested Virtualization.")
    osel = root.find("os")
    ldr = osel.find("loader")
    if osel.get("firmware") != "efi" and (ldr is None or ldr.get("type") != "pflash"):
        out.append("This VM starts with a BIOS instead of UEFI. Most modern GPUs need UEFI. You can "
                   "change that on its page Hardware, under Overview, but a system that was installed with BIOS has to be installed again then.")
    return out


# ---------------------------------------------------- system files (root)

def udev_rules(addrs, devs):
    """The rules that keep Ubuntu's drivers away from these cards from the start of the computer. They check the device's maker and number as well, because an
    address can belong to something else after a card was moved.
    Ubuntu always gets the last graphics card, also when another one was taken out since: vfio-bind looks for that at every start."""
    cards = [a for a in addrs if devs[a].is_gpu]
    lines = [
        "# Written by virtmenu. Reserves devices for virtual machines.",
        "# To skip this for one boot, add virtmenu_off to the kernel command line.",
        'ACTION!="add", GOTO="virtmenu_end"',
        'SUBSYSTEM!="pci", GOTO="virtmenu_end"',
        'IMPORT{cmdline}="virtmenu_off"',
        'ENV{virtmenu_off}=="?*", GOTO="virtmenu_end"',
    ]
    for a in addrs:
        d = devs[a]
        check = f'PROGRAM=="{BIND_HELPER} spare {" ".join(cards)}", ' if a in cards else ""
        lines.append(f'KERNEL=="{a}", ATTR{{vendor}}=="0x{d.vendor}", ATTR{{device}}=="0x{d.device}", {check}'
                     'ATTR{driver_override}="vfio-pci", ENV{VIRTMENU_VFIO}="1"')
    lines += [
        'ENV{VIRTMENU_VFIO}=="1", RUN{builtin}+="kmod load vfio-pci", '
        f'RUN{{program}}+="{BIND_HELPER} %k"',
        'LABEL="virtmenu_end"', ""]
    return "\n".join(lines)


DRACUT_TEXT = f"""# Written by virtmenu. Lets VMs claim devices before other drivers load.
add_drivers+=" vfio vfio_iommu_type1 vfio_pci "
install_items+=" {UDEV_RULE} {BIND_HELPER} "
"""

INITRAMFS_TEXT = f"""#!/bin/sh
# Written by virtmenu. Lets VMs claim devices before other drivers load.
case "$1" in prereqs) echo ""; exit 0;; esac
. /usr/share/initramfs-tools/hook-functions
manual_add_modules vfio vfio_iommu_type1 vfio_pci
copy_file rule {UDEV_RULE} /usr/lib/udev/rules.d/10-virtmenu-vfio.rules
copy_exec {BIND_HELPER} {BIND_HELPER}
"""

def grub_text(options):
    return ("# Written by virtmenu. Kernel options that GPU passthrough needs on this computer.\n" + (
            "" if distro.family() == "debian" else "# GRUB does not read this file here. virtual-virtman puts the options into every boot entry, and takes them out again.\n") +
            f'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT {" ".join(options)}"\n')


def kernel_options(text=None):
    """The options that the kernel gets, with this text in our file, or without our file. The files are read, not run."""
    names = {"GRUB_CMDLINE_LINUX": "", "GRUB_CMDLINE_LINUX_DEFAULT": ""}
    folder = os.path.dirname(GRUB_CFG)
    others = {f"{folder}/{os.path.basename(f)}" for f in glob.glob(P(folder) + "/*.cfg")}
    places = ["/etc/default/grub", *sorted(others | {GRUB_CFG})]
    if distro.family() != "debian":             # each kernel has its options in its boot entry there, and our file only says what to add
        names["GRUB_CMDLINE_LINUX_DEFAULT"], places = " ".join(distro.base_options()), [GRUB_CFG]
    for path in places:
        body = (text or "") if path == GRUB_CFG else read(path)
        for name, more, quote, value in re.findall(r"""^[ \t]*(GRUB_CMDLINE_LINUX(?:_DEFAULT)?)(\+?)=(["']?)(.*?)\3[ \t]*(?:#.*)?$""", body, re.M):
            if quote != "'":
                value = re.sub(r"\$\{?(\w+)\}?", lambda m: names.get(m[1], ""), value)
            names[name] = names[name] + value if more else value
    return " ".join(" ".join(names.values()).split())


def is_amd():
    return "AuthenticAMD" in read("/proc/cpuinfo")


def wanted_options(idle):
    """The kernel options that passthrough needs on this computer and that nobody else has set. idle: the cards that wait for VMs, if any."""
    ours, there = read(GRUB_CFG), kernel_options().split()
    out = []
    # after the restart the IOMMU is on because of our file, so the file still has to say it
    if intel_iommu() and (iommu_state()[2] or "intel_iommu=on" in ours):
        out.append("intel_iommu=on")            # AMD's is on by default, and has no such value
    if out or idle:
        out.append("iommu=pt")
    return [o for o in out if o not in there]


def without_options():
    """What happens when the kernel options are not set."""
    return ("Without it the IOMMU stays off, and a VM cannot get any hardware. The VM will not start." if iommu_state()[2] else
            f"Passthrough works without it. iommu=pt only makes {HOST}'s own devices a little faster while the IOMMU is on.")


def explain_options(line, devs=None):
    """[(level, text)] for the options in a kernel command line that have to do with passthrough. level: ok, note or warn."""
    out, amd = [], not intel_iommu()
    for o in dict.fromkeys(line.split()):
        name, _, value = o.partition("=")
        name = name.replace("-", "_")
        if name in ("amd_iommu", "intel_iommu", "iommu") and "off" in value.split(","):
            out.append(("warn", f"{o} turns the IOMMU off, and passthrough needs it. Take it out."))
        elif o == "iommu=pt":
            out.append(("ok", f"iommu=pt lets {HOST}'s own devices use memory directly, which is faster. Devices of VMs stay separated."))
        elif o == "intel_iommu=on":
            out.append(("note", f"{o} is for Intel processors and does nothing on this AMD one.") if amd else ("ok", f"{o} turns the IOMMU on."))
        elif o == "amd_iommu=on":
            out.append(("note", f"{o} does nothing. The kernel has no such value, and AMD's IOMMU is on by default. It does no harm either."))
        elif name == "vfio_pci.ids":
            out += explain_ids(o, value, scan() if devs is None else devs)
        elif name == "pcie_acs_override":
            out.append(("warn", f"{o} splits the device groups by force. Devices can then reach each other's memory, so the separation is not real."))
        elif o in ("preempt=full", "threadirqs") or name == "rcu_nocbs":
            out.append(("ok", f"{o} belongs to the low-latency kernel. It does not get in the way of passthrough."))
        elif name == "amdgpu.cwsr_enable":
            out.append(("note", f"{o} is about compute programs on AMD cards that {HOST} uses. It has no part in passthrough."))
    return out


def explain_ids(option, value, devs):
    """What vfio_pci.ids keeps for VMs here, and whether it works."""
    ids = {":".join(x.split(":")[:2]).lower() for x in value.split(",")}
    mine = [d for d in devs.values() if f"{d.vendor}:{d.device}" in ids]
    if not mine:
        return [("note", f"{option} names hardware that is not in this computer.")]
    out = [("ok", f"{option} keeps cards for VMs by model: " + ", ".join(d.name for d in mine) + ". It fits together with virtual-virtman's own rule, which goes by place.")]
    return out                                  # intent.py says when it does not work


GRUB_TEXT = grub_text(["intel_iommu=on", "iommu=pt"])


def system_files(plans, devs, reserved=None):
    """The files the given plans need, as {path: (text, mode)}; text None deletes. reserved: in place of load_reserved()."""
    idle = idle_cards(plans, devs, reserved)
    gone = {a for p in plans.values() for a in p["devices"]} - {a for p in plans.values() for a in in_place(p, devs)}
    if gone:
        log(f"No longer there or replaced: {', '.join(sorted(gone))}")
    dracut = os.path.exists(P("/usr/bin/dracut"))
    files = {
        UDEV_RULE: (udev_rules(idle, devs) if idle else None, 0o644),
        DRACUT_CONF: (DRACUT_TEXT if idle and dracut else None, 0o644),
        INITRAMFS_HOOK: (INITRAMFS_TEXT if idle and not dracut else None, 0o755),
    }
    for a, (path, driver) in driverctl_saved().items():
        if a in idle and driver != "vfio-pci":  # it would give the device to another driver later in the startup
            files[path] = (None, 0o644)
    if not plans and not idle:
        files[GRUB_CFG] = (None, 0o644)
    elif options := wanted_options(idle):
        files[GRUB_CFG] = (grub_text(options), 0o644)
    return files


def driverctl_saved():
    """What the program driverctl was told to do at every startup: {address: (its file, driver)}."""
    out = {}
    for f in sorted(glob.glob(P(DRIVERCTL) + "/pci-*")):
        a = os.path.basename(f)[4:]
        if ADDR_RE.match(a):
            path = f"{DRIVERCTL}/pci-{a}"
            out[a] = (path, read(path))
    return out


def driverctl_works():
    """Ubuntu 26.04's package puts its startup rule into /rules.d, where nothing looks for it."""
    return any(os.path.exists(P(f"{d}/udev/rules.d/05-driverctl.rules")) for d in ("/usr/lib", "/lib", "/etc", "/run"))


def held(plans, devs):
    """Whether Ubuntu really leaves the cards of the VMs alone: (level, title, detail) like checks()."""
    mine = [devs[a] for a in idle_cards(plans, devs)]
    if not mine:
        return []
    started = re.search(r"^btime (\d+)", read("/proc/stat"), re.M)
    try:
        waits = not started or os.stat(P(UDEV_RULE)).st_mtime > int(started[1])
    except OSError:                             # the person skipped it
        return [("warn", "Cards for VMs", f"{UDEV_RULE} is missing, so {HOST} uses them as well. A VM still gets its card when it starts, but the desktop may close then. "
                 "To change that, set up the passthrough again.")]
    wrong = [d for d in mine if d.driver != "vfio-pci"]
    if not wrong:
        return [("ok", "Cards for VMs", "; ".join(f"{d.name} ({d.addr})" for d in mine) + f". {HOST} leaves them alone (driver vfio-pci), and any VM can take them when it starts.")]
    said = "; ".join(f"{d.name} ({d.addr}) has {'the driver ' + d.driver if d.driver else 'no driver'}" for d in wrong)
    if waits:
        return [("warn", "Cards for VMs", f"{HOST} leaves them alone from the next restart. Until then: {said}.")]
    return [("fail", "Cards for VMs", f"{HOST} should have left them alone at the last start, but it did not work: {said}. A VM can still take them when it starts, but the desktop may "
             "close then. Create a debug report, which shows why.")]


def put_files(files):
    """Write files, returning {path: previous text or None} for those that changed."""
    old = {}
    for path, (text, mode) in files.items():
        full = P(path)
        before = None
        if os.path.exists(full):
            with open(full, encoding="utf-8") as f:
                before = f.read()
        if before == text:
            continue
        old[path] = before
        if text is None:
            os.unlink(full)
        else:
            write(path, text, mode)
    return old


def kept_awake():
    """Whether cards for VMs stay out of deep sleep: "now", "next" for after a restart, or ""."""
    if read("/sys/module/vfio_pci/parameters/disable_idle_d3") == "Y":
        return "now"
    said = [read(p[len(ROOT):]) for p in glob.glob(P("/etc/modprobe.d/*.conf"))]
    asked = any(re.search(r"(?m)^\s*options\s+vfio[-_]pci\s.*\bdisable_idle_d3=[1yY]", t) for t in said)
    return "next" if asked or re.search(r"vfio_pci\.disable_idle_d3=[1yY]", kernel_options(read(GRUB_CFG))) else ""


def keep_awake(on):
    """Root: write or remove the setting. It counts from the next start of this computer."""
    old = put_files({AWAKE_CONF: (AWAKE_TEXT if on else None, 0o644)})
    if old:
        rebuild_boot(old)
    return bool(old)


def rebuild_boot(changed):
    """Rebuild the boot image and the boot menu, but only when one of the changed files is part of them, because it takes minutes."""
    if set(changed) & {UDEV_RULE, DRACUT_CONF, INITRAMFS_HOOK, AWAKE_CONF, INSIDE_CONF}:
        log("Rebuilding the boot image. This can take a minute or two.")
        code, out = run(*distro.images_command(), timeout=1200)
        if code:
            raise GpuError(f"The boot image could not be rebuilt:\n{out[-1500:]}")
    if GRUB_CFG in changed:
        log("Updating the boot menu.")
        if distro.family() != "debian":         # the options in our file, less those that are there without it
            distro.set_options(kernel_options(current_text(GRUB_CFG)).split())
            return
        code, out = run("update-grub", timeout=300)
        if code:
            raise GpuError(f"The boot menu could not be updated:\n{out[-1500:]}")


def fingerprint(text):
    return "" if text is None else hashlib.sha256(text.encode()).hexdigest()


def current_text(path):
    """What a file says now, or None if there is no such file."""
    try:
        with open(P(path), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def check_text(path, text):
    """What is wrong with the text of one of our system files, or ''. The person may have edited it."""
    if "\0" in text:
        return "It contains characters that do not belong in a text file."
    if path == UDEV_RULE:
        tool, end = ("udevadm", "verify", "--no-style", "--resolve-names=never"), ".rules"
    else:                                       # all the others are read by a shell
        tool, end = (("bash" if path == DRACUT_CONF else "sh"), "-n"), ".sh"
    with tempfile.TemporaryDirectory() as folder:
        copy = f"{folder}/file{end}"
        with open(copy, "w", encoding="utf-8") as f:
            f.write(text)
        code, out = run(*tool, copy)
    if code in (0, 127):
        return ""
    lines = [re.sub(rf"{re.escape(copy)}:?\s*", "", x) for x in out.splitlines()]
    return next((x for x in lines if x.strip()), "It has an error.")


def _commit(new_plans, devs, files=None):
    """Write plans and system files; put everything back if a step fails."""
    if files is None:                           # nobody was asked, so no new file: what was skipped stays skipped
        files = {p: (t, m) for p, (t, m) in system_files(new_plans, devs).items()
                 if current_text(p) is not None and not p.startswith(DRIVERCTL)}
    files = dict(files)
    if distro.fixed() and set(files) & {UDEV_RULE, GRUB_CFG} and any(files[p][0] for p in (UDEV_RULE, GRUB_CFG) if p in files):
        raise GpuError(distro.fixed())
    files[PLANS] = (json.dumps(new_plans, indent=1) + "\n", 0o644)
    modes = {p: m for p, (_, m) in files.items()}
    old = put_files(files)
    try:
        rebuild_boot(old)
    except GpuError:
        log("Something went wrong, so the previous settings are being put back.")
        put_files({p: (t, modes[p]) for p, t in old.items()})
        try:
            rebuild_boot(old)
        except GpuError as e:
            log(str(e))
        raise
    return bool(set(old) & {UDEV_RULE, GRUB_CFG})


def check_plan_input(plan):
    """The plan crosses from the user's session to root, so trust nothing in it."""
    ok = (isinstance(plan, dict) and plan.get("mode") in ("boot", "switch")
          and UUID_RE.match(str(plan.get("uuid", "")))
          and all(ADDR_RE.match(str(a)) for k in ("devices", "vital") for a in plan.get(k, []))
          and all(re.match(r"^[0-9a-f]{4}\Z", str(u.get(k))) for u in plan.get("usb", [])
                  for k in ("vendor", "product"))
          and all(ADDR_RE.match(a) and re.match(rf"^{ROM_DIR}/[\w.-]+\Z", str(r))
                  for a, r in plan.get("rom", {}).items())
          and (not plan.get("window") or plan["window"].get("mib") in (32, 64, 128, 256, 512)))
    if not ok:
        raise GpuError("The setup request is not valid.")
    out = {k: plan[k] for k in ("uuid", "devices", "usb", "rom", "no_video", "hide_kvm", "vital") if k in plan}
    out["mode"] = "switch"                      # "boot" comes from a build that an older version began
    if plan.get("window"):
        size = str(plan["window"].get("size", ""))
        out["window"] = {"mib": plan["window"]["mib"], "size": size if re.match(r"^\d{3,5}x\d{3,5}\Z", size) else "2560x1440",
                         "private": plan["window"].get("private") is not False}
    return out


def prepare(plan, conn):
    """Work out everything that a setup would change, without changing anything. The window shows this, and apply() does it.
    Returns (plan, all plans, VM definition before, after, system files, devices)."""
    plan = check_plan_input(plan)
    dom = conn.lookupByUUIDString(plan["uuid"])
    # The VM may be running, for example while a system is being installed in it. libvirt keeps the definition for the next start apart from the one that runs,
    # and only the first is changed here (see XMLDesc(3) below). The hardware reaches the VM when it starts the next time.
    plan["vm"] = dom.name()
    devs, plans = scan(), load_plans()
    previous = plans.pop(plan["uuid"], None)
    plan["devices"], errors, _ = review(plan, devs, plans)
    if errors:
        raise GpuError("\n".join(errors))
    # The window showed what is vital before it asked for this. Something can have changed since, for example a disk that is in use only now.
    if unasked := [a for a in vital_now(devs, plan["devices"]) if a not in plan.get("vital", ())]:
        raise GpuError(f"{HOST} needs this hardware itself, and nobody has agreed to give it away: " + "; ".join(f"{devs[a].name} ({a}): {devs[a].critical}" for a in unasked) +
                       ". Nothing was changed. Look at the warnings again, then decide.")
    if not plan["devices"] and not plan.get("usb"):
        raise GpuError("Nothing is selected.")
    plan["known"] = {a: identity(devs[a]) for a in plan["devices"]}
    if plan.get("window"):
        if plan["window"].pop("private"):       # the person agreed to the private network
            take_link(plan["window"], plans, previous, conn, dom)
        plan["window"]["uid"] = int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or 0)
    plan["helper"] = bool(previous and previous.get("helper"))
    if previous and previous.get("helper_version"):
        plan["helper_version"] = previous["helper_version"]
    if previous and previous.get("drivers"):
        plan["drivers"] = previous["drivers"]
    original = dom.XMLDesc(3)                    # inactive, including passwords
    base = strip_domain(original, previous) if previous else original
    xml, plan["saved"] = change_domain(base, plan)
    plans = {**plans, plan["uuid"]: plan}
    files = system_files(plans, devs)
    plan["hooks"] = (previous or {}).get("hooks", {})       # own hooks that were set aside, to put them back later
    if plan["devices"]:
        from . import intent
        for path, what in intent.hooks_for(plan["vm"], devs, plan["devices"]).items():
            if what == "move":
                files[path] = (None, os.stat(P(path)).st_mode & 0o777)
    return plan, plans, original, xml, files, devs


def take_edits(edits, original, xml, files):
    """The person looked at the changes, and may have edited or skipped them. edits: {"xml" or path: {"was": fingerprint, "text": … or "skip": True}}.
    Nothing may have changed since, and only the files that belong to this setup can be named."""
    files = dict(files)
    for path, e in edits.items():
        skip = isinstance(e, dict) and e.get("skip") is True and path != "xml"
        ok = isinstance(e, dict) and isinstance(e.get("was"), str) and (skip or isinstance(e.get("text"), str) and len(e["text"]) < 1 << 20)
        if not ok or (path != "xml" and (path not in files or files[path][0] is None and not skip)):
            raise GpuError("The setup request is not valid.")
        if e["was"] != fingerprint(original if path == "xml" else current_text(path)):
            raise GpuError(f"{'The VM' if path == 'xml' else path} was changed by something else since you looked at it. "
                           "Nothing was done. Look at the changes again.")
        if skip:
            del files[path]                     # it stays as it is
        elif path == "xml":
            try:
                same = ET.fromstring(e["text"]).findtext("uuid") == ET.fromstring(original).findtext("uuid")
            except ET.ParseError as x:
                raise GpuError(f"The edited XML has an error: {x}") from x
            if not same:
                raise GpuError("The edited XML has the uuid of another VM.")
            xml = e["text"]
        else:
            wrong = check_text(path, e["text"])
            if wrong:
                raise GpuError(f"{path} was not written, because it has an error: {wrong}")
            files[path] = (e["text"], files[path][1])
    return xml, files


NEXT_START = "Ready. The VM is running, so it gets the hardware the next time it starts. A restart from inside is not enough: shut it down, then press Run."


def apply(plan, conn, edits=None):
    """Set up passthrough for one VM. Returns True when a restart is needed."""
    plan, plans, original, xml, files, devs = prepare(plan, conn)
    mine = {p for p in files if p.startswith(OWN_HOOKS)}
    xml, files = take_edits(edits or {}, original, xml, files)
    for path in mine:
        if path in files:
            plan["hooks"][path] = dict(text=current_text(path), mode=files[path][1])
    plan["own_hook"] = bool(mine - set(files))              # kept: then ours must not do the same thing next to it
    backup = f"/etc/virtmenu/backup/{plan['uuid']}.xml"
    if plan["uuid"] not in load_plans():
        os.makedirs(P("/etc/virtmenu/backup"), mode=0o700, exist_ok=True)
        write(backup, original, 0o600)
    link_network(conn, plans)
    conn.defineXML(xml)
    log(f"Added {len(plan['devices'])} PCI and {len(plan.get('usb', []))} USB devices to {plan['vm']}.")
    try:
        _commit(plans, devs, files)
    except Exception:
        conn.defineXML(original)
        raise
    # The new files count from the next start of the computer on. That is only worth a restart now if the IOMMU is still off, or if Ubuntu's desktop has a
    # card open that it will leave alone afterwards. Without the restart, the desktop would have to close when the VM starts.
    idle = set(idle_cards(plans, devs))
    live = [a for a in plan["devices"] if a in idle and devs[a].is_gpu and devs[a].driver not in ("", "vfio-pci")]
    reboot = bool(plan["devices"] and iommu_state()[2]) or bool(live and desktop_uses(devs, live))
    log("Restart this computer to finish." if reboot else NEXT_START if conn.lookupByUUIDString(plan["uuid"]).isActive() else "Ready. Start the VM when you like.")
    return reboot


def remember_helper(uuid, there, drivers="", system="windows"):
    """Note in the plan whether the helper is in the VM, and which version."""
    plans = load_plans()
    if uuid in plans:
        plans[uuid]["helper"] = there
        if there:
            from . import guest
            plans[uuid]["helper_version"] = list(guest.our_version(system))
        if drivers:
            plans[uuid]["drivers"] = drivers
        write(PLANS, json.dumps(plans, indent=1) + "\n", 0o644)


def remember_drivers(uuid, version):
    plans = load_plans()
    plans[uuid]["drivers"] = version
    write(PLANS, json.dumps(plans, indent=1) + "\n", 0o644)


def link_ready(dom):
    """For the window, one word: LINK-FINE when this VM's card on the private network isn't a slow one, or else whether Windows has the driver for the fast one: LINK-YES, LINK-NO or LINK-UNKNOWN.

    Until 1.106 adding the drivers changed the card at once, also when Windows had not taken the driver. Then the VM lost its line to virtual-virtman at the next start, and with it its picture here.
    So the window asks the person now, and says what was found out."""
    from . import guest, nested
    root = ET.fromstring(dom.XMLDesc(3))
    if not slow_link(root):
        return "LINK-FINE"
    if not nested.is_windows(root):             # Linux has always had it
        return "LINK-YES"
    return {True: "LINK-YES", False: "LINK-NO"}.get(guest.network_driver(dom), "LINK-UNKNOWN")


def faster_link(conn, dom):
    """Make the card of the private network a virtio one, because the person said so, see link_ready(). A VM that runs gets it at its next start. The other cards stay as they are."""
    root = ET.fromstring(dom.XMLDesc(3))        # 3: with the secrets, and as the VM is written down, not as it runs
    link = slow_link(root)
    if not link:
        return
    nic = next(n for n in root.findall("devices/interface") if n.find("mac") is not None and n.find("mac").get("address") == link[0])
    model = nic.find("model")
    if model is None:
        model = ET.SubElement(nic, "model")
    model.set("type", "virtio")
    conn.defineXML(ET.tostring(root, encoding="unicode"))
    log(f"The VM's card on the private network was a simulated {link[1]}. It is the much faster virtio from the next start of the VM.")


def migrate(conn):
    """After an update: VMs that 1.1.0 set up with the kvmfr driver get plain shared memory, and its settings go."""
    plans, changed = load_plans(), False
    for uid, plan in plans.items():
        w = plan.get("window") or {}
        if not w.pop("fast", False) or w.get("path"):
            continue
        try:
            dom = conn.lookupByUUIDString(uid)
        except Exception:                       # the VM was deleted
            continue
        base, plan = strip_domain(dom.XMLDesc(3), plan), without_removed(plan, dom.XMLDesc(3))
        plans[uid] = plan
        w["link"] = load_shares().get(plan["uuid"]) or link_number(plans, plan)
        xml, plan["saved"] = change_domain(base, plan)
        link_network(conn, plans)
        conn.defineXML(xml)
        changed = True
        log(f"{plan['vm']} now uses plain shared memory for its picture.")
    if changed:
        write(PLANS, json.dumps(plans, indent=1) + "\n", 0o644)
    if os.path.exists(P(KVMFR_CONF)):
        put_files({KVMFR_CONF: (None, 0o644)})
    if marked(QEMU_CONF, None):
        for unit in ("libvirtd.service", "virtqemud.service"):      # the second where libvirt runs as several services. Running VMs keep running
            run("systemctl", "try-restart", unit)
    if os.path.isdir(P("/etc/apparmor.d")):
        marked(APPARMOR_LOCAL, None)


def show_picture(uuid, size, conn, private=True):
    """Make the picture of a GPU that a VM already has readable by the person who asks. The GPU's own setup stays."""
    if not UUID_RE.match(uuid) or not re.match(r"^\d{3,5}x\d{3,5}\Z", size):
        raise GpuError("The request is not valid.")
    dom, plans, devs = conn.lookupByUUIDString(uuid), load_plans(), scan()
    previous = plans.pop(uuid, None)
    now = dom.XMLDesc(3)
    base = strip_domain(now, previous) if previous else now
    root = ET.fromstring(now)
    cards = own_gpus(root, devs)
    if not cards:
        raise GpuError(f"{dom.name()} has no graphics card of its own yet.")
    if all(d in cards for d in gpus(devs)):
        raise GpuError(f"{HOST} needs a second GPU, such as built-in graphics, to draw the picture with.")
    path, mib = own_memory(ET.fromstring(base))
    helper = bool(previous and previous.get("helper"))
    window = dict(uid=int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or 0), size=size,
                  mib=mib or frame_mib(*map(int, size.split("x"))))
    plan = dict(uuid=uuid, vm=dom.name(), mode="keep", devices=[], window=window, helper=helper)
    if previous and previous.get("mode", "keep") != "keep":     # virtual-virtman gave it the card: that setup stays, the picture is added
        plan = dict(without_removed(previous, now), window=window)
    elif previous and previous.get("drivers"):
        plan["drivers"] = previous["drivers"]
    if private:
        take_link(window, plans, previous, conn, dom)
    if path:
        window.update(path=path)
        log(f"{dom.name()} already has picture memory at {path}. It is used as it is.")
    if previous is None:
        os.makedirs(P("/etc/virtmenu/backup"), mode=0o700, exist_ok=True)
        write(f"/etc/virtmenu/backup/{uuid}.xml", now, 0o600)
    xml, plan["saved"] = change_domain(base, plan)
    link_network(conn, {**plans, plan["uuid"]: plan})
    conn.defineXML(xml)
    try:
        _commit({**plans, uuid: plan}, devs)
    except Exception:
        conn.defineXML(now)
        raise
    if path and dom.isActive() and os.path.exists(P(path)):
        share_memory(os.open(P(path), os.O_RDWR | os.O_NOFOLLOW), window)
        log("The picture can be opened now.")
    elif dom.isActive():
        log(f"Shut {dom.name()} down and start it again to finish.")


def share_memory(fd, window):
    """Let the person who set this up, and QEMU, use the picture memory.

    The file belongs to root, and the person gets in through an entry of their own in its access list. It belonged to the person before, and then systemd deleted it from /dev/shm as soon as
    they signed out of the desktop (RemoveIPC in logind.conf, which is on by default): the VM went on writing into memory without a name, and Direct Access could not open it any more
    until the VM was shut down and started again. systemd leaves root's files alone."""
    try:
        try:
            gid = grp.getgrnam("kvm").gr_gid
        except KeyError:
            gid = -1
        uid = window.get("uid") or 0
        try:
            os.fchown(fd, 0, gid)
            os.fchmod(fd, 0o660)
            if uid:
                os.setxattr(fd, "system.posix_acl_access", access_for(uid))
        except OSError as e:                    # a kernel without access lists for this place. Then it is as before: it works until the person signs out
            log(f"The picture memory gets the person as its owner, because it takes no access list: {e.strerror}")
            os.fchown(fd, uid, gid)
            os.fchmod(fd, 0o660)
    finally:
        os.close(fd)


def access_for(uid):
    """An access list as the kernel keeps it: read and write for the owner, the group and this one person, and nothing for others. See linux/posix_acl_xattr.h."""
    nobody, rw = 0xffffffff, 6
    entries = (1, rw, nobody), (2, rw, uid), (4, rw, nobody), (16, rw, nobody), (32, 0, nobody)      # owner, one person, group, the most that the two before may have, others
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)


def keep_memory():
    """After an update: the picture memory of VMs that run now is still the person's own file, which would be gone after the next time they sign out. So it is shared anew."""
    for plan in load_plans().values():
        window = plan.get("window")
        if not window or window.get("path"):
            continue
        try:
            share_memory(os.open(P(frame_path(plan)), os.O_RDWR | os.O_NOFOLLOW), window)
        except FileNotFoundError:
            pass                                # this VM is off, or it has lost its memory already
        except OSError as e:
            log(f"The picture memory of {plan.get('vm', 'a VM')} stays as it is: {e.strerror}")


def give_back(dom, plan, conn):
    """Take a plan out of a VM's definition. When libvirt refuses the definition with the old places of the devices in it, it may choose new ones."""
    now = dom.XMLDesc(3)
    try:
        conn.defineXML(strip_domain(now, plan))
    except Exception as first:                  # libvirt's own errors, whose class is only there when libvirt is
        try:
            conn.defineXML(strip_domain(now, plan, places=False))
        except Exception:
            raise GpuError(f"libvirt does not take the definition of {plan['vm']} without passthrough: {first}") from first


def undo(uuid, conn):
    """Remove passthrough from one VM ('all' for every VM).

    With 'all', which is also what removing the package does, a VM that fails does not stop the others, and what is done is noted even when the end is an error. Only a VM
    that has the hardware right now is a reason to stop: its hardware could not come back without this program."""
    plans = load_plans()
    todo, every = (list(plans), True) if uuid == "all" else ([uuid], False)
    running = []
    for uid in todo:
        plan = plans.get(uid)
        if plan is None:
            raise GpuError("That VM has no passthrough setup.")
        plan = {"vm": uid, "mode": "switch", "devices": [], **plan}         # a damaged file may lack these, and the package could not be removed then
        try:
            dom = conn.lookupByUUIDString(uid) if conn else None
        except Exception:                       # the VM was deleted
            dom = None
        if os.path.exists(state_path(uid)) or (dom is not None and dom.isActive() and plan["mode"] != "keep"):
            if not every:
                raise GpuError(f"Shut down {plan['vm']} first.")
            running.append(plan["vm"])
            continue
        if dom is not None:
            try:
                give_back(dom, plan, conn)
            except Exception as e:              # whatever it is, such as a definition that somebody has changed by hand
                if not every:
                    raise
                log(f"{e}\n{plan['vm']} keeps its definition as it is now. Look at the passed-through devices in it before you start it again.")
        plans.pop(uid)
        for path, h in plan.get("hooks", {}).items():
            if path.startswith(OWN_HOOKS) and ".." not in path and not os.path.exists(P(path)):
                os.makedirs(os.path.dirname(P(path)), exist_ok=True)
                write(path, h["text"], h["mode"])
                log(f"Your own hook {path} is back.")
        if conn and (plan.get("window") or {}).get("link"):
            try:
                link_network(conn, plans)
            except Exception as e:
                if not every:
                    raise
                log(f"The network between the VMs and {HOST} could not be changed: {e}")
        log(f"Removed passthrough from {plan['vm']}.")
    reboot = _commit(plans, scan())
    if running:
        raise GpuError(f"Shut down {' and '.join(running)} first. " + ("All others are done." if len(todo) > len(running) else ""))
    if every and load_reserved():
        from . import intent
        return intent.release() or reboot
    log(f"Restart this computer to give the hardware back to {HOST}." if reboot else "Done.")
    return reboot


# ------------------------------------------------ picture memory (root)

def marked(path, body):
    """Put body between our markers at the end of a file; None takes it out."""
    full, old = P(path), ""
    if os.path.exists(full):
        with open(full, encoding="utf-8") as f:
            old = f.read()
    text = re.sub(rf"{MARK[0]}\n.*?{MARK[1]}\n", "", old, flags=re.S)
    if body:
        text += ("\n" if text and not text.endswith("\n") else "") + f"{MARK[0]}\n{body}\n{MARK[1]}\n"
    if text == old:
        return False
    write(path, text, os.stat(full).st_mode & 0o777 if old else 0o644)
    return True


def ready_window(plan):
    """Just before the VM starts: make sure the memory exists and the user may read it."""
    w = plan["window"]
    if w.get("path"):
        return
    path = P(frame_path(plan))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.ftruncate(fd, w["mib"] << 20)
    share_memory(fd, w)


def free_window(uuid=""):
    """Give the picture's memory back: this VM's, which is off now, and what earlier VMs left behind."""
    plan = load_plans().get(uuid)
    own = P(frame_path(plan)) if plan and plan.get("window") and not plan["window"].get("path") else None
    files = {p: os.stat(p).st_size for p in glob.glob(P("/dev/shm/virtmenu-lg-") + "*") if os.path.isfile(p) and not os.path.islink(p)}
    others = [p for p in files if p != own and time.time() - os.stat(p).st_mtime > 60]
    used = set()
    for maps in glob.glob("/proc/[0-9]*/maps") if others else ():
        try:
            with open(maps) as f:
                used.update(p for line in f for p in others if p in line)
        except OSError:
            pass                                # that program just ended
    for p in [p for p in others if p not in used] + ([own] if own in files else []):
        if p == own:
            keep_helper_log(plan, p)
        try:
            os.unlink(p)
            log(f"Gave {files[p] >> 20} MiB of picture memory back.")
        except OSError as e:
            log(f"{p} could not be removed: {e.strerror}")


def keep_helper_log(plan, path):
    """What the helper in the VM said goes with the memory, so its end is kept for the debug report."""
    from .picture_memory import Memory
    try:
        m = Memory(path, look_only=True)
    except (OSError, ValueError):
        return
    said = m.log()[-3000:]
    m.close()
    if said:
        log(f"Last words of the helper in {plan['vm']}:\n{said}")


def dump_rom(addr):
    """Save a card's video BIOS where QEMU is allowed to read it."""
    if not ADDR_RE.match(addr):
        raise GpuError("That is not a PCI address.")
    rom = P(f"/sys/bus/pci/devices/{addr}/rom")
    if not os.path.exists(rom):
        raise GpuError("This card does not expose its video BIOS.")
    try:
        with open(rom, "w") as f:
            f.write("1")
        with open(rom, "rb") as f:
            data = f.read()
    except OSError as e:
        raise GpuError(f"The card refused to give up its video BIOS ({e.strerror}). This is normal "
                       "for a card that is in use.") from e
    finally:
        try:
            with open(rom, "w") as f:
                f.write("0")
        except OSError:
            pass
    return save_rom(data, addr)


def save_rom(data, addr):
    """Check and keep a video BIOS for a card. addr: the card."""
    if data[:2] != b"\x55\xaa" or b"PCIR" not in data[:65536]:
        raise GpuError("That is not a usable video BIOS. NVIDIA files saved by GPU-Z have a header "
                       "in front that must be removed so the file starts with 55 AA.")
    if len(data) > 4 << 20:
        raise GpuError("That file is too large to be a video BIOS.")
    path = f"{ROM_DIR}/virtmenu-{addr.replace(':', '-')}.rom"
    os.makedirs(P(ROM_DIR), exist_ok=True)
    with open(P(path), "wb") as f:
        f.write(data)
    os.chmod(P(path), 0o644)
    log(f"Saved {path}")
    return path


# ------------------------------------------- hand-over while running (root)

def state_path(uuid):
    return P(f"{RUN_DIR}/{uuid}.json")


def save_state(uuid, state):
    write(f"{RUN_DIR}/{uuid}.json", json.dumps(state))


def sysfs(path, value, timeout=30):
    """Write to sysfs in a child, since a stuck driver blocks the writer forever."""
    p = subprocess.Popen(["/bin/sh", "-c", 'printf "%s\\n" "$1" > "$2"', "sh", value, P(path)],
                         stderr=subprocess.PIPE, text=True)
    try:
        _, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise GpuError(f"The kernel did not respond while changing {path}. The driver is probably "
                       "still busy.") from e
    if p.returncode:
        raise GpuError(f"Could not change {path}: {err.strip()}")


def active(unit):
    return run("systemctl", "is-active", unit)[1] == "active"


def device_nodes(addrs):
    """/dev files that belong to these PCI devices."""
    nodes = set()
    for a in addrs:
        base = P(f"/sys/bus/pci/devices/{a}")
        for p in glob.glob(base + "/drm/*"):
            nodes.add("/dev/dri/" + os.path.basename(p))
        for p in glob.glob(base + "/sound/card*"):
            n = os.path.basename(p)[4:]
            nodes |= {f"/dev/snd/controlC{n}"} | set(glob.glob(f"/dev/snd/*C{n}D*"))
        if current_driver(a) == "nvidia":
            nodes |= set(glob.glob("/dev/nvidia*"))
        if current_driver(a) == "amdgpu":
            nodes.add("/dev/kfd")
    return nodes


def holders(nodes):
    """{pid: name} of programs that have any of these files open."""
    out = {}
    for fd in glob.glob("/proc/[0-9]*/fd/*"):
        try:
            if os.readlink(fd) in nodes:
                pid = int(fd.split("/")[2])
                out[pid] = read(f"/proc/{pid}/comm")
        except OSError:
            continue
    # These two only hold files on behalf of sessions that are already closing.
    return {p: n for p, n in out.items() if p not in (1, os.getpid()) and n != "systemd-logind"}


def close_programs(addrs):
    """Get programs to let go of the hardware: wait first, then ask them to end, then end them. A card that is taken while in use can freeze the
    computer."""
    nodes = device_nodes(addrs)
    for sig, patience in ((None, 12), (signal.SIGTERM, 5), (signal.SIGKILL, 5)):
        busy = holders(nodes)
        for pid, name in busy.items():
            if sig:
                log(f"Closing {name} ({pid}), which is still using the hardware.")
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
        end = time.monotonic() + patience
        while busy and time.monotonic() < end:
            time.sleep(0.5)
            busy = holders(nodes)
        if not busy:
            return
    raise GpuError("These programs would not let go of the hardware: " + ", ".join(busy.values()))


def close_desktop(state, uuid):
    """End the desktop, so that the card is free for the VM. Every stopped service is noted before it stops, so that all come back also after a
    crash."""
    if active("display-manager.service"):
        log("Closing the desktop.")
        state["services"].append("display-manager.service")
        save_state(uuid, state)
        run("systemctl", "stop", "display-manager.service")
    for line in run("loginctl", "list-sessions", "--no-legend")[1].splitlines():
        sid = line.split()[0] if line.split() else ""
        if sid and run("loginctl", "show-session", sid, "-p", "Type", "--value")[1] in ("wayland", "x11"):
            run("loginctl", "terminate-session", sid)
    for unit in ("nvidia-persistenced.service", "nvidia-powerd.service"):
        if active(unit):
            state["services"].append(unit)
            save_state(uuid, state)
            run("systemctl", "stop", unit)


REACH = "virtmenu-reach.service"                # the same as reach.SERVICE, which can't be used here: reach.py needs this file


def pause_reach(state, uuid):
    """Stop showing this computer's own screen to other computers, see reach.py, until the card is handed over.

    While somebody looks, the helper has every card open, also those that show nothing. Without this, desktop_uses() took it for a program of the desktop and closed the
    desktop, with unsaved work in it, although no monitor was on the card. And systemd starts the helper anew when it is ended, so it could open the card again in the
    middle of the hand-over. The viewer loses the picture for some seconds. Where the VM takes the only card, it comes back with the card."""
    if active(REACH):
        log("Whoever looks at this computer's screen over VNC loses the picture for a moment.")
        state["services"].append(REACH)
        save_state(uuid, state)
        run("systemctl", "stop", REACH)


def desktop_uses(devs, addrs):
    """Why the desktop has to close before these cards can go, or "". A program that only plays sound on a card lets go by itself."""
    if not any(d.driver not in ("", "vfio-pci") for d in gpus(devs) if d.addr not in addrs):
        return f"{HOST} has no other graphics card, so the desktop closes while the VM runs."
    if any(devs[a].boot_vga or glob.glob(P(f"/sys/bus/pci/devices/{a}/graphics/fb*")) for a in addrs):
        return f"{HOST}'s text screen is on this card."
    # a list of all NVIDIA files is taken for each NVIDIA card, so another one in use counts, too
    busy = holders({n for n in device_nodes(addrs) if not n.startswith("/dev/snd/")})
    return f"These programs use the card: {', '.join(sorted(set(busy.values())))}." if busy else ""


def consoles(on):
    """Give the text consoles the card, or take it away from them."""
    for con in glob.glob(P("/sys/class/vtconsole/vtcon*")):
        rel = con[len(ROOT):]
        if "frame buffer" in read(rel + "/name") and read(rel + "/bind") != str(int(on)):
            try:
                sysfs(rel + "/bind", str(int(on)))
            except GpuError as e:
                log(str(e))


def qemu_processes():
    """The QEMU processes on this computer: [(pid, uuid, name, the PCI devices it was started with)]. libvirt can lose sight of one, for example after a crash,
    and a VM of another program, such as GNOME Boxes, is in a list of its own. Both hold their card all the same, and the process list shows them."""
    out = []
    for f in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            with open(f, "rb") as fh:
                args = fh.read().decode(errors="replace").split("\0")
        except OSError:                         # it ended this moment
            continue
        if "qemu" not in os.path.basename(args[0]):
            continue
        after = {a: b for a, b in zip(args, args[1:]) if a in ("-uuid", "-name")}      # noqa: B905  the last one has nothing after it
        name = re.sub(r"^guest=|,.*", "", after.get("-name", ""))
        # libvirt writes {"driver":"vfio-pci","host":"0000:04:00.0",…}, people write vfio-pci,host=04:00.0
        cards = {a if a.count(":") == 2 else "0000:" + a for arg in args if "vfio-pci" in arg
                 for a in re.findall(r"host\"?[:=]\"?((?:[0-9a-f]{4}:)?[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])", arg)}
        out.append((int(f.split("/")[2]), after.get("-uuid", ""), name, cards))
    return out


def wait_for_others(uuid, addrs):
    """Before the hardware is taken for this VM: make sure that no other VM has it. One that is just shutting down gets time to give it back.

    The note that a VM leaves in RUN_DIR says that it has the hardware. After a crash the note can stay, and then every start would be refused although nothing
    runs. So a note without a QEMU process does not count: the hardware goes back to Ubuntu first, as it would have done at the end of that VM."""
    for path in glob.glob(P(RUN_DIR + "/*.json")):
        st = {}
        for _ in range(60):                     # 30 seconds, because NVIDIA's driver takes a while to come back
            try:
                with open(path, encoding="utf-8") as f:
                    st = json.load(f)
            except FileNotFoundError:           # it has given everything back
                st = {}
            if not set(st.get("drivers", ())) & set(addrs) or st["uuid"] == uuid or any(u == st["uuid"] for _p, u, _n, _c in qemu_processes()):
                break
            time.sleep(0.5)
        if not set(st.get("drivers", ())) & set(addrs) or st["uuid"] == uuid:
            continue
        if any(u == st["uuid"] for _p, u, _n, _c in qemu_processes()):
            raise GpuError(f"Another running VM is using this hardware: {st['vm']}.")
        log(f"{st['vm']} does not run any more, but it never gave its hardware back. That is done now.")
        attach(st["uuid"])


def let_go(addrs, pids=()):
    """Free hardware that only counts as taken: end the QEMU processes that the person agreed to, and let libvirt look again which VMs run.
    pids come from the window, so each one has to be a QEMU process with this hardware."""
    if not addrs or not all(ADDR_RE.match(a) for a in addrs):
        raise GpuError("The request is not valid.")
    mine = {p: name for p, _u, name, cards in qemu_processes() if cards & set(addrs)}
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for p in [p for p in pids if p in mine and os.path.exists(f"/proc/{p}")]:
            log(f"Ending the QEMU process {p} ({mine[p] or 'without a name'}).")
            try:
                os.kill(p, sig)
            except ProcessLookupError:
                pass
        for _ in range(20):
            if not any(os.path.exists(f"/proc/{p}") for p in pids if p in mine):
                break
            time.sleep(0.5)
    # libvirt keeps its list of taken devices in memory and makes it again from the running VMs when its service starts. The VMs themselves keep running.
    for unit in ("virtqemud.service", "libvirtd.service"):
        if active(unit):
            log(f"Starting {unit} again. Running VMs keep running.")
            code, out = run("systemctl", "restart", unit)
            if code:
                raise GpuError(f"{unit} did not start again: {out}")


WHEEL_UNIT = "/etc/systemd/system/virtmenu-wheel.service"
# Python is called the same way as in virtmenu-gpu: -I keeps everything out that a person's own settings could bring in. ExecStopPost also runs after the
# service was killed, so that the click never stays taken. The rest takes away from the service what it does not need: it reads mice, and that is all.
WHEEL_SERVICE = """[Unit]
Description=Hands the click with the mouse wheel to virtual-virtman while it asks for it

[Service]
ExecStart=/usr/bin/python3 -I {program} serve {uid}
ExecStopPost=/usr/bin/python3 -I {program} back
Restart=on-failure
RestartSec=2
RuntimeDirectory=virtmenu-wheel
DevicePolicy=closed
DeviceAllow=char-input rw
CapabilityBoundingSet=CAP_CHOWN CAP_DAC_OVERRIDE
NoNewPrivileges=yes
PrivateNetwork=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict
RestrictAddressFamilies=AF_UNIX

[Install]
WantedBy=multi-user.target
"""


def wheel(on):
    """Set up the service of wheel_root.py for the person who asks, or remove it. It does nothing until virtual-virtman connects to it."""
    if not on:
        run("systemctl", "disable", "--now", "virtmenu-wheel.service")
        if os.path.exists(P(WHEEL_UNIT)):
            os.unlink(P(WHEEL_UNIT))
            run("systemctl", "daemon-reload")
        return
    # pkexec and sudo say who asked. Without either, it is root's own virtual-virtman.
    uid = int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or 0)
    write(WHEEL_UNIT, WHEEL_SERVICE.format(program=os.path.join(os.path.dirname(os.path.abspath(__file__)), "wheel_root.py"), uid=uid), 0o644)
    # restart and not start: the service may run already, for somebody else or in an older version
    for step in (["daemon-reload"], ["enable", "virtmenu-wheel.service"], ["restart", "virtmenu-wheel.service"]):
        code, out = run("systemctl", *step)
        if code:
            raise GpuError(f"The service for the wheel did not start: {out}")


def left_alone(devs):
    """The addresses that our udev rule really keeps from Ubuntu now. The file says it and not idle_cards(), because the person can skip or edit it.
    Nothing, when this start of the computer goes without the rule, or when Ubuntu would have no other card."""
    if "virtmenu_off" in read("/proc/cmdline"):
        return set()
    kept = set(re.findall(r'^KERNEL=="([0-9a-f:.]+)"', current_text(UDEV_RULE) or "", re.M))
    return kept if any(d.addr not in kept for d in gpus(devs)) else set()


def detach(plan):
    """Take the plan's hardware from the host. Undoes itself on failure."""
    uuid, addrs = plan["uuid"], plan["devices"]
    if not addrs:                               # USB only: libvirt does that by itself
        return
    devs = scan()
    for a in addrs:
        if a not in devs:
            raise GpuError(f"The device {a} is no longer in this computer. Run the setup again.")
        if devs[a].critical and a not in plan.get("vital", ()):         # it was not vital when the person set this up
            raise GpuError(f"{devs[a].name} was not handed over, because {HOST} needs it now: {devs[a].critical}. To give it to the VM all the same, set up passthrough again and agree there.")
    wait_for_others(uuid, addrs)
    devs = scan()                               # another VM may have given it back just now
    # attach() gives everything back to the driver that is noted here. A card that Ubuntu leaves alone stays with vfio-pci instead, also when Ubuntu got hold
    # of it once or has not been restarted since the setup. Otherwise the desktop would open it after this VM, and close at the next start.
    stay = left_alone(devs)
    state = dict(uuid=uuid, vm=plan["vm"], drivers={a: "vfio-pci" if a in stay else devs[a].driver for a in addrs},
                 modules=[], services=[], folders=[])
    save_state(uuid, state)
    try:
        code, out = run("modprobe", "vfio-pci")
        if code:
            raise GpuError(f"The vfio-pci driver did not load: {out}")
        close_disks(state, uuid, addrs)
        live_gpus = [devs[a] for a in addrs if devs[a].is_gpu and devs[a].driver not in ("", "vfio-pci")]
        if live_gpus:
            pause_reach(state, uuid)
        why = desktop_uses(devs, addrs) if live_gpus else ""
        if live_gpus and not why:
            log("Nothing on the screen uses this card, so the desktop stays open.")
        elif live_gpus:
            log(why)
            close_desktop(state, uuid)
            close_programs(addrs)
            consoles(False)
            for drv in ("simple-framebuffer", "efi-framebuffer", "vesa-framebuffer"):
                for d in glob.glob(P(f"/sys/bus/platform/drivers/{drv}/{drv}.*")):
                    sysfs(f"/sys/bus/platform/drivers/{drv}/unbind", os.path.basename(d))
            if any(d.driver == "nvidia" for d in live_gpus):
                unload_nvidia(state, uuid, devs, addrs)
        else:
            busy = [n for n in holders(device_nodes(addrs)).values()]
            if busy:
                log("In use until now by: " + ", ".join(busy))
        for a in addrs:
            if current_driver(a) != "vfio-pci":
                bind_vfio(a)
        if not why and REACH in state["services"]:      # the desktop stayed, so nothing else brings this one back now
            start_services(dict(services=[REACH]))
            state["services"].remove(REACH)
            save_state(uuid, state)
        if why and any(d.driver not in ("", "vfio-pci") for d in gpus(devs) if d.addr not in addrs):
            log("Reopening the desktop on the remaining GPU.")
            consoles(True)
            start_services(state)
            state["services"] = []
            save_state(uuid, state)
    except Exception as e:
        log(f"Hand-over failed: {e}")
        attach(uuid)
        raise
    # Safety net: if the VM never comes up and libvirt forgets to tell us, go back.
    run("systemd-run", "--quiet", "--collect", "--on-active=120", TOOL, "check", uuid)
    log(f"The hardware now belongs to {plan['vm']}.")


def close_disks(state, uuid, addrs):
    """Unmount what Ubuntu has open on disks that go to the VM, so that no file is damaged. Raises GpuError when something still uses one. What Ubuntu
    itself runs from can't be unmounted, and then the VM does not start."""
    run("sync")
    for a in addrs:
        disk, places = disk_use(a)
        if set(places) & set(SYSTEM_PLACES):    # no way around this, on purpose: see the top of disk_use.py
            raise GpuError(f"{HOST} itself runs from {disk}, so {state['vm']} can't have it, and does not start.")
        for folder in sorted(places, reverse=True):             # a folder inside another one comes first
            code, out = run("umount", folder)
            if code:
                raise GpuError(f"{folder} is on {disk}, which goes to {state['vm']}, but something still uses it. Close the files and programs that are open there, then start the VM again. {out}")
            state["folders"].append(folder)
            save_state(uuid, state)


NVIDIA_MODULES = ("nvidia_drm", "nvidia_uvm", "nvidia_modeset", "nvidia")


def unload_nvidia(state, uuid, devs, addrs):
    """Unload NVIDIA's driver, which otherwise holds on to the card. It takes several tries, because the driver's parts depend on each other."""
    if any(d.driver == "nvidia" and d.addr not in addrs for d in gpus(devs)):
        return                                  # another card still needs the driver
    state["modules"] = [m for m in NVIDIA_MODULES if os.path.isdir(P(f"/sys/module/{m}"))]
    save_state(uuid, state)
    out = ""
    for _ in range(10):
        for m in NVIDIA_MODULES:
            if os.path.isdir(P(f"/sys/module/{m}")):
                out = run("modprobe", "-r", m)[1] or out
        if not os.path.isdir(P("/sys/module/nvidia")):
            return
        time.sleep(1)
    raise GpuError(f"The NVIDIA driver is still in use and could not be unloaded. {out}")


def bind_vfio(addr):
    """Hand a device to vfio-pci, the driver that keeps it for a VM."""
    base = f"/sys/bus/pci/devices/{addr}"
    sysfs(base + "/driver_override", "vfio-pci")
    if current_driver(addr):
        sysfs(base + "/driver/unbind", addr)
    sysfs("/sys/bus/pci/drivers_probe", addr)
    if current_driver(addr) != "vfio-pci":
        raise GpuError(f"{addr} could not be taken for the VM.")


def start_services(state):
    # nvidia services first, the desktop last
    for unit in reversed(state["services"]):
        run("systemctl", "start", "--no-block", unit)


def attach(uuid):
    """Give hardware back to the host. Keeps going past errors on purpose."""
    path = state_path(uuid)
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        state = json.load(f)
    if any(drv not in ("", "vfio-pci") for drv in state["drivers"].values()):       # the rest stays free for the next VM
        log(f"Returning hardware from {state['vm']} to {HOST}.")

    def attempt(fn, *args):
        try:
            fn(*args)
        except (GpuError, OSError) as e:
            log(str(e))

    for a, drv in state["drivers"].items():
        if drv == "vfio-pci":
            continue
        base = f"/sys/bus/pci/devices/{a}"
        attempt(sysfs, base + "/driver_override", "")
        if current_driver(a) == "vfio-pci":
            attempt(sysfs, base + "/driver/unbind", a)
    for m in reversed(state["modules"]):
        run("modprobe", m)
    for a, drv in state["drivers"].items():
        if drv not in ("", "vfio-pci") and current_driver(a) != drv:
            run("modprobe", drv)                # a harmless no-op for built-in drivers
            if current_driver(a) != drv:
                attempt(sysfs, "/sys/bus/pci/drivers_probe", a)
            if current_driver(a) != drv:
                log(f"{a} did not return to {drv}. Restart this computer if something is missing.")
    if state.get("folders"):                    # a setup from an older version has no such list
        run("udevadm", "settle", "--timeout=10")                # the disk needs a moment to turn up again
        for folder in reversed(state["folders"]):               # the outer folder first
            if run("mount", folder)[0]:
                log(f"{folder} was not opened again, because /etc/fstab does not name it. Open the disk in Files.")
    consoles(True)
    start_services(state)
    os.unlink(path)


def hook(argv, xml):
    """Called by libvirt: qemu <vm> <operation> <sub-operation> <extra>."""
    op = tuple(argv[1:3])
    if op not in (("prepare", "begin"), ("started", "begin"), ("release", "end")):
        return
    from . import card_reset, disk_use
    root = ET.fromstring(xml)
    uuid = root.findtext("uuid", "")
    if op == ("started", "begin"):
        own_cores(op, root, uuid)
        return
    if op == ("release", "end"):
        disk_use.passed(uuid, off=True)
    else:
        disk_use.gate(root)                     # first of all, before anything changes. It raises GpuError, and then libvirt does not start the VM
    from . import usb_driver
    try:
        hand_over(op, xml, root, uuid, card_reset)
        if op == ("prepare", "begin"):          # last, so that nothing can fail after it and leave this computer without its keyboard
            try:
                usb_driver.for_vm(root)
                usb_driver.tell_service()
            except Exception as e:              # QEMU then takes the devices by itself, as it does without us
                log(f"The USB drivers were not taken off first: {e}")
    except BaseException:
        disk_use.passed(uuid, off=True)
        raise
    finally:
        if op == ("release", "end"):            # also for what was added while the VM ran, which is not in this XML
            try:
                usb_driver.after_vm()
            except Exception as e:              # the VM is off either way, and what comes after this must still happen
                log(f"The USB drivers were not put back: {e}")
            own_cores(op, root, uuid)
    if op == ("prepare", "begin"):
        disk_use.passed(uuid)


def own_cores(op, root, uuid):
    """VMs with cores of their own: keep everything else off them while they run, see cores.py. A VM runs without that as well, only not as smoothly, so
    nothing that goes wrong here may stop it."""
    from . import cores
    try:
        if op == ("started", "begin"):
            cores.settle(log, event=(uuid, root))
        else:
            cores.settle(log, gone=uuid)
    except Exception as e:
        log(f"The cores of the VMs that run could not be sorted: {e}")


def hand_over(op, xml, root, uuid, card_reset):
    """The rest of the hook: the hardware goes to the VM and comes back, with everything that belongs to it."""
    owned = [a for a in map(_hostdev_addr, root.findall("devices/hostdev")) if a]
    if op == ("prepare", "begin"):
        from . import bootlog, sound
        distro.open_folders()
        sound.ready(xml)
        try:
            bootlog.ready(root)
        except OSError as e:                    # no reason to keep a VM from starting
            log(f"The file for the boot messages could not be made: {e}")
        try:
            link_still_open(xml)
        except Exception as e:                  # no reason either
            log(f"The firewall could not be looked at for the private network: {e}")
    if op == ("release", "end"):
        try:
            attach(uuid)
        finally:
            free_window(uuid)
            card_reset.awake(owned)             # vfio-pci lets a card sleep as soon as its VM is off
        return
    card_reset.awake(owned)
    plan = load_plans().get(uuid)
    if plan is None:
        return
    # A VM can be started without its card for once, see Host.start_once(). Only what it really gets now is taken from Ubuntu.
    left_out = bool(plan["devices"]) and not set(plan["devices"]) & set(owned)
    notes = [] if left_out else follow(plan, scan())[1]     # what is left out may just as well be gone from the computer
    if notes:
        raise GpuError(f"The hardware in this computer changed. {' '.join(notes)} Open Hardware passthrough for "
                       f"{plan['vm']} in virtual-virtman and set it up again.")
    if plan.get("window"):
        ready_window(plan)
    if left_out:
        log(f"{plan['vm']} starts without its hardware this time.")
        return
    plan = {**plan, "devices": [a for a in plan["devices"] if a in owned]}
    if plan.get("own_hook"):
        log("Your own hook hands the hardware over.")
    else:
        detach(plan)


def connect():
    """The connection to libvirt, with an error that says what is wrong."""
    import libvirt
    try:
        return libvirt.open(URI)
    except libvirt.libvirtError as e:
        raise GpuError(f"libvirt is not reachable: {e}") from e


USAGE = """usage: virtmenu-gpu COMMAND

  scan            list PCI devices and IOMMU groups
  check-system    show whether this computer is ready for passthrough
  plans           show the current setup
  undo VM|all     remove passthrough (works from a text console or recovery mode)
  disk-look VM-UUID               say EMPTY if nothing was ever written to the VM's disks
  helper-put VM-UUID [now] [over] [drivers], helper-remove VM-UUID
                  "now": say LATER and change nothing if the VM is on and has no guest agent
                  "over": write over a helper of the same version, too. A newer one always stays
                  put the picture helper into a VM, or take it out; with
                  "drivers", Fedora's virtio drivers go into a Windows VM too
  share VM-UUID, share-off VM-UUID
                  give a VM the network card that brings it this computer's
                  mouse and keyboard, or take it out
  share-port on|off [port]
                  open or close port 24800, or another one, in this computer's firewall, for Deskflow and Barrier
  usb-take PORT [whole], usb-back
                  take this computer's driver off the USB device in a port, such as
                  1-9, before a VM gets it; "whole" unloads the driver, now and in
                  future. usb-back puts back what no VM has any more
  drivers-get [VERSION]           download Fedora's virtio drivers for Windows, the newest without VERSION
  drivers-look VM-UUID            say which of them a Windows VM has
  drivers-put VM-UUID [VERSION]   put them into a Windows VM
  card-reset ADDRESS
                  reset a card that no running VM uses, such as 0000:01:00.0
  let-go ADDRESS,… [PID …]
                  free hardware that counts as taken although its VM is off, and
                  end these QEMU processes that still have it
  disk-users FILE show which programs have a VM's disk open
  settings-out, settings-in
                  root's part of the backup of all settings. Use virtmenu-settings instead
  cores-off       let this computer use the cores of VMs that run, until the next VM starts or stops
  release         give back cards that an older version kept for VMs in general
  report          print everything useful for finding a problem, without passwords
  bridge create|remove
                  make the network bridge br0 on the wired connection, or take it away
  net-restart NETWORK, dev-restart DEVICE
                  restart a network of libvirt, or a bridge or network card, with the VMs on it
  net-remove BRIDGE [anyway]
                  remove a bridge other than br0. Its network card keeps this computer connected. "anyway" also removes one whose card can't be
                  put back for sure
  net-forget DEVICE
                  remove the settings saved for a network card, which then connects by itself
  net-save DEVICE|UUID
                  save settings for a network card or a remembered Wi-Fi network that is not connected now
  home-net add|remove ADDRESS|show|off   let Windows computers call this one through WireGuard
  mesh-setup install|check NAME, mesh-setup remove [--data]
                  set up a MeshCentral server here, behind the nginx that runs already, or take it away
  sound-port on|off
                  let home networks and VMs through the firewall to shared speakers and microphones
  usb-door        the service for USB devices of other computers. Only systemd can start it, see virtmenu-usb.service
  reach near|near-off
                  show this computer's own screen to the computers joined with Connect,
                  through SSH, or no longer. It opens nothing on the network
  reach on|login-off
                  show it to any VNC viewer. "on" reads the login from its input:
                  {"name": "…", "password": "…"}, and if wanted "port": 5950 and
                  "old": "…", a password for viewers without encryption
  reach off|show  turn off both, or print what is on
  wheel on|off    let virtual-virtman have the click with the wheel on this computer's
                  desktop, for the person who asks, or never again
  password never|ask
                  never ask your account for the password when virtual-virtman changes something as root, or ask again.
                  "ask all" is for all accounts
  keep            stay and do what the window orders, so that it asks for the password once, see permission.py
  look-in FOLDER  read the files in a backup, for the window, which asks in JSON
  look-image      read and change files in disk images, for the window, which asks in JSON
  selinux-blocks  for the installer: ends with 0 when SELinux keeps libvirt from running hooks, else with 1
  open-pairing    let other computers ask for a code through the firewall, see virtmenu-pair
  open-folders    let the group libvirt see libvirt's hooks and boot messages, where only root may (Fedora)
  restore         return handed-over hardware to this computer right now
"""


def replaced():
    """Whether the old package, virtmenu, asks this, while virtual-virtman takes its place. Its removal script takes passthrough away from all VMs, because it can't know that the
    program stays under another name. dpkg says for which package a script runs. rpm doesn't, so our own %pre leaves a sign, see rpm/virtmenu.spec."""
    return os.environ.get("DPKG_MAINTSCRIPT_PACKAGE") == "virtmenu" or os.path.exists(P("/run/virtual-virtman-takes-over"))


def main(argv):
    """The command line of the root tool. What only reads works without root. "REBOOT" or "READY" as the last word tells the window how to go on."""
    cmd, args = (argv[0] if argv else "help"), argv[1:]
    if cmd in ("undo", "wheel", "reach", "cores-off") and replaced():
        print("READY")
        return 0
    try:
        if cmd == "scan":
            devs = scan()
            if args == ["--json"]:
                print(json.dumps([d.to_dict() for d in devs.values()]))
            else:
                for d in devs.values():
                    print(f"{d.addr}  group {d.group or '-':>3}  {d.driver or '-':<14} {d.kind}: {d.name}")
        elif cmd == "check-system":
            for level, title, detail in checks():
                print(f"[{level:>4}] {title}: {detail}")
        elif cmd == "plans":
            print(json.dumps(load_plans(), indent=1))
        elif cmd in ("help", "-h", "--help"):
            print(USAGE)
        elif cmd == "reach" and args in (["show"], ["door"]):       # everybody may ask, and the part that talks to the viewers is not root on purpose
            from . import reach
            reach.command(args, None)
        elif os.geteuid() != 0 and not ROOT:
            raise GpuError("Run this with sudo.")
        elif cmd == "apply":
            edits = json.loads(sys.stdin.read(4 << 20) or "{}") if "edits" in args[1:] else {}
            print("REBOOT" if apply(json.loads(args[0]), connect(), edits) else "READY")
        elif cmd == "selinux-blocks":
            return 0 if distro.hooks_blocked() else 1
        elif cmd == "open-folders":
            distro.open_folders()
        elif cmd == "images":
            from . import intent
            intent.refresh()
            print("READY")
        elif cmd == "let-go" and args and all(re.fullmatch(r"\d+", a) for a in args[1:]):
            let_go(args[0].split(","), [int(a) for a in args[1:]])
            print("READY")
        elif cmd == "disk-users" and len(args) == 1:
            from . import disk_use
            print(disk_use.list_users(args[0]))
        elif cmd == "cores-off":
            from . import cores
            cores.settle(log, nobody=True)
            print("READY")
        elif cmd == "release":
            from . import intent
            print("REBOOT" if intent.release() else "READY")
        elif cmd == "build":
            from . import builder
            builder.serve(sys.stdin, connect)
        elif cmd == "look-in" and len(args) == 1:
            from . import inside_backup
            return inside_backup.serve(os.path.abspath(args[0]), sys.stdin, lambda a: print(json.dumps(a), flush=True), int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or 0))
        elif cmd == "look-image" and not args:
            from . import inside_image
            return inside_image.serve(sys.stdin, lambda a: print(json.dumps(a), flush=True), int(os.environ.get("PKEXEC_UID") or os.environ.get("SUDO_UID") or 0))
        elif cmd == "net-restart" and len(args) == 1:
            from . import net_change
            net_change.restart(connect(), args[0], sys.stdin.read())
            print("READY")
        elif cmd == "dev-restart" and len(args) == 1:
            from . import net_change
            net_change.net_restart(args[0], sys.stdin.read())
            print("READY")
        elif cmd == "net-forget" and len(args) == 1:
            from . import net_change
            net_change.card_reset(args[0])
            print("READY")
        elif cmd == "net-remove" and args and args[1:] in ([], ["anyway"]):
            from . import net_change
            net_change.net_remove(args[0], len(args) == 2)
            print("READY")
        elif cmd == "net-save" and len(args) == 1:
            from . import net_change
            net_change.net_save(args[0], sys.stdin.read())
            print("READY")
        elif cmd == "mesh-setup" and args:
            from . import mesh_setup
            return mesh_setup.main(args)
        elif cmd == "home-net" and args:
            from . import home_net
            return home_net.main(args)
        elif cmd == "bridge" and args and args[0] in ("create", "remove"):
            from . import bridge
            getattr(bridge, args[0])()
            print("READY")
        elif cmd == "picture" and len(args) in (2, 3) and args[2:] in ([], ["direct"]):
            show_picture(args[0], args[1], connect(), private=len(args) == 2)
            print("READY")
        elif cmd == "share" and args and UUID_RE.match(args[0]):
            print("RESTART" if share_link(args[0], connect()) else "READY")
        elif cmd == "share-port" and args and args[0] in ("on", "off") and all(re.fullmatch(r"\d{4,5}", a) and 1024 <= int(a) <= 65535 for a in args[1:]):
            share_port(args[0] == "on", *map(int, args[1:2]))
            print("READY")
        elif cmd == "sound-port" and args in (["on"], ["off"]):         # for shared speakers and microphones, see patchwire.py
            for proto in ("tcp", "udp"):
                share_port(args[0] == "on", 47800, proto)
            print("READY")
        elif cmd == "usb-take" and args and args[1:] in ([], ["whole"]):
            from . import usb_driver
            if not usb_driver.PORT.fullmatch(args[0]):
                raise GpuError("This is not a USB port.")
            if usb_driver.model(args[0]) == ":":        # pulled out since the person pressed Add
                raise GpuError("There is no device in this USB port any more.")
            if args[1:]:
                usb_driver.whole(usb_driver.model(args[0]))
            usb_driver.take([args[0]])
            print("READY")
        elif cmd == "usb-door" and not args:    # the service for USB devices of other computers, started by systemd
            from . import usb_door
            usb_door.main()
        elif cmd == "usb-back" and not args:
            from . import usb_driver
            for port in usb_driver.resting():   # who asks for this wants it now
                usb_driver.rest(port, 0)
            usb_driver.give_back()
            print("READY")
        elif cmd == "wheel" and args in (["on"], ["off"]):
            wheel(args[0] == "on")
            print("READY")
        elif cmd == "share-off" and args and UUID_RE.match(args[0]):
            share_unlink(args[0], connect())
            print("READY")
        elif cmd == "keep" and not args:
            from . import permission
            import socket
            try:
                door = socket.socket(fileno=0)
                door.getpeername()              # a terminal, a pipe or a file is no socket, and one without another end is of no use
            except OSError:
                raise GpuError("Only virtual-virtman's window can start this.") from None
            permission.serve(door)
        elif cmd == "password" and args in (["never"], ["ask"], ["ask", "all"]):
            from . import permission
            permission.let(args[0] == "never", None if args[1:] else permission.asker())
            print("READY")
        elif cmd == "report":
            from . import debug
            print(debug.root_report())
        elif cmd == "drivers-get":
            from . import drivers
            drivers.get(*args[:1])
            print("READY")
        elif cmd == "disk-look" and args and UUID_RE.match(args[0]):
            from . import empty
            xml, devs = connect().lookupByUUIDString(args[0]).XMLDesc(0), scan()
            given = [devs.get(a) for a in map(_hostdev_addr, ET.fromstring(xml).findall("devices/hostdev")) if a]
            # Class 1 is storage, for example an NVMe drive that belongs to the VM alone.
            print("EMPTY" if empty.no_system(xml, any(d is None or d.cls >> 8 == 1 for d in given)) else "READY")
        elif cmd in ("drivers-look", "drivers-put") and args and UUID_RE.match(args[0]):
            from . import drivers, guest
            conn = connect()
            dom = conn.lookupByUUIDString(args[0])
            if cmd == "drivers-look":
                guest.look(dom)
            else:
                version = drivers.get(*args[1:2])
                guest.put_drivers(dom, version)
                if args[0] in load_plans():
                    remember_drivers(args[0], version)
                print(link_ready(dom))          # for every VM, because one without a plan can have such a card, too, and nothing would tell why it stays slow
            print("READY")
        elif cmd == "link-look" and args and UUID_RE.match(args[0]):
            print(link_ready(connect().lookupByUUIDString(args[0])))
            print("READY")
        elif cmd == "link-fast" and args and UUID_RE.match(args[0]):
            conn = connect()
            faster_link(conn, conn.lookupByUUIDString(args[0]))
            print("READY")
        elif cmd == "migrate":
            migrate(connect())
        elif cmd in ("helper-put", "helper-remove") and args and UUID_RE.match(args[0]):
            from . import guest
            put, conn = cmd == "helper-put", connect()
            dom = conn.lookupByUUIDString(args[0])
            version = ""
            if "drivers" in args[1:]:
                from . import drivers
                version = drivers.get()
            # With "over" the same version goes in again, because the person pressed the button and may have a reason. But without a guest agent
            # the VM would have to be shut down for that, and a helper that answers and is new enough is not worth it.
            if put and not version and dom.isActive() and (there := guest.answers(dom)) and \
                    there >= (ours := guest.our_version(guest.likely_system(dom))) and \
                    ("over" not in args[1:] or there > ours or not guest.Agent(dom).system()):
                log(f"The helper runs in {dom.name()} already, so nothing was installed.")
                remember_helper(args[0], True, system=guest.likely_system(dom))
                print("READY")
            elif "now" in args[1:] and dom.isActive() and not guest.Agent(dom).system():
                log("No guest agent answers. Looking at the VM's disk without changing it. This takes a moment.")
                guest.reachable(dom)            # else the VM would go down for nothing
                print("LATER")                  # it has to be off first
            else:
                try:
                    system, _name = guest.change(dom, put, version, "over" in args[1:])
                except guest.NeedsDisc:
                    if put:
                        print("DISC", flush=True)       # for the log: only the helper disc can help
                    raise
                remember_helper(args[0], put, version if system == "windows" else "", system)
                if version and system == "windows":
                    print(link_ready(dom))
                print("READY")
        elif cmd == "undo" and args:
            uid = next((u for u, p in load_plans().items() if args[0] in (u, p["vm"])), args[0])
            try:
                conn = connect()
            except (GpuError, ImportError) as e:
                if uid != "all":
                    raise GpuError(str(e)) from e
                log(f"{e}\nThe VMs keep their hardware entries; {HOST}'s own settings are undone.")
                conn = None
            print("REBOOT" if undo(uid, conn) else "READY")
        elif cmd == "settings-out":             # for the backup of all settings. Base64, because the caller reads text
            import base64
            from . import settings_root
            print(base64.b64encode(settings_root.collect()).decode())
        elif cmd == "settings-in":
            from . import settings_root
            reboot, wrong = settings_root.bring(json.loads(sys.stdin.read(settings_root.MOST * 2) or "{}"))
            print("".join(f"NOTE {w}\n" for w in wrong) + ("REBOOT" if reboot else "READY"))
        elif cmd == "sound-jack":
            from . import sound
            sound.set_up_jack()
            print("READY")
        elif cmd == "sound-host" and args and args[0] in ("on", "off"):
            from . import host_sound
            host_sound.change(args[0])
            print("READY")
        elif cmd == "share-vms" and (args == ["off"] or len(args) == 2 and args[0] == "on" and re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]{60,80}( [\w.@ -]*)?", args[1])):
            from . import ssh_server
            ssh_server.share_vms(args[0] == "on", *args[1:])
            print("READY")
        elif cmd == "open-pairing":
            from . import ssh_server
            ssh_server.pairing_port(True)
            print("READY")
        elif cmd == "reach":
            from . import reach
            reach.command(args, sys.stdin)
        elif cmd == "awake" and args and args[0] in ("on", "off"):
            print("REBOOT" if keep_awake(args[0] == "on") else "READY")
        elif cmd == "card-reset" and args:
            from . import card_reset
            card_reset.reset(args[0])
            print("READY")
        elif cmd == "inside" and args and args[0] in ("on", "off"):
            from . import nested
            nested.limit(args[0] == "on")
            print("READY")
        elif cmd == "free":                     # after an installation or an update
            free_window()
            keep_memory()
        elif cmd == "tools-disc":               # from the package, after an installation or an update
            from . import tools_disc
            tools_disc.make()
        elif cmd == "dump-rom":
            print("ROM " + dump_rom(args[0]))
        elif cmd == "import-rom" and ADDR_RE.match(args[0]):
            print("ROM " + save_rom(sys.stdin.buffer.read((4 << 20) + 1), args[0]))
        elif cmd == "hook":
            hook(args, sys.stdin.read())
        elif cmd == "check":
            if os.path.exists(state_path(args[0])):
                import libvirt
                try:
                    alive = connect().lookupByUUIDString(args[0]).isActive()
                except libvirt.libvirtError:
                    alive = False
                if not alive:
                    log("The VM is not running.")
                    attach(args[0])
        elif cmd == "restore":
            for path in glob.glob(P(RUN_DIR + "/*.json")):
                uid = os.path.basename(path)[:-5]
                try:
                    running = connect().lookupByUUIDString(uid).isActive()
                except Exception:
                    running = False
                if running:
                    raise GpuError("The VM is still running. Shut it down first.")
                attach(uid)
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except GpuError as e:
        print(f"virtmenu: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        import traceback
        log(f"Unexpected problem: {type(e).__name__}: {e}")
        log(traceback.format_exc())
        print(f"virtmenu: {e}", file=sys.stderr)
        return 1
    return 0
