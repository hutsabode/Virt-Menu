"""The USB devices of other computers in the list below a VM's screen, and what Add and Remove do with them. No GTK here.

The work is done by the service of usb_door.py on each computer. This is the window's side: it asks the service of this computer, which asks the others. A device that is
plugged in elsewhere is a row with "far". Add first brings it to the computer that has the VM, and from there on everything is as with any other device, see usb.py."""
import collections
import re
import time

from . import connect, debug, usb, usb_ip
from .gpu import GpuError
from .usb_door import Said, ask

HERE = dict(kind="here")
EMULATED = "0627", "0001"                       # the mouse, keyboard and tablet that QEMU makes for a VM. In a VM that is connected they look like devices, but nothing is plugged in


def way(uri, title=""):
    """How the service gets to the computer of a connection: see usb_door.Way. None when it is not reached through SSH."""
    t = connect.target_of(uri)
    return dict(kind="ssh", user=t.manager, host=t.address, port=t.port, title=title or t.address) if t else None


def server(text):
    """What the person typed as a computer with another program for USB/IP: name or name:port."""
    m = re.fullmatch(r"\s*(?:usbip://)?([\w%][\w.%-]*|\[[\w:%.]+\])(?::(\d{1,5}))?\s*", text)
    if not m or int(m[2] or 1) > 65535:
        raise Said("trouble", f"“{text.strip()}” is no name or address of a computer. Examples: raspberry, 192.168.1.20 or 192.168.1.20:3240")
    return dict(kind="usbip", host=m[1].strip("[]"), port=int(m[2] or 3240), title=m[1].strip("[]"))


KNOWN = {}                                      # {computer: what it had when it last answered}, as long as virtual-virtman runs. See remember()


def remember(got, uuids=()):
    """Keep what each computer has, for the times when it does not answer. A device doesn't disappear from the list only because its computer sleeps or its connection breaks.

    got: the answer of the service. A computer without an answer gets "last" here, its rows from before. uuids: the VMs of the computer that the list is for. When one of them is off, its
    devices are back at its host, which has them in the list already."""
    boots = {s.get("boot") for s in got["far"] if "why" not in s} | {got.get("boot")}
    for s in got["far"]:
        k = tuple(s["way"].get(x) for x in ("kind", "host", "user", "port"))
        old = KNOWN.get(k, {})
        if "why" in s:
            # The same computer may still answer by its other name
            if old and not (old["boot"] and old["boot"] in boots) and old["machine"].lower() not in uuids:
                s["last"] = old["rows"]
            continue
        if s.get("program") == "USB/IP":        # such as Linux's usbipd. It leaves out what somebody uses, and does not say so
            have = {(d["port"], d["vendor"], d["product"]) for d in s["rows"]}
            s["rows"] = s["rows"] + [dict(d, hidden=True) for d in old.get("rows", ()) if (d["port"], d["vendor"], d["product"]) not in have]
        # Not what a VM has from its host, because that goes back there. Nor what usbshare on this computer has brought here
        KNOWN[k] = dict(rows=[d for d in s["rows"] if not d.get("virtual") and not d.get("by_us")], boot=s.get("boot") or "", machine=s.get("machine") or "")


def ways(hosts, servers=()):
    """All other computers whose devices can be shown. hosts: the connections of the window. servers: what server() gave."""
    out = [way(uri, h.name) for uri, h in hosts.items() if not h.local]
    return [w for w in out if w] + list(servers)


def same(a, b):
    """Whether two ways lead to the same service."""
    return a["kind"] == b["kind"] and (a["kind"] == "here" or all(a.get(k) == b.get(k) for k in ("host", "user", "port")))


def at(host):
    """The way to the computer that has the VM."""
    return dict(HERE) if host.local else way(host.uri, host.name) or dict(HERE, kind="none")


def look(host, rows, all_ways, uuid="", find=False):
    """Add what the other computers have to the rows of usb.look() or usb.look_here(). Returns (rows, {title: why nothing is known of it}, [the ways to other
    programs, each with "kind" of what is wrong]).

    host: the computer that the list is for. uuid: the VM, or "" for the computer itself. find: also look for computers with usbshare in the home network."""
    if not all_ways and not find and not any(usb_ip.from_outside(r["port"]) or usb_ip.driver(r["port"]) == "usbip-host" for r in rows if r["port"]):
        return rows, {}, []                     # nobody has connected anything, so the service need not even start
    try:
        got = ask(dict(do="look", ways=list(all_ways), find=find), 20)
    except (GpuError, ValueError) as e:
        return rows, {"": str(e)} if all_ways else {}, []
    uuids = set()
    if any("why" in s for s in got["far"]):
        try:
            uuids = {d.UUIDString().lower() for d in host.open().listAllDomains()}
        except usb.libvirt.libvirtError:
            pass
    remember(got, uuids)
    return *merge(rows, got, at(host), uuid), [dict(s["way"], trouble=s.get("kind", ""), program=s.get("program", "")) for s in got["far"] if s["way"]["kind"] == "usbip"]


