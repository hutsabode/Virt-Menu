"""Which Windows updates are known to break Hyper-V, and whether the Windows in a VM has one of them.

The facts are in hyperv_updates.json, each with its sources and with how sure it is. This module only compares them with the VM. The list comes with each
release of virtual-virtman. It goes out of date, because Microsoft publishes updates every month, so the page says how old it is, and a button gets the newest
one from virtual-virtman's own repository. Nothing here locks anything: the page warns, and the person decides."""
import datetime
import json
import os
import re
import urllib.request

from . import own_files
from .gpu import GpuError, P

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hyperv_updates.json")
# HEAD is the repository's main branch, whatever its name is
URL = "https://raw.githubusercontent.com/hutsabode/virt-menu/HEAD/virtmenu/virtmenu/hyperv_updates.json"
FORMAT = 1
LARGEST = 1 << 20                                       # far more than the list will ever have; a wrong answer must not fill the memory
OLD = 45                                                # days. Microsoft's updates come each month, so an older list surely lacks some
SURE = {"confirmed": "Microsoft has confirmed this", "reports": "Several people report this, Microsoft has not confirmed it",
        "single": "One person reported this, nobody has confirmed it"}


def newest_file():
    """Where a list goes that the person got later. Not beside the program, because that belongs to the package."""
    return os.path.join(own_files.state_dir(), "virtmenu", "hyperv_updates.json")


def valid(data):
    """Whether this is a list that this version of virtual-virtman understands, down to each part that is used. A downloaded one is never trusted unseen."""
    def number(x):
        return isinstance(x, int) and not isinstance(x, bool)

    def entry(e):
        only = e["only"]
        return (e["windows"] in ("client", "server") and e["sure"] in SURE and e["harm"] in ("start", "part") and isinstance(e["text"], str) and isinstance(e["fix"], str)
                and all(b.isdigit() and len(r) == 2 and number(r[0]) and (r[1] is None or number(r[1])) for b, r in e["builds"].items())
                and only.get("cpu") in (None, "AMD", "Intel")
                and ("machine_up_to" not in only or len(only["machine_up_to"]) == 2 and all(map(number, only["machine_up_to"])))
                and all(isinstance(s, str) and s.startswith("https://") for s in e["sources"]))
    try:
        datetime.date.fromisoformat(data["looked"])
        return data["format"] == FORMAT and bool(data["entries"]) and all(map(entry, data["entries"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def load():
    """The newer one of the list that came with the program and the one that the person got."""
    own, later = own_files.read_json(HERE, {}), own_files.read_json(newest_file(), {})
    return later if valid(later) and later["looked"] > own["looked"] else own


def get():
    """Get the newest list from virtual-virtman's repository. Returns whether it is newer than the one that was here."""
    try:
        with urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "virtmenu"}), timeout=20) as r:
            data = json.loads(r.read(LARGEST).decode("utf-8"))
    except (OSError, ValueError) as e:
        raise GpuError(f"The newest list could not be read: {e}") from e
    if not valid(data):
        raise GpuError("The newest list needs a newer virtual-virtman, or it is damaged. The one that is here stays.")
    if data["looked"] <= load()["looked"]:
        return False
    own_files.write_json(newest_file(), data)
    return True


def processor():
    """"AMD", "Intel" or "", for this computer."""
    try:
        with open(P("/proc/cpuinfo"), encoding="utf-8", errors="replace") as f:
            text = f.read(4096)
    except OSError:
        return ""
    return "AMD" if "AuthenticAMD" in text else "Intel" if "GenuineIntel" in text else ""


def machine(root):
    """The version of QEMU's machine in the VM's definition, as (10, 2). None for names without one, such as Ubuntu's pc-q35-noble."""
    found = re.search(r"-(\d+)\.(\d+)", root.find("os/type").get("machine") or "")
    return (int(found[1]), int(found[2])) if found else None


def matching(data, version, server, root):
    """The entries that fit this Windows, on this computer, in this VM. What isn't known about the computer or the VM counts as fitting: a warning too
    many does less harm than one too few."""
    build, patch, out = str(version["build"]), version["patch"], []
    for e in data["entries"]:
        first, fixed = e["builds"].get(build, (None, None))
        if first is None or patch < first or fixed is not None and patch >= fixed or (e["windows"] == "server") != server:
            continue
        cpu, upto, now = e["only"].get("cpu"), e["only"].get("machine_up_to"), machine(root)
        if cpu and processor() not in (cpu, "") or upto and now and now > tuple(upto):
            continue
        out.append(e)
    return out


def lines(data, version, server, root, today=None):
    """[(level, text)] about the updates in the VM's Windows, for the choice "Hyper-V in Windows".

    version: {"build", "patch", "restart", "read"} from the guest agent or the VM's disk (see guest.py), or None when nobody could read it."""
    today = today or datetime.date.today()
    age = (today - datetime.date.fromisoformat(data["looked"])).days
    out = []
    if not version or not version.get("patch"):
        out.append(("caution", "The exact version of Windows is not known, so its updates can't be compared with the list of those that broke Hyper-V. "
                    "Press Read the Windows version. A VM that is on needs the guest agent for that. For one that is off, its disk is read."))
    else:
        found = matching(data, version, server, root)
        if version.get("restart"):
            # The update is only half in until then. If Hyper-V is turned on together with it, nobody can tell which one broke Windows.
            out.append(("caution", "A Windows update waits for a restart. Restart Windows and see that it works before you turn Hyper-V on."))
        for e in found:
            out.append(("bad" if e["harm"] == "start" else "caution", f"{e['text']} {e['fix']} ({SURE[e['sure']]}.)"))
        out.append(("note", f"Windows has version {version['build']}.{version['patch']}, read on {version['read']}. " +
                    ("" if found else "The list names no update in it that broke Hyper-V. That is no promise that it works.")))
    out.append(("caution" if age > OLD else "note", f"The list of these updates is from {data['looked']}" + (f", {age} days ago." if age > 1 else ".") +
                (" Newer Windows updates are not in it. Press Get the newest list." if age > OLD else "")))
    return out
