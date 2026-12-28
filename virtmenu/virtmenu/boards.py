"""Which motherboard this is, how to set its BIOS up for passthrough, and its known problems.

The facts are in boards.json, each with a source. This module only matches them to the
computer. It uses the standard library, reads /sys and /proc, and changes nothing.

    guide()                what fits this computer, as a plain dict
    guide(addrs=[...])     the same, and checks these PCI devices against the firmware's demands
"""
import glob
import json
import os
import re

from .distro import HOST

ROOT = os.environ.get("VIRTMENU_ROOT", "").rstrip("/")   # tests point this at a fake tree
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "boards.json")

GENERAL = {
    "AMD": [("virtualization", "SVM Mode", "Enabled"), ("iommu", "IOMMU", "Enabled, not Auto")],
    "Intel": [("virtualization", "Intel Virtualization Technology (VT-x)", "Enabled"), ("iommu", "VT-d", "Enabled")],
}
PURPOSE = {
    "virtualization": "Lets the processor run VMs.",
    "iommu": "Lets a VM own real hardware.",
    "first-graphics": f"Chooses which graphics shows the start screen. {HOST} should keep that one.",
    "keep-built-in": "Keeps the built-in graphics on while a card is installed.",
    "resizable-bar": "Leave it as it is. Turn it off if the VM's card stays black or shows Code 43.",
}
NEEDED = ("virtualization", "iommu")


