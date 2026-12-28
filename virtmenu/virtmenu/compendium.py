"""What is on record about this computer, its graphics cards and a guest system, and what to try first.

The records are in boards.json, cards.json, guests.json and seen.json, each with its sources. This module matches
them to the computer. What the computer itself shows beats what others reported, so it also helps when a board or
card has no record. It uses the standard library, reads /sys and /proc, and changes nothing.

    advise(addrs, guest)             what applies, most certain first
    check(addrs, guest)              does this combination work: ok, warn or fail
    facts_for(question, addrs, guest)  the records that bear on a question, as text for the assistant
    match_log(text, addrs, guest)    the records whose log texts appear in a log
"""
import glob
import os
import re

from .distro import HOST

try:
    from . import boards
except ImportError:
    import boards

FOLDER = os.path.dirname(os.path.abspath(__file__))
KINDS = {0x0300: "gpu", 0x0302: "gpu", 0x0380: "gpu", 0x0c03: "usb", 0x0200: "net", 0x0280: "wifi", 0x0108: "nvme",
         0x0106: "sata", 0x0403: "sound"}
NAMES = {"gpu": "graphics card", "igpu": "built-in graphics", "usb": "USB controller", "net": "network port",
         "wifi": "Wi-Fi", "nvme": "NVMe SSD", "sata": "SATA controller", "sound": "sound"}
BRIDGES = (0x0600, 0x0601, 0x0604, 0x0609)
FITS = ["found here", "this board", "this card", "this system", "similar boards", "any computer", "other hardware"]
SEEN = "dmesg"                                      # the source of seen.json


def load():
    data = {n: boards.load(os.path.join(FOLDER, n + ".json")) for n in ("boards", "cards", "guests", "seen")}
    data["sources"] = {**data["boards"]["sources"], **data["cards"]["sources"], **data["guests"]["sources"]}
    return data


# ------------------------------------------------ this computer

def devices():
    """{address: what the kernel shows of the device}"""
    out = {}
    for path in glob.glob(boards.ROOT + "/sys/bus/pci/devices/*"):
        base, addr = path[len(boards.ROOT):], os.path.basename(path)
        ids = [boards.read(f"{base}/{f}")[2:].lower() for f in ("vendor", "device", "class")]
        cls = int(ids[2][:4], 16) if re.fullmatch("[0-9a-f]{6}", ids[2]) else 0
        out[addr] = dict(addr=addr, vendor=ids[0], device=ids[1], cls=cls, kind=KINDS.get(cls, ""), group="",
                         boot=boards.read(base + "/boot_vga") == "1", path=os.path.realpath(path).split("/"))
    for path in glob.glob(boards.ROOT + "/sys/kernel/iommu_groups/*/devices/*"):
        if os.path.basename(path) in out:
            out[os.path.basename(path)]["group"] = path.split("/")[-3]
    for d in out.values():
        d["up"] = [a for a in d["path"] if a in out and a != d["addr"]]
        d["root"] = (d["up"] or [d["addr"]])[0][5:]
        d["side"] = side(d, out)
        slot = [x for x in out.values() if x["addr"][:-1] == d["addr"][:-1]]
        if d["kind"] == "gpu" and (d["addr"] == "0000:00:02.0" or any(x["vendor"] == "1022" for x in slot)):
            d["kind"] = "igpu"
    return out


def side(d, devs):
    """Whether a device hangs off the chipset or the processor. seen.json was made with the same rule."""
    if devs.get("0000:00:00.0", {}).get("vendor") == "8086":
        return "chipset" if int(d["root"][3:5], 16) >= 0x14 else "cpu"
    chain = [devs[a] for a in d["up"]] + [d]
    return "chipset" if any(x["vendor"] == "1022" and re.match(r"43[b-f]|57a", x["device"]) for x in chain) else "cpu"


def company(d, devs):
    """The other devices in its group, without bridges and the other parts of the same card."""
    return [x for x in devs.values() if d["group"] and x["group"] == d["group"] and x["cls"] not in BRIDGES
            and x["addr"][:-1] != d["addr"][:-1]]


def family(d, data):
    for f in data["cards"]["families"]:
        if d["vendor"] == f["vendor"] and d["device"] and in_ranges(d["device"], f["ids"]):
            return f
    return None


