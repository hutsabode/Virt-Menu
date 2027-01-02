"""Will a system run on this computer's hardware? The list of what runs on what is in guests.json, with a source for each
entry. A newer list can be put at ~/.config/virtmenu/compat.json without a new version of the program."""
import json
import os
import re

from . import gpu
from .distro import HOST

LISTS = (os.path.expanduser("~/.config/virtmenu/compat.json"), os.path.join(os.path.dirname(__file__), "guests.json"))
YES, LIMITED, NO, UNKNOWN = "yes", "limited", "no", "unknown"
ORDER = (YES, UNKNOWN, LIMITED, NO)             # from good to bad
WORDS = {YES: "works", LIMITED: "works with limits", NO: "does not work", UNKNOWN: "unknown"}


def load():
    """The list of what runs on what. The person's own list comes first, then the one of the program. A damaged own list is passed over, so that it
    cannot stop the program."""
    for path in LISTS:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if data["systems"]:
                return data
        except (OSError, ValueError, KeyError, TypeError):
            continue
    raise gpu.GpuError("The compatibility list is missing. Reinstall virtual-virtman.")


def processor():
    """(name, flags) of this computer's processor."""
    text = gpu.read("/proc/cpuinfo")
    name, flags = re.search(r"^model name\s*:\s*(.+)$", text, re.M), re.search(r"^flags\s*:\s*(.+)$", text, re.M)
    return re.sub(r"\s+", " ", name[1]) if name else "Processor", set(flags[1].split()) if flags else set()


def _rules(data, key, kind):
    """A system can point to another one's rules, or to a shared list."""
    rules = data["systems"][key][kind]
    if isinstance(rules, str):
        rules = data.get(kind, {}).get(rules) or data["systems"][rules][kind]
    return rules


def _in(number, ranges):
    n = int(number, 16)
    return any(int(r.partition("-")[0], 16) <= n <= int(r.partition("-")[2] or r, 16) for r in ranges)


def board():
    """(name, BIOS version and date) of the motherboard, each '' when the maker left it out."""
    def dmi(k):
        v = gpu.read(f"/sys/class/dmi/id/{k}").strip()
        return "" if v.lower() in ("to be filled by o.e.m.", "default string", "system manufacturer", "not applicable", "none", "o.e.m.") else v
    maker = {"asustek computer inc.": "ASUS", "micro-star international co., ltd.": "MSI", "gigabyte technology co., ltd.": "Gigabyte"}.get(
        dmi("board_vendor").lower(), dmi("board_vendor"))
    name = dmi("board_name")
    bios = dmi("bios_version")
    date = re.sub(r"(\d\d)/(\d\d)/(\d{4})", r"\3-\1-\2", dmi("bios_date"))
    return " ".join(filter(None, (maker, name))), bios + (f", from {date}" if bios and date else "")


def judge_cpu(data, key, name, flags):
    """What the list says about this processor: (verdict, why, source). name: the model. flags: what it can do. The first rule that fits counts, so
    the order in the file matters."""
    for r in _rules(data, key, "cpu"):
        if ("lacks" in r and not set(r["lacks"]) <= flags) or ("flags" in r and set(r["flags"]) <= flags) or \
                ("cpu" in r and re.search(r["cpu"], name)):
            return r["verdict"], r["why"], r["source"]
    return UNKNOWN, "This processor is not on the list.", ""


def judge_gpu(data, key, d):
    for r in _rules(data, key, "gpu"):
        if r["vendor"] == d.vendor and _in(d.device, r["ids"]):
            return r["verdict"], r["why"], r["source"]
    return UNKNOWN, f"This card ({d.vendor}:{d.device}) is not on the list.", ""


def check(key, cards, memory, cpus, free_disk, data=None):
    """Compare this computer with what a system needs. cards: the gpu.Dev of the cards that the VM should get. memory in GiB,
    processor threads and free disk in GiB are what this computer has.
    Returns (verdict, [(part, verdict, why, source)])."""
    data = data or load()
    s, base, extra = data["systems"][key], [], []
    name, flags = processor()
    if not flags & {"vmx", "svm"}:
        base.append((name, NO, gpu.NO_SVM if gpu.in_vm() else "Its virtualization is off. Turn on VT-x or SVM in the BIOS setup.", ""))
    base.append((name, *judge_cpu(data, key, name, flags)))
    if s.get("last"):
        base.append((s["name"], YES, s["last"], s["source"]))
    for what, have, need, unit in (("Memory", memory, s["memory"], " GiB"), ("Processor threads", cpus, s["cpus"], ""),
                                   ("Free disk space", free_disk, s["disk"], " GiB")):
        # Ubuntu itself needs 2 GiB of the memory. The disk grows, so little free space is not the end.
        ok = have >= need + (2 if what == "Memory" else 0)
        base.append((f"{what}: {have}{unit}", YES if ok else LIMITED if what == "Free disk space" else NO,
                     f"{s['name']} needs {need}{unit}." + ("" if ok or what != "Memory" else f" {HOST} needs 2 GiB as well."), s["source"]))
    for d in cards:
        extra.append((d.name, *judge_gpu(data, key, d)))
    if not cards:
        mac = key.startswith("macos")
        extra.append(("Virtual screen", LIMITED if mac else YES, "There is no graphics card for this VM, so it gets a simple virtual screen"
                      + (", and macOS is slow on it." if mac else "."), ""))
    # A card that does not fit still leaves a VM that runs on its virtual screen.
    verdicts = [v for _p, v, _w, _s in base] + [LIMITED if v == NO else v for _p, v, _w, _s in extra]
    return max(verdicts, key=ORDER.index), base + extra
