"""Everything that talks to libvirt and to the virt-install tools. No GTK here."""
import contextlib
import copy
import ctypes
import gc
import grp
import json
import os
import pwd
import re
import socket
import struct
import subprocess
import time
import urllib.parse
import uuid as uuids
import xml.etree.ElementTree as ET

import libvirt

from . import bootlog, discs, disk_use, display, distro, drivers, firmware, gpu, in_vm, own_files, patient, qemu_line, sound, vm_order
from .debug import log
from .gpu import HELPER_DISC, _hostdev_addr  # importing gpu also registers the qemu XML namespace

libvirt.registerErrorHandler(lambda ctx, err: None, None)   # errors are raised; do not also print


class HostError(Exception):
    pass


class CardHeld(HostError):
    """A VM did not start because its hardware counts as taken, although no VM in the list has it. The window offers to free it.
    addrs: the hardware. pids: QEMU processes that still have it, which would have to end."""
    def __init__(self, text, addrs, pids=()):
        super().__init__(text)
        self.addrs, self.pids = sorted(addrs), list(pids)


class DiskHeld(HostError):
    """A VM did not start, or did not get a device, because another running VM or this computer has it: a disk or any other hardware. The window can offer ways on then,
    but no way around it, see disk_use.py."""
    def __init__(self, text, uses):
        """uses: [disk_use.Use], never empty."""
        super().__init__(text)
        self.uses = uses


def hook_says(error):
    """What our own part of libvirt's start says, or "" for every other error. libvirt wraps it in the command line of the script and puts everything
    in front that the script noted on the way, which has nothing to do with the problem."""
    text = str(error)
    if "hooks/qemu.d/virtmenu " not in text or "virtmenu: " not in text:
        return ""
    return text.rsplit("virtmenu: ", 1)[1].strip()


def device_taken(error):
    """What to do when a VM did not start because another one has its graphics card or another PCI device, or "" for every other error.
    libvirt only names an address, which means nothing to a person who looks for the VM to shut down."""
    m = re.search(r"PCI device (\S+) is in use by driver \w+, domain (.+)", str(error))
    if not m:
        return ""
    found = gpu.scan().get(m[1])
    what = f"the graphics card {found.name}" if found is not None and found.is_gpu else f"{found.name} ({m[1]})" if found is not None else f"the device {m[1]}"
    return f"{m[2]} is running and has {what}. Only one VM can have it at a time. Shut {m[2]} down first, then start this one."


STATES = {0: "no state", 1: "running", 2: "blocked", 3: "paused", 4: "shutting down",
          5: "shut off", 6: "crashed", 7: "suspended"}


def state_of(dom):
    """The state in words. libvirt holds a VM paused for a moment while it starts, which is not a pause."""
    state, why = dom.state()
    if state == libvirt.VIR_DOMAIN_PAUSED and why == libvirt.VIR_DOMAIN_PAUSED_STARTING_UP:
        return "starting"
    return STATES.get(state, "?")


def now_and_later(dom):
    """The flags for a change that counts for the definition of a VM, and also at once when the VM runs."""
    return libvirt.VIR_DOMAIN_AFFECT_CONFIG | (libvirt.VIR_DOMAIN_AFFECT_LIVE if dom.isActive() else 0)


def has_crashed(dom):
    """Whether QEMU itself broke down at the last run. A crash of the system inside does not count."""
    return dom.state() == [libvirt.VIR_DOMAIN_SHUTOFF, libvirt.VIR_DOMAIN_SHUTOFF_CRASHED]


def give_back():
    """Return memory that this program no longer uses to the system, instead of keeping it for later."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def shown(state):
    """A state in the words of the menus. libvirt says paused for what Suspend does, and suspended for a VM that sleeps by itself."""
    return {"paused": "suspended", "suspended": "asleep"}.get(state, state)


CONFIG = os.path.join(own_files.config_dir(),
                      "virtmenu", "config.json")
DELETED = os.path.join(own_files.state_dir(), "virtmenu", "deleted")
OWN_HELPERS = "virtmenu-backup-"                # what backup.py needs for a moment: a paused helper that reads disks, and storage pools. They are no VMs or pools of the person
DEFAULTS = dict(connections=["qemu:///system"], remotes=[], firmware="uefi", screens="both",
                cpu="host-passthrough", disk_format="qcow2", interval=2, confirm=True,
                scaling="fit", lists_at="far", ai_model="normal", text_size=2, list_chars=40, window=None, display="console", bridge_offered=False,
                next_key=None, next_wheel=True,     # the ways to the next VM, see flip.py. None: the Pause key
                next_here=True,                  # whether this computer is a stop on that way, see here.py
                next_wheel_here=False,           # whether the wheel's click counts on this computer's desktop, too, see WheelHere there
                full_on={},                      # {VM: placement.STAYS, placement.FREE, or the name of a monitor for a saved remote desktop}. Without an entry, its place under Arrange counts, see spread.py
                at_edge={},                      # {VM: what the mouse does at the edge of full screen when the VM has another screen there}, see beyond.py
                spread={},                       # {VM: "here"}, see like_here.py. Older versions kept the monitors of a VM's full screen here, which wall.adopted() brings over
                no_line=[],                     # the VMs that shall not get QEMU's own line for their screen, see qemu_screen.py
                joins=[],                       # the VMs whose virtual screen shall join their desktop when they run next, see more_screens.py
                stood={},                        # {VM: [[screen, area]]}: how the screens stood on its desktop before full screen arranged them like this computer's
                wall={},                         # the page that arranges the screens of all VMs on all monitors, see wall.py
                desk_word="",                    # the desktop's word for the permission to show this computer's own screen, see desk_cast.py
                mesh=[],                         # the MeshCentral servers, see mesh_pages.py
                lend_ok={},                      # by uuid: what the person agreed to show on this VM's monitors, see lend_pages.py
                in_vms={})                       # the VMs that may show a Virt Menu of their own, by uuid: the code and whether it opens by itself, see in_vm.py


def load_config():
    """The person's settings, with the usual value for everything that the file does not have.

    list_chars is how many characters fit on a line of the menu's lists. It changes when the person drags the border.
    lists_at says where the menu is: "far" from the back arrow, which is the right edge of the monitor, or "near" it. It is not called
    left or right, because a person may count the sides from the computer's point of view. It used to be menu_at, and before that
    menu_side. The new name makes the new order count for everyone, since the file has every setting in it, also those that nobody chose.
    """
    cfg = copy.deepcopy(DEFAULTS)               # with its own lists, or a change to one would also change the usual value
    cfg.update(_in_file())
    if in_vm.SHOWN_IN:
        in_vm.for_second(cfg)
    _known.clear()
    _known.update(copy.deepcopy(cfg))
    return cfg


_known = {}                                     # the settings as this program last read or wrote them, see save_config()


def _in_file():
    """What the file has now. {} when there is none, or none that can be read."""
    return own_files.read_json(CONFIG, {})


def save_config(cfg):
    """Save the settings.

    Two Virt Menus can run at once, one here and one on the monitors of a VM (in_vm.py). So each writes only what it changed itself since it last read or
    wrote, and leaves the rest as the file has it. Otherwise the one that saves last would take back what the other one has saved."""
    if _known:
        now, gone = _in_file(), object()
        own = in_vm.OWN if in_vm.SHOWN_IN else ()
        for k in {*cfg, *_known}:
            if k in own or cfg.get(k, gone) == _known.get(k, gone) and (k in now or in_vm.SHOWN_IN):
                continue
            if k in cfg:
                now[k] = cfg[k]
            else:
                now.pop(k, None)
        _known.clear()
        _known.update(copy.deepcopy(cfg))
        cfg = now
    own_files.write_json(CONFIG, cfg, aside=f".{os.getpid()}.tmp")


def tool(args, stdin=None, timeout=None):
    """Run a command-line tool and return its output, or raise HostError."""
    try:
        r = subprocess.run(args, input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as e:
        raise HostError(f"{args[0]} is not installed.") from e
    except subprocess.TimeoutExpired as e:
        raise HostError(f"{args[0]} did not finish in time.") from e
    if r.returncode:
        text = (r.stderr.strip() or r.stdout.strip() or f"exit code {r.returncode}")
        # virt-install surrounds the real reason with warnings and advice
        real = re.search(r"^ERROR\s+(.*?)(?=^Domain installation does not|\Z)", text, re.M | re.S)
        raise HostError(real[1].strip() if real else text)
    return r.stdout


def human(n):
    """A number of bytes in the unit that is easy to read."""
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if abs(n) < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


# What a computer had when the system was made. Such systems have no drivers for anything newer.
HARDWARE = {"older": dict(bus="ide", nic="rtl8139", video="vga", sound="ac97"), "dos": dict(bus="ide", nic="pcnet", video="cirrus", sound="sb16")}




def disc_drive(found):
    """(drive, disc that is in it now) for the next disc of the person, or ("", "") when the VM needs one more drive. found: from Host.media().

    An empty drive comes first. Then the last one with a disc of the person, because that is the one to swap, as with the discs of a game. Our own
    two discs stay in, because the person may still be installing from them."""
    drives = [(m["target"], m["path"]) for m in found if m["kind"] == "cdrom"]
    empty = [d for d in drives if not d[1]]
    theirs = [d for d in drives if d[1] and d[1] not in (drivers.disc(), HELPER_DISC)]
    return empty[0] if empty else theirs[-1] if theirs else ("", "")


OPTIONAL = {True: {"startupPolicy": "optional"}}         # for the driver disc: a VM also starts when its package was removed


def closed_folders(path, user=""):
    """The folders on the way to a file that the VMs' own user may not pass, such as a home folder. Empty when all is well."""
    user = user or distro.vm_user()
    try:
        who = pwd.getpwnam(user)
        groups = {who.pw_gid, *(g.gr_gid for g in grp.getgrall() if user in g.gr_mem)}
    except KeyError:
        return []
    out, folder = [], os.path.dirname(os.path.realpath(path))
    while True:
        try:
            st = os.stat(folder)
        except OSError:
            return out
        ok = bool(st.st_mode & (0o100 if st.st_uid == who.pw_uid else 0o010 if st.st_gid in groups else 0o001))
        if not ok:
            try:                                # an access list can allow one more user
                acl = os.getxattr(folder, "system.posix_acl_access")
                rows = [struct.unpack_from("<HHI", acl, i) for i in range(4, len(acl) - 7, 8)]
                mask = next((p for t, p, _i in rows if t == 0x10), 7)
                ok = any(t == 0x02 and i == who.pw_uid and p & mask & 1 for t, p, i in rows)
            except OSError:
                pass
        if not ok:
            out.insert(0, folder)
        if folder == "/":
            return out
        folder = os.path.dirname(folder)