def in_ranges(device, ranges):
    return any(int(r.split("-")[0], 16) <= int(device, 16) <= int(r.split("-")[-1], 16) for r in ranges)


# ------------------------------------------------ records

def record(p, fit, data, **more):
    return dict(dict(id=p["id"], area=p["area"], title=p["title"], why=p["what"], tries=p["try"], sure=p["sure"], fit=fit,
                     sources=[data["sources"][s] for s in p["sources"]], log=p.get("log", [])), **more)


def measured(ident, title, why, tries, fit, data):
    return dict(id=ident, area="IOMMU groups", title=title, why=why, tries=tries, sure="measured", fit=fit, log=[],
                sources=[data["sources"][SEEN]])


def seen_board(board, data):
    name = re.sub(r"\s+", " ", re.sub("-CF$", "", board["name"]))
    return data["seen"]["boards"].get(f"{board['maker']}|{name}")


def seen_device(d, board, data):
    """(alone, seen, where) for this kind of device on the same board, or else the same chipset."""
    entry = seen_board(board, data)
    if entry:
        for kind, where, root, alone, n in entry["ports"]:
            if (kind, where, root) == (d["kind"], d["side"], d["root"]):
                return alone, n, "this board"
    kinds = data["seen"]["chipsets"].get(board["chipset"], {}).get("kinds", {})
    if f"{d['kind']} {d['side']}" in kinds:
        return *kinds[f"{d['kind']} {d['side']}"], "similar boards"
    return None


def groups(devs, chosen, board, data):
    """What the groups on this computer mean for the chosen devices, next to what others measured."""
    out = []
    for d in chosen:
        others, seen = company(d, devs), seen_device(d, board, data)
        if not d["kind"] or (d["group"] and not others):
            continue
        name = NAMES[d["kind"]]
        text = ""
        if seen:
            alone, n, fit = seen
            text = (f" Logs from other computers with {'this board' if fit == 'this board' else 'the ' + board['chipset'] + ' chipset'}"
                    f" show {n} such devices in the same place, and {alone} had a group of their own.")
        if d["group"]:
            with_ = ", ".join(sorted({NAMES.get(x["kind"], "another device") for x in others}))
            tries = ["Choose another device of this kind, if the computer has one in its own group."]
            if d["side"] == "chipset" and d["kind"] == "gpu":
                tries.insert(0, "Move the card to the slot closest to the processor.")
            if seen and seen[0] * 2 > seen[1]:
                tries.insert(0, "Most of those computers kept it apart, so compare the BIOS version and look for ACS Enable and AER in the BIOS.")
            tries.append(f"Give the whole group to the VM, if {HOST} can do without all of it.")
            out.append(measured("group-shared", f"The {name} at {d['addr'][5:]} shares its group", f"It can only be handed "
                                f"over together with: {with_}." + text, tries, "found here", data))
        elif seen:
            out.append(measured("group-expected", f"What to expect for the {name} at {d['addr'][5:]}",
                                "This computer shows no groups yet, because the IOMMU is off." + text,
                                ["Turn the IOMMU on in the BIOS and look again."], seen[2], data))
    return out


def bios_history(board, chosen, devs, data):
    """BIOS versions that kept devices together which other versions keep apart."""
    joined = [d for d in chosen if d["side"] == "cpu" and d["kind"] in ("gpu", "igpu", "nvme") and company(d, devs)]
    if not joined and any(d["group"] for d in devs.values()):
        return []                                   # the groups here are fine, so its past does not matter
    out, entry = [], seen_board(board, data)
    versions = (entry or {}).get("bios", {})
    good = [v for v, (bad, n, _) in versions.items() if not bad and n > 1]
    mine = versions.get(board["bios"])
    if mine and mine[0] and good:
        out.append(measured("bios-groups", f"BIOS {board['bios']} may keep the groups together", f"With this BIOS, {mine[0]} of "
                            f"{mine[1]} computers with this board had a processor-side device in a shared group. Versions "
                            f"without a shared one: {', '.join(good[-5:])}.",
                            ["Look for ACS Enable and AER in the BIOS.", f"Try a newer BIOS. {good[-1]} looked good."], "this board", data))
    months = data["seen"]["am4_months"].get(board["maker"], {}) if board["family"] == "am4" else {}
    m = re.fullmatch(r"(\d\d)/\d\d/(\d{4})", board["bios_date"])
    if m and months and not out:
        now = int(m[2]) * 12 + int(m[1])
        def total(first, last):
            rows = [v for k, v in months.items() if first <= int(k[:4]) * 12 + int(k[5:]) - now <= last]
            return sum(r[0] for r in rows), sum(r[1] for r in rows)
        (bad, n), (later, ln) = total(-1, 1), total(3, 18)
        if n >= 10 and bad * 5 >= n and ln >= 10 and later * n * 2 < bad * ln:
            out.append(measured("bios-months", "BIOS versions from this time often kept groups together", f"With BIOS versions of this "
                                f"maker from around {m[2]}-{m[1]}, {bad} of {n} computers had a processor-side device in a shared "
                                f"group. With versions from 3 to 18 months later it was {later} of {ln}.",
                                ["Install a newer BIOS.", "Look for ACS Enable and AER in the BIOS."], "similar boards", data))
    return out


