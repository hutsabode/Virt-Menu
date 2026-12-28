"""The USB devices of a computer: which ones are plugged in, who has each of them, and how one goes to a VM and comes back.

Nothing here draws anything, so that it can be tested without a window. The list below a VM's screen is in usb_panel.py.

A VM knows a USB device in two places. Its settings name the model (vendor and product), so that the VM gets the device again at every
start, in whatever port it is. The running VM holds the one device at an address on the bus. That address is a new one each time the device
is plugged in, so a device that was pulled out and put back in is no longer in the VM, although both places still name it.
"""
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET

import libvirt

from . import debug, gpu, usb_driver
from .distro import HOST

ROOT = "/sys/bus/usb/devices"
# What the parts of a device are for, by the class in its descriptors. Those that say nothing to people are left out.
CLASSES = {"01": "sound", "06": "camera", "07": "printer", "08": "storage", "0b": "card reader", "0e": "camera", "e0": "wireless"}
POINTING = {"01": "keyboard", "02": "mouse"}    # the protocols of an input device, class 03
# Ubuntu runs from these folders, and with it libvirt and QEMU, so a VM that got a drive with one of them would stop together with Ubuntu. This is not
# a protection that the person could do without: it cannot work. Every other drive can go to a VM, also one with /home or /boot.
SYSTEM = ("/", "/usr", "/var")


class UsbError(gpu.GpuError):
    """Something that the person can do something about. The text is for them."""


class Held(UsbError):
    """Ubuntu cannot let go of a drive because something on it is still open. The text says what. The person may take the drive anyway: see add()."""


# -- what is plugged in ------------------------------------------------------

def plugged(root=ROOT, blocks="/sys/class/block", mounts="/proc/self/mounts", swaps="/proc/swaps"):
    """Every USB device of this computer, without the hubs: [dict].

    vendor, product: four hexadecimal digits each. bus, dev: its address now. port: where it is plugged in, which stays the same as long as
    nobody moves it. kinds: what it is for, in words. online: Ubuntu has a network connection through it. drives: see drives_in()."""
    out = []
    for n in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        base = f"{root}/{n}"
        read = lambda name, base=base: gpu.read(f"{base}/{name}")
        vendor, product = read("idVendor"), read("idProduct")
        # Names with a colon are the parts of a device. 1d6b is the computer's own socket, and class 09 is a hub.
        if ":" in n or not vendor or vendor == "1d6b" or read("bDeviceClass") == "09":
            continue
        kinds, online = [], False
        for part in sorted(os.listdir(base)):
            if not part.startswith(n + ":"):
                continue
            cls = read(part + "/bInterfaceClass")
            kinds.append(POINTING.get(read(part + "/bInterfaceProtocol"), "") if cls == "03" else CLASSES.get(cls, ""))
            if cls == "e0" and read(part + "/bInterfaceSubClass") == "01" and read(part + "/bInterfaceProtocol") == "01":
                kinds[-1] = "Bluetooth"
            nets = f"{base}/{part}/net"
            for card in os.listdir(nets) if os.path.isdir(nets) else ():
                kinds.append("network")
                online = online or gpu.read(f"{nets}/{card}/operstate") == "up"
        out.append(dict(vendor=vendor, product=product, name=full_name(read("manufacturer"), read("product")), port=n,
                        bus=int(read("busnum") or 0), dev=int(read("devnum") or 0), kinds=list(dict.fromkeys(filter(None, kinds))), online=online,
                        drives=drives_in(base, blocks, mounts, swaps) if "storage" in kinds else None))
    return out


def full_name(maker, model):
    """The name to show. Many devices repeat the maker in the name of the model."""
    maker, model = maker.strip(), model.strip()
    return (model if maker and model.lower().startswith(maker.lower()) else f"{maker} {model}".strip()) or "USB device"


def drives_in(base, blocks="/sys/class/block", mounts="/proc/self/mounts", swaps="/proc/swaps"):
    """How this computer uses the drives in a USB device, or a drive that is given as its folder in /sys: dict(names, mounted=[(partition, folder)], deep, swap).

    names: its drives and partitions, such as sdb and sdb1. deep: there is something on it that cannot simply be ejected, such as an encrypted
    or combined drive that is open, or swap space. Those are drives of their own to the kernel, which only "holders" ties to this one."""
    home = os.path.realpath(base) + "/"
    names = {b for b in (os.listdir(blocks) if os.path.isdir(blocks) else ()) if (os.path.realpath(f"{blocks}/{b}") + "/").startswith(home)}
    on_top, todo = set(), list(names)
    while todo:
        holders = f"{blocks}/{todo.pop()}/holders"
        try:
            above = os.listdir(holders)
        except (FileNotFoundError, NotADirectoryError):     # none, or the drive was pulled out this moment. Another error is the caller's to know
            above = []
        for h in above:
            if h not in on_top:
                on_top.add(h)
                todo.append(h)
    # A path such as /dev/mapper/x is a link to the real name
    real = lambda path: os.path.basename(os.path.realpath(path))
    mounted = []
    for line in gpu.read(mounts).split("\n"):
        dev, _, rest = line.partition(" ")
        if dev.startswith("/dev/") and real(dev) in names | on_top:
            mounted.append((real(dev), re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), rest.split(" ")[0])))
    swap = any(line.startswith("/dev/") and real(line.split()[0]) in names | on_top for line in gpu.read(swaps).split("\n"))
    return dict(names=sorted(names), mounted=mounted, deep=bool(on_top) or swap, swap=swap)