def each_once(sites, base):
    """The same list without computers that are in it twice, for example by name and by address. Only their own identity counts, see usb_door.identity(). base: the one that has to stay."""
    out, boots, off = [], set(), set()
    for s in sorted(sites, key=lambda s: not same(s["way"], base)):
        if s.get("boot") and s["boot"] in boots or "why" in s and s.get("address") and s["address"] in off:
            continue
        boots.add(s.get("boot"))
        if "why" in s:
            off.add(s.get("address"))
        out.append(s)
    return sorted(out, key=sites.index)


def through_vms(sites):
    """The devices that a VM has while that VM is in the list as a computer of its own: [(the computer that it is plugged into, its row there, the VM's, its row there)].

    Inside a VM, a device looks as if it were plugged into it. The VM's uuid proves that both are the same computer, and only then two rows can be the same device. Of several equal
    dongles, only as many are taken for the same as the host has given to it, and only those in a controller that QEMU made. Everything else is a device of its own."""
    out, used = [], set()
    vms = {s["machine"]: s for s in sites if s.get("machine")}
    # A copy of a VM on another computer can have the same uuid. Then it is not certain which of them is connected
    hosts = collections.Counter(u for s in sites for u in {d["other_id"].lower() for d in s.get("rows", ())})
    for s in sites:
        for d in s.get("rows", ()):
            vm = vms.get(d["other_id"].lower()) if d["other_id"] else None
            if vm is None or vm is s or hosts[d["other_id"].lower()] > 1:
                continue
            alike = [x for x in vm["rows"] if x.get("virtual") and (x["vendor"], x["product"], x.get("serial", "")) == (d["vendor"], d["product"], d.get("serial", "")) and id(x) not in used]
            if alike:
                used.add(id(alike[0]))
                out.append((s, d, vm, alike[0]))
    return out


