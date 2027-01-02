"""One mouse and keyboard for this computer and its VMs: what is chosen, where the pointer is, and what goes over the wire.

The pointer leaves Ubuntu at an edge of the screen and comes out on the monitor of the VM that sits on that side. share_agent.py
runs in the background and does this, also without virtual-virtman's window. helper/share.c in the VM is the other end. The computer
alone keeps track of where the pointer is, so a VM that hangs or cheats can never keep it.
"""
import copy
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import threading
import time
import xml.etree.ElementTree as ET

from gi.repository import GLib

from . import gpu, own_files, share_options
from .debug import log

PORT = 48055                                    # within the range that gpu.link_firewall opens. The same for all VMs
HELLO = b"VMSHARE1"
HEAD = struct.Struct("<IiiI")                   # kind, a, b, and how many bytes follow
BEAT, TO, BY, BUTTON, WHEEL, KEY, ENTER, LEAVE, TEXT, SCREEN = range(1, 11)
MOST_TEXT = 1 << 20
SIDES = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}      # and where in the grid that is: right, down
HERE, ACROSS, UP_DOWN = (0, 0), 3, 2             # this computer, and how far the grid goes from it each way at first. It grows with what is in it
OTHERS_PORT, PLAIN = 24800, "other:plain:"      # Deskflow's usual port, and what those without encryption are known by
EMPTY = "empty:"                                # in front of a square that waits for its VM or computer. The rest of its id is random
FARTHEST = 50                                   # so that a damaged file cannot make it endless
NEW = "New computer"                            # what an empty square is called
OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}
NEEDED = {"linux": (2, 1, 0), "windows": (2, 1, 0)}
AGENT = "/usr/lib/virtmenu/virtmenu-share"
SILENT = 3.0                                    # seconds without a sign of life, until a VM counts as hung


# ------------------------------------------------ what is chosen

def config_dir():
    return own_files.config_dir()


def config_path():
    return os.path.join(config_dir(), "virtmenu", "share.json")


def status_path():
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or config_dir(), "virtmenu-share.json")


def still_path():
    """Where a window says that it is about to change the monitors, see Still."""
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or config_dir(), "virtmenu-still.json")


def full_path():
    """Where virtual-virtman's window says which monitor it fills, see full_screen.py."""
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or config_dir(), "virtmenu-full-screen.json")


def autostart_path():
    return os.path.join(config_dir(), "autostart", "virtmenu-share.desktop")


def read(path):
    """A settings file as a dictionary. A missing or damaged one counts as empty, because the program must start all the same."""
    return own_files.read_json(path, {})


def write(path, text):
    own_files.write_text(path, text)


