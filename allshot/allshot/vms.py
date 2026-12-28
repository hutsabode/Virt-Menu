"""Pictures of running virtual machines, taken from outside, and setting up the helper where that cannot work."""
import glob
import io
import os
import re
import time
import xml.etree.ElementTree as ET

import libvirt
from PIL import Image

from . import ShotError, helper

libvirt.registerErrorHandler(lambda _ctx, _err: None, None)     # errors are raised; do not also print

# One private network for Virt Menu and All Shot. Whichever program needs it first makes it, both in the same way.
NETWORK, GATEWAY, CARD = "virtmenu-picture", "10.213.77.1", "52:54:00:76:6d:"
OLD_NETWORK, OLD_GATEWAY, OLD_CARD = "allshot", "10.213.78.1", "52:54:00:61:73:"        # All Shot's own, until 1.2.0
VIRTMENU_MEMORY = "/dev/shm/virtmenu-lg-"
STICK = "/var/lib/allshot/helper.img"
NETWORK_XML = f"""<network>
  <name>{NETWORK}</name>
  <bridge name='virbr-vmpic' stp='off' delay='0'/>
  <dns enable='no'/>
  <ip address='{GATEWAY}' netmask='255.255.255.0'><dhcp><range start='10.213.77.251' end='10.213.77.254'/></dhcp></ip>
</network>"""


def connect():
    """Open connections: the system's VMs, and the user's own ones if there are any (GNOME Boxes makes such VMs)."""
    out, problem = [], None
    uris = ["qemu:///system"]
    if glob.glob(os.path.expanduser("~/.config/libvirt/qemu/*.xml")):
        uris.append("qemu:///session")
    for uri in uris:
        try:
            out.append(libvirt.open(uri))
        except libvirt.libvirtError as e:
            problem = problem or e
    if problem and not out:
        raise ShotError("The virtual machines cannot be reached. Log out and back in once after installing, so that "
                        f"you may use them. ({problem.get_error_message()})")
    return out


