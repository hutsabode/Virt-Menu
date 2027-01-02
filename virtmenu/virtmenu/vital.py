"""What Ubuntu itself loses when a VM takes hardware: its own disk, its screen, its network, its keyboard and mouse, or a part of the chipset.

Nothing here draws anything and nothing is refused. The program says plainly what will happen, and the person decides. The answers come from what
the kernel says about this computer and not from the AI's model, so that the warning is reliable and is also there when no model is installed.

This runs as root as well, see gpu.prepare(), so it uses the standard library only until a question about USB devices comes up.
"""
import glob
import os
from collections import namedtuple

from . import gpu
from .distro import HOST

# key: what kind of loss it is, so that a warning which is on the screen already is not given twice. text: for the person.
# grave: Ubuntu probably stops working or cannot be controlled any more. The window then asks "Do it anyway?" before it goes on.
# addr: the device that it is about, or "" when it is about several.
Loss = namedtuple("Loss", "key text grave addr")


def listed(names):
    """A, B and C."""
    names = list(dict.fromkeys(names))          # two equal cards are named once
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


def behind(path, addrs):
    """Whether something in /sys hangs on one of these PCI devices. The kernel's real path of a device names every device on the way to it."""
    real = os.path.realpath(gpu.P(path)) + "/"
    return any(f"/{a}/" in real for a in addrs)


# ---------------------------------------------------------------- the disks

def about_disk(d):
    """The loss of the disks behind this device, or None when Ubuntu uses none of them."""
    disk, places = gpu.disk_use(d.addr)
    if not disk:
        return None
    if set(places) & set(gpu.SYSTEM_PLACES):
        where = listed([{"swap": "its swap space"}.get(p, p) for p in places if p in gpu.SYSTEM_PLACES])
        return Loss("disk", f"{d.name} ({d.addr}) holds {HOST} itself: the disk {disk} is in use as {where}. The VM never starts with it, because that would destroy "
                    "files and freeze this computer.", True, d.addr)
    if not places:                              # ZFS spreads over disks without saying so in the list of mounts
        return Loss("disk", f"{HOST} may be using the disk {disk} on {d.name} ({d.addr}). It is part of a combined or ZFS drive, and virtual-virtman cannot see what is on it. If {HOST} needs "
                    "it, this computer can freeze when the VM starts, and files can be damaged.", True, d.addr)
    return Loss("disk", f"{HOST} uses the disk {disk} on {d.name} ({d.addr}) as {listed(places)}. virtual-virtman closes it there before the VM starts and opens it again afterwards. While files "
                "on it are open, the VM does not start. A VM whose own disk is kept there cannot start either.", False, d.addr)


def note(d):
    """A few words for the line of a device in a list, or "" when Ubuntu does not depend on it."""
    if not d.critical:
        return ""
    _disk, places = ("", []) if d.chipset else gpu.disk_use(d.addr)
    if places and not set(places) & set(gpu.SYSTEM_PLACES):
        return f"{HOST} uses it as {listed(places)}"
    return f"vital to {HOST}: {d.critical}"


# ---------------------------------------------------------------- the network

def uplinks():
    """{network connection: the real cards below it} for every way that leads out of this computer, by the kernel's list of routes."""
    names = set()
    for line in gpu.read("/proc/net/route").splitlines()[1:]:
        f = line.split()
        if len(f) > 7 and f[1] == f[7] == "00000000":           # to everywhere, with an empty mask
            names.add(f[0])
    for line in gpu.read("/proc/net/ipv6_route").splitlines():
        f = line.split()
        if len(f) > 9 and f[0] == "0" * 32 and f[1] == "00" and f[9] != "lo":
            names.add(f[9])

    def cards(name, seen):
        """A bridge, a bond or a VPN is no card. The kernel names what is below it."""
        if name in seen:
            return set()
        seen.add(name)
        base = f"/sys/class/net/{name}"
        below = [os.path.basename(p)[len("lower_"):] for p in glob.glob(gpu.P(base + "/lower_*"))]
        return {name} if os.path.exists(gpu.P(base + "/device")) else {c for b in below for c in cards(b, seen)}
    return {n: cards(n, set()) for n in sorted(names)}


def about_network(devs, addrs, ports):
    """The loss of Ubuntu's way to the network. ports: the USB devices that go to the VM, by the port they are in."""
    ways = {n: c for n, c in uplinks().items() if c}            # a way without a card, such as a VPN, needs one of the others
    taken = {c for cs in ways.values() for c in cs if behind(f"/sys/class/net/{c}/device", [*addrs, *ports])}
    lost = [n for n, cs in ways.items() if cs <= taken]
    if not lost:
        return []
    who = [devs[a] for a in addrs if any(behind(f"/sys/class/net/{c}/device", [a]) for c in taken)]
    name, addr = listed([d.name for d in who]) or "a USB device", who[0].addr if len(who) == 1 else ""
    if len(lost) < len(ways):
        return [Loss("network", f"{HOST} loses the network connection {listed(lost)} on {name}. It still has {listed([n for n in ways if n not in lost])}.", False, addr)]
    return [Loss("network", f"{HOST}'s only network connection is on {name}. While the VM runs, {HOST} has no internet, the other VMs that use its network have none either, and nobody "
                 "can reach this computer from another one.", True, addr)]