def load():
    """{"off": the person turned all sharing off, "text": share copied text, "asked": counts up when the person wants to be asked again, "vms": {uuid: {"name", "spot", "address"}},
    "others": let Deskflow and Barrier in, "port": where they call, "unasked": the person does not want Ubuntu's question,
    "empty": {"empty:...": {"name", "spot", "for"}}}.
    Those with Deskflow or Barrier can have two things more: "mac", the network card they call from, and "vm", the VM on this computer that has this card.
    Computers with Deskflow or Barrier are among the VMs, with "other:" in front of what they are known by, and no address. "other:plain:" is one that the person let in without encryption.
    A spot is where it is in the grid, seen from this computer: [right, down]. Up to 1.10.0 there was a "side" instead.
    The empty ones are squares that the person put into the grid and did not set up yet. "for" is the VM that was chosen for one, or "". They are kept
    apart from the VMs, so that the program in the background never takes one for a screen.
    "out" are the VMs that the person took out of the grid. All others with our helper get a square by themselves.
    "options" and "own" are Deskflow's settings for all screens and for each one, see share_options.py. "freed" counts up when the person locks the
    mouse to this computer on the page, or lets it out."""
    data = read(config_path())
    vms, good = data.get("vms"), {}
    for u, v in vms.items() if isinstance(vms, dict) else ():
        if not isinstance(v, dict) or not (v.get("address") == "" if u.startswith("other:") else re.fullmatch(r"10\.213\.7[79]\.\d{1,3}", str(v.get("address")))):
            continue
        spot = v.get("spot") if "spot" in v else SIDES.get(v.get("side"))
        if in_grid(spot):
            good[u] = {"name": str(v.get("name") or "?"), "address": v["address"], "spot": free_spot(good, spot)}
            if u.startswith("other:"):
                good[u].update({k: v[k] for k in ("mac", "vm") if isinstance(v.get(k), str) and v[k]})
    tell_apart(good)
    out, kept, empty = data.get("out"), data.get("empty"), {}
    for i, v in kept.items() if isinstance(kept, dict) else ():
        if i.startswith(EMPTY) and isinstance(v, dict) and in_grid(v.get("spot")):
            empty[i] = {"name": str(v.get("name") or NEW), "spot": free_spot(good | empty, v["spot"]), "for": str(v.get("for") or "")}
    own, chosen = data.get("own"), data.get("options")
    own = {u: share_options.checked_screen(v) for u, v in own.items() if isinstance(v, dict) and (u in good or u == share_options.HERE)} if isinstance(own, dict) else {}
    return {"off": data.get("off") is True, "options": share_options.checked_all(chosen if isinstance(chosen, dict) else {}), "own": own, "freed": int(data.get("freed") or 0),
            "text": data.get("text") is not False, "asked": int(data.get("asked") or 0), "others": data.get("others") is True, "unasked": data.get("unasked") is True,
            "port": port if type(port := data.get("port")) is int and 1024 <= port <= 65535 else OTHERS_PORT, "vms": good, "empty": empty,
            "out": sorted({u for u in out if isinstance(u, str) and u not in good}) if isinstance(out, list) else []}


def own_name(key):
    """The name that the computer behind this id gave itself, which may not be the one in the grid."""
    return key.removeprefix(PLAIN).removeprefix("other:").partition(":")[2].partition("@")[0]


def tell_apart(vms):
    """Give every screen a name of its own. Every Windows can call itself the same, so a second "win11" becomes "win11 (2)". Our own VMs come first
    and keep their names, because the person knows them by those. A number that is not needed any more goes, but only from a name that the computer
    gave itself: somebody may well call a computer "Office (2)"."""
    used = set()
    for u, v in vms.items():
        if u.startswith("other:") and re.fullmatch(re.escape(own_name(u)) + r" \(\d+\)", v["name"]):
            v["name"] = own_name(u)
    for _u, v in sorted(vms.items(), key=lambda i: i[0].startswith("other:")):
        name, n = v["name"], 2
        while v["name"] in used:
            v["name"], n = f"{name} ({n})", n + 1
        used.add(v["name"])


def doubles(vms, here):
    """The squares that lead to a screen that is in the grid already: a VM with our helper that runs Deskflow or Barrier as well. The helper is the
    better way, so the pointer passes over the other square. here: the ids that are connected now. Without the helper, the other way has to do."""
    return {u for u, v in vms.items() if u in here and v.get("vm") in here}


def wanted(config):
    """Whether the program in the background has something to do. The switch for all sharing comes first: with it off the program ends and does not come
    back at the next sign-in, while the grid and every VM's place in it stay in the settings."""
    return not config["off"] and (config["others"] or any(not u.startswith("other:") for u in config["vms"]))


def turn(on, version):
    """Turn all sharing on or off. Off, the program in the background ends, and with it everything that the desktop does for it: no edge is watched any more, and
    no port is open. version: see keep_running()."""
    config = load()
    config["off"] = not on
    save(config)
    keep_running(version)


def save(config):
    write(config_path(), json.dumps(config, indent=1) + "\n")


def place(config, uuid, name, address, spot=None):
    """Add a VM or computer, or say more about it. It keeps its spot in the grid. A new one gets the empty square that was chosen for it, or the
    first free spot next to what is there."""
    before, empty = config["vms"].get(uuid), config.get("empty", {})
    for i in [i for i, v in empty.items() if v["for"] == uuid]:
        taken = empty.pop(i)["spot"]            # also when it has a spot already, or the square would stay behind for ever
        spot = spot or (None if before else taken)
    # The number of a VM that was deleted goes to the next new VM. An entry that the old one left behind would then catch the new VM's helper, and
    # the new VM's own square would wait for ever.
    for old in [u for u, v in config["vms"].items() if address and u != uuid and v["address"] == address]:
        del config["vms"][old]
    config["out"] = [u for u in config.get("out", ()) if u != uuid]
    config["vms"][uuid] = {"name": name, "address": address, "spot": spot or (before["spot"] if before else free_spot(config["vms"] | empty))}