def merge(rows, got, base, uuid=""):
    """The part of look() that only thinks. got: the answer of the service. base: the way to the computer that the list is for.

    Each device has one row, which says who has it now. Two rows become one only when it is certain that they are the same device. Equal models never are a reason."""
    sites = each_once([dict(way=dict(HERE, title=got["name"]), rows=got["rows"], arrived=got["arrived"], shared=got.get("shared", ()), machine=got.get("machine", ""), boot=got.get("boot", "")),
                       *got["far"]], base)
    wrong = {s["way"]["title"]: s["why"] for s in sites if "why" in s and s.get("kind") != "wait"}
    ours = next((s for s in sites if same(s["way"], base)), {})
    came = {a["port"]: a for a in ours.get("arrived", ())}
    # Below the screen of a VM's own VM, the row of that computer is the one that Add can use. Everywhere else it is the one of the computer where the device is plugged in
    pairs = through_vms(sites)
    double = {id(d if vm is ours else x) for _s, d, vm, x in pairs}

    def arrived(d, title):
        """Whether the row d of the computer with this title is a device that has come here. Its own computer says that we have it, or the link has the same name for that computer."""
        return any((c["frm"] == title or d.get("lent") == ours["way"]["title"]) and all(c["device"].get(k) == d[k] for k in ("vendor", "product", "port")) for c in came.values())
    # A VM can pass on what it has from its host, and it can come to this computer that way. Then the row of what came is the one
    passed = {id(d) for _s, d, vm, x in pairs if vm is not ours and arrived(x, vm["way"]["title"])}
    double |= passed
    gone = {d["port"] for d in ours.get("rows", ()) if id(d) in passed}
    lent = {r["port"]: r["lent"] for r in ours.get("rows", ()) if r.get("lent")}
    out = []
    for r in rows:
        port = local_name(r["port"])
        if port in gone:
            continue
        if port and port in ours.get("shared", ()):
            r = dict(r, shared=True)            # with usbshare and others, see share()
        if port in came:
            r = dict(r, link=came[port]["id"], home=came[port]["device"]["port"], **{"from": came[port]["frm"]})
        elif port in lent:                      # another computer has it. For the lists it is a user like a VM
            r = dict(r, other=lent[port], other_id="", lent=lent[port], kinds=next(x["kinds"] for x in ours["rows"] if x["port"] == port))
        out.append(r)
    links = [x for x in got["links"] if same(x["dest"], base) and not x["local"]]      # those that are broken now
    # Who brought what from where, to know whom to ask for a device of usbshare, which itself never takes one back for us
    holders = [(s["way"], a) for s in sites for a in s.get("arrived", ())]
    for s in sites:
        if s is ours:
            continue
        silent = "why" in s
        for d in s.get("last", ()) if silent else s["rows"]:
            if id(d) in double or (d["vendor"], d["product"]) == EMULATED:
                continue
            user = d["other"] or d["disk"]
            r = dict(d, far=s["way"], has=False, later=False, on=out[0]["on"] if out else d["on"], also=[], other="", other_id="", disk="", disk_id="", mine=False, twin=False)
            if arrived(d, s["way"]["title"]):
                continue                        # that is this one here, which has a row already
            if d.get("by_us") and any((x["vendor"], x["product"]) == (d["vendor"], d["product"]) and usb_ip.from_outside(x["port"]) for x in rows if x["port"]):
                continue                        # usbshare on this computer has brought it here, so it is in the list as one of this computer
            r["took"] = d.get("lent") or user   # what the service there calls it
            r["other"] = d["lent"] if d.get("lent") else f"{user} on {s['way']['title']}" if user else ""
            if silent and s.get("kind") != "wait":
                if d.get("serial") and any((x["vendor"], x["product"], x.get("serial")) == (d["vendor"], d["product"], d["serial"]) for x in rows):
                    continue                    # somebody has plugged it into this computer since then
                r.update(quiet=s["why"], other="", took="")         # who has it now is not known
            if s["way"]["kind"] == "usbip" and r["other"]:
                has = [(w, a) for w, a in holders if all(a["device"].get(k) == d[k] for k in ("vendor", "product", "port")) and a["frm"] in (s["way"]["title"], s.get("name"), s["way"]["host"])]
                if len(has) == 1:               # the link belongs to the service that made it: this computer's, or the one of the computer that has the device
                    w, a = has[0]
                    r["holder"] = dict(way=dict(HERE) if any(x["id"] == a["id"] for x in got["links"]) else w, id=a["id"])
            link = next((x for x in links if same(x["source"], s["way"]) and x["device"]["port"] == d["port"]), None)
            if link:
                r.update(link=link["id"], why=link["why"])
            # The VM's settings name this model, and none is plugged into its own computer. Then that row is this device
            shell = next((x for x in out if not x["here"] and not x.get("far") and (x["vendor"], x["product"]) == (d["vendor"], d["product"])), None)
            if shell and uuid:
                out.remove(shell)
                r["later"] = True
            out.append(r)
    for r in out:                               # the way there is broken, so the device is not in any list. Remove still has to end the link
        if not r["here"] and (link := next((x for x in links if x["vm"] == uuid and (x["device"]["vendor"], x["device"]["product"]) == (r["vendor"], r["product"])), None)):
            r.update(link=link["id"])
    return out, wrong


def local_name(port):
    """The kernel's name of a port, such as 5-1.2. libvirt on another computer calls it usb_5_1_2."""
    if not port.startswith("usb_"):
        return port
    bus, _, rest = port.removeprefix("usb_").partition("_")
    return f"{bus}-{rest.replace('_', '.')}"


def bring(host, r, vm="", force=False):
    """Have a device come from the other computer to the one of this host. Returns the answer: dict(id, port). vm: for whom. Without one, the drivers there take it.

    usbshare on that computer never takes a device from somebody for us. So whoever has it is asked to let it go first."""
    freed = r["far"]["kind"] == "usbip" and bool(r.get("holder"))
    if freed:
        release(host, r)
    until = time.monotonic() + 15
    while True:
        try:
            return ask(dict(do="link", source=r["far"], dest=at(host), device={k: r.get(k) for k in ("vendor", "product", "port", "serial", "name")}, vm=vm, drivers=not vm, force=force,
                            took_from=r.get("took", "")))
        except Said as e:
            # It is restarting, or the other program has not noticed yet that it is free
            if time.monotonic() < until and (e.kind == "gone" and r.get("away") or freed and e.kind in ("busy", "trouble")):
                time.sleep(1)
                continue
            wrong = e
        if r["far"]["kind"] == "usbip" and usb.user(r) and not freed:
            release(host, r)                    # says who has it, and that only that program can take it back
        raise (usb.Held if wrong.kind == "held" else usb.UsbError)(str(wrong) if wrong.kind != "gone" else f"It is not plugged into {r['far']['title']} any more.") from wrong


def send_back(link):
    """End a link: the device goes back to the computer where it is plugged in."""
    try:
        ask(dict(do="unlink", id=link))
    except Said as e:
        raise usb.UsbError(str(e)) from e


def recall(host, r):
    """Take a device back that another computer has."""
    what, there = dict(do="recall", port=local_name(r["port"])), at(host)
    try:
        got = ask(what if host.local else dict(do="at", way=there, order=what))
    except Said as e:
        raise usb.UsbError(str(e)) from e


    return "It is no longer shared with other programs, or the other computer would take it again at once." if got.get("shared") else ""