def read(path):
    """A small file of the kernel, or "" when it is not there. ROOT lets the tests use a made-up computer."""
    try:
        with open(ROOT + path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def load(path=DATA):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- which board

def chipset_of(name, data, cpu=""):
    """The chipset in a board's name, such as B550 in "MAG B550 TOMAHAWK (MS-7C91)", or ""."""
    text = re.sub(r"\(?MS-\w+\)?", " ", name.upper())            # MSI's own numbers look like chipsets
    found = []
    for c, info in data["chipsets"].items():
        if cpu and info["cpu"] != cpu:
            continue
        tail = "(?![0-9])" if c[-1].isdigit() else "(?![0-9A-Z])"
        # "970" and the like must start a word, or follow the letters of a model such as M5A97
        head = "(?<![0-9])" if c[0].isalpha() else "(?<![0-9A-Z])(?:GA-)?"
        head = "" if c[0].isalpha() and re.match(r"[BHPQWXZ]\d\d$", c) else head      # P8Z77-V
        m = re.search(head + re.escape(c) + tail, text) or (
            c[0].isdigit() and re.search(r"(?<![0-9A-Z])" + c + "[A-Z]", text))
        if m:
            found.append((m.start(), -len(c), c))
    return min(found)[2] if found else ""


def identify(data=None):
    """What the computer says about itself, and which of the known makers, chipsets and processor families that is.

    The chipset is in the name of nearly every board for home use. When it is not, the processor still tells the family, which is enough for
    most BIOS settings."""
    data = data or load()
    dmi = "/sys/class/dmi/id/"
    vendor, name = read(dmi + "board_vendor"), read(dmi + "board_name")
    info = read("/proc/cpuinfo")
    cpu = "AMD" if "AuthenticAMD" in info else "Intel" if "GenuineIntel" in info else ""
    num = [re.search(rf"^{k}\s*:\s*(\d+)", info, re.M) for k in ("cpu family", "model")]
    model = re.search(r"^model name\s*:\s*(.+)", info, re.M)
    maker = next((m for m, names in data["makers"].items()
                  if any(re.match(re.escape(n) + r"\b", vendor, re.I) for n in names)), "")
    if maker == "asrock" or re.match("ASRock", vendor, re.I):    # also "ASRockRack"
        maker = "asrock"
    chipset = chipset_of(name, data, cpu)
    family = data["chipsets"][chipset]["family"] if chipset else ""
    if not family and all(num):
        family = data["processors"].get(f"{cpu} {num[0][1]}/{num[1][1]}", "")
    return dict(vendor=vendor, name=name, product=read(dmi + "product_name"), maker=maker, chipset=chipset, family=family,
                cpu=cpu, cpu_name=model[1] if model else "", bios=read(dmi + "bios_version"), bios_date=read(dmi + "bios_date"))


# ----------------------------------------------------------- what this computer shows

def fixed_memory(addrs=None):
    """Devices the firmware ties to fixed memory, which Linux refuses to hand to a VM.

    The type "direct" blocks passthrough. "direct-relaxable" (USB and graphics on Intel) does not.
    """
    out = []
    for f in glob.glob(ROOT + "/sys/kernel/iommu_groups/*/reserved_regions"):
        with open(f, encoding="utf-8") as fh:
            if not any(line.split()[-1:] == ["direct"] for line in fh):
                continue
        out += os.listdir(os.path.join(os.path.dirname(f), "devices"))
    return sorted(a for a in out if addrs is None or a in addrs)


def has_device(vendor, devices):
    """Whether a PCI device of this maker is in the computer. devices: a pattern for its number."""
    for d in glob.glob(ROOT + "/sys/bus/pci/devices/*"):
        base = d[len(ROOT):]
        if read(base + "/vendor") == "0x" + vendor and re.fullmatch(devices, read(base + "/device")[2:]):
            return True
    return False


def seen_here(check, board, addrs):
    """True or False when the computer itself can tell, None when it cannot."""
    if check == "direct-region":
        if not glob.glob(ROOT + "/sys/kernel/iommu_groups/*/reserved_regions"):
            return None
        return bool(fixed_memory(addrs))
    if check == "iommu-off":
        return not glob.glob(ROOT + "/sys/kernel/iommu_groups/*")
    if check == "bios-2019":
        m = re.fullmatch(r"(\d\d)/\d\d/(\d{4})", board["bios_date"])
        return (2019, 5) <= (int(m[2]), int(m[1])) <= (2020, 3) if m else None
    if check == "matisse":
        return has_device("1022", "149c|148c|1487")
    if check == "am5-graphics":
        return has_device("1002", "164e|13c0")
    if check == "rtx50":
        return has_device("10de", "2b8.")
    return None


# ------------------------------------------------------------------ matching

def fits(rule, board):
    """Whether a rule from boards.json is meant for this board. A rule only names what matters, and all that it names must agree."""
    return all((
        "maker" not in rule or rule["maker"] == board["maker"],
        "model" not in rule or re.search(r"(?<![A-Z0-9])" + rule["model"], board["name"] + " " + board["product"], re.I),
        "bios" not in rule or re.search(rule["bios"], board["bios"]),
        "chipsets" not in rule or board["chipset"] in rule["chipsets"],
        "families" not in rule or board["family"] in rule["families"]))


def settings(board, data):
    """(BIOS settings in order, how well they fit, a note)"""
    for entry in data["bios"]:                      # the closest entries come first
        if fits(entry, board):
            rows = [dict(s, purpose=PURPOSE[s["do"]], needed=s["do"] in NEEDED,
                         source=data["sources"][s["source"]]) for s in entry["settings"]]
            return rows, entry["fit"], entry.get("note", "")
    rows = [dict(do=d, path="", name=n, value=v, purpose=PURPOSE[d], needed=True, source=None)
            for c, rows in GENERAL.items() if board["cpu"] in (c, "") for d, n, v in rows]
    return rows, "general", "Menu names differ by maker. Look under Advanced, CPU, Chipset or Overclocking."


def problems(board, data, addrs=None):
    """The known problems of this board, the surest first. Some can be seen on the running computer. What it shows there counts more than what
    others reported about the model, in both directions.

    addrs: the cards that a VM should get, or None for all."""
    out = []
    for p in data["problems"]:
        named = any(fits(r, board) for r in p["where"])
        near = any(fits(r, board) for r in p.get("similar", []))
        here = seen_here(p["live"], board, addrs) if "live" in p else None
        # What the computer shows beats what others reported about its model.
        if here is False or not (named or near or (here and p["live"] == "direct-region")):
            continue
        if here and p["id"] == "hp-rmrr" and board["maker"] != "hp":
            continue
        if here and p["id"] == "firmware-mapping" and (board["cpu"] == "Intel" or board["maker"] == "hp"):
            continue
        out.append(dict(id=p["id"], area=p["area"], title=p["title"], what=p["what"], tries=p["try"], sure=p["sure"],
                        fit="found here" if here and p["live"] == "direct-region" else "this board" if named else "similar boards",
                        sources=[data["sources"][s] for s in p["sources"]]))
    order = ["found here", "this board", "similar boards"]
    return sorted(out, key=lambda p: order.index(p["fit"]))


def guide(addrs=None, data=None):
    """Everything for the page about the motherboard in one go: the board, its BIOS settings, its problems, and cards whose memory the BIOS keeps
    for itself. addrs: see problems(). data: for the tests."""
    data = data or load()
    board = identify(data)
    rows, fit, note = settings(board, data)
    return dict(board=board, fit=fit, note=note, settings=rows, problems=problems(board, data, addrs),
                blocked=fixed_memory(addrs), updated=data["updated"])


FIT_TEXT = {"series": "From the maker's manual for this series.",
            "similar": "From a manual of a similar board by the same maker. Your menus may differ.",
            "general": "General steps. This board's menus are not in the list."}
SURE_TEXT = {"maker": "The maker says so.", "confirmed": "Reported by several people or by kernel developers.",
             "one": "Reported by one person.", "measured": "Measured on other people's computers."}


def as_text(g):
    """The guide as plain text, for the command line and the Debug report."""
    b = g["board"]
    out = [f"{b['vendor']} {b['name']}".strip() or "Unknown motherboard",
           f"BIOS {b['bios']} of {b['bios_date']}, chipset {b['chipset'] or 'not known'}, {b['cpu_name']}", "",
           "BIOS settings", FIT_TEXT[g["fit"]]] + ([g["note"]] if g["note"] else [])
    for s in g["settings"]:
        where = f"{s['path']} > {s['name']}" if s["path"] else s["name"]
        out.append(f"  {where}" + (f": {s['value']}" if s["value"] else "") + f"\n      {s['purpose']}")
    out += ["", "Known problems" if g["problems"] else "No known problems for this board."]
    for p in g["problems"]:
        out += [f"  {p['title']} ({p['fit']})", f"      {p['what']} {SURE_TEXT[p['sure']]}"]
        out += [f"      - {t}" for t in p["tries"]] + [f"      {s['title']}: {s['url']}" for s in p["sources"]]
    return "\n".join(out)


if __name__ == "__main__":
    print(as_text(guide()))