def applies(p, fams, guest):
    if p.get("guests") and guest not in p["guests"]:
        return False
    return "where" not in p or bool(fams & set(p["where"]))


def situation(addrs, data):
    """(all devices, the motherboard, the devices that this is about). addrs: the chosen cards, or None for all graphics cards."""
    devs, board = devices(), boards.identify(data["boards"])
    chosen = [devs[a] for a in (addrs or []) if a in devs]
    if not addrs:
        chosen = [d for d in devs.values() if d["kind"] in ("gpu", "igpu")]
    return devs, board, chosen


def advise(addrs=None, guest=None, data=None):
    """Everything on record that fits, the most certain first. Without addrs, all graphics cards count as chosen."""
    data = data or load()
    devs, board, chosen = situation(addrs, data)
    out = groups(devs, chosen, board, data)
    for p in boards.problems(board, data["boards"], addrs):
        if p["id"] == "rtx50-x8" and not any((family(d, data) or {}).get("id") == "rtx50" for d in chosen):
            continue
        if p["id"] == "am5-built-in" and not any(d["kind"] == "igpu" for d in chosen):
            continue
        rule = next(x for x in data["boards"]["problems"] if x["id"] == p["id"])
        out.append(record(rule, p["fit"], data))
    out += bios_history(board, chosen, devs, data)
    fams = {f["id"] for d in chosen if (f := family(d, data))}
    out += [record(p, "this card", data) for p in data["cards"]["problems"] if p.get("where") and applies(p, fams, guest)]
    if guest:
        out += [record(p, "this system", data) for p in data["guests"]["problems"] if p.get("guests") and applies(p, fams, guest)]
    return sorted(out, key=lambda r: FITS.index(r["fit"]))


# ------------------------------------------------ does it work

def rules(system, part, data):
    """A system's rules for cpu or gpu. A name stands for another system's rules, or for a shared list."""
    found = data["guests"]["systems"].get(system, {}).get(part, [])
    if isinstance(found, str):
        shared = data["guests"].get(part, {})
        return shared[found] if found in shared else rules(found, part, data)
    return found


def check(addrs, guest, data=None):
    """[{level, title, detail, sources}]. fail only when a source says that it cannot work. Empty: nothing on record."""
    data = data or load()
    devs, _, _ = situation(addrs, data)
    chosen = [devs[a] for a in addrs or [] if a in devs]
    system, out = data["guests"]["systems"].get(guest, {}), []
    name = system.get("name", guest)

    def add(level, title, detail, url):
        out.append(dict(level=level, title=title, detail=detail, sources=[dict(title=re.sub(r"^https?://([^/]+).*", r"\1", url), url=url)]))

    levels = {"yes": "ok", "limited": "warn", "no": "fail"}
    info = boards.read("/proc/cpuinfo")
    model = re.search(r"^model name\s*:\s*(.+)", info, re.M)
    flags = set((re.search(r"^flags\s*:\s*(.+)", info, re.M) or ["", ""])[1].split())
    for r in rules(guest, "cpu", data):
        if ("lacks" in r and flags and not flags.issuperset(r["lacks"])
                or "flags" in r and flags.issuperset(r["flags"]) or "cpu" in r and model and re.search(r["cpu"], model[1])):
            word = {"yes": "suits", "limited": "is not a full match for", "no": "cannot run"}[r["verdict"]]
            add(levels[r["verdict"]], f"The processor {word} {name}", r["why"], r["source"])
            break
    for d in chosen:
        if d["kind"] not in ("gpu", "igpu"):
            continue
        for r in rules(guest, "gpu", data):
            if d["vendor"] == r["vendor"] and in_ranges(d["device"], r["ids"]):
                word = {"yes": "works in", "limited": "has limits in", "no": "has no driver in"}[r["verdict"]]
                add(levels[r["verdict"]], f"The graphics at {d['addr'][5:]} {word} {name}", r["why"], r["source"])
                break
    for a in boards.fixed_memory(addrs or []):
        src = data["sources"]["kiommu"]
        out.append(dict(level="fail", title=f"The BIOS blocks {a[5:]}", sources=[src],
                        detail="The board's firmware ties it to fixed memory, so Linux refuses to hand it to a VM."))
    return out


