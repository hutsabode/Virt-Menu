"""What is possible at each step of a new VM on this computer, best choice first in rank. Fixed rules, no AI."""
import re

from . import assistant as ai
from .distro import HOST


def _sizes(values, low, high, now):
    return sorted({v for v in (*values, now) if low <= v <= high} | {low})


def _old(dos, networks):
    """The same for systems from the time when this was a lot."""
    memory = [(16, "16 MB", "enough for DOS", False), (64, "64 MB", "good for DOS and Windows 3.1", True), (256, "256 MB", "for Windows 95 and 98", False)] if dos else [
        (256, "256 MB", "", False), (512, "512 MB", "enough for Windows XP", False), (1024, "1 GiB", "good for most", True), (2048, "2 GiB", "", False),
        (3072, "3 GiB", "the most that a 32-bit system can use", False)]
    disk = [(1, "1 GiB", "", False), (2, "2 GiB", "the most that DOS can use as one drive", True), (8, "8 GiB", "for Windows 98", False)] if dos else [
        (v, f"{v} GiB", "", v == 20) for v in (4, 10, 20, 40, 120)]
    cpus = [(1, "1", "the safe choice", True)] + ([] if dos else [(2, "2", "not every old system can use the second one", False)])
    return [("memory", "Memory", memory, "MB"), ("vcpus", "Processor threads", cpus, "threads"), ("size", "Disk size", disk, "GiB"),
            *([("network", "Network", _networks(networks), "")] if networks else [])]


def _networks(networks):
    return [(v, t, "programs and updates cannot be downloaded" if v == "none" else
             "the VM is a computer of its own in your home network" if v.startswith(("bridge=", "type=direct")) else
             "works everywhere, other computers cannot reach the VM", i == 0) for i, (v, t) in enumerate(networks)]


BUILT_IN = re.compile(r"linux|ubuntu|debian|fedora|centos|rhel|rocky|alma|suse|arch|manjaro|gentoo|alpine|nixos|mageia|kali|zorin|elementary|"
                      r"mint|pop-?os|android|freebsd|openbsd|netbsd|dragonfly|proxmox", re.I)     # their kernels bring the VirtIO drivers


def disk_types(system, os_name="", hardware="current", drivers=True):
    """[(value, label, why, recommended)] for the main disk, the fastest one first that this system can use.
    os_name: what the disc or the person says it is. drivers: whether the driver disc for Windows is here."""
    windows = system.startswith("windows") or system == "other" and re.match(r"win|.*microsoft", os_name, re.I)
    known = system not in (*ai.OLD, "other", "windows") or bool(BUILT_IN.search(os_name))
    if hardware in ai.OLD:
        return [("ide", "IDE", "what systems of that time know", True)] + (
            [("virtio", "VirtIO", "the fastest, for an older Linux or BSD", False)] if hardware == "older" else [])
    best = "virtio" if (windows and drivers) or (known and not windows) else "nvme" if windows else "sata"
    why = {"virtio": "the fastest. Windows gets its driver from the disc in the second CD drive" if windows and drivers else
           "the fastest, but Windows needs the driver disc for it" if windows else "the fastest, and its driver is built in" if known else
           "the fastest, if the system on your disc has a driver for it. Linux and BSD do",
           "nvme": "fast, and today's systems have the driver. No snapshots while the VM runs",
           "sata": "slower, but works with nearly every system"}
    return [(k, t, why[k], k == best) for k, t in (("virtio", "VirtIO"), ("nvme", "NVMe"), ("sata", "SATA"))]


def disk_type_for(root, guest=None):
    """The fastest type for one more disk in a VM that exists. guest: what is known about its Windows drivers."""
    buses = [d.find("target").get("bus") for d in root.findall("devices/disk") if d.get("device", "disk") == "disk" and d.find("target") is not None]
    text = " ".join(e.get("id", "") for e in root.iter() if e.tag.endswith("}os"))
    if "virtio" in buses:
        return "virtio"
    if "ide" in buses or "q35" not in root.find("os/type").get("machine", ""):
        return "ide"
    windows = "microsoft" in text or root.find("features/hyperv") is not None
    if (guest or {}).get("have", {}).get("viostor") or not windows and BUILT_IN.search(text):
        return "virtio"
    return "sata"


def choices(s, f, networks=()):
    """[(key, title, [(value, label, why, recommended)], what may be typed instead or '')] for the settings s of ai.plan()."""
    if s.get("hardware") in ai.OLD:
        return _old(s["hardware"] == "dos", networks)
    title, _os, low_mem, low_cpu, low_disk, good_disk, _site = ai.SYSTEMS[s["system"]]
    title = s["title"] or title
    heavy = bool(s.get("cards")) or s["size"] >= 200
    out = []

    top = max(low_mem, f["memory"] - max(2, f["memory"] // 8))
    best = min(top, max(low_mem, 8, f["memory"] // 2 if heavy else 8))
    free, taken = f.get("free"), f.get("taken", 0)
    rows = _sizes((2, 4, 8, 12, 16, 24, 32, 48, 64, 96, 128), low_mem, top, s["memory"] // 1024)
    best = min(rows, key=lambda v: (abs(v - best), v))
    if free is not None and best > free:        # it should also fit next to what is running now
        best = max((v for v in rows if v <= free), default=min(rows))
    out.append(("memory", "Memory", [(v * 1024, f"{v} GiB", (
        f"the least that {title} runs with" if v == low_mem and v != best else
        (f"fits next to what runs now, {free} GiB are free" if free is not None and v <= free < min(top, max(8, f["memory"] // 2 if heavy else 8)) else
         "half of the computer, for games and big programs" if heavy else "enough for everyday use") if v == best else
        f"leaves {HOST} little" if v > f["memory"] * 0.75 else f"more than the {free} GiB that are free now" if free is not None and v > free else ""), v == best) for v in rows], "GiB"))

    best = min(f["threads"], max(low_cpu, f["threads"] // 2 if heavy else 4))
    best = max(low_cpu, min(best, f["threads"] - taken))
    rows = _sizes((1, 2, 4, 6, 8, 12, 16, 24, 32, 48, 64), low_cpu, max(low_cpu, f["threads"]), s["vcpus"])
    best = min(rows, key=lambda v: (abs(v - best), v))
    out.append(("vcpus", "Processor threads", [(v, str(v), (
        f"other VMs use {taken} of {f['threads']} now" if taken and best > f["threads"] - taken - 1 else "half of the computer" if heavy else "good for everyday use") if v == best else
        f"all of them, {HOST} then has to share" if v == f["threads"] else "", v == best) for v in rows], "threads"))

    best = max(good_disk, 200 if heavy else 0)
    rows = _sizes((25, 40, 60, 80, 100, 200, 500, 1000), low_disk, 65536, s["size"])
    best = min(rows, key=lambda v: (abs(v - best), v))
    out.append(("size", "Disk size", [(v, f"{v} GiB", (
        f"more than the {f['disk']} GiB that are free now" if v > f["disk"] else
        ("room for games and projects" if heavy else f"good for {title}") if v == best else
        f"the least that {title} needs" if v == low_disk else ""), v == best) for v in rows], "GiB"))

    if networks:
        out.append(("network", "Network", _networks(networks), ""))
    return out