def remove(config, uuid):
    """Take a screen out of the grid. A VM is remembered, or it would come back by itself as soon as its helper answers."""
    if config["vms"].pop(uuid, None) and not uuid.startswith("other:"):
        config["out"] = [*config["out"], uuid]


def welcome(uuid):
    """The person puts the helper into this VM, so they want it in the grid, also when they took it out before."""
    config = load()
    if uuid in config["out"]:
        config["out"].remove(uuid)
        save(config)


def add_empty(config, spot):
    """Put a square into the grid that waits for a VM or computer. Returns its id."""
    i = EMPTY + secrets.token_hex(4)
    config["empty"][i] = {"name": NEW, "spot": free_spot(config["vms"] | config["empty"], spot), "for": ""}
    return i


def titled(names, everything=False):
    """Call everything in the grid that belongs to a VM by the VM's title: the VM itself, its Deskflow or Barrier, and the square that waits for it.
    names: {uuid: title}. The title is only for the eye. What tells them apart is the uuid, so two VMs may have the same title, and get numbers.
    everything: these are all VMs that there are. Then the square of a VM that is not among them goes, because that VM was deleted."""
    config = load()
    before = copy.deepcopy(config)
    if everything:
        for u in [u for u in config["vms"] if not u.startswith("other:") and u not in names]:
            del config["vms"][u]
        for v in config["vms"].values():
            if v.get("vm") and v["vm"] not in names:
                del v["vm"]
        config["out"] = [u for u in config["out"] if u in names]
    call(config, names)
    if config != before:
        save(config)


def call(config, names):
    """The same for settings that are being changed already."""
    for kind, of in (("vms", "vm"), ("empty", "for")):
        for u, v in config.get(kind, {}).items():
            v["name"] = names.get(v.get(of) or u, v["name"])
    tell_apart(config["vms"])


def renamed(uuid, name):
    """A VM is called something else now. The grid shows it, if the VM is in there."""
    titled({uuid: name})


# ------------------------------------------------ the grid

def in_grid(spot):
    return isinstance(spot, (list, tuple)) and len(spot) == 2 and all(type(n) is int for n in spot) and \
        max(abs(n) for n in spot) <= FARTHEST and tuple(spot) != HERE


def free_spot(vms, wish=None):
    """The wish if it is free, else a spot beside this computer, else one that the pointer can reach over the others."""
    used = {tuple(v["spot"]) for v in vms.values()}
    beside = [(1, 0), (-1, 0), (0, -1), (0, 1)]
    others = ((side * n, y) for y in (0, -1, 1) for n in range(1, FARTHEST + 1) for side in (1, -1))        # first the row of this computer
    return list(next((s for s in [wish and tuple(wish), *beside, *others] if s and s != HERE and s not in used), (1, 0)))


def neighbour(spots, spot, side):
    """What the pointer meets when it leaves this spot on one side: the next one in the row or column, over any gap.
    spots: {spot: what is there}, this computer included. None when there is nothing."""
    (x, y), (right, down) = spot, SIDES[side]
    ahead = [((a - x) * right + (b - y) * down, there) for (a, b), there in spots.items() if (a == x if down else b == y)]
    return min((s for s in ahead if s[0] > 0), key=lambda s: s[0], default=(0, None))[1]


def out_of_reach(vms):
    """The VMs and computers that the pointer cannot get to from here, in no way."""
    spots = {HERE: HERE, **{tuple(v["spot"]): u for u, v in vms.items()}}
    reached, new = set(), [HERE]
    while new:
        spot = new.pop()
        for side in SIDES:
            u = neighbour(spots, spot, side)
            if u and u != HERE and u not in reached:
                reached.add(u)
                new.append(tuple(vms[u]["spot"]))
    return [u for u in vms if u not in reached]