def plugged_there(host):
    """The same for another computer, as far as libvirt there can tell. Whether it uses a drive or a network card is not known: drives is then None."""
    found, parts = {}, {}
    for nd in host.open().listAllDevices(libvirt.VIR_CONNECT_LIST_NODE_DEVICES_CAP_USB_DEV | libvirt.VIR_CONNECT_LIST_NODE_DEVICES_CAP_USB_INTERFACE):
        root = ET.fromstring(nd.XMLDesc(0))
        cap = root.find("capability")
        if cap.get("type") == "usb":            # one part of a device, whose number is in decimal here
            cls, protocol = (f"{int(cap.findtext(t) or 0):02x}" for t in ("class", "protocol"))
            parts.setdefault(root.findtext("parent"), []).append(POINTING.get(protocol, "") if cls == "03" else CLASSES.get(cls, ""))
            continue
        v, p = cap.find("vendor"), cap.find("product")
        if v is None or p is None or v.get("id") == "0x1d6b":
            continue
        found[root.findtext("name")] = dict(vendor=v.get("id")[2:], product=p.get("id")[2:], name=full_name(v.text or "", p.text or ""), port=root.findtext("name"),
                                            bus=int(cap.findtext("bus") or 0), dev=int(cap.findtext("device") or 0), online=False, drives=None)
    # libvirt lists a hub as a device, too. Its only part has the class 9.
    hubs = {name for name, d in found.items() if re.search(r"\bhub\b", d["name"], re.I)}
    return [dict(d, kinds=list(dict.fromkeys(filter(None, parts.get(name, ()))))) for name, d in sorted(found.items()) if name not in hubs]


# -- who has it --------------------------------------------------------------

def entries(root):
    """The USB devices in a VM's XML: [(vendor, product, bus, dev, the element)]. What the XML does not say is ""  or 0."""
    out = []
    for h in root.findall("devices/hostdev[@type='usb']"):
        v, p, a = h.find("source/vendor"), h.find("source/product"), h.find("source/address")
        at = (int(a.get("bus") or 0), int(a.get("device") or 0)) if a is not None else (0, 0)
        out.append((v.get("id", "")[2:].lower() if v is not None else "", p.get("id", "")[2:].lower() if p is not None else "", *at, h))
    return out


def fits(entry, d):
    """Whether an entry of a VM's XML means this device. An address decides, because two devices can be the same model."""
    vendor, product, bus, dev, _h = entry
    return (not vendor or (vendor, product) == (d["vendor"], d["product"])) and (not dev or (bus, dev) == (d["bus"], d["dev"])) and bool(vendor or dev)


def table(there, uuid, vms):
    """The rows of the list for one VM: the devices that are plugged in, and those that the VM's settings name but that are not here.

    there: from plugged(). vms: from all_vms(). Each row is the device with these on top:
    has: the running VM has it now. later: its settings name it, so it gets it at every start. other: the VM that has it now. other_id: its uuid.
    disk, disk_id: the VM that uses the drive in it as a disk, which can also be this one.
    also: other VMs whose settings name it. here: it is plugged in. twin: there are two or more of this model."""
    me, rest = vms[uuid], {k: v for k, v in vms.items() if k != uuid}
    nobody = "", dict(name="")
    out = []
    for d in there:
        ids = d["vendor"], d["product"]
        names = set((d["drives"] or {}).get("names", ()))
        other = next(((k, v) for k, v in rest.items() if any(fits(e, d) for e in v["now"])), nobody)
        # The drive in it can be a disk of a VM, without the USB device as a whole
        disk = next(((k, v) for k, v in vms.items() if names & v["disks"]), nobody)
        out.append(dict(d, here=True, on=me["on"], has=any(fits(e, d) for e in me["now"]), later=any(fits(e, d) for e in me["then"]),
                        other=other[1]["name"], other_id=other[0], disk=disk[1]["name"], disk_id=disk[0], mine=disk[0] == uuid,
                        also=[v["name"] for v in rest.values() if any(fits(e, d) for e in v["then"])], twin=sum((x["vendor"], x["product"]) == ids for x in there) > 1))
    # From the settings alone. What the running VM still lists of a device that was pulled out is an empty shell, which add() and remove() clear.
    for e in me["then"]:
        if not any(fits(e, d) for d in there):
            out.append(dict(vendor=e[0], product=e[1], name="", port="", bus=e[2], dev=e[3], kinds=[], online=False, drives=None, here=False, on=me["on"], has=False,
                            later=True, other="", other_id="", disk="", disk_id="", mine=False, also=[], twin=False))
    return out