def let_through(folders, user=""):
    """Let the VMs' own user pass these folders. It cannot see what else is in them."""
    for f in folders:
        tool(["setfacl", "-m", f"u:{user or distro.vm_user()}:--x", f])


def opts(d):
    """{'path': '/a,b', 'bus': ''} -> 'path=/a,,b' for virt-install options. It drops single backslashes, and the name of a drive's label can have some: My\\x20Games."""
    bare = lambda v: str(v).replace("\\", "\\\\").replace(",", ",,")
    return ",".join(f"{k}={bare(v)}" for k, v in d.items() if v not in ("", None))


class Host:
    """One libvirt host: this computer or another one. Everything that the pages want from it goes through here."""
    def __init__(self, uri):
        self.uri, self.conn = uri, None
        self.known_hw = {}                      # VM -> (when, its definition, its hardware list)
        self.titles = {}                        # {UUID: title} of the VMs, "" for none
        self.sound_ways = {}                    # VM -> its way of sound if that is not PipeWire, for offer_pipewire()
        self.sound_faults = {}                  # VM -> what is wrong with its sound settings, for ask_about_sound()

    @property
    def label(self):
        u = urllib.parse.urlparse(self.uri)
        where = f"{u.username + '@' if u.username else ''}{u.hostname}" if u.hostname else "This computer"
        return where + (" (user session)" if u.path == "/session" else "")

    @property
    def local(self):
        return not urllib.parse.urlparse(self.uri).hostname

    def open(self):
        """The connection. A lost one is opened again. For the window it is one that gives up after a short time, so that the window never freezes."""
        conn = patient.for_window(self.conn) if self.conn is not None else None
        if conn is None or not conn.isAlive():
            self.conn = libvirt.open(self.uri)
            conn = patient.for_window(self.conn)
        return conn

    def close(self):
        """Close the connection. One that is broken already is no error."""
        if self.conn is not None:
            try:
                self.conn.close()
            except libvirt.libvirtError:
                pass
            self.conn = None

    describe = None                             # makes both hardware lists of a definition: (every part, the short one). See details.py

    def _hardware(self, d):
        """The VM's two hardware lists. They are only worked out again when the definition changed. Another computer is not asked every time."""
        uuid = d.UUIDString()
        at, text, out = self.known_hw.get(uuid, (0, None, ([], [])))
        if self.describe is None or not self.local and time.monotonic() - at < 15 and text:
            return out
        now = _try(lambda: d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
        if now and now != text:
            root = ET.fromstring(now)
            out = _try(lambda: self.describe(root, self.local), ([], []))
            self.titles[uuid] = (root.findtext("title") or "").strip()
            # Looked at whenever a definition is new or different, so a VM that was imported just now is noticed, whichever program did it. A VM that
            # is gone once it is off has nothing that could be saved.
            stays = self.local and _try(d.isPersistent)
            self.sound_faults[uuid] = sound.faults(root) if stays else []
            self.sound_ways[uuid] = sound.elsewhere(root) if stays and self.uri == gpu.URI else ""      # only there the hook opens the way to PipeWire
        self.known_hw[uuid] = (time.monotonic(), now or text, out)
        return out

    def picture(self, uuid):
        """What QEMU has on the VM's virtual screen: the bytes of an image file."""
        c, out = self.open(), []
        s = c.newStream()
        try:
            c.lookupByUUIDString(uuid).screenshot(s, 0)
            while data := s.recv(262144):
                out.append(data)
            s.finish()
        except libvirt.libvirtError:
            _try(s.abort)
            raise
        return b"".join(out)

    def _ages(self, vms):
        """About when these VMs were created, see vm_order.ages(). Files can only be looked at on this computer."""
        if not self.local:
            return {}
        out = []
        for v in vms:
            root = _try(lambda v=v: ET.fromstring(self.dom(v["uuid"]).XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)))
            images = [s.get("file") for d in root.findall("devices/disk") if d.get("device") in (None, "disk") and (s := d.find("source")) is not None and s.get("file")] if root is not None else []
            out.append((v["uuid"], v["real"], images))
        return vm_order.ages(out)

    def snapshot(self):
        """Names and states for the menu tree, fetched in one go.

        A VM's "name" is what the person sees everywhere: its title, or libvirt's name when it has none, as in virt-manager. "real" is always
        libvirt's name, for commands and files that go by it. Two VMs can have the same title, but never the same real name."""
        c = self.open()
        vms = [dict(uuid=d.UUIDString(), real=d.name(), state=_try(lambda d=d: state_of(d)), crashed=bool(_try(lambda d=d: has_crashed(d))), boot=bool(_try(lambda d=d: d.autostart())), **dict(zip(("hw", "short"), self._hardware(d), strict=True)))
               for d in c.listAllDomains() if not d.name().startswith(OWN_HELPERS)]
        for v in vms:
            v["name"] = self.titles.get(v["uuid"]) or v["real"]
        vms = [v for v in vms if v["state"]]    # without those that were deleted this moment
        # something can go away between the list and the question, such as the pool that deleting a disk uses
        nets = [dict(name=n.name(), active=bool(on), bridge=own_bridge(n)) for n in _try(c.listAllNetworks, []) if (on := _try(n.isActive)) is not None]
        pools = [dict(name=p.name(), active=bool(on)) for p in _try(c.listAllStoragePools, []) if not p.name().startswith(OWN_HELPERS) and (on := _try(p.isActive)) is not None]
        key = lambda x: x["name"].lower()
        return dict(vms=vm_order.in_order(self.uri, vms, self._ages), nets=sorted(nets, key=key), pools=sorted(pools, key=key))

    def start_with_computer(self, uuids, on):
        for u in uuids:
            self.dom(u).setAutostart(int(on))

    def boot_clashes(self):
        """[(VM, VM, what both need)] of the VMs that start with the computer but can't run together."""
        c, out = self.open(), []
        vms = [(d, ET.fromstring(d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))) for d in c.listAllDomains() if d.isPersistent() and d.autostart()]
        vms.sort(key=lambda x: x[0].name().lower())
        for i, (a, x) in enumerate(vms):
            for b, y in vms[i + 1:]:            # as if the second one ran already
                as_on = (b.name(), b.UUIDString(), "runs", disk_use.disks(y, c), disk_use.hardware(y, self.local))
                if u := next((u for u in disk_use.find(x, a.UUIDString(), c, [as_on], self.local) if u.how == "runs"), None):
                    out.append((a.name(), b.name(), f"{'the image' if u.what == 'base image' else 'the ' + u.what} {u.path}"))
        return out

    def dom(self, uuid):
        return self.open().lookupByUUIDString(uuid)

    def virt(self, prog, *args, timeout=None):
        return tool([prog, "--connect", self.uri, *args], timeout=timeout)

    # -- definitions -----------------------------------------------------

    def xml(self, uuid):
        """The VM's saved definition as an element tree, passwords included."""
        flags = libvirt.VIR_DOMAIN_XML_INACTIVE | libvirt.VIR_DOMAIN_XML_SECURE
        return ET.fromstring(self.dom(uuid).XMLDesc(flags))

    def define(self, root):
        """Save a VM's definition after libvirt has checked it."""
        text = root if isinstance(root, str) else ET.tostring(root, encoding="unicode")
        c = self.open()
        try:
            return c.defineXMLFlags(text, libvirt.VIR_DOMAIN_DEFINE_VALIDATE)
        except libvirt.libvirtError as e:
            if e.get_error_code() != libvirt.VIR_ERR_XML_INVALID_SCHEMA:
                raise
            # A VM made elsewhere can hold something the schema does not know. Then only libvirt's own checks count.
            old = _try(lambda: c.lookupByUUIDString(ET.fromstring(text).findtext("uuid")).XMLDesc(3))
            if old is None or _valid(c, old):
                raise
            return c.defineXML(text)

    def set_title(self, uuid, title):
        """Give a VM a title, or none with "". That works while it runs, too, and then both the running VM and its definition get it. Its name,
        by which libvirt, its files and the person's own scripts know it, stays."""
        d = self.dom(uuid)
        both = now_and_later(d)
        d.setMetadata(libvirt.VIR_DOMAIN_METADATA_TITLE, title or None, None, None, both)
        self.known_hw.pop(uuid, None)           # another computer is not asked every time, but now something is new

    def rename(self, uuid, new):
        self.dom(uuid).rename(new)

    # -- power -----------------------------------------------------------

    def power(self, uuid, action):
        """Start, stop, suspend and so on. "start" also resumes a paused VM."""
        d = self.dom(uuid)
        if action in ("shutdown", "off") and not d.isActive():
            return                              # it went off by itself while the window still showed it as running
        paused = d.state()[0] == libvirt.VIR_DOMAIN_PAUSED
        {"start": lambda: d.resume() if paused else self.start(d),
         "pause": d.suspend, "resume": d.resume, "shutdown": d.shutdown,
         "reboot": d.reboot, "reset": d.reset, "off": d.destroy,
         "save": lambda: d.managedSave(0), "forget": lambda: d.managedSaveRemove(0)}[action]()

    def drop_empty_usb_drives(self, d):
        """Before a VM starts: take empty CD drives on USB out of its definition, because it would not start with them. Virt Menu 1.35.0 left such
        drives behind when a disc was taken out."""
        for disk in self.xml(d.UUIDString()).findall("devices/disk"):
            source = disk.find("source")
            if disk.get("device") == "cdrom" and disk.find("target").get("bus") == "usb" and (source is None or not (source.get("file") or source.get("dev"))) and disk.get("type") in ("file", "block"):
                log.info("%s: an empty CD drive on USB is taken out, because the VM would not start with it", d.name())
                d.detachDeviceFlags(ET.tostring(disk, encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_CONFIG)

    def start(self, d):
        """Start a VM that is off. One that was saved comes back as it was, so its hardware is left alone."""
        if not d.hasManagedSaveImage(0):
            self.drop_empty_usb_drives(d)
        self.begin(d.create, d.UUIDString())

    def held(self, error, uuid):
        """Why the hardware of a VM counts as taken when no VM in the list runs with it: a CardHeld, or None for every other error.

        Seen in libvirt's words: "PCI device … is in use by driver QEMU, domain X" while X is off, or while X is this very VM, and "Device or resource busy"
        when a QEMU process has the card that libvirt knows nothing about."""
        text = str(error)
        m = re.search(r"PCI device (\S+) is in use by driver \w+, domain (.+)", text)
        if not self.local or not (m or "vfio" in text and "busy" in text):
            return None
        on = {d.UUIDString(): d.name() for d in self.open().listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE)}
        if m and m[2].strip() in [name for u, name in on.items() if u != uuid]:
            return None                         # that VM really runs, and device_taken() names it
        mine = {_hostdev_addr(h) for h in self.xml(uuid).findall("devices/hostdev")} - {None}
        lost = [(pid, name) for pid, u, name, cards in gpu.qemu_processes() if cards & mine and u not in on]
        found = gpu.scan()
        what = " and ".join(found[a].name for a in sorted(mine) if a in found and found[a].is_gpu) or "This VM's hardware"
        if lost:
            who = " and ".join(f"{name or 'a VM without a name'} (process {pid})" for pid, name in lost)
            return CardHeld(f"{what} is still held by {who}. It is not in the list of running VMs: it is left over from an earlier run, or another program started it. Freeing the card "
                            "ends it at once, as if you pulled the plug. Unsaved work in it is lost.", mine, [pid for pid, _name in lost])
        if m:
            return CardHeld(f"{what} is free, but libvirt still has a note that {m[2].strip()} is using it. That VM does not run. Freeing the card starts libvirt's service again, "
                            "so that it looks for itself. VMs that run keep running.", mine)
        return CardHeld(f"{what} is held by something that Virt Menu could not find. Starting libvirt's service again can free it. VMs that run keep running. If that does not "
                        "help, restart this computer.", mine)

    def disk_held(self, error, uuid):
        """Who has the disk that QEMU could not get: a DiskHeld, or None for every other error. QEMU only names the file."""
        path = disk_use.refused(error)
        if not path:
            return None
        dom = self.dom(uuid)
        uses = [u for u in _try(lambda: disk_use.look(self, uuid), []) if u.firm]
        if not uses:                            # it let go in the meantime, or it can't be seen from here
            what = next((d["what"] for d in disk_use.disks(self.xml(uuid), self.open()) if d["path"] == path), "base image")
            found = disk_use.programs(path) if self.local else []
            uses = [disk_use.Use(path, what, "program", name=" and ".join(x[1] for x in found), pids=tuple(x[0] for x in found))]
        return self.told(uses, dom)

    @staticmethod
    def told(uses, dom):
        """The DiskHeld for what disk_use.look() found."""
        return DiskHeld("\n".join([*disk_use.plain(uses, _try(lambda: dom.metadata(libvirt.VIR_DOMAIN_METADATA_TITLE, None), "") or dom.name()), "", disk_use.NEVER]), uses)

    def refuse_shared(self, uuid, root=None):
        """Raise DiskHeld when the VM that is about to start has something in common with one that runs, or with this computer. There is no way around this, on purpose: see the top of
        disk_use.py. root: what it starts with, when that is not its definition."""
        if uses := [u for u in disk_use.look(self, uuid, root) if u.firm]:
            raise self.told(uses, self.dom(uuid))

    def refuse_plugging(self, uuid, element):
        """The same for a device that a running VM is about to get. element: its XML. No hook hears of this, so it has to be asked here."""
        d, conn = self.dom(uuid), self.open()
        if not d.isActive():
            return
        root = ET.fromstring(f"<domain><devices>{element}</devices></domain>")
        others = [o for x in conn.listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE) if (o := _try(lambda x=x: disk_use.other(x, uuid, conn, self.local)))]
        if uses := [u for u in disk_use.find(root, uuid, conn, others, self.local) if u.firm]:
            raise self.told(uses, d)

    def begin(self, start, uuid="", root=None):
        """Run a function that starts a VM, and put the errors that a person can do something about into plain words. Every start goes through here, because this also refuses the ones
        that must not be. root: what the VM starts with, when that is not its definition."""
        if uuid:
            self.refuse_shared(uuid, root)
        try:
            return start()
        except libvirt.libvirtError as e:
            if uuid and (held := self.held(e, uuid)):
                log.info("libvirt said: %s", e)
                raise held from e
            if uuid and (held := self.disk_held(e, uuid)):
                log.info("libvirt said: %s", e)
                raise held from e
            words = (hook_says(e) or device_taken(e)) if self.local else ""     # the addresses of another computer say nothing about the cards in this one
            if not words:
                raise
            log.info("libvirt said: %s", e)     # the report keeps the original
            raise HostError(words) from e

    def lacks_boot(self, d):
        """Could the start of this VM be shown, if its definition had a serial port that libvirt keeps?"""
        return self.local and not d.isActive() and not d.hasManagedSaveImage(0) and not bootlog.is_kept(self.xml(d.UUIDString()))

    def keep_boot(self, d):
        """Before a VM starts, and only after the person agreed: its console is kept, so that the start can be seen. That is no reason for it not to start."""
        try:
            if self.lacks_boot(d):
                root = self.xml(d.UUIDString())
                bootlog.keep(root)
                self.define(root)
                log.info("The console of %s is kept from now on", d.name())
        except libvirt.libvirtError as e:
            log.info("The console of %s cannot be kept: %s", d.name(), e)

    def offers_line(self):
        """Whether QEMU here can hand a VM's screen to Virt Menu, see qemu_screen.py. Only on this computer, because the line can't go over the network. Asked once."""
        if self.has_offer is None and self.local:
            found = _try(lambda: self.open().getDomainCapabilities(None, None, None, None, 0))
            self.has_offer = qemu_line.offered(found) if found else None      # no answer is no "no", so it is asked again
        return bool(self.has_offer)

    has_offer = None

    def lacks_line(self, d):
        """Would this VM's screen come straight from QEMU, if its definition had the line for it? Not for one that goes on from its saved state, which only fits the hardware it was saved with."""
        if d.isActive() or not d.isPersistent() or d.hasManagedSaveImage(0) or not self.offers_line():
            return False
        root = self.xml(d.UUIDString())
        return has_chip(root) and not qemu_line.has_line(root) and not qemu_line.draws_3d(root)

    def give_line(self, d):
        """Before a VM starts: give it that line. If this fails, the VM starts without it."""
        try:
            self.define(qemu_line.add_line(self.xml(d.UUIDString())))
            log.info("The screen of %s comes straight from QEMU from now on", d.name())
        except libvirt.libvirtError as e:
            log.info("The screen of %s can't come straight from QEMU: %s", d.name(), e)

    def start_smaller(self, uuid, mib):
        """Start a VM with less memory."""
        self.start_once(uuid, mib)

    def start_once(self, uuid, mib=0, without=(), no_usb=()):
        """Start a VM differently for this one time. libvirt keeps the saved definition beside the one that runs, and goes back to it when the VM is off.
        mib: this much memory. without: leave out the cards that have these PCI addresses, whole, because the sound part is of no use alone.
        no_usb: leave out the USB devices of these models, (vendor, product)."""
        root = self.start_with(uuid, without, no_usb)
        for tag in ("memory", "currentMemory") if mib else ():
            e = root.find(tag)
            if e is None:
                e = ET.SubElement(root, tag)
            e.set("unit", "MiB")
            e.text = str(mib)
        self.begin(lambda: self.open().createXML(ET.tostring(root, encoding="unicode"), 0), uuid, root)

    def start_with(self, uuid, without=(), no_usb=()):
        """The definition without the hardware that is left out this time, see start_once()."""
        root = self.xml(uuid)
        for h in root.findall("devices/hostdev[@type='usb']"):
            if gpu.usb_model(h) in no_usb:
                root.find("devices").remove(h)
        if without:
            devs, slots = root.find("devices"), {a.rpartition(".")[0] for a in without}
            for h in devs.findall("hostdev"):
                if (_hostdev_addr(h) or "").rpartition(".")[0] in slots:
                    devs.remove(h)
            # Without its card the VM needs a virtual screen, or nobody could see it. VGA works with every system and without a driver.
            if all(v.find("model") is None or v.find("model").get("type") == "none" for v in devs.findall("video")):
                for v in devs.findall("video"):
                    devs.remove(v)
                ET.SubElement(ET.SubElement(devs, "video"), "model", type="vga")
            if devs.find("graphics") is None:
                ET.SubElement(devs, "graphics", type="vnc", port="-1", autoport="yes", listen="127.0.0.1")
        return root

    def storage(self, uuid):
        """The VM's virtual disks: [dict(path, size, full, kind, changed, keep)]. keep says why a disk must stay, '' when it can be deleted. Discs are not listed."""
        c, users, bases, out = self.open(), {}, {}, []
        for d in c.listAllDomains():
            if d.UUIDString() == uuid:
                continue
            for flags in (0, libvirt.VIR_DOMAIN_XML_INACTIVE):
                for x in ET.fromstring(d.XMLDesc(flags)).iterfind("devices/disk//source"):
                    for path in filter(None, (x.get("file"), x.get("dev"))):
                        users.setdefault(os.path.realpath(path), d.name())
        for p in c.listAllStoragePools(libvirt.VIR_CONNECT_LIST_STORAGE_POOLS_ACTIVE):
            _try(p.refresh)
            for v in _try(p.listAllVolumes, []):
                text = _try(lambda v=v: v.XMLDesc(0))       # a file can go between the two questions
                base = ET.fromstring(text).findtext("backingStore/path") if text else ""
                if base:                        # a clone or snapshot that would lose its other half
                    bases.setdefault(os.path.realpath(base), []).append(v.path())
        mine = [p for p, _ro in disk_paths(self.xml(uuid))]
        for path, protected in disk_paths(self.xml(uuid)):
            real = os.path.realpath(path)
            others = [b for b in bases.get(real, ()) if b not in mine]
            vol = _try(lambda path=path: c.storageVolLookupByPath(path))
            keep = f"{users[real]} uses it" if real in users else f"{os.path.basename(others[0])} is based on it" if others else \
                "it is shared or read only" if protected else "it is an installation disc" if path.lower().endswith(".iso") else \
                "it is a real drive" if path.startswith("/dev/") and vol is None else ""
            size, full, kind, changed = file_facts(path, vol)
            out.append(dict(path=path, size=size, full=full, kind=kind, changed=changed, keep=keep))
        return out

    def delete(self, uuid, files, keep_state=False):
        """Remove a VM and the given disk files. Returns problems with files.
        keep_state: leave its UEFI settings and TPM, so that the definition can be used again."""
        d, problems = self.dom(uuid), []
        if d.isActive():
            d.destroy()
        more = []
        try:
            more = more if keep_state else self._earlier_settings(uuid)
        except libvirt.libvirtError as e:       # The VM is off by now and has to go all the same. Only small files would stay, so that is only said
            problems.append(f"The settings of the VM's earlier firmware: {e}")
        flags = (libvirt.VIR_DOMAIN_UNDEFINE_MANAGED_SAVE | libvirt.VIR_DOMAIN_UNDEFINE_NVRAM |
                 libvirt.VIR_DOMAIN_UNDEFINE_SNAPSHOTS_METADATA |
                 libvirt.VIR_DOMAIN_UNDEFINE_CHECKPOINTS_METADATA | libvirt.VIR_DOMAIN_UNDEFINE_TPM)
        if keep_state:
            flags = flags & ~(libvirt.VIR_DOMAIN_UNDEFINE_NVRAM | libvirt.VIR_DOMAIN_UNDEFINE_TPM) | \
                libvirt.VIR_DOMAIN_UNDEFINE_KEEP_NVRAM | libvirt.VIR_DOMAIN_UNDEFINE_KEEP_TPM
        d.undefineFlags(flags)
        for path in [*files, *more]:
            try:
                self._delete_file(path)
            except (libvirt.libvirtError, HostError) as e:
                problems.append(f"{path}: {e}")
        return problems

    def _earlier_settings(self, uuid):
        """The files with the settings of this VM's earlier firmware, which libvirt does not know of, see firmware.py. One that another VM uses
        by now stays, and so does one that is gone or was put anywhere else than where the VMs' settings are."""
        mine = firmware.files(self.xml(uuid))
        if not mine:
            return []
        others = {ET.fromstring(d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)).findtext("os/nvram") for d in self.open().listAllDomains() if d.UUIDString() != uuid}
        out = [p for p in mine if p not in others and p.endswith(".fd") and os.path.basename(os.path.dirname(p)) == "nvram"]
        return [p for p in out if self._is_there(p)]

    def _is_there(self, path):
        """Whether libvirt sees this file. The folder with the VMs' settings is closed to this program, so it can't look by itself."""
        with self._folder(os.path.dirname(path)) as pool:
            return os.path.basename(path) in pool.listVolumes()

    @contextlib.contextmanager
    def _folder(self, folder):
        """A storage pool of libvirt for a folder, for as long as it is needed. The folder stays. Some programs, such as virt-clone, leave a pool behind
        for each folder that they touch, and libvirt refuses a second one for the same folder. Then that one is used, and stays as well."""
        there = next((p for p in self.open().listAllStoragePools(libvirt.VIR_CONNECT_LIST_STORAGE_POOLS_ACTIVE)
                      if ET.fromstring(p.XMLDesc(0)).findtext("target/path") == folder), None)
        if there is not None:
            there.refresh()
            yield there
            return
        root = ET.Element("pool", type="dir")
        ET.SubElement(root, "name").text = f"virtmenu-look-{os.getpid()}"
        ET.SubElement(ET.SubElement(root, "target"), "path").text = folder
        pool = self.open().storagePoolCreateXML(ET.tostring(root, encoding="unicode"), 0)
        try:
            yield pool
        finally:
            pool.destroy()

    def look_at_disks(self, uuid):
        """What is on the VM's disks, as far as it matters for the firmware: firmware.together(). Only reads, and works while the VM runs."""
        root, found = self.xml(uuid), []
        for d in root.findall("devices/disk"):
            if d.get("device", "disk") not in ("disk", "lun"):
                continue
            source, driver = d.find("source"), d.find("driver")
            path = (source.get("file") or source.get("dev")) if source is not None else None
            try:
                if not path:                    # in a pool or on the network
                    raise firmware.Unknown("no file")
                found.append(firmware.look(firmware.contents(driver.get("type", "raw") if driver is not None else "raw", self._reader(path))))
            except (firmware.Unknown, libvirt.libvirtError, OSError, struct.error) as e:
                log.info("The disk %s can't be looked at: %s", path or "without a file", e)
                found.append(None)
        # A real controller or drive that was passed through can hold the system as well, and nobody can look into it from here
        given = {_hostdev_addr(x) for x in root.findall("devices/hostdev") if x.get("type") == "pci"}
        devs = gpu.scan() if given and self.local else {}
        if any(a not in devs or devs[a].cls >> 8 == 1 for a in given):
            found.append(None)
        return firmware.together(found)

    def _reader(self, path):
        """A function (at, size) that gives bytes of a disk image. libvirt reads those that belong to root."""
        if self.local and os.access(path, os.R_OK):
            def read(at, size):
                with open(path, "rb") as f:
                    f.seek(at)
                    return f.read(size)
            return read
        vol = self.volume_for(path)

        def ask(at, size):
            stream, out = self.open().newStream(0), b""
            vol.download(stream, at, size, 0)
            try:
                while len(out) < size and (some := stream.recv(min(size - len(out), 1 << 18))):
                    out += some
                stream.finish()
            except BaseException:
                stream.abort()
                raise
            return out
        return ask

    def _delete_file(self, path):
        """Delete a disk through libvirt, which has the rights for it. That is why a file outside all storage pools gets a pool for a moment."""
        try:
            self.volume_for(path).delete()
            return
        except libvirt.libvirtError as e:
            if e.get_error_code() != libvirt.VIR_ERR_NO_STORAGE_VOL:
                raise
        # Its folder is no storage pool. libvirt makes one that is gone again afterwards.
        with self._folder(os.path.dirname(path)) as pool:
            pool.storageVolLookupByName(os.path.basename(path)).delete()

    def volume_for(self, path):
        """The volume with this path. A file that was made behind libvirt's back is found after the pools have been read again."""
        c = self.open()
        try:
            return c.storageVolLookupByPath(path)
        except libvirt.libvirtError:
            for p in c.listAllStoragePools(libvirt.VIR_CONNECT_LIST_STORAGE_POOLS_ACTIVE):
                p.refresh()
            return c.storageVolLookupByPath(path)

    def disks(self, uuid):
        """[(path, read only or shared, used by other VMs)] for the VM's own disks."""
        users = {}
        for d in self.open().listAllDomains():
            for p in disk_paths(ET.fromstring(d.XMLDesc(0))):
                users.setdefault(p[0], set()).add(d.UUIDString())
        return [(p, ro, len(users.get(p, ())) > 1) for p, ro in disk_paths(self.xml(uuid))]

    def addresses(self, uuid):
        """IP addresses a running VM is known to have."""
        d, out = self.dom(uuid), []
        for src in (libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_LEASE,
                    libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_AGENT,
                    libvirt.VIR_DOMAIN_INTERFACE_ADDRESSES_SRC_ARP):
            for nic in _try(lambda s=src: d.interfaceAddresses(s), {}).values():
                for a in nic.get("addrs") or []:
                    ip = a["addr"]
                    if ip not in out and not ip.startswith(("127.", "169.254.", "fe80", "::1")):
                        out.append(ip)
        return sorted(out, key=lambda ip: ":" in ip)

    def insert_disc(self, uuid, path):
        """Put a disc image into an empty drive, or into a new USB drive, which also works while the VM is on."""
        drives = [x for x in self.xml(uuid).findall("devices/disk") if x.get("device") == "cdrom"]
        source = lambda x: next(iter(x.find("source").attrib.values()), "") if x.find("source") is not None else ""
        there = next((x for x in drives if source(x) == path), None)
        if there is not None:
            if path == HELPER_DISC:             # a running VM keeps the disc of the Virt Menu that it was put in with
                self.change_media(uuid, there.find("target").get("dev"), "")
                if there.find("target").get("bus") == "usb":        # such a drive is gone together with its disc, see change_media()
                    self.new_usb_drive(uuid, path)
                else:
                    self.change_media(uuid, there.find("target").get("dev"), path)
            return
        empty = next((x for x in drives if not source(x)), None)
        if empty is not None:
            self.change_media(uuid, empty.find("target").get("dev"), path)
            return
        self.new_usb_drive(uuid, path)

    def put_disc(self, uuid, path):
        """Put in the disc that the person chose: into the drive that disc_drive() names, or into a new one."""
        found = self.media(uuid)
        if any(m["kind"] == "cdrom" and m["path"] == path for m in found):
            return                              # it is in already
        target, _there = disc_drive(found)
        if target:
            self.change_media(uuid, target, path)
        else:
            self.new_usb_drive(uuid, path)

    def new_usb_drive(self, uuid, path):
        """A CD drive on USB with this disc in it. Unlike the other kinds, it can be plugged in while the VM is on. path: an image, or a drive of this
        computer, such as /dev/sr0."""
        block = path.startswith("/dev/")
        used = {t.get("dev") for t in self.xml(uuid).findall("devices/disk/target")}
        dev = next(f"sd{c}" for c in "abcdefghijklmnopqrstuvwxyz" if f"sd{c}" not in used)
        d = self.dom(uuid)
        flags = now_and_later(d)
        disk = ET.Element("disk", type="block" if block else "file", device="cdrom")
        ET.SubElement(disk, "driver", name="qemu", type="raw")
        ET.SubElement(disk, "source", {"dev" if block else "file": path}, **OPTIONAL.get(path in (drivers.disc(), HELPER_DISC), {}))
        # Without "removable", QEMU refuses to change or take out the disc while the VM runs.
        ET.SubElement(disk, "target", dev=dev, bus="usb", removable="on")
        ET.SubElement(disk, "readonly")
        self.refuse_plugging(uuid, ET.tostring(disk, encoding="unicode"))
        d.attachDeviceFlags(ET.tostring(disk, encoding="unicode"), flags)

    def graphics(self, uuid):
        """[(type, index, host, port)] of the running VM."""
        root = ET.fromstring(self.dom(uuid).XMLDesc(0))
        return [(g.get("type"), i, g.get("listen") or "127.0.0.1", int(g.get("port") or -1))
                for i, g in enumerate(root.findall("devices/graphics"))]

    # -- creating --------------------------------------------------------

    def os_list(self):
        out = []
        for line in self.virt("virt-install", "--osinfo", "list").splitlines():
            out += [w.strip() for w in line.split(",") if w.strip()]
        return out

    def pool_for_new_disks(self, name=""):
        """The storage for new disks. Without a name it is "default", which is made and started when it is missing, as virt-manager does."""
        c = self.open()
        if name:
            return c.storagePoolLookupByName(name)
        names = [p.name() for p in c.listAllStoragePools()]
        if "default" not in names:
            path = "/var/lib/libvirt/images" if self.uri.endswith("/system") else \
                os.path.expanduser("~/.local/share/libvirt/images")
            p = c.storagePoolDefineXML(f"<pool type='dir'><name>default</name><target><path>{path}"
                                       "</path></target></pool>")
            _try(p.build)
            p.setAutostart(1)
        p = c.storagePoolLookupByName("default")
        if not p.isActive():
            p.create()
        return p

    def create_volume(self, pool, name, gib, fmt="qcow2", backing=""):
        """Make a disk image. It takes its room only as it fills up, except raw ones. backing: an image that this one builds on."""
        p = self.open().storagePoolLookupByName(pool)
        root = ET.Element("volume")
        ET.SubElement(root, "name").text = name
        ET.SubElement(root, "capacity", unit="bytes").text = str(int(float(gib) * 2 ** 30))
        if fmt != "raw":
            ET.SubElement(root, "allocation").text = "0"
        ET.SubElement(ET.SubElement(root, "target"), "format", type=fmt)
        if backing:
            b = ET.SubElement(root, "backingStore")
            ET.SubElement(b, "path").text = backing
            info = json.loads(tool(["qemu-img", "info", "-U", "--output=json", backing])) if self.local else {}
            ET.SubElement(b, "format", type=info.get("format", "qcow2"))
        return p.createXML(ET.tostring(root, encoding="unicode"), 0)

    def _settings(self, a):
        """virt-install's options for everything in the form's answers but where to install from, and the disks."""
        name = a["name"].strip()
        if not re.match(r"^[\w.+-]+\Z", name):
            raise HostError("Use only letters, numbers, dots, dashes and underscores in the name.")
        if any(d.name() == name for d in self.open().listAllDomains()):
            raise HostError(f"There is already a VM called {name}.")
        args = ["--name", name, "--memory", str(a["memory"]), "--vcpus", str(a["vcpus"]),
                "--noautoconsole"]
        if a["virt"] != "auto":
            args += ["--virt-type", a["virt"]]
        elif os.path.exists("/dev/kvm") or not self.local:
            # Windows 9x and DOS programs stumble over what today's processors can do
            args += ["--cpu", "pentium3,check=none" if a.get("hardware") == "dos" else a["cpu"]]
        args += ["--osinfo", f"name={a['os']}" if a.get("os") else "detect=on,require=off"]
        fw = a["firmware"]
        machine = ["--machine", a["machine"]] if a["machine"] != "default" else []
        args += machine
        # stateless=no: otherwise libvirt may pick the AMD SEV build, which forgets its settings
        boots = {"uefi": "firmware=efi,loader.stateless=no,firmware.feature0.name=secure-boot,firmware.feature0.enabled=no",
                 "secure": "firmware=efi,loader.stateless=no,firmware.feature0.name=secure-boot,firmware.feature0.enabled=yes,"
                           "firmware.feature1.name=enrolled-keys,firmware.feature1.enabled=yes"}
        # For BIOS too it has to be said, because virt-install picks UEFI for systems that ask for it, such as Windows 11
        args += ["--boot", boots.get(fw, "uefi=off")]
        args += ["--tpm", "backend.type=emulator,backend.version=2.0,model=tpm-crb" if a["tpm"] else "none"]
        old = HARDWARE.get(a.get("hardware"), {})
        args += ["--network", a["network"] + (f",model={old['nic']}" if old and a["network"] not in ("none", "passt") else "")]
        if old:
            args += ["--video", old["video"], "--sound", old["sound"]]
        elif a["graphics"] != "none" and self.virtio_display(a):
            args += ["--video", display.VIRTIO]     # virt-install alone would give Windows, and every system it doesn't know, "qxl"
        args += self.screens(a["graphics"])
        if a["graphics"] != "none" and self.offers_line():      # virt-install has no option for this kind, so it is written into the XML
            n = args.count("--graphics") + 1
            args += ["--xml", f"./devices/graphics[{n}]/@type={qemu_line.GRAPHICS}", "--xml", f"./devices/graphics[{n}]/@p2p=yes"]
        # Whoever asks for a VM without a word about sound gets PipeWire where it can work. On another computer nobody would hear that.
        voice = a.get("sound") or (sound.usual(a.get("sound_uid")) if self.uri == gpu.URI else "spice")
        if voice != "spice" and a["graphics"] != "none" or voice in ("pipewire", "jack"):
            i = args.index("--audio") if "--audio" in args else None
            if i is not None:
                del args[i:i + 2]               # SPICE's own
            args += sound.install_options(voice, name, a.get("sound_uid", os.getuid()))
        for u in a.get("usb") or ():
            args += ["--hostdev", f"0x{u['vendor']}:0x{u['product']}"]
        return args

    def virtio_display(self, a):
        """Whether a new VM gets the virtio display. Otherwise virt-install chooses, which takes "qxl" beside SPICE and "vga" without it.
        Both the name in the form and the disc are looked at, because any disc may go with the hardware of any system."""
        src = (a.get("source") or "").strip()
        disc = discs.osinfo(src) if self.local and a.get("method") == "iso" and os.path.isfile(src) else ""
        if not all(map(display.supports_virtio, (a.get("os"), disc))):
            return False
        # An older QEMU on another computer may not have it, and the VM would then not start
        can = _try(lambda: self.open().getDomainCapabilities(None, "x86_64", None if a["machine"] == "default" else a["machine"], None, 0))
        return not can or display.offered(can)

    def screens(self, which):
        """virt-install's options for the virtual screens. VNC has a port of its own, SPICE on this computer needs none."""
        spice = ["--graphics", "spice,listen=none" if self.local else "spice,listen=127.0.0.1", "--audio", "id=1,type=spice"]
        vnc = ["--graphics", f"vnc,port={self.free_port()},listen=127.0.0.1"] if which in ("both", "vnc") else []
        return ["--graphics", "none"] if which == "none" else vnc + (spice if which in ("both", "spice") else [])

    def ports(self, but=None):
        """{port: name of the VM} for the screens of all VMs, those of running ones included."""
        out = {}
        for d in self.open().listAllDomains():
            if d.UUIDString() == but:
                continue
            for flags in {libvirt.VIR_DOMAIN_XML_INACTIVE, 0 if d.isActive() else libvirt.VIR_DOMAIN_XML_INACTIVE}:
                text = _try(lambda d=d, flags=flags: d.XMLDesc(flags))
                for g in ET.fromstring(text).findall("devices/graphics") if text else ():
                    out.update({int(p): d.name() for p in (g.get("port"), g.get("tlsPort"), g.get("websocket")) if p and int(p) > 0})
        return out

    def free_port(self, but=None, taken=()):
        """The first port from 5900 up that no screen has."""
        used = {*self.ports(but), *taken}
        return next(p for p in range(5900, 65536) if p not in used and (not self.local or port_open(p)))

    def port_conflict(self, uuid):
        """(the VNC port that something else uses now, a free one), or None. The VM could not start like that."""
        if not self.local or self.dom(uuid).isActive():
            return None
        for g in self.xml(uuid).findall("devices/graphics"):
            port = int(g.get("port") or -1)
            if g.get("type") == "vnc" and g.get("autoport") != "yes" and port > 0 and not port_open(port):
                return port, self.free_port(uuid)
        return None

    def draft_vm(self, a, uuid, discs):
        """The definition of a VM that does not exist yet: a new disk or a real drive, then the given discs. Nothing is made."""
        pool = ET.fromstring(self.pool_for_new_disks(a.get("pool")).XMLDesc(0)).findtext("target/path")
        name = a["name"].strip()
        xml = self.virt("virt-install", *self._settings(a), "--uuid", uuid, *(bootlog.options(uuid) if self.local else []), "--import", "--disk",
                        opts(dict(path=a["disk_path"], **disk_type(a)) if a.get("disk") == "drive" else
                             dict(path=f"{pool}/{name}.{a['format']}", size=a["size"], format=a["format"], **disk_type(a))), "--check", "disk_size=off,path_in_use=off", "--dry-run", "--print-xml")
        root = _first_stage(xml)
        devs, osel = root.find("devices"), root.find("os")
        for b in osel.findall("boot"):
            osel.remove(b)
        for dev in ("hd", "cdrom"):             # the disk is empty at first, so the first start uses the disc
            ET.SubElement(osel, "boot", dev=dev)
        used = {t.get("dev") for t in devs.findall("disk/target")}
        free = [f"sd{c}" for c in "abcdefgh" if f"sd{c}" not in used]
        after = list(devs).index(devs.findall("disk")[-1]) + 1
        for i, path in enumerate(discs):
            d = ET.Element("disk", type="file", device="cdrom")
            ET.SubElement(d, "driver", name="qemu", type="raw")
            ET.SubElement(d, "source", file=path, **OPTIONAL.get(path == drivers.disc(), {}))
            ET.SubElement(d, "target", dev=free[i], bus="sata")
            ET.SubElement(d, "readonly")
            devs.insert(after + i, d)
        agent = "org.qemu.guest_agent.0"        # virt-install only adds it for systems that it knows
        if not any(t.get("name") == agent for t in devs.findall("channel/target")):
            ch = ET.SubElement(devs, "channel", type="unix")
            ET.SubElement(ch, "target", type="virtio", name=agent)
        return ET.tostring(root, encoding="unicode"), pool

    def _place(self, a):
        """How the main disk is connected, and its turn when the VM starts from a stick."""
        stick = self.local and a["method"] == "iso" and discs.medium(a["source"].strip()) == "stick"
        return {**disk_type(a), "boot.order": 2 if stick else ""}

    def _medium(self, a):
        """virt-install's options for the disc, floppy or stick that the system is installed from."""
        src, method = a["source"].strip(), a["method"]
        out = ["--import"]
        kind = discs.medium(src) if method == "iso" and self.local else "cd"
        if method == "pxe":
            out = ["--pxe"]
        elif method == "iso" and src and kind == "cd":
            out = ["--cdrom", src]
        elif method == "iso" and src and kind == "floppy":
            out += ["--disk", opts(dict(path=src, device="floppy")), "--boot", "fd,hd" + ("" if a["firmware"] in ("uefi", "secure") else ",uefi=off")]
        elif method == "iso" and src:           # an image for a USB stick. The disk is empty at first, so the stick comes first
            out += ["--disk", opts({"path": src, "bus": "usb", "removable": "on", "boot.order": 1, "readonly": "on"})]
        if a.get("hardware") == "dos" and kind != "floppy" and not a.get("floppy"):
            out += ["--disk", "device=floppy"]  # an empty drive, because it cannot be plugged in later
        return out

    def _more_media(self, a):
        """The driver disc in a second CD drive, a floppy and a USB stick, next to what the system is installed from."""
        out = ["--disk", opts({"device": "cdrom", "path": drivers.disc(), "source.startupPolicy": "optional"})] if a.get("driver_disc") and drivers.disc() and self.local else []
        first = self.local and a["method"] == "iso" and discs.medium(a["source"].strip()) == "floppy"
        if a.get("floppy"):
            out += ["--disk", opts(dict(device="floppy", path=a["floppy"]))]
        elif a.get("floppy_drive") and not first and a.get("hardware") != "dos":
            out += ["--disk", "device=floppy"]
        if a.get("stick"):
            out += ["--disk", opts(dict(path=a["stick"], bus="usb", removable="on"))]
        return out

    def preview(self, a):
        """The definition that create_vm(a) would make, as an element. Nothing is made."""
        name, src, method = a["name"].strip(), a["source"].strip(), a["method"]
        args = [*self._settings(a), "--uuid", a["uuid"], *(bootlog.options(a["uuid"]) if self.local else [])]
        args += self._medium(a)
        for extra in a.get("extra_iso", []):
            args += ["--disk", opts(dict(device="cdrom", path=extra))]
        args += self._more_media(a)
        if method == "import":
            args += ["--disk", opts(dict(path=src, **disk_type(a)))] if src else ["--disk", "none"]
        elif a["disk"] == "new":
            pool = ET.fromstring(self.pool_for_new_disks(a.get("pool")).XMLDesc(0)).findtext("target/path")
            args += ["--disk", opts(dict(path=f"{pool}/{name}.{a['format']}", size=a["size"], format=a["format"], **self._place(a)))]
        elif a["disk"] in ("existing", "drive") and a["disk_path"]:      # a real drive is given to virt-install by its path, like an image
            args += ["--disk", opts(dict(path=a["disk_path"], **self._place(a)))]
        else:
            args += ["--disk", "none"]
        return _first_stage(self.virt("virt-install", *args, "--check", "disk_size=off,path_in_use=off", "--dry-run", "--print-xml", *(["1"] if method in ("iso", "pxe") and "--import" not in args else [])))

    def upload_volume(self, pool, name, path, gib=0, fmt="raw"):
        """Put a file of ours into a storage pool, which needs no password. gib: make the disk this large afterwards."""
        p, size = self.open().storagePoolLookupByName(pool), os.path.getsize(path)
        root = ET.Element("volume")
        ET.SubElement(root, "name").text = name
        ET.SubElement(root, "capacity", unit="bytes").text = str(size)
        ET.SubElement(ET.SubElement(root, "target"), "format", type="raw" if fmt == "raw" else fmt)
        vol = p.createXML(ET.tostring(root, encoding="unicode"), 0)
        try:
            stream = self.open().newStream(0)
            with open(path, "rb") as f:
                vol.upload(stream, 0, size, 0)
                stream.sendAll(lambda _s, n, _o: f.read(n), None)
                stream.finish()
            p.refresh(0)                        # it is a disk image now, with a size of its own
            vol = p.storageVolLookupByName(name)
            if gib:
                vol.resize(int(gib) << 30, 0)
        except Exception:
            _try(vol.delete)
            raise
        return vol

    def create_vm(self, a, xml=None):
        """Create a VM from the form's answers, or from xml, an edited preview() of them. Returns the new VM's UUID."""
        name, args, c = a["name"].strip(), self._settings(a), self.open()
        if self.local:                          # each VM's boot messages go to a file of its own
            uuid = str(uuids.uuid4())
            args += ["--uuid", uuid, *bootlog.options(uuid)]
        method, src = a["method"], a["source"].strip()
        if method not in ("manual", "pxe") and not src:        # the network needs no file or address
            raise HostError("Choose what to install from first.")
        if method == "url":
            args += ["--location", src]
            if a.get("kernel_args"):
                args += ["--extra-args", a["kernel_args"]]
        else:
            args += self._medium(a)
        for extra in a.get("extra_iso", []):
            args += ["--disk", opts(dict(device="cdrom", path=extra))]
        args += self._more_media(a)
        # Several VMs may have the same floppy, stick or disk. For a disk, the window has said what that means before it came here, see ask_second()
        args += ["--check", "path_in_use=off"]
        made = None
        try:
            if method == "import":
                args += ["--disk", opts(dict(path=src, **disk_type(a)))]
            elif a["disk"] == "new":
                pool = a.get("pool") or self.pool_for_new_disks().name()
                fmt = a["format"]
                made = self.create_volume(pool, f"{name}.{fmt}", a["size"], fmt)
                args += ["--disk", opts({"vol": f"{pool}/{made.name()}", **self._place(a)})]
            elif a["disk"] in ("existing", "drive"):
                args += ["--disk", opts(dict(path=a["disk_path"], **self._place(a)))]
            else:
                args += ["--disk", "none"]
            if xml:
                dom = self.define(xml)
                if not a["customize"] and method != "manual":
                    self.begin(dom.create, dom.UUIDString())
            elif a["customize"] or method in ("manual", "import"):
                xml = self.virt("virt-install", *args, "--print-xml",
                                *(["1"] if "--import" not in args else []))
                dom = self.define(_first_stage(xml))
                if not a["customize"] and method != "manual":       # "Nothing yet" only saves the VM: there is nothing to start from
                    self.begin(dom.create, dom.UUIDString())
            else:
                self.virt("virt-install", *args)
                dom = c.lookupByName(name)
            return dom.UUIDString()
        except Exception:
            for d in c.listAllDomains():
                if d.name() == name:
                    _try(lambda d=d: self.delete(d.UUIDString(), []))
            if made is not None:
                _try(made.delete)
            raise

    # -- devices ---------------------------------------------------------

    def add_device(self, uuid, flag, value, live):
        args = [uuid, "--add-device", f"--{flag}", value]
        if live and self.dom(uuid).isActive():
            if flag in ("disk", "hostdev", "serial", "parallel"):
                self.refuse_plugging(uuid, self.virt("virt-xml", "--build-xml", f"--{flag}", value))
            args.append("--update")
        return self.virt("virt-xml", *args)

    def add_devices(self, uuid, flag, values):
        """Add several devices to the VM's settings, or none of them when one can't be added: half an IOMMU group would keep the VM from starting."""
        before = self.xml(uuid)
        try:
            for v in values:
                self.add_device(uuid, flag, v, False)
        except HostError:
            self.define(before)
            raise

    def update_device(self, uuid, index, new):
        """Replace the index-th device element in the saved definition."""
        root = self.xml(uuid)
        devs = root.find("devices")
        devs[index] = new
        drop_spice_extras(devs)
        self.define(root)

    def remove_device(self, uuid, index, live):
        """Remove a device from the definition and, with live, from the running VM. index: its place in the definition. The running VM can have it
        at another place, so it is looked for there."""
        root = self.xml(uuid)
        devs = root.find("devices")
        el = devs[index]
        d = self.dom(uuid)
        if live and d.isActive():
            running = ET.fromstring(d.XMLDesc(0)).find("devices")
            match = [x for x in running.findall(el.tag) if same_device(x, el)]
            if match:
                d.detachDeviceFlags(ET.tostring(match[0], encoding="unicode"),
                                    libvirt.VIR_DOMAIN_AFFECT_LIVE)
        devs.remove(el)
        drop_spice_extras(devs)
        self.define(root)

    def change_media(self, uuid, target, path):
        """Put a disc in a drive, or eject it with an empty path, now and for the next start."""
        d = self.dom(uuid)
        flags = now_and_later(d)
        disk = next(x for x in self.xml(uuid).findall("devices/disk")
                    if x.find("target").get("dev") == target)
        target_ = disk.find("target")
        # A VM with an empty CD drive on USB does not start: QEMU refuses it. So the drive goes with its disc, and the next disc brings a new one.
        if not path and disk.get("device") == "cdrom" and target_.get("bus") == "usb":
            self.unplug_stick(uuid, target)
            return
        # USB drives from before 1.35.0 lack this, and QEMU then keeps their disc while the VM runs. So such a drive is unplugged and comes back
        # with the other disc in it.
        stuck = disk.get("device") == "cdrom" and target_.get("bus") == "usb" and target_.get("removable") != "on" and d.isActive()
        if stuck:
            before = ET.tostring(disk, encoding="unicode")
            self.unplug_stick(uuid, target)
            target_.set("removable", "on")
            for el in disk.findall("alias") + disk.findall("address"):
                disk.remove(el)
        for tag in ("source", "backingStore"):
            for el in disk.findall(tag):
                disk.remove(el)
        if path:
            block = path.startswith("/dev/")
            disk.set("type", "block" if block else "file")
            ET.SubElement(disk, "source", {"dev" if block else "file": path})
        else:
            disk.set("type", "file")
        text = ET.tostring(disk, encoding="unicode")
        if path and not stuck:
            self.refuse_plugging(uuid, text)
        if stuck:
            try:
                self.refuse_plugging(uuid, text)
                d.attachDeviceFlags(text, flags)
            except (libvirt.libvirtError, DiskHeld):    # for example a file that can't be read. The VM gets its old disc back
                d.attachDeviceFlags(before, flags)
                raise
        else:
            d.updateDeviceFlags(text, flags | libvirt.VIR_DOMAIN_DEVICE_MODIFY_FORCE)

    def hardware_users(self, but="", held=False):
        """The VMs that have PCI devices of this computer: {address: {uuid: (name, whether it runs)}}. but: the uuid of a VM to leave out.
        It goes by the definitions, so it also finds what was set up in another program. A VM that runs is asked for what it has now as well,
        because that can differ from what it gets at its next start. held: only what a VM that runs has now, for when only that is in the way."""
        out = {}
        for d in self.open().listAllDomains():
            try:
                uuid, on = d.UUIDString(), bool(d.isActive())
                if uuid == but:
                    continue
                roots = [ET.fromstring(d.XMLDesc(f)) for f in ([0] if on and held else [0, libvirt.VIR_DOMAIN_XML_INACTIVE] if on else [libvirt.VIR_DOMAIN_XML_INACTIVE])]
                for a in {_hostdev_addr(h) for root in roots for h in root.findall("devices/hostdev")} - {None}:
                    out.setdefault(a, {})[uuid] = (d.name(), on)
            except libvirt.libvirtError:        # it was deleted or stopped this moment
                continue
        return out

    def in_the_way(self, uuid):
        """The running VMs that have hardware which this VM needs to start: {uuid: (name, its addresses)}."""
        mine = {_hostdev_addr(h) for h in self.xml(uuid).findall("devices/hostdev")} - {None}
        out = {}
        for a, vms in (self.hardware_users(uuid, held=True) if mine else {}).items():
            for other, (name, on) in vms.items():
                if on and a in mine:
                    out.setdefault(other, (name, []))[1].append(a)
        return out

    def wake(self, uuid):
        """Let a suspended VM go on, because it can't shut down while it is frozen."""
        d = self.dom(uuid)
        if d.isActive() and d.state()[0] == libvirt.VIR_DOMAIN_PAUSED:
            d.resume()

    def in_use(self):
        """What the running VMs take from this computer now, and how much memory is left for one more, in GiB."""
        out = dict(memory=0, threads=0, vms=[], cards={}, usb={})
        for d in self.open().listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE):
            try:
                root = ET.fromstring(d.XMLDesc(0))
                _state, most, _now, cpus, _time = d.info()
            except libvirt.libvirtError:        # it stopped this moment
                continue
            out["vms"].append(d.name())
            out["memory"] += most / 2 ** 20
            out["threads"] += cpus
            for h in root.findall("devices/hostdev"):
                v, p, a = h.find("source/vendor"), h.find("source/product"), _hostdev_addr(h) if h.get("type") == "pci" else None
                if a:
                    out["cards"][a] = d.name()
                elif v is not None and p is not None:
                    out["usb"][v.get("id").replace("0x", ""), p.get("id").replace("0x", "")] = d.name()
        try:
            with open("/proc/meminfo", encoding="ascii") as f:
                kib = {k: int(v.split()[0]) for k, v in (line.split(":") for line in f)}
            # A VM takes its memory bit by bit, so what it may still take is not free either
            out["free"] = max(0, int(min(kib["MemAvailable"], kib["MemTotal"] - out["memory"] * 2 ** 20 - 2 * 2 ** 20) / 2 ** 20))
            out["spare"] = spare_memory(kib, out["memory"])
        except (OSError, KeyError, ValueError):
            out["free"] = out["spare"] = None
        return out

    def media(self, uuid):
        """The VM's drives for discs and floppies, and its USB sticks that are files."""
        out = []
        for d in self.xml(uuid).findall("devices/disk"):
            t, src = d.find("target"), d.find("source")
            stick = d.get("device", "disk") == "disk" and t.get("bus") == "usb"
            if stick or d.get("device") in ("cdrom", "floppy"):
                out.append(dict(kind="stick" if stick else d.get("device"), target=t.get("dev"),
                                path=next((src.get(k) for k in ("file", "dev") if src.get(k)), "") if src is not None else ""))
        return out

    def _next_target(self, uuid, prefix):
        have = {t.get("dev") for t in self.xml(uuid).iterfind("devices/disk/target")}
        return next(prefix + c for c in "abcdefghijklmnopqrstuvwxyz" if prefix + c not in have)

    def plug_stick(self, uuid, path):
        """Give the VM an image as a USB stick, at once when it runs."""
        d, disk = self.dom(uuid), ET.Element("disk", type="block" if path.startswith("/dev/") else "file", device="disk")
        ET.SubElement(disk, "driver", name="qemu", type=discs.image_format(path) if self.local else "raw")
        ET.SubElement(disk, "source", {"dev" if disk.get("type") == "block" else "file": path})
        ET.SubElement(disk, "target", dev=self._next_target(uuid, "sd"), bus="usb", removable="on")
        self.refuse_plugging(uuid, ET.tostring(disk, encoding="unicode"))
        d.attachDeviceFlags(ET.tostring(disk, encoding="unicode"), now_and_later(d))

    def unplug_stick(self, uuid, target):
        """Unplug a virtual USB stick and wait until the VM has let go of it. Its file could be damaged if it was used elsewhere before that."""
        d = self.dom(uuid)
        both = [(self.xml(uuid), libvirt.VIR_DOMAIN_AFFECT_CONFIG)]
        if d.isActive():
            both.insert(0, (ET.fromstring(d.XMLDesc(0)), libvirt.VIR_DOMAIN_AFFECT_LIVE))
        for root, flag in both:
            disk = next((x for x in root.findall("devices/disk") if x.find("target").get("dev") == target), None)
            if disk is not None:
                d.detachDeviceFlags(ET.tostring(disk, encoding="unicode"), flag)
        for _ in range(50):                     # the VM lets go a moment later
            if not d.isActive() or all(t.get("dev") != target for t in ET.fromstring(d.XMLDesc(0)).iterfind("devices/disk/target")):
                return
            time.sleep(0.1)
        raise HostError("The VM has not let go of it yet. Eject it inside the VM, then try again.")

    def add_drive(self, uuid, kind):
        """An empty drive for discs or floppies. Only for a VM that is off."""
        root = self.xml(uuid)
        old = "i440fx" in (root.find("os/type").get("machine") or "") or "pc-i" in (root.find("os/type").get("machine") or "")
        disk = ET.Element("disk", type="file", device=kind)
        ET.SubElement(disk, "driver", name="qemu", type="raw")
        bus, prefix = ("fdc", "fd") if kind == "floppy" else ("ide", "hd") if old else ("sata", "sd")
        ET.SubElement(disk, "target", dev=self._next_target(uuid, prefix), bus=bus)
        if kind == "cdrom":
            ET.SubElement(disk, "readonly")
        self.dom(uuid).attachDeviceFlags(ET.tostring(disk, encoding="unicode"), libvirt.VIR_DOMAIN_AFFECT_CONFIG)

    def while_out(self, uuid, m, work):
        """Do something with an image while the VM does not have it, and give it back whatever happens."""
        if not self.dom(uuid).isActive():
            return work()
        stick = m["kind"] == "stick"
        if stick:
            self.unplug_stick(uuid, m["target"])
        else:
            self.change_media(uuid, m["target"], "")
        try:
            return work()
        finally:
            if stick:
                self.plug_stick(uuid, m["path"])
            else:
                self.change_media(uuid, m["target"], m["path"])

    def node_devices(self, kind):
        """[(value for virt-xml, label)] of host devices: 'usb_device', 'pci', 'mdev'."""
        out = []
        for nd in self.open().listAllDevices():
            root = ET.fromstring(nd.XMLDesc(0))
            cap = root.find("capability")
            if cap is None or cap.get("type") != kind:
                continue
            v, p = cap.find("vendor"), cap.find("product")
            text = " ".join(filter(None, ((v.text if v is not None else "") or "",
                                          (p.text if p is not None else "") or ""))).strip()
            if kind == "usb_device":
                if (cap.findtext("device") or "") == "1" or v is None or v.get("id") == "0x1d6b":
                    continue                    # root hubs
                val = f"{v.get('id')}:{p.get('id')}"
                out.append((val, f"{text or 'USB device'} ({val.replace('0x', '')})"))
            elif kind == "mdev":
                out.append((nd.name(), nd.name()))
            else:
                n = [int(cap.findtext(t) or 0) for t in ("domain", "bus", "slot", "function")]
                addr = "%04x:%02x:%02x.%x" % tuple(n)
                out.append((nd.name(), f"{addr} {text}"))
        return sorted(set(out), key=lambda x: x[1].lower())

    def node_group(self, name):
        """The names of all devices that go to a VM together with this one, itself included, as libvirt's IOMMU group. Bridges stay where they are."""
        cap = lambda n: ET.fromstring(self.open().nodeDeviceLookupByName(n).XMLDesc(0)).find("capability")
        out = [name]
        for a in cap(name).findall("iommuGroup/address"):
            n = "pci_%04x_%02x_%02x_%x" % tuple(int(a.get(k, "0"), 0) for k in ("domain", "bus", "slot", "function"))
            if n not in out and (cap(n).findtext("class") or "")[:6] not in ("0x0600", "0x0604", "0x0609"):
                out.append(n)
        return sorted(out)

    # -- networks and storage -------------------------------------------

    def create_network(self, a):
        """Make a network from the form's answers and start it."""
        root = ET.Element("network")
        ET.SubElement(root, "name").text = a["name"].strip()
        mode = a["mode"]
        if mode == "bridge":
            ET.SubElement(root, "forward", mode="bridge")
            ET.SubElement(root, "bridge", name=a["device"])
        elif mode == "hostdev":
            fwd = ET.SubElement(root, "forward", mode="hostdev", managed="yes")
            ET.SubElement(fwd, "pf", dev=a["device"])
        else:
            if mode != "isolated":
                fwd = ET.SubElement(root, "forward", mode=mode)
                if a.get("device"):
                    fwd.set("dev", a["device"])
            if a.get("domain"):
                ET.SubElement(root, "domain", name=a["domain"], localOnly="yes")
            for key, family in (("ipv4", "ipv4"), ("ipv6", "ipv6")):
                if a.get(key):
                    ET.SubElement(root, "ip", ip_block(a[key], family))
                    if a.get(key + "_dhcp"):
                        first, last = (a.get(key + "_first"), a.get(key + "_last")) if a.get(key + "_first") and a.get(key + "_last") else dhcp_range(a[key])
                        dh = ET.SubElement(root.findall("ip")[-1], "dhcp")
                        ET.SubElement(dh, "range", start=first, end=last)
        net = self.open().networkDefineXML(ET.tostring(root, encoding="unicode"))
        try:
            net.create()
            net.setAutostart(1)
        except libvirt.libvirtError:
            net.undefine()
            raise

    def create_pool(self, a):
        """Make a storage pool from the form's answers. If it cannot be started, its definition is taken away again."""
        root = ET.Element("pool", type=a["type"])
        ET.SubElement(root, "name").text = a["name"].strip()
        src = ET.Element("source")
        if a.get("host"):
            ET.SubElement(src, "host", name=a["host"])
        if a.get("source"):
            t = a["type"]
            if t in ("netfs", "gluster"):
                ET.SubElement(src, "dir", path=a["source"])
            elif t in ("logical", "zfs", "rbd"):
                ET.SubElement(src, "name").text = a["source"]
            else:
                ET.SubElement(src, "device", path=a["source"])
        if a["type"] == "scsi" and a.get("source"):
            src = ET.Element("source")
            ET.SubElement(src, "adapter", name=a["source"])
        if len(src):
            root.append(src)
        if a.get("target"):
            ET.SubElement(ET.SubElement(root, "target"), "path").text = a["target"]
        p = self.open().storagePoolDefineXML(ET.tostring(root, encoding="unicode"))
        try:
            if a.get("build"):
                p.build(libvirt.VIR_STORAGE_POOL_BUILD_NEW if a["type"] in ("dir", "netfs") else
                        libvirt.VIR_STORAGE_POOL_BUILD_NO_OVERWRITE if a["type"] in ("fs", "disk") else 0)
            p.create()
            p.setAutostart(1)
        except libvirt.libvirtError:
            p.undefine()
            raise