def address_in(xml):
    """The VM's address on the private network, from its definition, or ""."""
    for nic in ET.fromstring(xml).findall("devices/interface"):
        mac = nic.find("mac")
        address = (mac.get("address") or "").lower() if mac is not None else ""
        if m := gpu.LINK_CARD.fullmatch(address):
            return gpu.LINK_WAYS[address[12:14]] + str(int(m[1], 16))
    return ""


# ------------------------------------------------ the program in the background

def running():
    """What the background program last said, or {} when it does not run."""
    status = read(status_path())
    try:
        with open(f"/proc/{int(status['pid'])}/cmdline", "rb") as f:
            return status if b"virtmenu-share" in f.read() else {}
    except (KeyError, TypeError, ValueError, OSError):
        return {}


class Still:
    """No edge is watched for the mouse while this holds: with share.STILL: ... around everything that changes this computer's monitors. Why, is in share_input.Capture.pause().

    The program in the background watches them, so it is asked with a file and says in its status when it has done so. Several threads can hold it at the same time. The edges come back when
    the last one is done, or by themselves after a while, in case we end in between."""
    WAIT, LONGEST = 1.0, 20                     # seconds: for the answer, and until the edges come back without a word

    def __init__(self):
        self.lock, self.holders, self.number = threading.Lock(), 0, 0

    def __enter__(self):
        with self.lock:
            self.holders += 1
            now = running()
            if now.get("still") is None:        # it doesn't run, or it is one from before 1.105 that can't do it
                return self
            self.number = max(self.number + 1, int(time.monotonic() * 1000))
            write(still_path(), json.dumps({"number": self.number, "until": time.monotonic() + self.LONGEST}))
            end = time.monotonic() + self.WAIT
            while running().get("still") != self.number:
                if time.monotonic() > end:
                    log.warning("Sharing the mouse: the program in the background doesn't take the edges away. The monitors change all the same")
                    break
                time.sleep(0.005)
        return self

    def __exit__(self, *_):
        with self.lock:
            self.holders -= 1
            if not self.holders and self.number:
                write(still_path(), json.dumps({"number": 0, "until": 0}))


STILL = Still()


def held_still():
    """The number of the Still that counts now, or 0."""
    said = read(still_path())
    try:
        return int(said["number"]) if said["until"] > time.monotonic() else 0
    except (KeyError, TypeError, ValueError):
        return 0


def filled():
    """The monitors that virtual-virtman's window fills: {(width, height, x, y)}. Nothing when that virtual-virtman is gone, also if it was killed and could not
    clean up, or the edges would stay closed for ever."""
    said = read(full_path())
    try:
        with open(f"/proc/{int(said['pid'])}/cmdline", "rb") as f:
            return {tuple(int(n) for n in m) for m in said["monitors"]} if b"virtmenu" in f.read() else set()
    except (KeyError, TypeError, ValueError, OSError):
        return set()


def arranged():
    """Whether what fills the monitors are the arranged screens of several VMs, see wall_windows.py. The mouse then belongs to all of the desk."""
    return bool(filled()) and read(full_path()).get("arranged") is True


def kept():
    """The places on the desk that the VM in full screen takes the mouse to by itself, as {(x, y, width, height)}. None when nothing may be reached, because what fills the
    monitors didn't say it."""
    said = read(full_path()).get("keeps")
    try:
        return None if said is None else {tuple(int(n) for n in a) for a in said}
    except (TypeError, ValueError):
        return None


def say(status):
    write(status_path(), json.dumps(status) + "\n")


def take_out(uuid, version):
    """Take one screen out of the grid for good. The settings are read now, because they can have changed while a question was open.
    version: this virtual-virtman's, see keep_running()."""
    config = load()
    remove(config, uuid)
    save(config)
    keep_running(version)                       # the program in the background ends when nothing is left to share with