def all_vms(host):
    """{uuid: dict(name, on, now, then, disks)}. now and then: the entries of the running VM and of its settings. disks: the drives of this
    computer that the running VM uses as disks."""
    out = {}
    for d in host.open().listAllDomains():
        try:
            on, then = bool(d.isActive()), ET.fromstring(d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
            now = ET.fromstring(d.XMLDesc(0)) if on else None
        except libvirt.libvirtError:            # it was deleted or stopped this moment
            continue
        # A device that was missing when the VM started is in the running VM's XML as well, but without an address: there is nothing behind it
        have = [e for e in entries(now) if e[3]] if on else []
        disks = {os.path.basename(os.path.realpath(s.get("dev"))) for s in now.findall("devices/disk/source[@dev]")} if on else set()
        out[d.UUIDString()] = dict(name=d.name(), on=on, now=have, then=entries(then), disks=disks)
    return out


def look(host, uuid):
    """The rows for this VM now, see table(). Empty when the VM was deleted."""
    vms = all_vms(host)
    return table(plugged() if host.local else plugged_there(host), uuid, vms) if uuid in vms else []


# -- the same for this computer itself ---------------------------------------

HERE = "this computer"                          # stands for it among the VMs, in place of a uuid. Not "", which is what a device has that nobody uses


def look_here(host):
    """(the rows for this computer, the devices, the VMs). A row is one of table() as a VM would have it that has nothing: the devices that no VM has are all this computer's."""
    there, vms = plugged() if host.local else plugged_there(host), all_vms(host)
    return table(there, HERE, {**vms, HERE: dict(name="", on=True, now=[], then=[], disks=set())}), there, vms


def state_here(r):
    """Who has it, for the list of this computer."""
    if user(r) or not r["also"]:
        return state(r)
    return f"goes to {listed(r['also'])}"         # at its next start. Short, or it would leave no room for the name of the device


def can_come(r):
    """Whether this computer can have it back: a VM has it, or gets it at its next start."""
    return bool(user(r) or r["also"])


def can_go(r):
    """Whether this computer has it, so that it can go to a VM."""
    return not user(r)


def counted_here(rows):
    """The list in a few words, for its heading."""
    out = sum(bool(user(r)) for r in rows)
    return (f"{len(rows)} plugged in" if rows else "none plugged in") + (f", {out} in VMs" if out else "")


def advice_here(rows):
    """The words below the list for the devices that are chosen."""
    if len(rows) == 1:
        r = rows[0]
        if user(r):
            return f"It is in use by {user(r)} now. Add brings it back to this computer."
        gets = f"{listed(r['also'])} {'gets' if len(r['also']) == 1 else 'get'} it at the next start. Add keeps it here." if r["also"] else ""
        return stays(r) or " ".join(filter(None, ("Remove gives it to a VM that you choose.", gets, loses(r))))
    back, out = [r["name"] for r in rows if can_come(r)], [r["name"] for r in rows if can_go(r)]
    return "\n".join(([f"Add brings {listed(back)} back to this computer."] if back else []) + ([f"Remove gives {listed(out)} to a VM that you choose."] if out else []) +
                     [f"{r['name']}: {why}" for r in rows if can_go(r) and (why := stays(r) or loses(r))])


def bring_back(host, _uuid, wanted):
    """This computer gets a device back, and keeps it: it also goes out of the settings of every VM that would take it again at its next start. Returns what else the person should
    know, or "". Made of what the lists of the VMs do for Add and Remove, so the driver comes back in the same way."""
    r = next((x for x in look_here(host)[0] if key(x) == key(wanted)), None)
    if r is None:
        raise UsbError("It is not plugged in any more.")
    if user(r) and user(r) != user(wanted):
        raise UsbError(f"{user(r)} began to use it in the meantime. Try again to take it from there.")
    if r["disk"] and not r["other"]:            # its drive is a disk of a running VM. The disk stays in that VM's settings, because Virt Menu did not put it there as a USB device
        take_from_vm(host, r)
        disk = f"It is still a disk in the settings of {r['disk']}, which uses it again at its next start."
    else:
        disk = ""
    said = [disk] + [remove(host, uuid, r) for uuid, v in all_vms(host).items() if any(fits(e, r) for e in (*v["now"], *v["then"]))]
    return " ".join(dict.fromkeys(filter(None, said)))


def key(r):
    """What tells one row from the others, also after the list was read again."""
    return r["vendor"], r["product"], r["port"]


# -- what to say about it ----------------------------------------------------

def state(r):
    """Who has it, in a few words for the end of the line."""
    if r["has"]:
        return "in this VM" if r["later"] else "in this VM until it is off"
    if r["other"] or r["disk"]:
        return f"{r['other'] or r['disk']} has it"
    if not r["here"]:
        return "not plugged in"
    if r["later"]:
        return "not in this VM right now" if r["on"] else "goes in when this VM starts"
    return f"{HOST} uses it" if ubuntus(r) else "free"


def ubuntus(r):
    """Whether Ubuntu itself uses it, so that it would miss it. Everything else that no VM has is free, also when a driver of Ubuntu holds it."""
    d = r["drives"] or {}
    return bool(r["online"] or d.get("mounted") or d.get("deep") or {"keyboard", "mouse", "Bluetooth"} & set(r["kinds"]))


def order(rows):
    """The rows as the list shows them: what is free comes first, since that is what a person looks for who wants to add something. Below it is what
    is in use: by this VM, by Ubuntu, by another VM, and last what is not plugged in. Within each of them they go by name, so that a
    device does not change its place when others come and go."""
    def group(r):
        return 4 if not r["here"] else 3 if r["other"] or r["disk"] else 1 if r["has"] or r["later"] else 2 if ubuntus(r) else 0
    return sorted(rows, key=lambda r: (group(r), r["name"].casefold(), r["port"]))


def stays(r):
    """Why this device cannot go to the VM at all, or "". Being in use is no reason: add() takes it from Ubuntu or from the VM that has it."""
    ours = [f for _d, f in (r["drives"] or {}).get("mounted", ()) if f in SYSTEM]
    if r["has"]:
        return ""
    if not r["here"]:
        return "It is not plugged in. This VM gets it at the next start after it is back." if not r["on"] else "It is not plugged in. Plug it in, then press Add."
    if r["mine"]:
        return "This VM already uses the drive in it as a disk."
    if ours:
        return f"{HOST} runs from this drive, as {listed(ours)}. Without it, {HOST} and the VM itself would stop at once."
    if r["twin"] and not r["on"]:
        return "Two devices of this model are plugged in, and a VM's settings cannot tell them apart. Start the VM, then add it."
    return ""


def can_add(r):
    """Whether there is anything to add. The button also works for a device that cannot go to the VM: then add() says why."""
    return not r["has"] and (r["on"] or not r["later"])


def can_remove(r):
    return r["has"] or r["later"]


def user(r):
    """The running VM that has it now, or whose disk the drive in it is, or "". Only then is there a question before it is taken."""
    return "" if r["mine"] else r["other"] or r["disk"]


def loses(r):
    """What Ubuntu loses when the VM gets this device, or "". It is said while the device is chosen, and holds nothing up."""
    folders = [f for _d, f in (r["drives"] or {}).get("mounted", ())]
    if folders:
        return f"{HOST} has it open as {listed(folders)}. Virt Menu ejects it first, so that no files are damaged."
    if own := [k for k in ("keyboard", "mouse") if k in r["kinds"]]:
        return (f"{HOST} can't use this {' and '.join(own)} while the VM has it. If you have no other one, you get it back by shutting the VM down "
                "from inside it.")
    if r["online"]:
        return f"{HOST} is connected to the network through it, and loses that connection while the VM has it."
    if "Bluetooth" in r["kinds"]:
        return f"Everything that is connected to {HOST} by Bluetooth loses the connection while the VM has it."
    if r["drives"] is None and "storage" in r["kinds"]:
        return "Virt Menu cannot see whether the other computer uses this drive. Eject it there first, or files on it can be damaged."
    return ""


def note(r):
    """The line below the list, for the device that is chosen."""
    if why := stays(r):
        return why
    if r["has"]:
        return f"{HOST} gets it back when you remove it" + (", or when the VM shuts down. The VM gets it again at every start." if r["later"] else
                                                          " or when the VM shuts down. Two of this model are plugged in, so the VM does not get it by itself next time.")
    if r["later"] and r["twin"] and not r["on"]:
        return "Two devices of this model are plugged in, and the VM's settings cannot tell them apart. The VM starts only after you unplug one or remove this."
    if r["later"] and not user(r):
        return "It was plugged in again, or it was missing when the VM started. Press Add to put it into the VM." if r["on"] else ""
    if name := user(r):
        return f"It is in use by {name} now. " + ("Add takes it from there." if r["on"] else f"This VM gets it at its next start, once {name} no longer has it.")
    out = [loses(r)] if loses(r) else []
    if r["also"]:                               # libvirt refuses to start a VM when another one has its device
        out.append(f"{' and '.join(r['also'])} {'has' if len(r['also']) == 1 else 'have'} it in the settings, too. Only one VM with this device can run at a time.")
    return " ".join(out) or ("The VM gets it at once and at every start." if r["on"] and not r["twin"] else
                             "The VM gets it at once, until it shuts down." if r["on"] else "The VM gets it at every start.")


def counted(rows):
    """The list in a few words, for its heading."""
    here, free, mine = sum(r["here"] for r in rows), sum(state(r) == "free" for r in rows), sum(r["has"] or r["later"] for r in rows)
    return (f"{here} plugged in, {free or 'none'} free" if here else "none plugged in") + (f", {mine} for this VM" if mine else "")


def listed(names):
    """A, B and C."""
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else ""


def advice(rows):
    """The words below the list for all devices that are chosen. With several, it says which of them each button is for."""
    if len(rows) < 2:
        return note(rows[0]) if rows else ""
    into, out = [r["name"] for r in rows if can_add(r) and not stays(r)], [r["name"] for r in rows if can_remove(r)]
    said = [f"Add gives the VM {listed(into)}."] if into else []
    said += [f"Remove takes {listed(out)} out of the VM."] if out else []
    # Only what stands in the way or needs attention is said for each device, or the text would become longer than the list
    said += [f"{r['name']}: {why}" for r in rows if (why := stays(r) or (f"In use by {user(r)} now." if user(r) else ""))]
    return "\n".join(said)


def question(rows):
    """What to ask before these devices go to the VM, as (text, the button that agrees), or None.

    Only a device that a running VM uses at this moment is asked about. A VM that is off does not count, nor does a use by Ubuntu. A VM that is off
    itself takes nothing from anybody now."""
    asked = [r for r in rows if user(r) and r["on"] and not stays(r)]
    if not asked:
        return None
    # Pulling a disk out from under a system is worse than taking a device, so that is said as well
    said = [f"{r['name']} is currently in use by {user(r)}." + ("" if r["other"] else f" It is a disk there. If {r['disk']} runs from it, that VM crashes.") for r in asked]
    return "\n".join(said) + f"\nTake {'it' if len(asked) == 1 else 'them'} from there?", "Take it" if len(rows) == 1 else "Add all"


def held_question(held):
    """The same for drives that Ubuntu could not let go of. held: [(row, what holds it)]."""
    it = "it" if len(held) == 1 else "them"
    return ("\n".join(f"{r['name']} was not added. {why}" for r, why in held) + f"\nClose that and press Add again, or take {it} anyway. That is like pulling {it} out: "
            "what is not saved yet is lost, and programs that use it can crash.", f"Take {it} anyway")


def outcome(done, went, failed, _held=(), said=()):
    """What came of it. done: "added" or "removed". The others: from each(), where the held ones become a question of their own. Those that
    did not work come first."""
    return "\n".join([f"{name} was not {done}. {why}" for name, why in failed] + ([f"{listed(went)} {'was' if len(went) == 1 else 'were'} {done}."] if went else []) + list(said))


# -- giving and taking -------------------------------------------------------

def element(d, live):
    """The XML for a device. For the running VM it names the address, so that the right one of two equal devices is taken. For the settings it
    names only the model, and says that the VM also starts when the device is not plugged in."""
    h = ET.Element("hostdev", mode="subsystem", type="usb", managed="yes")
    src = ET.SubElement(h, "source", **({} if live else {"startupPolicy": "optional"}))
    ET.SubElement(src, "vendor", id="0x" + d["vendor"])
    ET.SubElement(src, "product", id="0x" + d["product"])
    if live:
        ET.SubElement(src, "address", bus=str(d["bus"]), device=str(d["dev"]))
    return ET.tostring(h, encoding="unicode")


def eject(drives, force=False):
    """Unmount everything on a drive and close encrypted drives on it, as the desktop does it. What was still to be written is written then.

    That needs no password for the person's own sticks. For others, the desktop asks for one. Whether it worked is for the caller to see.
    force: also when files are open. They stay open for their programs, but nothing more gets onto the drive."""
    def run(*args):
        p = subprocess.run(["udisksctl", args[0], "--no-user-interaction", *args[1:]], capture_output=True, text=True, timeout=120)
        if p.returncode and "NotAuthorized" in p.stderr:
            p = subprocess.run(["udisksctl", *args], capture_output=True, text=True, timeout=120)
        if p.returncode:
            debug.log.info("udisksctl %s: %s", " ".join(args), p.stderr.strip())
    for part, _folder in reversed(drives["mounted"]):       # the last one can be mounted inside an earlier one
        run("unmount", *(["--force"] if force else []), "-b", f"/dev/{part}")
    for name in drives["names"]:
        holders = f"/sys/class/block/{name}/holders"
        if os.path.isdir(holders) and os.listdir(holders):
            run("lock", "-b", f"/dev/{name}")


def programs(paths=(), folders=(), proc="/proc"):
    """The programs that have one of these files open, or anything on the file systems in these folders: their names. Only the person's own programs can
    be looked into, so an empty answer does not mean that there are none. QEMU is left out, because it is how the VMs themselves use a device."""
    systems, out = set(), set()
    for f in folders:
        try:
            systems.add(os.stat(f).st_dev)
        except OSError:
            pass
    for pid in filter(str.isdigit, os.listdir(proc)):
        base = f"{proc}/{pid}"
        try:
            for link in [f"{base}/cwd", f"{base}/exe", *(f"{base}/fd/{n}" for n in os.listdir(f"{base}/fd"))]:
                try:
                    if os.readlink(link) in paths or systems and os.stat(link).st_dev in systems:
                        out.add(gpu.read(f"{base}/comm").strip())
                        break
                except OSError:                 # closed this moment
                    pass
        except OSError:                         # it ended, or it is somebody else's
            pass
    return sorted(n for n in out if n and not n.startswith("qemu"))


def vms_on(host, folders):
    """The running VMs that have a disk file in one of these folders, by name. Only libvirt can tell: QEMU runs as another user, so programs() cannot see it."""
    out = []
    for d in host.open().listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE):
        try:
            files = [os.path.realpath(s.get("file")) for s in ET.fromstring(d.XMLDesc(0)).iterfind("devices/disk//source[@file]")]
        except libvirt.libvirtError:            # it stopped this moment
            continue
        if any(f.startswith(os.path.realpath(folder) + "/") for f in files for folder in folders):
            out.append(d.name())
    return sorted(out)


