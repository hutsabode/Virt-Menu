"""Everything that talks to libvirt and to the virt-install tools. No GTK here."""
import contextlib
import copy
import ctypes
import gc
import grp
import hashlib
import json
import os
import pwd
import re
import socket
import struct
import subprocess
import threading
import time
import urllib.parse
import uuid as uuids
import xml.etree.ElementTree as ET

import libvirt

from . import bootlog, discs, disk_use, display, distro, drivers, firmware, gpu, image_layers, in_vm, newvm, own_files, patient, qemu_line, sound, vm_order
from .debug import log
from .gpu import FORK_DISC, HELPER_DISC, _hostdev_addr  # importing gpu also registers the qemu XML namespace

libvirt.registerErrorHandler(lambda ctx, err: None, None)   # errors are raised; do not also print


def has_door(a):
    """Whether a new VM gets the text console of second_door.py: every one that can be Linux. Windows and old systems have no use for it. a: the form's answers."""
    return not HARDWARE.get(a.get("hardware")) and not (a.get("os") or "").startswith(("win", "msdos", "freedos")) and a.get("method") != "vbox"


class HostError(Exception):
    pass


BEFORE_START = []                               # functions to call before a VM starts, such as that of the file manager, which may have a disk open for changes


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


def listed(data, uri, what="vms"):
    """The VMs of a computer, or its "nets" or "pools", and nothing while they aren't known. data: App.data. There a computer that doesn't answer has a text with the reason in place of its lists, and a
    page that forgot about that text failed as a whole."""
    found = data.get(uri)
    return found.get(what) or () if isinstance(found, dict) else ()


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