def keep_running(version=""):
    """Have the background program run now and after every sign-in while a VM is chosen, and not otherwise."""
    needed, now = wanted(load()), running()
    if needed:
        write(autostart_path(), "[Desktop Entry]\nType=Application\nName=virtual-virtman: mouse and keyboard for VMs\nIcon=virtmenu\n"
                                 f"Exec={AGENT}\nTryExec={AGENT}\nNoDisplay=true\n")
    elif os.path.exists(autostart_path()):
        os.unlink(autostart_path())
    if now and (not needed or (version and now.get("version") != version)):     # after an update, the new one takes over
        os.kill(now["pid"], 15)
        now = {}
    if needed and not now:
        subprocess.Popen([AGENT], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ------------------------------------------------ where the pointer is

def edge(zones, side):
    """The parts of Ubuntu's screens on one outer side: [(x1, y1, x2, y2)], and the range (from, to) along that side.
    zones: [(width, height, x, y)]. A part that touches another screen is no way out."""
    across = side in ("left", "right")
    parts = []
    for w, h, x, y in zones:
        line = {"left": x, "right": x + w, "top": y, "bottom": y + h}[side]
        a, b = (y, y + h) if across else (x, x + w)
        for w2, h2, x2, y2 in zones:
            facing = {"left": x2 + w2, "right": x2, "top": y2 + h2, "bottom": y2}[side]
            a2, b2 = (y2, y2 + h2) if across else (x2, x2 + w2)
            if facing == line and a2 < b and b2 > a:
                break
        else:
            parts.append((line, a, line, b - 1) if across else (a, line, b - 1, line))
    if not parts:
        return [], (0, 1)
    n = 1 if across else 0
    return parts, (min(p[n] for p in parts), max(p[n + 2] for p in parts) + 1)


def on_a_screen(part, zones):
    """Whether this piece of an edge lies on the edge of one of the screens, from its beginning to its end. zones: as for edge().

    This must be asked about every piece before GNOME gets it. Mutter 50 and 51 refuse one that touches no screen, but without a reason, and then read that reason
    (handle_add_barrier in meta-input-capture-session.c). That ends the whole desktop with every program on it."""
    a, b, x, y = part
    return any((a == x and a in (left, left + w) and top <= b < y <= top + h) or (b == y and b in (top, top + h) and left <= a < x <= left + w) for w, h, left, top in zones)


CORNER = 90                                     # pixels of the desktop: GNOME's top bar and the title bar of a window below it


def still_open(parts, full, corners=0):
    """The parts of an edge where the pointer may leave this computer. full: the monitors that virtual-virtman's window fills. While there is one, no part
    of any monitor is open. Closing only the edges of the filled one is not enough: nothing stops the pointer between two monitors, so one that is
    thrown at the bar on top of the VM flies on over the monitor above, to that one's outer edge. Mouse and keyboard were gone then, and F11 with them.
    corners: how much of each end stays closed as well, or (at the beginning, at the end) when the person chose that. The buttons of a large window are there, and the desktop's own menus. Whoever reaches for
    them pushes the pointer against the edge, and would lose mouse and keyboard to the next computer without wanting to."""
    if full:
        return []
    chosen, out = isinstance(corners, tuple), []
    for a, b, x, y in parts:
        # On a very small monitor our own corners give way, so that two thirds of the edge stay open. Those that the person chose only leave a gap
        most = (x - a + y - b) // (2 if chosen else 6)
        first, last = (min(c, most) for c in (corners if chosen else (corners, corners)))
        out.append((a, b + first, x, y - last) if a == x else (a + first, b, x - last, y))
    return out


def without(parts, holes):
    """The parts of an edge, less what lies within the holes. Both as edge() has them, on the same side of this computer's screens."""
    out = []
    for a, b, x, y in parts:
        upright = a == x
        left = [(b, y) if upright else (a, x)]
        for hole in holes:
            if (hole[0] if upright else hole[1]) == (a if upright else b) and (hole[0] == hole[2]) == upright:       # on the same line
                first, last = (hole[1], hole[3]) if upright else (hole[0], hole[2])
                left = [q for p in left for q in ((p[0], min(p[1], first - 1)), (max(p[0], last + 1), p[1])) if q[1] > q[0]]
        out += [(a, p, x, q) if upright else (p, b, q, y) for p, q in left]
    return out


class Pointer:
    """The pointer on the screens of a VM. Positions are in its pixels."""

    def __init__(self, side, size, along):
        """It comes in at one side, that far along it (0 to 1)."""
        self.w, self.h = size
        self.x, self.y = {"right": (self.w - 1, along * self.h), "left": (0, along * self.h),
                          "bottom": (along * self.w, self.h - 1), "top": (along * self.w, 0)}[side]
        self._keep_in()

    def _keep_in(self):
        self.x, self.y = min(max(self.x, 0), self.w - 1), min(max(self.y, 0), self.h - 1)

    def move(self, dx, dy):
        """Returns the sides that it was pushed against, the hardest push first, each with how far along it (0 to 1)."""
        x, y = self.x + dx, self.y + dy
        push = {"left": -x, "right": x - (self.w - 1), "top": -y, "bottom": y - (self.h - 1)}
        self.x, self.y = x, y
        self._keep_in()
        return [(side, self.along(side)) for side in sorted(push, key=push.get, reverse=True) if push[side] > 0]

    def from_edge(self, side):
        """How many pixels it is away from this side."""
        return {"left": self.x, "right": self.w - 1 - self.x, "top": self.y, "bottom": self.h - 1 - self.y}[side]

    def along(self, side):
        return self.y / self.h if side in ("left", "right") else self.x / self.w

    def place(self):
        """For the VM: 0 to 65535 across all of its screens, in the middle of a pixel."""
        return int((int(self.x) + 0.5) * 65536 / self.w), int((int(self.y) + 0.5) * 65536 / self.h)


def packed(kind, a=0, b=0, data=b""):
    return HEAD.pack(kind, a, b, len(data)) + data


def key_message(code, down, scancodes):
    """Both numbers of a key: Linux VMs use the first, Windows the PC scancode."""
    scan, extended = scancodes.get(code, (code, 0) if code <= 88 else (0, 0))
    return packed(KEY, code, int(bool(down)) | scan << 8 | extended << 16)


class Line:
    """A connection that never waits. Below it, _take() reads self.read and raises ValueError for nonsense, and gone(why) hears the end."""
    left = float("-inf")                        # when the mouse was in it last
    most = MOST_TEXT                            # how much copied text it takes, in bytes
    uuid = None

    def __init__(self, sock):
        """sock: the connection. It never blocks, since all connections share one loop. Small messages are sent at once instead of being collected,
        or the mouse would lag."""
        self.sock, self.size, self.heard = sock, None, time.monotonic()
        self.read, self.plain, self.unsent, self.writing = bytearray(), bytearray(), bytearray(), 0
        sock.setblocking(False)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.reading = GLib.io_add_watch(sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, self._in)

    def alive(self):
        return self.size is not None and time.monotonic() - self.heard < SILENT

    def send(self, data):
        """Send now what the connection takes, and the rest as soon as it can. A side that takes nothing any more is dropped before its messages
        fill the memory."""
        if self.sock is None:
            return
        self.unsent += data
        if len(self.unsent) > 3 * max(self.most, MOST_TEXT):
            self.close("it takes nothing any more")
        elif not self.writing and self._out():
            self.writing = GLib.io_add_watch(self.sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.OUT, self._more)

    def _out(self):
        """Returns whether something is left."""
        try:
            while self.unsent:
                del self.unsent[:self.sock.send(self.unsent)]
        except BlockingIOError:
            pass
        except OSError as e:
            self.close(str(e))
        return bool(self.sock and self.unsent)

    def _more(self, _fd, _condition):
        if self.sock and self._out():
            return True
        self.writing = 0
        return False

    def _in(self, _fd, _condition):
        """Something arrived, or the other side is gone. The answer tells GLib whether to go on watching."""
        try:
            data = self.sock.recv(1 << 16)
        except BlockingIOError:
            return True
        except OSError:
            data = b""
        if not data:
            self.reading = 0
            self.close("the other side closed it")
            return False
        self.read += data
        try:
            self._take()
        except ValueError as e:
            self.reading = 0
            self.close(str(e))
            return False
        return self.sock is not None

    def close(self, why):
        """End the connection and tell gone() why. A second call does nothing, because several places may notice the same end."""
        if self.sock is None:
            return
        for source in (self.reading, self.writing):
            if source:
                GLib.source_remove(source)
        self.reading = self.writing = 0
        self.sock.close()
        self.sock = None
        self.gone(why)
