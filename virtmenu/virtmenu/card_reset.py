"""Start a card for VMs afresh, without powering the computer off.

A card can keep a bad state when its VM ends: the next start gives no picture on its monitor, or the
card does not start at all. Linux can reset everything behind the PCI bridge that the card hangs on,
which is as close to a power cycle as a running computer gets. That is only safe when nothing uses
the card, and when the card still answers: a card that is stuck in deep sleep can block programs for
minutes, so it is left alone then.
"""
import glob
import os
import subprocess

from . import gpu
from .distro import HOST

ANSWER = 100            # Linux itself gives a sleeping card about 65 seconds
STUCK = ("{name} does not answer any more, so a reset can't help and could make this computer hang. Shut the computer down, "
         "turn off its power supply for half a minute, and start it again.")

# What the person reads before such a card is used again, see note_failed(). It happened on 1 January 2027: a Radeon RX 6800 XT whose driver had given up was reset and handed to a VM once more, and half a
# minute later the whole computer reset itself ("data fabric sync flood"). That the card did it is very likely and not proven, so the words say "can"
CRASH = "Giving this card to a VM again, or resetting it, can crash the whole computer. Unsaved work here and in all VMs would be lost, and files can be damaged."
# The same Radeon ran in a Windows VM three hours after that crash, and the computer had only restarted in between. So a restart can be enough. That was seen once, and the words don't promise it
SAFE = ("The safe way: save your work, shut down all VMs and then {computer}, take its power away for about a minute, and start it again. A restart alone may help, but it is less sure, because the card keeps its power.")


def safe_way():
    """SAFE for this computer. In a VM, turning that VM off changes nothing for the card, so it names the one outside."""
    return SAFE.format(computer="the real computer, outside this VM" if gpu.in_vm() else "this computer")


def boot():
    """What is different after each start of this computer."""
    return gpu.read("/proc/sys/kernel/random/boot_id").strip()


def failed(known, addr):
    """{"vm", "error"} when a VM's driver could not start this card since this computer was started, else None. known: cfg["cards_failed"].
    Linux can't tell a restart from a full power-off. So the note ends with either, and safe_way() says which one helps."""
    found = known.get(addr)
    return found if found and found.get("boot") == boot() else None


def note_failed(known, addrs, vm, error):
    """cfg["cards_failed"] with these cards in it. It is about the card and not about the VM, so it counts for every VM that has the card. Notes from before the last start drop out."""
    now = boot()
    return {**{a: n for a, n in known.items() if n.get("boot") == now}, **{a: {"boot": now, "vm": vm, "error": error} for a in addrs}}


def whole(addr):
    """All functions of the card, such as its picture and its sound."""
    return sorted(os.path.basename(p) for p in glob.glob(gpu.P(f"/sys/bus/pci/devices/{addr.rsplit('.', 1)[0]}.*")))


def bridge(addr):
    """The PCI bridge above a device, or "" when there is none, as with built-in graphics."""
    up = os.path.basename(os.path.dirname(os.path.realpath(gpu.P(f"/sys/bus/pci/devices/{addr}"))))
    return up if gpu.ADDR_RE.match(up) else ""


def behind(addr):
    """Every device behind a bridge."""
    top = os.path.realpath(gpu.P(f"/sys/bus/pci/devices/{addr}"))
    return sorted(d for _path, dirs, _files in os.walk(top) for d in dirs if gpu.ADDR_RE.match(d))


def answers(addr, timeout=ANSWER):
    """Whether the card reacts. A child asks, since a stuck card blocks whoever does."""
    p = subprocess.Popen(["/usr/bin/head", "-c", "4", gpu.P(f"/sys/bus/pci/devices/{addr}/config")], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        out = p.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        return False
    return len(out) == 4 and out != b"\xff" * 4


def users(addrs):
    """Programs that have the card open through vfio-pci: a VM that runs."""
    nodes = set()
    for a in addrs:
        base = gpu.P(f"/sys/bus/pci/devices/{a}")
        nodes |= {"/dev/vfio/devices/" + os.path.basename(p) for p in glob.glob(base + "/vfio-dev/vfio*")}
        if os.path.exists(base + "/iommu_group"):
            nodes.add("/dev/vfio/" + os.path.basename(os.path.realpath(base + "/iommu_group")))
    return gpu.holders(nodes)


def refuse(addr):
    """Why the card can't be reset now, or "". Does not touch the card."""
    if not gpu.ADDR_RE.match(addr) or addr not in whole(addr):
        return f"There is no device {addr} in this computer."
    parts, up = whole(addr), bridge(addr)
    if not up:
        return "This card is built into the computer, so it has no connection of its own that could be reset."
    for a in sorted({*parts, *behind(up)}):
        if gpu.current_driver(a) != "vfio-pci":
            return (f"{a} is not free for VMs now" + (f": {HOST}'s driver {gpu.current_driver(a)} has it." if gpu.current_driver(a) else ".") +
                    " The reset would hit it, too.")
    if users({*parts, *behind(up)}):
        return "A VM that is on uses this card. Shut the VM down first."
    return ""


def awake(addrs, timeout=5):
    """Keep devices that wait for a VM out of deep sleep from now on, without a restart of the computer."""
    for a in addrs:
        path = f"/sys/bus/pci/devices/{a}/power/control"
        if gpu.current_driver(a) == "vfio-pci" and gpu.read(path) == "auto":
            try:
                gpu.sysfs(path, "on", timeout=timeout)
            except gpu.GpuError as e:
                gpu.log(str(e))


def reset(addr):
    """Root: reset the card with everything behind its bridge."""
    why = refuse(addr)
    if why:
        raise gpu.GpuError(why)
    name, parts, up = gpu.scan()[addr].name, whole(addr), bridge(addr)
    gpu.log(f"Asking {name} whether it answers. This can take a minute if it sleeps.")
    if not answers(addr):
        raise gpu.GpuError(STUCK.format(name=name))
    awake(parts, ANSWER)
    why = refuse(addr)                          # a VM may have started meanwhile
    if why:
        raise gpu.GpuError(why)
    if os.path.exists(gpu.P(f"/sys/bus/pci/devices/{up}/reset_subordinate")):
        gpu.log("Resetting its connection to this computer, with all of the card.")
        gpu.sysfs(f"/sys/bus/pci/devices/{up}/reset_subordinate", "1", timeout=ANSWER)
    else:                                       # Linux before 6.13
        gpu.log("Resetting the card. This Linux can't reset its connection as well.")
        for a in parts:
            if os.path.exists(gpu.P(f"/sys/bus/pci/devices/{a}/reset")):
                gpu.sysfs(f"/sys/bus/pci/devices/{a}/reset", "1", timeout=ANSWER)
    if not answers(addr):
        raise gpu.GpuError(STUCK.format(name=name))
    gpu.log(f"{name} was reset and answers.")