def small_reserves():
    """Let the threads of this program share two stores of memory. Usually each thread gets a store of its own, up to eight for each processor core, and what was in it stays there when a
    screen is closed: about 30 MB after three screens. Only at the start, before there are threads. -8 is M_ARENA_MAX in glibc's malloc.h, and other C libraries don't have it."""
    try:
        ctypes.CDLL("libc.so.6").mallopt(-8, 2)
    except (OSError, AttributeError):
        pass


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
AUTOMATIC = 5900                                # the first port that libvirt itself gives to VNC screens
FIRST_PORT = AUTOMATIC                          # a setting, see tuning.py. While it is this number, libvirt chooses a port at each start. With another one, each new VM gets a fixed port from there on
FOR_UBUNTU, STAYS_FREE = 2048, 1024             # MiB that all VMs together leave to Ubuntu, and that stay free of what is free now, see spare_memory()
OWN_HELPERS = "virtmenu-backup-"                # what backup.py needs for a moment: a paused helper that reads disks, and storage pools. They are no VMs or pools of the person
DEFAULTS = dict(connections=["qemu:///system"], remotes=[], firmware="uefi", screens="both",
                cpu="host-passthrough", disk_format="qcow2", interval=2, confirm=True,
                scaling="fit", lists_at="far", ai_model="normal", text_size=2, text_follows=True, list_chars=40, window=None, display="console", bridge_offered=False,
                next_key=None, next_wheel=True,     # the ways to the next VM, see flip.py. None: the Pause key
                next_here=True,                  # whether this computer is a stop on that way, see here.py
                next_wheel_here=False,           # whether the wheel's click counts on this computer's desktop, too, see WheelHere there
                full_on={},                      # {VM: placement.STAYS, placement.FREE, or the name of a monitor for a saved remote desktop}. Without an entry, its place under Arrange counts, see spread.py
                at_edge={},                      # {VM: what the mouse does at the edge of full screen when the VM has another screen there}, see beyond.py
                screen_marks={},                 # {VM: {number: [card, name] of its monitor}}, see LendPages.screens_numbered()
                chosen_screens={},               # {VM or page: which of its monitors to show}, see screen_numbers.py. Without one, it is the main screen
                spread={},                       # {VM: "here"}, see like_here.py. Older versions kept the monitors of a VM's full screen here, which wall.adopted() brings over
                no_line=[],                     # the VMs that shall not get QEMU's own line for their screen, see qemu_screen.py
                joins=[],                       # the VMs whose virtual screen shall join their desktop when they run next, see more_screens.py
                stood={},                        # {VM: [[screen, area]]}: how the screens stood on its desktop before full screen arranged them like this computer's
                wall={},                         # the page that arranges the screens of all VMs on all monitors, see wall.py
                desk_word="",                    # the desktop's word for the permission to show this computer's own screen, see desk_cast.py
                mesh=[],                         # the MeshCentral servers, see mesh_pages.py
                desk_way="",                     # how pictures get to VMs' monitors: "" by itself, "mesh" films as JPEG, "rdp" as RemoteFX, "vnc" always exactly, see lend.Loan._small()
                desk_card=False,                 # whether a VM's graphics card draws what is lent to its monitors, see helper/show_card.c. Off until it has proven itself on real cards
                desk_around=True,                # whether a VM's own desktop stays in sight around this computer's programs on its monitor, see desk_more.py
                desk_closed=False,               # whether the person turned Move Programs off, see LendPages.set_open()
                desk_used=False,                 # whether the person has used Move Programs. Before that, no VM's monitor becomes a part of this computer's desktop by itself
                desk_windows=True,               # each program gets a real window in the VM. Otherwise they are one picture there
                desk_front="",                   # what is in front on a VM's monitor: "" the window that was clicked last, be it a program from here or one of the VM's, "own" always the programs from here
                desk_keys="",                    # where Alt+Tab, Send Key's keys and the like go while the mouse is on a VM's monitor: "" to that VM, "own" always to this computer
                desk_new="",                     # where new windows open while the mouse is on a VM's monitor: "" there, as GNOME does it, "own" on this computer's main monitor
                volume_places={},                # {what a slider below a screen is about: "here" or "there"}, when the person has chosen which volume it changes, see volume.py
                volume_yes=[],                   # the other computers whose own volume the person has agreed to change, see volume_pages.may_change()
                far={},                          # {number: the MeshCentral computers that show this computer's programs as windows}, see far_pages.py
                far_open=False,                  # the button Move on the Move screen of the MeshCentral computers, see far_pages.far_set_open()
                cards_failed={},                 # {a card's address: what card_reset.note_failed() keeps of it}. Using such a card again can crash the whole computer
                far_vm={},                       # {the number of a MeshCentral computer that is a VM of this computer: the VM's uuid}, so that programs go there over the VM's own line
                far_here={},                     # {the number of a MeshCentral computer that is this one itself: what far.machine() says here}, so that it isn't offered
                far_ask=False,                   # whether the person at such a computer has to agree before its drives can be used here, see far_drives.py. Off for now, as the user wants it
                far_name="",                     # the name that the person at such a computer sees with these windows. "": the account's name
                desk_drag="",                    # what a VM's monitor shows of a window that is dragged there: "" all of it, "still" its old contents, "frame" only a frame, see drag.py
                program_places={},               # {name: [{app, title, key, part}]}: which program was where, saved on Move Programs, see window_places.py
                desk_input=True,                 # whether the mouse and keys of a VM count on its monitors that belong to this computer's desktop, see desk_more.py
                lend_ok={},                      # by uuid: what the person agreed to show on this VM's monitors, see lend_pages.py
                computers={},                    # {address of a connection: the name of that computer}, for the headings in the lists, see connect.py
                logins={},                       # {address of a connection: the account that logs in there}, when root manages the VMs, for a repair
                connect_as="virtmenu",           # who manages the VMs on computers that are connected with Connect: virtmenu, root, or "" for the account that logs in
                connect_not=[],                  # the computers on the network that the person left out, by their network cards. The button Connect does not offer them again
                pairing_asked=False,            # whether the person was asked about the port for codes, see ConnectPages.ask_about_port()
                shared_seen=[],                  # what other computers left for this one and was taken over, so that a computer that the person removes does not come back
                vms_closed=[],                   # the computers whose VMs are folded away in the list of all VMs
                cd_folders={},                   # {address of a connection: the folder of the last disc on that computer}, see media_pages.put_in_cd()
                dosbox="",                       # where DOSBox is, as the person said. Without it, nothing about DOSBox shows, see dos_pages.py
                tuned={},                        # {"module.NAME": value}: the small settings that the person has changed, see tuning.py
                root_password="open",            # how often the administrator's password is asked for: permission.OPEN or permission.EACH. "Never" is no setting of ours but a rule of the desktop
                in_vms={})                       # the VMs that may show a virtual-virtman of their own, by uuid: the code and whether it opens by itself, see in_vm.py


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


def changed_outside(key):
    """A setting that something else than this program has changed in the file since it was last read, or None. Another computer can add its connection, see
    ssh_there.add_connections(), and the second window on a VM's monitor uses the same file."""
    now = _in_file().get(key)
    if not _known or now is None or now == _known.get(key):
        return None
    _known[key] = copy.deepcopy(now)
    return now


def save_config(cfg):
    """Save the settings.

    Two virtual-virtmans can run at once, one here and one on the monitors of a VM (in_vm.py). So each writes only what it changed itself since it last read or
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




def ours(path):
    """Whether a disc is one of virtual-virtman's own two: where the packages put them, or as bring_ours() copied them to another computer."""
    return path in (drivers.disc() or drivers.DISC, HELPER_DISC, FORK_DISC) or bool(re.fullmatch(r"virtmenu-(helper|drivers)-[0-9a-f]{12}\.iso", os.path.basename(path)))