def pci_class(address):
    """The class of one of this computer's PCI devices, such as 0x030000, or ""."""
    try:
        with open("/sys/bus/pci/devices/{:04x}:{:02x}:{:02x}.{:x}/class".format(*address), encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return ""


def describe(root):
    """What matters for pictures in a VM's XML."""
    vm = dict(name=root.findtext("name"), uuid=root.findtext("uuid"), heads=0, accelerated=False, gpu=False, link=None)
    old = None
    devices = root.find("devices")
    for video in devices.findall("video/model"):
        if video.get("type") != "none":
            vm["heads"] += int(video.get("heads") or 1)
            accel = video.find("acceleration")
            vm["accelerated"] |= accel is not None and accel.get("accel3d") == "yes"
    for dev in devices.findall("hostdev"):
        if dev.get("type") == "pci" and (a := dev.find("source/address")) is not None:
            where = [int(a.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function")]
            vm["gpu"] |= pci_class(where).startswith("0x03")
        vm["gpu"] |= dev.get("type") == "mdev" and dev.get("display") != "on"
    for mac in devices.findall("interface/mac"):
        text = mac.get("address", "").lower()
        if text.startswith(CARD):
            vm["link"] = (GATEWAY, int(text[-2:], 16))
        elif text.startswith(OLD_CARD):
            old = (OLD_GATEWAY, int(text[-2:], 16))
    vm["link"] = vm["link"] or old
    vm["needs_helper"] = vm["gpu"] or vm["accelerated"] or not vm["heads"]
    return vm


def running(conns):
    """[(description, domain)] of the VMs that are on."""
    found = []
    for conn in conns:
        try:
            for dom in conn.listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE):
                try:
                    found.append((describe(ET.fromstring(dom.XMLDesc(0))), dom))
                except libvirt.libvirtError:
                    pass                        # it was turned off just now
        except libvirt.libvirtError as e:
            raise ShotError(f"The virtual machines cannot be listed: {e.get_error_message()}") from e
    return sorted(found, key=lambda x: x[0]["name"].lower())


# ------------------------------------------------ from outside

def _screen(dom, head):
    stream = dom.connect().newStream(0)
    try:
        dom.screenshot(stream, head, 0)
        data = io.BytesIO()
        stream.recvAll(lambda _s, part, _o: data.write(part), None)
        stream.finish()
    except libvirt.libvirtError:
        try:
            stream.abort()
        except libvirt.libvirtError:
            pass
        raise
    data.seek(0)
    with Image.open(data) as f:
        return f.convert("RGB")


def _empty(image):
    """A second screen that the VM does not use is one colour, or has only a short line of text on it."""
    colours = image.getcolors(8)
    return bool(colours) and max(n for n, _c in colours) > 0.97 * image.width * image.height


def from_outside(vm, dom):
    out, problem = [], None
    for head in range(vm["heads"]):
        try:
            image = _screen(dom, head)
        except (libvirt.libvirtError, OSError) as e:
            problem = problem or e
            continue
        if head == 0 or not _empty(image):
            out.append((f"Screen {head + 1}", image))
    if not out and problem:
        raise ShotError(f"The VM's screen could not be copied: {problem}")
    return out


# ------------------------------------------------ with the Virt Menu helper, if a VM has only that

def _still(mem, look_only, wait):
    """One picture out of the memory that the Virt Menu helper writes to."""
    end, start = time.monotonic() + wait, None
    while time.monotonic() < end:
        if not look_only:
            mem.tick()
        s = mem.state()
        if s:
            beat, w, h, slots, seq, latest, _fault = s
            start = start or (beat, seq)
            fresh = beat != start[0] if look_only else seq != start[1]      # what is there may be hours old
            if slots and fresh:
                at = mem.frame(w, h, latest)
                data = bytes(mem.map[at:at + w * h * 4])
                now = mem.state()
                if now and now[1:4] == s[1:4] and now[4] - seq < 2:         # not overwritten meanwhile
                    return Image.frombuffer("RGB", (w, h), data, "raw", "BGRX", 0, 1)
        time.sleep(0.03)
    return None


def from_virtmenu(vm):
    path = VIRTMENU_MEMORY + vm["uuid"][:8]
    image = None
    if os.path.exists(path):
        from .virtmenu_memory import HOST_BEAT, Memory
        try:
            mem = Memory(path, look_only=True)
            before = mem.u32(HOST_BEAT)
            time.sleep(0.4)
            in_use = mem.u32(HOST_BEAT) != before       # Virt Menu shows this VM now, so only look
            image = _still(mem if in_use else Memory(path), in_use, 4)
        except (OSError, ValueError):
            pass
    if image is None and vm["link"] and vm["link"][0] == GATEWAY:
        from .virtmenu_link import LinkMemory
        gateway, number = vm["link"]
        mem = LinkMemory(number, gateway)               # it cannot listen while Virt Menu shows this VM
        try:
            end = time.monotonic() + 2
            while time.monotonic() < end and not mem.sock:
                time.sleep(0.05)
            image = _still(mem, False, 5) if mem.sock else None
        finally:
            mem.close()
    return [("Monitor 1", image)] if image else []


# ------------------------------------------------ where the monitors stand

def _overlap(a, b):
    across, down = (min(a[i] + a[i + 2], b[i] + b[i + 2]) - max(a[i], b[i]) for i in (0, 1))
    return max(across, 0) * max(down, 0)


def side_by_side(sizes, at=0):
    out = []
    for w, h in sizes:
        out.append((at, 0, w, h))
        at += w
    return out


def layout(pictures):
    """[(x, y, width, height)] of the monitors as they stand on the VM's desktop, or None if the helper does not know.

    Windows gives x and y in pixels that all monitors share, and no "desk". Linux can scale each monitor differently: there, x, y and
    "desk", the size of the whole desktop, are in pixels of that monitor. The result is in pixels of the first one that has them."""
    known = [p for p in pictures if p["desk"]]
    if known:
        whole = known[0]["desk"]
        def place(p):
            across, down = whole[0] / p["desk"][0], whole[1] / p["desk"][1]
            return p["x"] * across, p["y"] * down, p["image"].width * across, p["image"].height * down
    else:
        known = pictures
        def place(p):
            return p["x"], p["y"], *p["image"].size
    found = [place(p) for p in known]
    for i, a in enumerate(found):               # two monitors with the same picture, or an older Linux helper: all are at 0, 0
        if any(_overlap(a, b) > 0.02 * min(a[2] * a[3], b[2] * b[3]) for b in found[:i]):
            return None
    left, top = min(p[0] for p in found), min(p[1] for p in found)
    found = [(x - left, y - top, w, h) for x, y, w, h in found]
    others = [p for p in pictures if not any(p is k for k in known)]
    beside = iter(side_by_side([p["image"].size for p in others], max(x + w for x, _y, w, _h in found)))
    found = iter(found)
    return [next(beside) if any(p is o for o in others) else next(found) for p in pictures]


# ------------------------------------------------ all ways together

def shoot(vm, dom, wait=4.0):
    """([(title of the screen, picture, place, name)], [remarks]). The places (x, y, width, height) are for each other, not for other VMs.
    The name is the graphics card's in Windows and the plug's in Linux, or the title again where there is none."""
    def beside(pictures):
        return [(name, image, place, name) for (name, image), place in zip(pictures, side_by_side([i.size for _n, i in pictures]))]
    remarks = []
    if vm["needs_helper"]:
        if vm["link"]:
            try:
                ensure_network(dom.connect(), vm["link"][0])
                pictures, remarks = helper.shoot(*vm["link"], wait=wait)
                remarks = [f"{vm['name']}: {text}" for text in remarks]       # the helper does not know what its VM is called here
                if pictures:
                    places = layout(pictures) or side_by_side([p["image"].size for p in pictures])
                    return [(f"Monitor {i + 1}", p["image"], place, p["name"]) for i, (p, place) in enumerate(zip(pictures, places))], remarks
            except helper.NoAnswer:
                pass
            except ShotError as e:
                remarks.append(str(e))
        pictures = from_virtmenu(vm)
        if pictures:
            return beside(pictures), remarks
        what = "its graphics card's monitors" if vm["gpu"] or not vm["heads"] else "its 3D screen"
        remarks.append(f"{vm['name']}: no picture of {what}, because the helper in the VM did not answer. "
                       "Use Set up helper next to the VM.")
        if vm["accelerated"] or not vm["heads"]:
            return [], remarks
    return beside(from_outside(vm, dom)), remarks


# ------------------------------------------------ setting up the helper

def ensure_network(conn, gateway=GATEWAY, create=False):
    """Turn on the private network. Making it is only for setting up."""
    name = NETWORK if gateway == GATEWAY else OLD_NETWORK
    if name == NETWORK:
        drop_old_network(conn)
    try:
        net = conn.networkLookupByName(name)
    except libvirt.libvirtError:
        if not create or name != NETWORK:
            return
        net = conn.networkDefineXML(NETWORK_XML)
    if not net.autostart():
        net.setAutostart(True)
    if not net.isActive():
        net.create()


def drop_old_network(conn):
    """Remove All Shot's former network, once no VM has a card on it."""
    try:
        net = conn.networkLookupByName(OLD_NETWORK)
        both = (0, libvirt.VIR_DOMAIN_XML_INACTIVE)
        if OLD_GATEWAY not in net.XMLDesc(0) or any(OLD_CARD in d.XMLDesc(f).lower() or f"network='{OLD_NETWORK}'" in d.XMLDesc(f)
                                                    for d in conn.listAllDomains() for f in both):
            return
        if net.isActive():
            net.destroy()
        net.undefine()
    except libvirt.libvirtError:
        pass                                            # there is none


def _move_card(dom):
    """Take the card on the former network out of the saved definition. A running VM keeps it until it is turned off."""
    root = ET.fromstring(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
    for nic in root.findall("devices/interface"):
        mac = nic.find("mac")
        if mac is not None and mac.get("address", "").lower().startswith(OLD_CARD):
            dom.detachDeviceFlags(ET.tostring(nic, encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_CONFIG)


def _numbers_in_use(conn):
    used = set()
    for dom in conn.listAllDomains():
        for text in re.findall(re.escape(CARD) + "([0-9a-f]{2})", dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE).lower() +
                               (dom.XMLDesc(0).lower() if dom.isActive() else "")):
            used.add(int(text, 16))
    return used


def add_card(dom):
    """Give the VM the private network card. True if it can be used now, False if the VM must be turned off and on."""
    conn = dom.connect()
    ensure_network(conn, create=True)
    saved = describe(ET.fromstring(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)))
    now = describe(ET.fromstring(dom.XMLDesc(0)))
    moving = now["link"] and now["link"][0] == OLD_GATEWAY
    if now["link"] and not moving or moving and saved["link"] and saved["link"][0] == GATEWAY:
        return True
    if saved["link"] and not moving:
        return False
    used = _numbers_in_use(conn)
    number = next(n for n in range(2, 255) if n not in used)
    mac, ip = f"{CARD}{number:02x}", f"{GATEWAY.rpartition('.')[0]}.{number}"
    net = conn.networkLookupByName(NETWORK)
    both = libvirt.VIR_NETWORK_UPDATE_AFFECT_LIVE | libvirt.VIR_NETWORK_UPDATE_AFFECT_CONFIG
    host = f"<host mac='{mac}' ip='{ip}'/>"
    if mac in net.XMLDesc(0).lower():                   # left over from a VM that is gone
        net.update(libvirt.VIR_NETWORK_UPDATE_COMMAND_DELETE, libvirt.VIR_NETWORK_SECTION_IP_DHCP_HOST, 0, host, both)
    net.update(libvirt.VIR_NETWORK_UPDATE_COMMAND_ADD_LAST, libvirt.VIR_NETWORK_SECTION_IP_DHCP_HOST, 0, host, both)
    # e1000e works in Windows without extra drivers. "isolated" keeps VMs away from each other.
    card = (f"<interface type='network'><mac address='{mac}'/><source network='{NETWORK}'/><model type='{{}}'/>"
            "<port isolated='yes'/></interface>")
    root = ET.fromstring(dom.XMLDesc(0))
    model = "e1000e" if "q35" in (root.find("os/type").get("machine") or "") else "e1000"
    card = card.format(model)
    if dom.isPersistent():
        dom.attachDeviceFlags(card, libvirt.VIR_DOMAIN_AFFECT_CONFIG)
        _move_card(dom)
    if moving:
        return True                                     # its former card works until the VM is turned off
    try:
        dom.attachDeviceFlags(card, libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as e:                   # no free slot: it is there after turning the VM off and on
        if not dom.isPersistent():
            raise ShotError(f"The VM cannot be given a network card while it is on: {e.get_error_message()}") from e
        return False
    return True


def _stick(dom):
    for disk in ET.fromstring(dom.XMLDesc(0)).findall("devices/disk"):
        source = disk.find("source")
        if source is not None and source.get("file") == STICK:
            return disk
    return None


def plug_stick(dom):
    """Plug a small USB drive with the helper into the VM. It is gone when the VM is turned off."""
    if _stick(dom) is not None:
        return
    root = ET.fromstring(dom.XMLDesc(0))
    used = {t.get("dev") for t in root.findall("devices/disk/target")}
    dev = next(d for d in (f"sd{c}" for c in "zyxwvutsrqponmlkjihgfedcba") if d not in used)
    try:
        dom.attachDeviceFlags(f"""<disk type='file' device='disk'><driver name='qemu' type='raw'/>
            <source file='{STICK}'><seclabel model='dac' relabel='no'/></source>
            <target dev='{dev}' bus='usb' removable='on'/><readonly/><serial>ALLSHOT</serial></disk>""",
                              libvirt.VIR_DOMAIN_AFFECT_LIVE)
    except libvirt.libvirtError as e:
        raise ShotError(f"The drive with the helper could not be plugged into the VM: {e.get_error_message()}") from e


def unplug_stick(dom):
    disk = _stick(dom)
    if disk is not None:
        try:
            dom.detachDeviceFlags(ET.tostring(disk, encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_LIVE)
        except libvirt.libvirtError:
            pass


def find_helper(dom):
    """The version of the helper that is in the VM already, from this program or from Virt Menu. "" is an old one, None is none."""
    link = describe(ET.fromstring(dom.XMLDesc(0)))["link"]
    ensure_network(dom.connect(), link[0])
    try:
        return helper.version(*link)
    except helper.NoAnswer:
        return None


def set_up(dom):
    """Everything on this side: (can the helper reach us now or only after a restart of the VM, version as in find_helper).
    The drive with the helper is only plugged in if the VM needs it."""
    try:
        new_card = not describe(ET.fromstring(dom.XMLDesc(0)))["link"]
        ready = add_card(dom)
        found = find_helper(dom) if ready else None
        end = time.monotonic() + 10                     # a card that was just plugged in needs a moment to get its address
        while ready and new_card and found is None and time.monotonic() < end:
            found = find_helper(dom)
        if not found:
            plug_stick(dom)
        return ready, found
    except libvirt.libvirtError as e:
        raise ShotError(f"The VM could not be set up: {e.get_error_message()}") from e