def _valid(conn, xml):
    """Does an existing definition pass the schema? Saving it again changes nothing."""
    try:
        conn.defineXMLFlags(xml, libvirt.VIR_DOMAIN_DEFINE_VALIDATE)
        return True
    except libvirt.libvirtError:
        return False


def own_bridge(net):
    """The bridge that libvirt made for this network, or "". A network that only leads to somebody else's bridge has none of its own."""
    root = ET.fromstring(_try(lambda: net.XMLDesc(0), "<network/>"))
    way, made = root.find("forward"), root.find("bridge")
    return made.get("name", "") if made is not None and (way is None or way.get("mode") != "bridge") else ""


def pci_of_node(name):
    """The PCI address in libvirt's name of a device: pci_0000_05_00_0 is 0000:05:00.0."""
    dom, bus, slot, fn = name.split("_")[1:]
    return f"{dom}:{bus}:{slot}.{fn}"


def _try(fn, default=None):
    try:
        return fn()
    except libvirt.libvirtError:
        return default


def bus_of(a):
    """How the disks of a new VM are connected. Empty leaves it to virt-install."""
    return a.get("bus") or HARDWARE.get(a.get("hardware"), {}).get("bus", "")


def disk_type(a):
    """The options for how the main disk of a new VM is connected."""
    bus = bus_of(a)
    return {"bus": bus, "serial": "virtmenu" if bus == "nvme" else ""}      # an NVMe disk must have a number