# ------------------------------------------------ questions and logs

COMMON = set("""a about all am an and any are as at be been but by can could did do does for from get give gives go goes had has have
how i if in into is it its just know known let make me might my need no not of off on one or our please problem problems should show so
some tell than that the their them then there they thing things this to try up use used using was way we were what when where which
while who why will with work working works would you your vm vms virtual machine machines pass passthrough passed passing issue issues
trouble wrong happen happens computer pc fix fixes board boards motherboard mobo card cards graphics gpu gpus system guest
anything everything record records tried first start starts""".split())
SAME = {"network": ["ethernet", "lan", "wifi"], "restart": ["reboot", "restarts"], "freeze": ["hang", "hangs", "freezes", "lockup", "crash"],
        "black": ["blank", "screen"], "sound": ["audio"], "reset": ["resets", "restart", "again", "second", "twice", "reboot"], "bios": ["uefi", "firmware"], "slow": ["lag", "speed"]}


def words(text):
    """The words of a text that say something, for comparing texts. Common words are left out, and words that mean the same count as one."""
    found = {w for w in re.findall(r"[a-z0-9]+(?:[-.][a-z0-9]+)*", text.lower()) if w not in COMMON and len(w) > 1}
    for key, others in SAME.items():
        if found & set(others):
            found.add(key)
    return found


def everything(applied, data, board=None):
    """Every record that is not in applied, marked by how far it is from this computer."""
    have = {r["id"] for r in applied}
    if board:
        for p in data["boards"]["problems"]:        # not happening now, but this kind of board can get it
            if p["id"] not in have | {"am5-built-in"} and any(boards.fits(r, board) for r in p["where"] + p.get("similar", [])):
                have.add(p["id"])
                yield record(p, "similar boards", data, title=p["title"] + " (not seen on this computer now)")
    for p in data["boards"]["problems"] + data["cards"]["problems"] + data["guests"]["problems"]:
        if p["id"] not in have:
            yield record(p, "other hardware" if any(p.get(k) for k in ("where", "similar", "guests", "live")) else "any computer", data)


def named_cards(question, data):
    """Families whose model number is in the question, such as 3050 or 7800."""
    out = set()
    for n in re.findall(r"(?<![\d.])(\d{3,4})(?![\d.])", question):
        nv = {"30": "rtx30", "40": "rtx40", "50": "rtx50", "20": "rtx20", "16": "gtx16", "10": "pascal"}
        amd = {"68": "navi21", "69": "navi21", "67": "navi22", "66": "navi23", "64": "navi24", "65": "navi24", "90": "rx9000"}
        found = nv.get(n[:2]) or amd.get(n[:2]) or {"7": "rx7000", "5": "navi1"}.get(n[0]) if len(n) == 4 else {
            "9": "maxwell", "7": "kepler", "6": "kepler", "4": "polaris", "5": "polaris"}.get(n[0])
        out |= {found} if found else set()
    return out & {f["id"] for f in data["cards"]["families"]}


def named_boards(question, data):
    """Measured facts for a board named in the question."""
    text = " " + re.sub(r"[^a-z0-9]+", " ", question.lower()) + " "
    hits = []
    for key, b in data["seen"]["boards"].items():
        name = re.sub(r"\s*\(ms-.*", "", key.split("|")[1].lower())
        plain = re.sub(r"[^a-z0-9]+", " ", name).strip()
        if len(plain) > 4 and re.search(r"\d", plain) and f" {plain} " in text:
            hits.append((len(plain), key, b))
    for _, key, b in sorted(hits, key=lambda h: h[0], reverse=True)[:1]:
        yield board_record(key, b, "other hardware", data)