def add(host, uuid, r, force=False, whole=False):
    """What Add does: the device comes to this VM from wherever it is, and whoever has it gives it up first. Returns what the person should know, from whom it was taken above all."""
    user = usb.user(r) if r["on"] or r.get("far") else ""       # a VM that is off takes nothing from another one now
    said = add_it(host, uuid, r, force, whole)
    return " ".join(filter(None, (f"{r['name']} was taken from {user}." if user else "", said)))


def add_it(host, uuid, r, force, whole):
    """usb.add() for every device in the list, wherever it is plugged in."""
    if r.get("lent") and not r.get("far"):      # one of another computer that somebody has is taken from there by its own computer, see bring()
        recall(host, r)
        r = wait_for(host, uuid, local_name(r["port"]))
    if not r.get("far"):
        said = usb.add(host, uuid, r, force=force, whole=whole)
        if r.get("from"):                       # it was here for another VM or for this computer. The service has to know who gets it when it comes back
            ask(dict(do="for", id=r["link"], vm=uuid))
        return said
    link = bring(host, r, uuid, force)
    try:
        return usb.add(host, uuid, wait_for(host, uuid, link["port"]))
    except Exception:
        try:                                    # it did not get into the VM, so the other computer should not lose it either
            send_back(link["id"])
        except usb.UsbError as e:
            debug.log.warning("USB: not sent back: %s", e)
        raise


def wait_for(host, uuid, port):
    """The row of a device that arrived this moment. libvirt on another computer needs a little longer to hear of it."""
    for _ in range(40):
        r = next((r for r in usb.look(host, uuid) if local_name(r["port"]) == port), None)
        if r:
            return r
        time.sleep(0.1)
    raise usb.UsbError("It came, but was gone again at once.")


def remove(host, uuid, r):
    """Take a device out of whatever has it: this VM, another one, or another computer. Then it is free on the computer where it is plugged in, and any VM can get it."""
    said = release(host, r) if usb.user(r) and not r["has"] else usb.remove(host, uuid, r)
    if r.get("link"):
        send_back(r["link"])
    return said


def release(host, r):
    """Have the VM or the computer that uses a device give it up, wherever that is. It also goes out of the settings of the VMs there, or one of them would have it again soon."""
    if not r.get("far"):
        if r.get("lent"):
            return recall(host, r)
        return usb.bring_back(host, "", {k: v for k, v in r.items() if k != "far"}, rest=True)
    if r["far"]["kind"] == "usbip" and r.get("holder"):
        what = dict(do="unlink", id=r["holder"]["id"])
        try:
            ask(what if r["holder"]["way"]["kind"] == "here" else dict(do="at", way=r["holder"]["way"], order=what))
        except Said as e:
            raise usb.UsbError(str(e)) from e
        return ""
    if r["far"]["kind"] == "usbip":
        raise usb.UsbError(f"{usb.user(r)} got it from {r['far']['title']} with another program, which takes no such order from here. Take it back in that program.")
    what = dict(do="free", device={k: r.get(k) for k in ("vendor", "product", "port", "serial", "name")}, took_from=r.get("took", ""))
    try:
        got = ask(what if r["far"]["kind"] == "here" else dict(do="at", way=r["far"], order=what))
    except Said as e:
        if "does not know that order" in str(e):
            raise usb.UsbError(f"The USB part on {r['far']['title']} is from an older version. Right-click Connect and add the USB devices there again, which replaces it.") from e
        raise usb.UsbError(str(e)) from e
    return got.get("said") or ("It is no longer shared with other programs, or the other computer would take it again at once." if got.get("shared") else "")


def bring_back(host, uuid, r, force=False):
    """What Add does below this computer's own screen: the device comes to this computer, from a VM or from another computer."""
    if r.get("far"):
        bring(host, r, force=force)
        return ""
    if r.get("lent"):
        return recall(host, r)
    return usb.bring_back(host, uuid, r)


def give_back(_host, _uuid, r):
    """What Remove can do there with a device that came from another computer."""
    send_back(r["link"])
    return ""


def password(w, words):
    """Note the password for the usbshare of another computer, or with None forget that computer."""
    ask(dict(do="password", way={k: w[k] for k in ("kind", "host", "port", "title")}, password=words))


def share(rows, on, password=None):
    """Offer devices of this computer to usbshare and other programs for USB/IP, or no longer. password: see usb_door.Service.share()."""
    try:
        ask(dict(do="share", on=on, password=password, devices=[{k: r[k] for k in ("port", "vendor", "product")} for r in rows]))
    except Said as e:
        raise usb.UsbError(str(e)) from e