# ---------------------------------------------------------------- keyboard, mouse and other USB devices

# Where a desktop opens the drives that a person plugs in. What is in use anywhere else belongs to the system.
OPENED = ("/media/", "/run/media/", "/mnt/")


def usb_here():
    """The USB devices of this computer, see usb.plugged(). Nothing when they cannot be read, because a warning must never stop the page."""
    from . import usb                           # not at the top: it needs libvirt, which root's program loads only when it uses it
    try:
        return usb.plugged()
    except (OSError, ValueError):
        return []


def usb_behind(port, addrs):
    """Whether the USB device in this port belongs to a USB controller that goes to the VM."""
    return behind(f"/sys/bus/usb/devices/{port}", addrs)


def about_usb(devs, addrs, usb, screen_left):
    """(losses, ports that go to the VM). usb: [{vendor, product}] that go as single devices. screen_left: Ubuntu keeps a graphics card."""
    here, models = usb_here(), {(u["vendor"], u["product"]) for u in usb}
    single = [d for d in here if (d["vendor"], d["product"]) in models]
    gone = [d for d in here if d in single or usb_behind(d["port"], addrs)]
    out = []
    # Without a screen for Ubuntu, the keyboard and mouse belong with the VM: that is how the person controls it. A laptop has its own besides.
    if screen_left and not gpu.is_laptop():
        none = [k for k in ("keyboard", "mouse") if any(k in d["kinds"] for d in here) and all(d in gone for d in here if k in d["kinds"])]
        if none:
            out.append(Loss("control", f"The VM gets every {' and every '.join(none)} of this computer, so you cannot control {HOST} while it runs. They come back when the VM is shut down "
                            "from inside it.", True, ""))
    radio = [d["name"] for d in gone if "Bluetooth" in d["kinds"]]
    if radio:
        out.append(Loss("bluetooth", f"{listed(radio)} goes to the VM. Everything that is connected to {HOST} by Bluetooth loses the connection, such as a keyboard, a mouse or headphones.",
                        False, ""))
    for d in single:                            # drives behind a whole USB controller are found by about_disk()
        drives = d["drives"] or {}
        folders = [f for _part, f in drives.get("mounted", ()) if not f.startswith(OPENED)]
        if folders or drives.get("deep"):
            out.append(Loss("disk", f"{HOST} needs the drive in {d['name']} itself" + (f" and uses it as {listed(folders)}" if folders else ": an encrypted or combined drive or swap space on "
                            "it is open") + ". Files on it can be damaged when the VM takes it.", True, ""))
    return out, [d["port"] for d in single]


# ---------------------------------------------------------------- all of it

def losses(devs, addrs, usb=()):
    """Everything vital that Ubuntu loses to a VM with this hardware: [Loss], the gravest first. addrs: all PCI devices that go, with their whole
    groups, see gpu.expand(). usb: single USB devices as [{vendor, product}]."""
    addrs = [a for a in addrs if a in devs]
    out = []
    for a in addrs:
        d = devs[a]
        if d.chipset:
            out.append(Loss("chipset", f"{d.name} ({a}) is part of the motherboard's chipset. Without it, {HOST} can lose sensors, power control or other devices, or freeze, and the VM may "
                            "not start with it.", True, a))
        elif d.critical and (loss := about_disk(d)):
            out.append(loss)
    cards, left = [devs[a] for a in addrs if devs[a].is_gpu], [d for d in gpu.gpus(devs) if d.addr not in addrs]
    if cards and not left:                      # the usual thing with a single card, so it is said but not asked
        out.append(Loss("screen", f"{listed([d.name for d in cards])} {'is' if len(cards) == 1 else 'are'} all that {HOST} has for its screen. Its desktop and every open program close "
                        "when the VM starts, and the desktop comes back when the VM stops.", False, ""))
    more, ports = about_usb(devs, addrs, usb, bool(left))
    out += about_network(devs, addrs, ports) + more
    return sorted(out, key=lambda x: not x.grave)


SHORT = {"disk": "a disk that is in use", "network": "a network connection", "control": "the keyboard or mouse", "chipset": "a part of the motherboard's chipset",
         "bluetooth": "Bluetooth", "screen": "the graphics card of its screen"}


def headline(found):
    """One line for the top of the warnings. The lines below it have the details, so they are not repeated there."""
    return f"Careful: this VM takes something that {HOST} needs: {listed([SHORT[x.key] for x in found])}. The advice below says what happens. You can still go on." if found else ""


def words(found):
    """All of it as one text for the AI's page, or "" when nothing vital goes."""
    if not found:
        return ""
    return "\n".join([f"Careful: this VM takes something that {HOST} needs. You can still go on.", *("•  " + x.text for x in found)])