def _first_stage(xml):
    """Make virt-install's install-time XML suitable for keeping."""
    root = ET.fromstring(xml[:xml.index("</domain>") + 9])
    reboot = root.find("on_reboot")
    if reboot is not None:
        reboot.text = "restart"
    osel = root.find("os")
    boots = osel.findall("boot")
    if [b.get("dev") for b in boots] == ["cdrom"]:
        ET.SubElement(osel, "boot", dev="hd")
    return root


def spare_memory(kib, held):
    """MiB that one more VM can have. 2 GiB stay for Ubuntu beside all VMs, and 1 GiB of what is free now, so that nothing has to be closed.
    kib: /proc/meminfo. held: GiB of the running VMs. They take it bit by bit, so what they may still take is not free."""
    return max(0, int(min(kib["MemAvailable"] / 1024 - 1024, kib["MemTotal"] / 1024 - held * 1024 - 2048)))


def port_open(port):
    """Whether a program could take this port on this computer now."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def has_chip(root):
    """Whether a VM has an emulated graphics chip, and so a virtual screen."""
    return any(v.find("model") is None or v.find("model").get("type") != "none" for v in root.findall("devices/video"))


def set_vnc(root, port):
    """Give a VM a VNC screen on this port. SPICE gives up its own port, which it could take from another VM's VNC."""
    devs = root.find("devices")
    vnc = next((g for g in devs.findall("graphics") if g.get("type") == "vnc"), None)
    if vnc is None:
        vnc = ET.Element("graphics", type="vnc", listen="127.0.0.1")
        first = devs.find("graphics")
        devs.insert(list(devs).index(first) if first is not None else len(devs), vnc)
    vnc.set("port", str(port))
    vnc.set("autoport", "no")
    for g in devs.findall("graphics"):
        if g.get("type") == "spice" and g.get("autoport") == "yes" and g.get("listen", "127.0.0.1") in ("127.0.0.1", "localhost"):
            for k in ("port", "tlsPort", "autoport", "listen"):
                g.attrib.pop(k, None)
            for x in g.findall("listen"):
                g.remove(x)
            ET.SubElement(g, "listen", type="none")
    return root