def holds(host, drives):
    """What keeps Ubuntu from letting go of a drive, in a sentence for the person."""
    folders = [f for _p, f in drives["mounted"]]
    if not folders:
        return f"An encrypted or combined drive, or swap space, is still open on it in {HOST}."
    vms, who = vms_on(host, folders), programs(folders=folders)
    said = [f"it is currently in use by the VM {listed(vms)}, which {'has its' if len(vms) == 1 else 'have their'} disk files there and would lose them"] if vms else []
    said += [f"{listed(who) or 'a program'} still {'use' if len(who) > 1 else 'uses'} it"] if who or not vms else []
    return f"{HOST} can't eject {listed(folders)}, because {listed(said)}."


def let_go(host, r, force=False):
    """Have Ubuntu eject the drives in a device. Raises Held when something on them stays open, unless force is set."""
    if not r["drives"] or not (r["drives"]["mounted"] or r["drives"]["deep"]):
        return
    eject(r["drives"], force)
    left = next((d["drives"] for d in plugged() if key(d) == key(r)), None)
    if left and (left["mounted"] or left["deep"]) and not force:
        raise Held(holds(host, left))


def before_start(host, uuid):
    """Eject the drives that a VM gets as it starts. libvirt would take them from Ubuntu while files on them are open, which damages them.

    Returns those that Ubuntu cannot let go of: [dict(ids=(vendor, product), name, why, never)]. never: Ubuntu runs from it, so that the VM can only
    start without it. Nothing is taken by force: see disk_use.py."""
    out = []
    if not host.local:
        return out
    then = [e for e in entries(ET.fromstring(host.dom(uuid).XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))) if e[0]]
    for d in plugged() if then else ():
        if not any(fits(e, d) for e in then):
            continue
        found = dict(ids=(d["vendor"], d["product"]), name=d["name"], never=False)
        if ours := [f for _p, f in (d["drives"] or {}).get("mounted", ()) if f in SYSTEM]:
            out.append(dict(found, never=True, why=f"{HOST} runs from it, as {listed(ours)}."))
            continue
        try:
            let_go(host, d, False)
        except Held as e:
            out.append(dict(found, why=str(e)))
    return out