def board_record(key, b, fit, data):
    text = "; ".join(f"{NAMES[k]} on the {'chipset' if s == 'chipset' else 'processor'} side at {r}: {a} of {n} alone"
                     for k, s, r, a, n in b["ports"][:9])
    why = f"Measured on {b['n']} computers with BIOS versions from {b['from']} to {b['to']}. Devices with a group of their own: {text}."
    return measured("seen " + key, "Device groups on " + key.split("|")[1], why, [], fit, data)


def as_line(n, r):
    tries = " Try, likeliest first: " + " ".join(f"({i}) {t}" for i, t in enumerate(r["tries"], 1)) if r["tries"] else ""
    return f"[{n}] {r['title']}. {r['why']}{tries} ({r['fit']}; {boards.SURE_TEXT[r['sure']].rstrip('.').lower()})"


def facts_for(question, addrs=None, guest=None, data=None, room=5800):
    """The records that fit a question best, as text for the language model and as a list for the page. room: how many letters the model can take.

    Every word of the question gives points, more in a title than in the text, and more when it is rare. What is on record about this very
    computer counts more than what is about other hardware, unless the question names that. Without this choice the model would get everything,
    forget half and mix up the rest."""
    data = data or load()
    applied = advise(addrs, guest, data)
    board = boards.identify(data["boards"])
    own = seen_board(board, data)
    if own:
        applied.append(board_record(f"{board['maker']}|{board['name']}", own, "this board", data))
    asked, named = words(question), list(named_boards(question, data))
    cards = named_cards(question, data)
    about = {p["id"] for p in data["cards"]["problems"] if cards & set(p.get("where", []))}
    pool = applied + list(everything(applied, data, board))
    texts = [(words(r["title"] + " " + r["area"]), words(r["why"] + " " + " ".join(r["tries"]))) for r in pool]
    ranked = []
    for r, (title, body) in zip(pool, texts):
        score = 0
        for w in asked:
            rare = 1 / sum(w in t or w in b for t, b in texts) if any(w in t or w in b for t, b in texts) else 0
            score += (3 if w in title else 1 if w in body else 0) * (1 + 4 * rare)
        if r["id"] in about:
            score = score * 2 + 6
        if r["title"].endswith("now)"):
            score *= 0.8
        if score or (not asked and r in applied):
            ranked.append((score * (0.3 if r["fit"] == "other hardware" and r["id"] not in about else 2 - FITS.index(r["fit"]) / 5), r))
    ranked.sort(key=lambda x: -x[0])
    if ranked and ranked[0][0]:
        ranked = [x for x in ranked if x[0] >= ranked[0][0] / 6]
    lines, records = [], []
    for r in named + [r for _, r in ranked if r["id"] not in {x["id"] for x in named}]:
        line = as_line(len(records) + 1, r)
        if sum(map(len, lines)) + len(lines) + len(line) > room:
            break
        lines.append(line)
        records.append(dict(n=len(records) + 1, title=r["title"], fit=r["fit"], sure=r["sure"],
                            sources=[dict(title=s["title"], url=s["url"]) for s in r["sources"]]))
        if len(records) == 8:
            break
    return dict(text="\n".join(lines), records=records, nothing=not records)


def match_log(text, addrs=None, guest=None, data=None):
    """The records whose log texts appear in a log, each with the first line that matched."""
    data = data or load()
    applied, out = advise(addrs, guest, data), []
    lines = text.splitlines()
    for r in applied + list(everything(applied, data)):
        line = next((x for x in lines if any(re.search(p, x) for p in r["log"])), None)
        if line is not None and r["fit"] != "other hardware":
            out.append(dict(r, line=line.strip()))
    return out


def as_text(records):
    """The records as plain text, for the command line and the Debug report."""
    out = []
    for r in records:
        out += [f"{r['title']} ({r['fit']})", f"    {r['why']} {boards.SURE_TEXT[r['sure']]}"]
        out += [f"    {i}. {t}" for i, t in enumerate(r["tries"], 1)] + [f"    {s['title']}: {s['url']}" for s in r["sources"]]
    return "\n".join(out) or "Nothing on record."


if __name__ == "__main__":
    import sys
    print(as_text(advise(guest=sys.argv[1] if len(sys.argv) > 1 else None)))