def drop_spice_extras(devs):
    """Channels and USB redirection that only work next to a SPICE screen."""
    if any(g.get("type") == "spice" for g in devs.findall("graphics")):
        return
    for d in list(devs):
        if d.get("type") in ("spicevmc", "spiceport") or (d.tag == "audio" and d.get("type") == "spice"):
            devs.remove(d)


def ip_block(cidr, family):
    """The address part of a network. For a network address, the first address in it becomes this computer's."""
    import ipaddress
    try:
        i = ipaddress.ip_interface(cidr)
    except ValueError as e:
        raise HostError(f"{cidr} is not a valid network. Example: 192.168.100.0/24") from e
    addr = i.ip if i.ip != i.network.network_address else i.network.network_address + 1
    return dict(family=family, address=str(addr), prefix=str(i.network.prefixlen))


def dhcp_range(cidr):
    """The addresses to hand out in a network: all but the first, or 256 of them with IPv6."""
    import ipaddress
    n = ipaddress.ip_interface(cidr).network
    if n.num_addresses < 8:
        raise HostError(f"{cidr} is too small for DHCP.")
    if n.version == 6:
        if n.num_addresses < 0x200:             # such a small one is rare, and then what it has must do
            return str(n.network_address + 2), str(n.broadcast_address)
        return str(n.network_address + 0x100), str(n.network_address + 0x1ff)
    return str(n.network_address + 2), str(n.broadcast_address - 1)