def disc_drive(found):
    """(drive, disc that is in it now) for the next disc of the person, or ("", "") when the VM needs one more drive. found: from Host.media().

    An empty drive comes first. Then the last one with a disc of the person, because that is the one to swap, as with the discs of a game. Our own
    two discs stay in, because the person may still be installing from them."""
    drives = [(m["target"], m["path"]) for m in found if m["kind"] == "cdrom"]
    empty = [d for d in drives if not d[1]]
    theirs = [d for d in drives if d[1] and not ours(d[1])]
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


def quiet(uri):
    """A connection's address for libvirt.open(). ssh gives up there instead of asking for a password."""
    return uri + ("&" if "?" in uri else "?") + "no_tty=1" if "+ssh:" in uri and "no_tty" not in uri else uri


class Host:
    """One libvirt host: this computer or another one. Everything that the pages want from it goes through here."""
    def __init__(self, uri):
        self.uri, self.conn = uri, None
        self.door = threading.Lock()            # one attempt to connect at a time
        self.misses, self.rest, self.why = 0, 0, None       # attempts that failed in a row, until when there is no other one, and the last reason
        self.name = ""                          # what the computer calls itself, once that is known. The address can be a bare number
        self.known_hw = {}                      # VM -> (when, its definition, its hardware list)
        self.titles = {}                        # {UUID: title} of the VMs, "" for none
        self.sound_ways = {}                    # VM -> its way of sound if that is not PipeWire, for offer_pipewire()
        self.sound_faults = {}                  # VM -> what is wrong with its sound settings, for ask_about_sound()

    @property
    def label(self):
        u = urllib.parse.urlparse(self.uri)
        where = f"{u.username + '@' if u.username else ''}{u.hostname}" if u.hostname else "This computer"
        where = self.name or where
        return where + (" (user session)" if u.path == "/session" else "")

    @property
    def local(self):
        return not urllib.parse.urlparse(self.uri).hostname

    def open(self):
        """The connection. A lost one is opened again. For the window it is one that gives up after a short time, so that the window never freezes."""
        conn = patient.for_window(self.conn) if self.conn is not None else None
        if conn is None or not conn.isAlive():
            self.conn = libvirt.open(self.uri) if self.local else self._knock(self.conn)
            conn = patient.for_window(self.conn)
        return conn

    LONGEST_REST = 30

    def _knock(self, old):
        """Connect to another computer. old: the connection that was lost.

        Many parts of the window ask again every second or two. One that is still starting refuses every login, writes each one into its log, and its SSH server shuts out
        an address that comes too often. So each failure doubles the pause until the next attempt, and in between everybody gets the last reason at once.

        The log gets a reason here, and only when it is another one than before. The error carries "told", so that nobody who gets it writes it down again, see App.bg(). Two computers
        that were off filled the whole log otherwise, because the parts of the window ask for both by turns."""
        with self.door:
            if self.conn is not None and self.conn is not old and self.conn.isAlive():
                return self.conn                # somebody else was faster
            if time.monotonic() < self.rest:
                raise self.why.with_traceback(None)
            try:
                # Through SSH it must never wait for a password: there is no terminal for it
                conn = libvirt.open(quiet(self.uri))
            except libvirt.libvirtError as e:
                if not self.why or str(self.why) != str(e):
                    log.warning("%s doesn't answer: %s", self.label, e)
                e.told = True
                self.misses, self.why = self.misses + 1, e
                self.rest = time.monotonic() + min(2 ** (self.misses + 1), self.LONGEST_REST)
                raise
            if self.why:
                log.info("%s answers again", self.label)
            self.misses, self.rest, self.why = 0, 0, None
            return conn

    def try_now(self):
        """The person wants it, or something was repaired: the next attempt comes without a pause."""
        self.misses, self.rest = 0, 0

    def close(self):
        """Close the connection. One that is broken already is no error."""
        if self.conn is not None:
            try:
                self.conn.close()
            except libvirt.libvirtError:
                pass
            self.conn = None

    describe = None                             # makes the short list of the hardware in a definition. See details.py

    def _hardware(self, d):
        """The short list of the VM's hardware. It is only worked out again when the definition changed. Another computer is not asked every time."""
        uuid = d.UUIDString()
        at, text, out = self.known_hw.get(uuid, (0, None, []))
        if self.describe is None or not self.local and time.monotonic() - at < 15 and text:
            return out
        now = _try(lambda: d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE))
        if now and now != text:
            root = ET.fromstring(now)
            out = _try(lambda: self.describe(root, self.local), [])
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
        vms = [dict(uuid=d.UUIDString(), real=d.name(), state=_try(lambda d=d: state_of(d)), crashed=bool(_try(lambda d=d: has_crashed(d))), boot=bool(_try(lambda d=d: d.autostart())), short=self._hardware(d))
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
        """Before a VM starts: take empty CD drives on USB out of its definition, because it would not start with them. virtual-virtman 1.35.0 left such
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
        return CardHeld(f"{what} is held by something that virtual-virtman could not find. Starting libvirt's service again can free it. VMs that run keep running. If that does not "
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
        for let_go in BEFORE_START:
            let_go()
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
        """Whether QEMU here can hand a VM's screen to virtual-virtman, see qemu_screen.py. Only on this computer, because the line can't go over the network. Asked once."""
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

    def start_once(self, uuid, mib=0, without=(), no_usb=(), ports=()):
        """Start a VM differently for this one time. libvirt keeps the saved definition beside the one that runs, and goes back to it when the VM is off.
        mib: this much memory. without: leave out the cards that have these PCI addresses, whole, because the sound part is of no use alone.
        no_usb: leave out the USB devices of these models, (vendor, product). ports: fixed ports that are taken, for which libvirt chooses others."""
        root = automatic(self.start_with(uuid, without, no_usb), ports)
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
        """Put a disc image into an empty drive, or into a new USB drive, which also works while the VM is on. The Deskflow CD goes its own way, see helper_disc_in()."""
        if path == HELPER_DISC:
            self.helper_disc_in(uuid, path)
            return
        drives = [x for x in self.xml(uuid).findall("devices/disk") if x.get("device") == "cdrom"]
        source = lambda x: next(iter(x.find("source").attrib.values()), "") if x.find("source") is not None else ""
        if any(source(x) == path for x in drives):
            return
        empty = next((x for x in drives if not source(x)), None)
        if empty is not None:
            self.change_media(uuid, empty.find("target").get("dev"), path)
            return
        self.new_usb_drive(uuid, path)

    def cds(self, uuid):
        """{drive: the disc in it, or ""} of a VM, as it runs now, or as it will start when it is off."""
        root = ET.fromstring(self.dom(uuid).XMLDesc(0))
        # An emptied drive of a running VM can keep a "source" that has nothing but libvirt's own number
        disc = lambda x: next((s.get(k) for s in x.findall("source") for k in ("file", "dev", "name") if s.get(k)), "")          # noqa: E731
        return {x.find("target").get("dev"): disc(x) for x in root.findall("devices/disk") if x.get("device") == "cdrom"}

    def helper_disc_in(self, uuid, path):
        """Put the Deskflow CD into the VM, always as a new USB drive, and make sure that it is really there.

        A new drive is what Windows and Linux notice at once. When the disc went into a drive that had been empty all along, the VM showed nothing new, and the button seemed to do nothing.
        Every older Deskflow CD goes out, whichever version it is, because they all look alike in the VM and an old one would install an old helper."""
        if self.local and not os.path.isfile(path):     # said before anything goes out, or the VM would be left without any
            raise HostError(f"The Deskflow CD is missing on this computer: {path}\nInstall the package virtual-virtman again. It brings the disc.")
        saved = {x.find("target").get("dev"): next(iter(x.find("source").attrib.values()), "") for x in self.xml(uuid).findall("devices/disk")
                 if x.get("device") == "cdrom" and x.find("source") is not None}
        for dev, disc in saved.items():
            if re.fullmatch(r"virtmenu-(fork-)?helper.*\.iso", os.path.basename(disc)):
                try:
                    self.change_media(uuid, dev, "")
                    log.info("Took an older Deskflow CD out of drive %s: %s", dev, disc)
                except (libvirt.libvirtError, HostError) as e:      # the new one can go in beside it
                    log.warning("An older Deskflow CD stays in drive %s: %s", dev, e)
        try:
            self.new_usb_drive(uuid, path)
        except libvirt.libvirtError as e:       # a VM without USB
            empty = next((dev for dev, disc in self.cds(uuid).items() if not disc), None)
            if empty is None:
                raise
            log.info("No new drive for the Deskflow CD, so it goes into the empty one %s: %s", empty, e)
            self.change_media(uuid, empty, path)
        there = self.cds(uuid)
        log.info("The CD drives now: %s", ", ".join(f"{dev} {disc or 'empty'}" for dev, disc in there.items()))
        if path not in there.values():
            raise HostError("libvirt took the Deskflow CD without an error, but the VM does not have it. Please press Copy report and paste it into the chat.")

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

    # -- the files of another computer ------------------------------------

    def look_into(self, folder):
        """What is in a folder of the computer that the VMs run on: ([names of folders], [(name of a file, its size)]). libvirt reads it there, so this
        needs no login of its own and also works where the account for the VMs may not look by itself."""
        folders, files = [], []
        with self._folder(folder) as pool:
            for v in pool.listAllVolumes():
                kind, size, _used = v.info()
                if kind == libvirt.VIR_STORAGE_VOL_DIR:
                    folders.append(v.name())
                else:
                    files.append((v.name(), size))
        return sorted(folders, key=str.casefold), sorted(files, key=lambda f: f[0].casefold())

    def cd_drives(self):
        """The real CD drives of the computer that the VMs run on, such as /dev/sr0."""
        found = []
        for d in _try(lambda: self.open().listAllDevices(libvirt.VIR_CONNECT_LIST_NODE_DEVICES_CAP_STORAGE), []):
            text = _try(lambda d=d: d.XMLDesc(0))       # a drive on USB can be gone by now
            drive = ET.fromstring(text).find("capability[@type='storage']") if text else None
            if drive is not None and drive.findtext("drive_type") == "cdrom" and drive.findtext("block"):
                found.append(drive.findtext("block"))
        return sorted(found)

    def bring(self, path, name="", told=lambda _done, _total: None):
        """Copy a disc image of this computer to the one that the VM runs on, into its storage for disks, where VMs may read. Returns its path there.
        name: what it is called there. told(done, total) is called on the way.

        One of the same name and size stays and is used. Another one of that name stays, too, and the new file gets a number."""
        name, size = name or os.path.basename(path), os.path.getsize(path)
        pool = self.pool_for_new_disks()
        pool.refresh()
        there = {v.name(): v for v in pool.listAllVolumes()}
        stem, end = os.path.splitext(name)
        for name in (name, *(f"{stem}-{i}{end}" for i in range(2, 9999))):
            if name not in there:
                break
            _kind, full, used = there[name].info()
            if full == size:
                if used >= size * 0.9:          # it takes its room only as it arrives. So one with less can be left from a copy that was cut off
                    return there[name].path()
                if ours(name):                  # nobody else uses these names. Any other file can be the disk of a VM that is mostly empty, so it is never deleted
                    there[name].delete()
                    break
        root = ET.Element("volume")
        ET.SubElement(root, "name").text = name
        ET.SubElement(root, "capacity", unit="bytes").text = str(size)
        ET.SubElement(root, "allocation").text = "0"
        ET.SubElement(ET.SubElement(root, "target"), "format", type="raw")
        vol, sent = pool.createXML(ET.tostring(root, encoding="unicode"), 0), 0
        try:
            stream = self.open().newStream(0)
            vol.upload(stream, 0, size, 0)
            try:
                with open(path, "rb") as f:
                    while some := f.read(1 << 18):
                        while some:             # libvirt may take only a part at once
                            n = stream.send(some)
                            some, sent = some[n:], sent + n
                        told(sent, size)
                stream.finish()
            except BaseException:
                _try(stream.abort)
                raise
        except BaseException:
            _try(vol.delete)
            raise
        return vol.path()

    def bring_ours(self, path, kind, told=lambda _done, _total: None):
        """The path of virtual-virtman's own disc on the computer that the VM runs on. path: where the packages put it, on every computer. kind: "helper" or "drivers".

        With virtual-virtman installed there, its own disc is taken, because its helper is the one that fits that virtual-virtman. Otherwise ours is copied there once. It gets
        its checksum in the name, so that a newer one never counts as the old one."""
        if self.local:
            return path
        try:
            if self._is_there(path):
                return path
        except libvirt.libvirtError as e:       # not even the folder is there, so virtual-virtman isn't
            log.info("%s is not on %s: %s", path, self.label, e)
        if not os.path.exists(path):
            raise HostError(f"This disc is neither on this computer nor on {self.label}: {path}\nInstalling virtual-virtman's packages again on one of them brings it back.")
        with open(path, "rb") as f:
            mark = hashlib.file_digest(f, "sha256").hexdigest()[:12]
        return self.bring(path, f"virtmenu-{kind}-{mark}.iso", told)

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
        ET.SubElement(disk, "source", {"dev" if block else "file": path}, **OPTIONAL.get(ours(path), {}))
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
        """The storage for new disks. Without a name it is "default", which is made and started when it is missing, as virt-manager does.
        name can also be a folder. libvirt makes disks only in a storage pool, so the folder becomes one, unless it is one already. virt-install does the same for every folder that it is given."""
        c = self.open()
        if name.startswith("/"):
            return self._folder_as_pool(name)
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

    def _folder_as_pool(self, folder):
        """The storage pool that is this folder. A new one is named after the folder and is there again after a restart. Nothing in the folder changes."""
        c, real, names = self.open(), os.path.realpath(folder), set()
        for p in c.listAllStoragePools():
            names.add(p.name())
            at = ET.fromstring(p.XMLDesc(0))
            if at.get("type") in ("dir", "fs", "netfs") and at.findtext("target/path") and os.path.realpath(at.findtext("target/path")) == real:
                if not p.isActive():
                    p.create()
                return p
        if self.local and not os.path.isdir(real):
            raise HostError(f"The folder {folder} is not there.")
        stem = re.sub(r"[^\w.+-]+", "-", os.path.basename(real)).strip("-.") or "disks"
        name = next(n for n in (stem, *(f"{stem}-{i}" for i in range(2, 9999))) if n not in names)
        root = ET.Element("pool", type="dir")
        ET.SubElement(root, "name").text = name
        ET.SubElement(ET.SubElement(root, "target"), "path").text = real
        p = c.storagePoolDefineXML(ET.tostring(root, encoding="unicode"))
        try:
            p.create()
        except libvirt.libvirtError:
            _try(p.undefine)                    # or a pool that can't work would stay in the list
            raise
        _try(lambda: p.setAutostart(1))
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
        came = a.get("machine_of") if a.get("method") == "vbox" else None      # what read() of virtualbox.py says about a machine that is taken over
        args = ["--name", name, "--memory", str(a["memory"]), "--vcpus", str(a["vcpus"]),
                "--noautoconsole"]
        if a["virt"] != "auto":
            args += ["--virt-type", a["virt"]]
        elif os.path.exists("/dev/kvm") or not self.local:
            # Windows 9x and DOS programs stumble over what today's processors can do
            args += ["--cpu", "pentium3,check=none" if a.get("hardware") == "dos" else f"{came['processor']},check=none" if came and came["processor"] else a["cpu"]]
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
        # virt-install lets the clock make up for lost ticks. ReactOS then hangs while it starts, which was found by trying
        clock = came and opts({"offset": came["offset"], "rtc_tickpolicy": "" if came["catchup"] else "delay"})
        if clock:
            args += ["--clock", clock]
        if came and not came["acpi"] and fw == "bios":          # UEFI can't do without it
            args += ["--features", "acpi=off"]
        args += ["--tpm", "backend.type=emulator,backend.version=2.0,model=tpm-crb" if a["tpm"] else "none"]
        old = HARDWARE.get(a.get("hardware"), {})
        net = dict(**newvm.network((came or {}).get("nic") or old.get("nic", ""), a["network"]), mac=self.free_mac((came or {}).get("mac"), a.get("uuid")))
        args += ["--network", a["network"] + ("," + opts(net) if any(net.values()) and a["network"] not in ("none", "passt") else "")]
        if old:
            args += ["--video", old["video"], "--sound", (came or {}).get("sound") or old["sound"]]
        elif a["graphics"] != "none" and (chip := self.chip_for(a)):
            args += ["--video", chip]               # virt-install alone would give Windows, and every system it doesn't know, "qxl"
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
        return args + newvm.machine(a.get("hardware") or "current", bool(clock))

    def free_mac(self, mac, uuid=None):
        """This address of a network card, or "" when another VM has it already, such as when a machine is taken over twice. Two with one address would take the network from each other."""
        for d in self.open().listAllDomains() if mac else ():
            text = _try(lambda d=d: d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE)) if d.UUIDString() != uuid else None
            if text and any(m.get("address", "").lower() == mac for m in ET.fromstring(text).findall("devices/interface/mac")):
                return ""
        return mac or ""

    def chip_for(self, a):
        """The display that a new VM gets, mostly virtio. "" leaves it to virt-install, which takes "qxl" beside SPICE and "vga" without it.
        Both the name in the form and the disc are looked at, because any disc may go with the hardware of any system."""
        src = (a.get("source") or "").strip()
        names = a.get("os"), discs.osinfo(src) if self.local and a.get("method") == "iso" and os.path.isfile(src) else ""
        special = display.text_only(names)
        if not special and not all(map(display.supports_virtio, names)):
            return ""
        # An older QEMU on another computer may not have it, and the VM would then not start
        can = _try(lambda: self.open().getDomainCapabilities(None, "x86_64", None if a["machine"] == "default" else a["machine"], None, 0))
        return display.for_text_only(can) if special else display.VIRTIO if not can or display.offered(can) else ""

    def screens(self, which):
        """virt-install's options for the virtual screens. libvirt chooses a free port for VNC at each start: a fixed one can be taken by then, also by a VM that another program made.
        SPICE on this computer needs none."""
        spice = ["--graphics", "spice,listen=none" if self.local else "spice,listen=127.0.0.1", "--audio", "id=1,type=spice"]
        vnc = ["--graphics", "vnc,listen=127.0.0.1" + (f",port={port}" if (port := self.new_port()) else "")] if which in ("both", "vnc") else []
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

    def new_port(self, but=None, taken=()):
        """The VNC port for a VM that gets a VNC screen now: 0 for an automatic one, or the first from FIRST_PORT up that no screen has, when the person set another number there."""
        if FIRST_PORT == AUTOMATIC:
            return 0
        used = {*self.ports(but), *taken}
        return next(p for p in range(FIRST_PORT, 65536) if p not in used and (not self.local or port_open(p)))

    def port_conflict(self, uuid):
        """[(kind, port, name of the running VM that has it, or "")] for the fixed VNC and SPICE ports of this VM that are taken now. The VM could not start like that. Other programs are only
        seen on this computer."""
        d = self.dom(uuid)
        if d.isActive():
            return []
        # A VM that was saved comes back with the ports that it had then, and not with those of its definition
        root = ET.fromstring(d.managedSaveGetXMLDesc(0)) if d.hasManagedSaveImage(0) else self.xml(uuid)
        wanted = [(g.get("type"), p) for g in root.findall("devices/graphics") for p in fixed_ports(g)]
        on = {}
        for other in self.open().listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE) if wanted else ():
            text = _try(lambda other=other: other.XMLDesc(0))
            title = _try(lambda other=other: other.metadata(libvirt.VIR_DOMAIN_METADATA_TITLE, None), "") or other.name()      # as the lists show it
            on.update({p: title for g in (ET.fromstring(text).findall("devices/graphics") if text else ()) for p in fixed_ports(g, True)})
        return [(kind, p, on.get(p, "")) for kind, p in wanted if p in on or self.local and not port_open(p)]

    def free_ports(self, uuid, ports):
        """Let libvirt choose a free port at each start in place of these fixed ones, from now on."""
        self.define(automatic(self.xml(uuid), ports))

    def free_saved_ports(self, uuid, ports):
        """The same for a VM that was saved while it ran: its state has settings of its own. True when it was one."""
        d = self.dom(uuid)
        if not d.hasManagedSaveImage(0):
            return False
        d.managedSaveDefineXML(ET.tostring(automatic(ET.fromstring(d.managedSaveGetXMLDesc(libvirt.VIR_DOMAIN_XML_SECURE)), ports), encoding="unicode"), 0)
        return True

    def draft_vm(self, a, uuid, discs):
        """The definition of a VM that does not exist yet: a new disk or a real drive, then the given discs. Nothing is made."""
        pool = ET.fromstring(self.pool_for_new_disks(a.get("pool") or "").XMLDesc(0)).findtext("target/path")
        name = a["name"].strip()
        xml = self.virt("virt-install", *self._settings(a), "--uuid", uuid, *(bootlog.options(uuid, has_door(a)) if self.local else []), "--import", "--disk",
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
        args = [*self._settings(a), "--uuid", a["uuid"], *(bootlog.options(a["uuid"], has_door(a)) if self.local else [])]
        args += self._medium(a)
        for extra in a.get("extra_iso", []):
            args += ["--disk", opts(dict(device="cdrom", path=extra))]
        args += self._more_media(a)
        if method == "import":
            args += ["--disk", opts(dict(path=src, **disk_type(a)))] if src else ["--disk", "none"]
        elif method == "vbox":
            disks = self.vbox_disks(a)
            if any(d["bus"] == "scsi" for d in disks):      # VirtualBox's own one of this kind. libvirt alone would take one from the 1990s
                args += ["--controller", "type=scsi,model=virtio-scsi"]
            for d in disks:
                args += ["--disk", opts(dict(path=d["path"], size=d["gib"], format=d["format"], bus=d["bus"], serial=d["serial"]))]
        elif a["disk"] == "new":
            pool = ET.fromstring(self.pool_for_new_disks(a.get("pool") or "").XMLDesc(0)).findtext("target/path")
            args += ["--disk", opts(dict(path=f"{pool}/{name}.{a['format']}", size=a["size"], format=a["format"], **self._place(a)))]
        elif a["disk"] in ("existing", "drive") and a["disk_path"]:      # a real drive is given to virt-install by its path, like an image
            args += ["--disk", opts(dict(path=a["disk_path"], **self._place(a)))]
        else:
            args += ["--disk", "none"]
        return _first_stage(self.virt("virt-install", *args, "--check", "disk_size=off,path_in_use=off", "--dry-run", "--print-xml", *(["1"] if method in ("iso", "pxe") and "--import" not in args else [])))

    def vbox_disks(self, a):
        """The disks of a VM that is taken over from VirtualBox: [dict(path, name, format, gib, bus, serial, layers)]. Nothing is made.

        The first one is connected as the person chose. The others stay as they were, unless another type was chosen for the first: then they all get that one."""
        m, out = a["machine_of"], []
        chosen, was = bus_of(a) or m["disks"][0]["bus"], m["disks"][0]["bus"]
        if a.get("take") != "itself":
            pool = self.pool_for_new_disks(a.get("pool") or "")
            info = ET.fromstring(pool.XMLDesc(0))
            folder, there = info.findtext("target/path"), set(pool.listVolumes())
            form = a["format"] if info.get("type") in ("dir", "fs", "netfs", "gluster") else "raw"
        for i, d in enumerate(m["disks"]):
            bus = d["bus"] if chosen == was else chosen
            if bus == "ide" and a["machine"] == "q35":      # this chipset has no IDE. The person hears of it for the first disk
                bus = "sata"
            one = dict(bus=bus, serial=f"virtmenu{i or ''}" if bus == "nvme" else "", gib=max(1, -(-d["full"] >> 30)), layers=d["layers"], used=d["used"])
            if a.get("take") == "itself":
                file = d["layers"][0]["file"]
                one.update(path=file, format=image_layers.kind_of(file))
            else:
                stem = a["name"].strip() + (f"-{i + 1}" if i else "")
                # A name that is taken, for example by a disk of a VM that was deleted, is left alone
                name = next(n for n in (f"{stem}.{form}", *(f"{stem}-copy{k or ''}.{form}" for k in range(9999))) if n not in there)
                there.add(name)
                one.update(name=name, path=f"{folder}/{name}", format=form)
            out.append(one)
        return out

    def create_from_vbox(self, a, xml=None, told=lambda what, done, total: None):
        """Make a VM out of a machine of VirtualBox. a: as for create_vm(), with "machine_of", what virtualbox.read() gave. told: called as the copy goes on, and may raise
        image_layers.Stopped. Returns (uuid, "" or why the VM did not start).

        What was copied stays when only the start fails: copying again could take an hour, and the person can put right what is in the way."""
        c, disks, made = self.open(), self.vbox_disks(a), []
        text = xml or ET.tostring(self.preview(a), encoding="unicode")      # before the copy, so that a mistake shows at once
        total = sum(d["used"] for d in disks) or 1
        before = 0
        try:
            if a.get("take") != "itself":
                pool = self.pool_for_new_disks(a.get("pool") or "")
                for i, d in enumerate(disks, 1):
                    what = f"Copying disk {i} of {len(disks)}" if len(disks) > 1 else "Copying the disk"
                    with image_layers.Disk(d["layers"]) as disk:
                        made.append(image_layers.write_volume(c, pool, d["name"], disk, d["format"], lambda n, what=what, before=before: told(what, before + n, total)))
                    before += d["used"]
            told("Putting the VM together", total, total)
            dom = self.define(text)
        except BaseException:
            for vol in made:
                _try(lambda vol=vol: vol.delete(0))
            raise
        if not a["customize"]:
            try:
                self.begin(dom.create, dom.UUIDString())
            except (HostError, libvirt.libvirtError) as e:
                return dom.UUIDString(), str(e)
        return dom.UUIDString(), ""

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
            # The one from the form, because the plan for its hardware was approved for that uuid before the VM was there, see new_hardware.py
            uuid = a.get("uuid") or str(uuids.uuid4())
            args += ["--uuid", uuid, *bootlog.options(uuid, has_door(a))]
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
                pool = self.pool_for_new_disks(a.get("pool") or "").name()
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
            ET.SubElement(disk, "source", {"dev" if block else "file": path}, **OPTIONAL.get(ours(path), {}))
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


def node_of_pci(address):
    """libvirt's name for a PCI device of this computer. address: such as 0000:0a:00.1"""
    return "pci_" + address.replace(":", "_").replace(".", "_")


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
    return {"bus": bus, "serial": "virtmenu" if bus == "nvme" else "", **newvm.disk()}      # an NVMe disk must have a number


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
    """MiB that one more VM can have. FOR_UBUNTU stays for Ubuntu beside all VMs, and STAYS_FREE of what is free now, so that nothing has to be closed.
    kib: /proc/meminfo. held: GiB of the running VMs. They take it bit by bit, so what they may still take is not free."""
    return max(0, int(min(kib["MemAvailable"] / 1024 - STAYS_FREE, kib["MemTotal"] / 1024 - held * 1024 - FOR_UBUNTU)))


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


def fixed_ports(screen, running=False):
    """The ports that a display asks for. running: it is from a VM that runs, where the ones that libvirt chose count as well."""
    return [int(p) for p in (screen.get("port"), screen.get("tlsPort"), screen.get("websocket")) if p and int(p) > 0 and (running or screen.get("autoport") != "yes" or p == screen.get("websocket"))]


def automatic(root, ports):
    """Every display that wants one of these ports gets free ones from libvirt at each start instead. The others keep theirs."""
    for g in root.findall("devices/graphics"):
        if {*fixed_ports(g)} & {*ports}:
            if g.get("websocket") and int(g.get("websocket")) > 0:
                g.set("websocket", "-1")
            g.attrib.pop("tlsPort", None)
            g.set("port", "-1")
            g.set("autoport", "yes")
    return root


def set_vnc(root, port=0):
    """Give a VM a VNC screen on this port, or without one on a free port that libvirt chooses at each start. SPICE gives up its own port, which it could take from another VM's VNC."""
    devs = root.find("devices")
    vnc = next((g for g in devs.findall("graphics") if g.get("type") == "vnc"), None)
    if vnc is None:
        vnc = ET.Element("graphics", type="vnc", listen="127.0.0.1")
        first = devs.find("graphics")
        devs.insert(list(devs).index(first) if first is not None else len(devs), vnc)
    vnc.set("port", str(port or -1))
    vnc.set("autoport", "no" if port else "yes")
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