def start_question(name, held):
    """What to ask when before_start() found something: (question, explanation, the button for without, the one for with it or "")."""
    it = "it" if len(held) == 1 else "them"
    why = "\n".join(f"{h['name']}: {h['why']}" for h in held)
    if any(h["never"] for h in held):
        return f"Start {name} without its USB drive?", f"{why}\n\n{name} can't have it while {HOST} runs from it. It stays in the VM's settings.", f"Start without {it}", ""
    # There is no "anyway" here, on purpose: a VM never starts with a drive that this computer is using, see disk_use.py
    return (f"Start {name} without its USB drive?", f"{why}\n\nThe VM can't have {it} while {HOST} is using {it}. Without {it}, the VM starts as usual, and you can add {it} later below its screen. "
            f"To start with {it}, close the files and programs first and press Start again.", f"Start without {it}", "")


def take_from_vm(host, r):
    """Take a device from the running VM that has it, or the disk that is the drive in it. That VM's settings stay as they are, so it can have it
    again later. Returns what undoes it: [(the VM, XML)]."""
    uuid = r["other_id"] or r["disk_id"]
    if not uuid:
        return []
    dom, names = host.dom(uuid), set((r["drives"] or {}).get("names", ()))

    def there():
        root = ET.fromstring(dom.XMLDesc(0)) if dom.isActive() else ET.Element("domain")
        if r["other_id"]:
            return [e[4] for e in entries(root) if e[3] and fits(e, r)]
        return [d for d in root.findall("devices/disk") if (s := d.find("source")) is not None and s.get("dev") and os.path.basename(os.path.realpath(s.get("dev"))) in names]
    back = [(dom, ET.tostring(x, encoding="unicode")) for x in there()]
    try:
        for _d, xml in back:
            dom.detachDeviceFlags(xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as e:
        raise UsbError(f"{user(r)} did not let go of it: {e}") from e
    for _ in range(100):                        # a system inside the VM is asked first for a disk, and may take its time
        if not there():
            return back
        time.sleep(0.1)
    raise UsbError(f"{user(r)} has not let go of it yet. Eject it inside that VM, or shut that VM down, then try again.")


def fresh(host, uuid, wanted):
    """The row as it is at this moment. Between the look at the list and the click, somebody may have pulled the device out."""
    return next((r for r in look(host, uuid) if key(r) == key(wanted)), None)


def add(host, uuid, wanted, force=False, whole=False):
    """Give the VM a device: at once when it runs, and at every start from now on. Whoever uses it now, Ubuntu or another VM, loses it.

    wanted: the row that the person saw. If a VM has begun to use the device since then, nothing happens, because they were not told.
    force: take a drive also when Ubuntu cannot eject it. Without it, Held is raised then.
    whole: unload the whole driver of this computer for it, also when the VM has the device already but it does not work there.
    Returns what else the person should know, or ""."""
    r = fresh(host, uuid, wanted)
    if r is None or not r["here"]:
        raise UsbError("It is not plugged in any more.")
    if r["has"]:
        if not whole:
            return ""
        let_go_of(host.dom(uuid), r)
        as_root("usb-back")                     # so that its driver is known and can be taken away as a whole
        r = dict(r, has=False)
    if why := stays(r):
        raise UsbError(why)
    said = ""
    if r["on"] and user(r) and user(r) != user(wanted):
        raise UsbError(f"{user(r)} began to use it in the meantime. Try again to take it from there.")
    if r["on"]:                                 # a VM that is off gets it later: see before_start()
        let_go(host, r, force)
        clear_shells(host, uuid, r)
        back = take_from_vm(host, r)
        try:
            said = free_driver(host, r, whole)
            host.refuse_plugging(uuid, element(r, True))        # the drive in it can still be in a VM that has the whole controller
            host.dom(uuid).attachDeviceFlags(element(r, True), libvirt.VIR_DOMAIN_AFFECT_LIVE)
        except (libvirt.libvirtError, UsbError, *not_allowed()) as e:
            driver_back(host, r)
            for dom, xml in back:               # it did not come here, so the other VM should not lose it either
                try:
                    dom.attachDeviceFlags(xml, libvirt.VIR_DOMAIN_AFFECT_LIVE)
                except libvirt.libvirtError as again:
                    debug.log.warning("USB device not given back to %s: %s", dom.name(), again)
            if isinstance(e, (UsbError, *not_allowed())):
                raise UsbError(str(e)) from e
            if not no_ports(e) or r["twin"]:
                who = programs([node(r)]) if host.local else []
                raise UsbError(refused(e) + (f"\n{listed(who)} in {HOST} has it open." if who else "")) from e
            if not r["later"]:
                save(host, uuid, r)             # raises its own words when that does not work either
            raise UsbError("All USB ports of the VM are taken, and it cannot get more while it runs. Its settings have more now, with this device in one of them. "
                           "Shut the VM down fully and start it again.") from e
    # With two of a model, the settings could not say which one is meant, and libvirt would then refuse to start the VM.
    if not r["later"] and not r["twin"]:
        try:
            save(host, uuid, r)
        except (UsbError, libvirt.libvirtError) as e:
            raise UsbError(f"The VM has it now, but does not get it by itself at the next start. {e}" if r["on"] else refused(e)) from e
    # QEMU takes a device from the drivers of Ubuntu, but a program that speaks to the device itself keeps it, and QEMU does not say so
    who = programs([node(r)]) if r["on"] and host.local else []
    return said or (f"{listed(who)} in {HOST} still has {r['name']} open. If it does not work in the VM, close that program, then remove the device and add it again." if who else "")


def as_root(*args):
    """Run virtmenu-gpu as root, which asks for the password. Raises UsbError when it did not work or when the person cancelled."""
    try:
        p = subprocess.run([*([] if os.geteuid() == 0 else ["pkexec"]), gpu.TOOL, *args], capture_output=True, text=True, timeout=300)
    except OSError as e:
        raise UsbError(str(e)) from e
    if p.returncode in (126, 127):              # pkexec's own: cancelled, or not allowed
        raise UsbError("The password was not entered.")
    if p.returncode:
        raise UsbError(p.stderr.strip().removeprefix("virtmenu: ") or "It did not work.")


def free_driver(host, r, whole=False):
    """Take this computer's driver off a device before a VM gets it, see usb_driver.py. Returns what to tell the person, or "".

    When a VM starts with the device, libvirt's hook does this, without a password. Most devices also work when only QEMU takes them, so the person
    gets them without the password as well. Bluetooth adapters are known not to."""
    if not host.local or not usb_driver.ours(r["port"]):
        return ""
    try:
        as_root("usb-take", r["port"], *(["whole"] if whole else []))
    except UsbError as e:
        if whole or "Bluetooth" in r["kinds"]:
            raise UsbError(f"{HOST}'s driver has to let go of it first, or it does not work in the VM. {e}") from e
        return f"{HOST}'s driver was not taken off {r['name']} first. If it does not work in the VM, remove it and add it again. {e}"
    return ""


def driver_back(host, r):
    """Put the driver back after a device came back from a VM. Returns what to tell the person when that did not work, or ""."""
    if not (host.local and r["port"] and usb_driver.waits(r["port"])):
        return ""
    try:
        as_root("usb-back")
    except UsbError as e:
        return f"{HOST} can't use {r['name']} yet. Plug it in again, restart this computer, or run: sudo virtmenu-gpu usb-back. {e}"
    return ""


def second_try(host, rows, went, fine=()):
    """After Bluetooth adapters were added: (their rows, the question whether they work). None when there is nothing to ask. Only the person can see
    whether Bluetooth is on inside the VM. fine: the models, vendor:product, for which they said so before."""
    mine = [r for r in rows if r["name"] in went and r["on"] and "Bluetooth" in r["kinds"] and not {f"{r['vendor']}:{r['product']}"} & {*fine} and
            not usb_driver.is_whole(f"{r['vendor']}:{r['product']}")] if host.local else []
    if not mine:
        return None
    return mine, (f"Does Bluetooth work in the VM now? If it stays off there, Virt Menu can unload {HOST}'s whole Bluetooth driver and add the adapter again. "
                  "It then does so every time.")


def not_allowed():
    """The error of Host.refuse_plugging(). core needs this file, so it can't be taken at the top."""
    from . import core
    return (core.DiskHeld,)


def node(r):
    """The file through which programs speak to a USB device directly."""
    return f"/dev/bus/usb/{r['bus']:03d}/{r['dev']:03d}"


def no_ports(e):
    """Whether libvirt refused because the VM has no free USB port, or no USB at all."""
    return any(x in str(e) for x in ("No free USB ports", "no USB bus", "No 'usb-bus' bus"))


def refused(e):
    """libvirt's reason in words that say what to do, or its own when there is nothing to add."""
    return f"The VM has no free USB port. Remove another device from it first.\n{e}" if no_ports(e) else str(e)


def save(host, uuid, r):
    """Write the device into the VM's settings, so that the VM gets it at every start. When all USB ports there are taken, it gets more."""
    dom = host.dom(uuid)
    try:
        dom.attachDeviceFlags(element(r, False), libvirt.VIR_DOMAIN_AFFECT_CONFIG)
    except libvirt.libvirtError as e:
        root = host.xml(uuid)
        # Old machine types belong to old systems, which often have no driver for this controller
        if not no_ports(e) or "q35" not in (root.find("os/type").get("machine") or ""):
            raise UsbError(refused(e)) from e
        more_ports(root)
        host.define(root)
        host.dom(uuid).attachDeviceFlags(element(r, False), libvirt.VIR_DOMAIN_AFFECT_CONFIG)


def more_ports(root):
    """Give the VM in this XML one more USB controller. 15 ports are the most that it can have. Without the number it would have four."""
    devices = root.find("devices")
    for c in devices.findall("controller[@type='usb'][@model='none']"):     # this says that the VM is to have no USB
        devices.remove(c)
    taken = {int(c.get("index") or 0) for c in devices.findall("controller[@type='usb']")}
    ET.SubElement(devices, "controller", type="usb", index=str(next(i for i in range(len(taken) + 1) if i not in taken)), model="qemu-xhci", ports="15")


def clear_shells(host, uuid, r):
    """Take entries of this model out of the running VM whose device is gone. QEMU has nothing behind them, but libvirt counts them."""
    here = plugged() if host.local else plugged_there(host)
    dom = host.dom(uuid)
    for e in entries(ET.fromstring(dom.XMLDesc(0))):
        if e[:2] == (r["vendor"], r["product"]) and (not e[3] or not any(fits(e, d) for d in here)):
            dom.detachDeviceFlags(ET.tostring(e[4], encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_LIVE)


def remove(host, uuid, wanted):
    """Take a device out of the VM and out of its settings. Ubuntu has it again when this returns. Returns what else the person should know, or ""."""
    dom = host.dom(uuid)
    r = fresh(host, uuid, wanted) or wanted
    let_go_of(dom, r)
    for e in entries(ET.fromstring(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))):
        if fits(e, r):
            dom.detachDeviceFlags(ET.tostring(e[4], encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_CONFIG)
    return driver_back(host, r)


def let_go_of(dom, r):
    """Have the running VM give up a device, and wait until it has. Its settings stay."""
    if not dom.isActive():
        return
    mine = lambda e: fits(e, r) if r["here"] else e[:2] == (r["vendor"], r["product"])
    for e in [e for e in entries(ET.fromstring(dom.XMLDesc(0))) if mine(e)]:
        dom.detachDeviceFlags(ET.tostring(e[4], encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_LIVE)
    for _ in range(50):                         # the VM lets go a moment later
        if not dom.isActive() or not any(mine(e) for e in entries(ET.fromstring(dom.XMLDesc(0)))):
            return
        time.sleep(0.1)
    raise UsbError("The VM has not let go of it yet. Eject it inside the VM, then try again.")


def each(fn, host, uuid, rows, **more):
    """Do add() or remove() for each device in turn. One that does not work does not keep the others from it. more: for the function, such as force.
    Returns (names that worked, [(name, reason)], [(row, what holds it)] for drives that can be taken by force, [what else to say])."""
    went, failed, held, said = [], [], [], []
    for r in rows:
        try:
            if words := fn(host, uuid, r, **more):
                said.append(words)
            went.append(r["name"])
        except Held as e:
            held.append((r, str(e)))
        except (gpu.GpuError, libvirt.libvirtError, OSError, subprocess.SubprocessError) as e:
            debug.log.warning("USB %s: %s", fn.__name__, e)
            failed.append((r["name"], str(e)))
    return went, failed, held, said


def why_not_started(text):
    """What to do when libvirt did not start a VM because of a USB device, or "" when that was not the reason. text: libvirt's own words."""
    if m := re.search(r"USB device \S+ is in use by driver \S+, domain (.+)", text):
        return f"{m[1].strip()} has one of its USB devices now. Open the screen of one of the two VMs, choose the device under USB devices and press Remove."
    if re.search(r"Multiple USB devices for ", text):
        return "Two USB devices of the same model are plugged in, and the VM's settings cannot tell them apart. Unplug one, or remove it under USB devices below the VM's screen."
    return ""