def file_facts(path, vol):
    """(size on disk, full size, kind, time of the last change) of a disk file, None or '' for what cannot be known."""
    used = full = when = None
    kind = ""
    if vol is not None:
        x = ET.fromstring(vol.XMLDesc(0))
        used, full = vol.info()[2], vol.info()[1]
        f = x.find("target/format")
        kind = f.get("type") if f is not None else ""
        when = x.findtext("target/timestamps/mtime")
    try:
        st = os.stat(path)
        used, when = st.st_blocks * 512, when or st.st_mtime
        full = full or st.st_size
    except OSError:
        pass
    return used, full, kind, float(when) if when else None


def keep_definition(dom):
    """Keep a copy of a VM's definition before it is deleted. It can hold a screen password, so only its owner may read it."""
    os.makedirs(DELETED, mode=0o700, exist_ok=True)
    path = os.path.join(DELETED, f"{re.sub(r'[^A-Za-z0-9_.+-]', '_', dom.name())}-{time.strftime('%Y%m%d-%H%M%S')}.xml")
    with open(path, "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as f:
        f.write(dom.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE | libvirt.VIR_DOMAIN_XML_SECURE))
    return path


def disk_paths(root):
    """[(path, read only or shared)] for real disks, skipping CD-ROMs."""
    out = []
    for d in root.findall("devices/disk"):
        src = d.find("source")
        path = (src.get("file") or src.get("dev") or src.get("volume")) if src is not None else None
        if path and d.get("device", "disk") == "disk" and path.startswith("/"):
            out.append((path, d.find("readonly") is not None or d.find("shareable") is not None))
    return out


def same_device(a, b):
    """Do two device elements (running and saved) describe the same thing?"""
    for path, attr in (("target", "dev"), ("mac", "address")):
        x, y = a.find(path), b.find(path)
        if a.tag in ("disk", "interface") and x is not None and y is not None and \
                x.get(attr) and y.get(attr) and path == ("target" if a.tag == "disk" else "mac"):
            return x.get(attr) == y.get(attr)
    x, y = a.find("address"), b.find("address")
    if x is not None and y is not None:
        return x.attrib == y.attrib
    return ET.tostring(a.find("source")) == ET.tostring(b.find("source")) \
        if a.find("source") is not None and b.find("source") is not None else a.attrib == b.attrib


def device_label(d):
    """Short human description of a device element."""
    def at(path, attr, default=""):
        el = d.find(path)
        return (el.get(attr) if el is not None else None) or default
    t = d.tag
    if t == "disk":
        kind = {"cdrom": "CD/DVD drive", "floppy": "Floppy drive", "lun": "Disk (LUN)"}.get(
            d.get("device"), "Disk")
        src = d.find("source")
        path = next(iter(src.attrib.values()), "") if src is not None else ""
        return f"{kind} {at('target', 'dev')}: {os.path.basename(path) or 'empty'}"
    if t == "interface":
        src = d.find("source")
        where = next((src.get(k) for k in ("network", "bridge", "dev") if src is not None and src.get(k)),
                     d.get("type"))
        return f"Network card: {where} ({at('mac', 'address')})"
    if t == "hostdev":
        if d.get("type") == "pci":
            return f"PCI device {_hostdev_addr(d).removeprefix('0000:')}"
        return f"Host USB device {at('source/vendor', 'id')}:{at('source/product', 'id')}" \
            if d.get("type") == "usb" else f"Host device ({d.get('type')})"
    if t == "controller":
        return f"Controller: {d.get('type')} {d.get('index', '')} {d.get('model') or ''}".rstrip()
    names = dict(graphics="Display", video="Video", sound="Sound", input="Input", serial="Serial port",
                 parallel="Parallel port", console="Text console", channel="Channel", tpm="TPM",
                 rng="Random numbers", watchdog="Watchdog", filesystem="Shared folder",
                 smartcard="Smartcard", redirdev="USB redirection", panic="Panic notifier",
                 vsock="VirtIO socket", memballoon="Memory balloon", audio="Audio output",
                 emulator="Emulator", iommu="Virtual IOMMU", shmem="Shared memory", hub="USB hub")
    detail = (d.get("type") if t in ("graphics", "input", "serial", "parallel", "console") else None) or \
        at("model", "type") or d.get("model") or at("target", "name") or at("target", "dir") or ""
    return names.get(t, t) + (f": {detail}" if detail else "")
