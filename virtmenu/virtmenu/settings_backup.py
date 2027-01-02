"""One backup of all settings, and one restore that brings them back, also after an uninstall and on a computer that was installed anew.

Every file stays where it is. The backup is one file with a copy of each: the person's own files, the passwords in the keyring, the definitions of the VMs, networks and
storage pools as libvirt gives them, and what only root can read (settings_root.py). places() is the list of where everything is. The page and the command line show it.

A restore never guesses: look() compares the backup with this computer, piece by piece, and the person chooses which of the two counts. What is replaced is kept.

The disks of the VMs are not in it. They are far too large for this, and have backups of their own (backup.py). No GTK here."""
import base64
import collections
import difflib
import getpass
import gzip
import hashlib
import io
import json
import os
import pwd
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import zlib
import xml.etree.ElementTree as ET

import libvirt

from . import __version__, core, gpu, keep_secret, own_files, permission, settings_root, ssh_there
from .core import HostError, _try
from .debug import log

VERSION = 1
MAGIC = b"VIRTMENU-LOCKED-1\n"                  # the beginning of a backup with a password. One without is an ordinary .tar.gz
PIECE = 1 << 20
LARGE = 20 << 20                                # no setting is larger than this. What is, came into one of the folders some other way, and stays out
SYSTEMS = {"system": "qemu:///system", "session": "qemu:///session"}
# What belongs together and comes back together: {key: (title, [places in the backup])}. The first part of a place says which folder it is, see real().
GROUPS = {
    "settings": ("virtual-virtman's settings, connections, layout and notes", ["config/virtmenu", "config/autostart/virtmenu-share.desktop", "data/virtmenu/drafts", "data/virtmenu/builds",
                                                                         "data/virtmenu/ssh", "state/virtmenu/deleted", "state/virtmenu/backup/history.json"]),
    "ssh": ("SSH key and known computers of Connect", [f"ssh/{n}" for n in (ssh_there.KEY, ssh_there.KEY + ".pub", ssh_there.KEY + ".old", ssh_there.KEY + ".old.pub", ssh_there.CONFIG, ssh_there.KNOWN)]),
    "dosbox": ("DOSBox machines", ["data/virtmenu/dosbox"]),
    "allshot": ("All Shot's settings", ["config/allshot"])}
Item = collections.namedtuple("Item", "key what state there here note take undone", defaults=(False,))
Item.__doc__ = """One line of a restore. state: "missing", "differs" or "same". there, here: both as text, to show them. note: what to know before. take: whether the backup counts, as a proposal.
undone: a VM that lost its passthrough here, as after an uninstall. It differs, but nobody changed it on purpose, so it comes back like something that is missing."""


def real(place):
    """Where a place in the backup is on this computer."""
    top, _, rest = place.partition("/")
    folder = {"config": own_files.config_dir(), "state": own_files.state_dir(), "ssh": os.path.expanduser("~/.ssh"),
              "data": os.path.expanduser("~/.local/share")}[top]
    if place.startswith("data/virtmenu/dosbox"):        # the only one there that follows XDG_DATA_HOME, see dosbox.home()
        folder = os.environ.get("XDG_DATA_HOME") or folder
    return os.path.join(folder, rest)


IN_IT = {True: "In the backup", False: "Not in the backup", None: "Only in the backup if you choose it"}


def places():
    """[(what, where, is it in the backup, what an uninstall does)], for the page, the command line and the README. None: only when somebody wants it, see IN_IT."""
    home = os.path.expanduser("~")

    def short(p):
        return "~" + p[len(home):] if p.startswith(home + "/") else p
    yours, stay, gone = "stays", "stays, also with purge", "stays, but purge deletes it"
    return [
        ("Settings, connected computers, layout, mouse and keyboard, notes", short(real("config/virtmenu")) + "/", True, yours),
        ("DOSBox machines", short(real("data/virtmenu/dosbox")) + "/", None, yours),
        ("New VMs that are not finished", short(real("data/virtmenu/drafts")) + "/ and builds/", True, yours),
        ("Keys for Windows' terminal", short(real("data/virtmenu/ssh")) + "/", True, yours),
        ("Definitions of deleted VMs", short(real("state/virtmenu/deleted")) + "/", True, yours),
        ("The key that Connect uses", f"~/.ssh/{ssh_there.KEY}, {ssh_there.CONFIG}, {ssh_there.KNOWN}", True, yours),
        ("Saved passwords: Remote Desktop, VNC, MeshCentral", "the keyring of your desktop (Passwords and Keys)", True, yours),
        ("All Shot's settings", short(real("config/allshot")) + "/", True, yours),
        ("GPU passthrough", gpu.PLANS, True, "is undone and deleted"),
        ("Who may see this computer's own screen (Connect, VNC login)", "/etc/virtmenu/reach.json, reach-secret.json", True, "is deleted"),
        ("Other settings for hardware", "/etc/virtmenu/", True, gone),
        ("Definitions of VMs, networks and storage", "/etc/libvirt/", True, stay),
        ("Firmware and TPM memory of the VMs", f"{settings_root.NVRAM}/, {settings_root.SWTPM}/", True, stay),
        ("The account for other computers", settings_root.SHARE_HOME + "/", True, stay),
        ("The VMs' disks", "/var/lib/libvirt/images/, or where you put them", False, stay),
        ("Backups of whole VMs", "the folder that you chose under Backups", False, yours),
        ("A MeshCentral server on this computer", "/var/www/meshcentral/", False, stay),
        ("The AI's files, which can be downloaded again", short(real("data/virtmenu/ai")) + "/", False, yours),
        ("Logs", short(real("state/virtmenu")) + "/", False, yours)]


# ---------------------------------------------------------------- what is here

def files_of(key):
    """{place in the backup: path here} of all files in a group."""
    out = {}
    for place in GROUPS[key][1]:
        top = real(place)
        if os.path.isfile(top):
            out[place] = top
        for d, _dirs, names in os.walk(top):
            for n in names:
                path = os.path.join(d, n)
                if os.path.isfile(path) and not n.endswith((".tmp", ".new")):
                    out[f"{place}/{os.path.relpath(path, top)}"] = path
    return out


def _reader(path):
    """A function that opens a file. DOSBox machines can have some that are larger than the memory, so nothing here reads a whole one at once."""
    return lambda: open(path, "rb")


def _digest(opened):
    """(size, checksum) of what an open file has."""
    size, sha = 0, hashlib.sha256()
    with opened as f:
        while piece := f.read(PIECE):
            size += len(piece)
            sha.update(piece)
    return size, sha.hexdigest()


def _bytes(path):
    with open(path, "rb") as f:
        return f.read()


def plain_xml(text, *drop):
    """A definition in one way of writing, to compare two. drop: parts that differ by themselves between two computers and mean nothing."""
    root = ET.fromstring(text)
    for name in drop:
        for e in root.findall(name):
            root.remove(e)
    for e in root.iter():
        e.text, e.tail = (e.text or "").strip() or None, None
    ET.indent(root)
    return ET.tostring(root, encoding="unicode") + "\n"


KINDS = {                                       # how to list them, how to define one, and what to leave out when two are compared
    "networks": (lambda c: c.listAllNetworks(), lambda c, x: c.networkDefineXML(x), ("uuid", "mac"), "Network"),
    "pools": (lambda c: c.listAllStoragePools(), lambda c, x: c.storagePoolDefineXML(x, 0), ("uuid", "capacity", "allocation", "available"), "Storage")}


def _defined(x):
    """The definition of a network or a pool as it is saved, not as it runs now. libvirt's drivers that can't tell the two apart refuse the question."""
    return _try(lambda: x.XMLDesc(1)) or x.XMLDesc(0)


def definitions(conn):
    """Everything that libvirt has defined on one connection: {"vms": {uuid: …}, "networks": {name: …}, "pools": {name: …}}. What is only there for a moment is left out."""
    out = {"vms": {}, "networks": {}, "pools": {}}
    for d in conn.listAllDomains():
        if not d.isPersistent() or d.name().startswith(core.OWN_HELPERS):
            continue
        # The outer snapshots come first, because libvirt only takes one whose parent it knows
        shots, todo = [], list(_try(lambda d=d: d.listAllSnapshots(libvirt.VIR_DOMAIN_SNAPSHOT_LIST_ROOTS), []))
        now = _try(lambda d=d: d.snapshotCurrent().getName()) if todo else None
        while todo:
            s = todo.pop(0)
            shots.append(s.getXMLDesc(libvirt.VIR_DOMAIN_SNAPSHOT_XML_SECURE))
            todo += s.listAllChildren()
        out["vms"][d.UUIDString()] = dict(name=d.name(), xml=d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE | libvirt.VIR_DOMAIN_XML_SECURE), autostart=bool(d.autostart()), snapshots=shots, current=now)
    for kind, (every, _define, _drop, _word) in KINDS.items():
        for x in every(conn):
            if x.isPersistent() and not x.name().startswith(core.OWN_HELPERS):
                out[kind][x.name()] = dict(name=x.name(), xml=_defined(x), autostart=bool(x.autostart()))
    return out


def connections():
    """{"system": connection, "session": connection} of this computer. The second only when the person uses it, since asking for it starts a service."""
    out = {"system": libvirt.open(SYSTEMS["system"])}
    if os.path.isdir(os.path.join(own_files.config_dir(), "libvirt", "qemu")):
        got = _try(lambda: libvirt.open(SYSTEMS["session"]))
        if got is not None:
            out["session"] = got
    return out


def ask_root(*args, stdin=None):
    """Run virtmenu-gpu as root and return what it prints. The desktop asks for the password."""
    p = permission.run(*args, input=stdin, stdin=subprocess.DEVNULL if stdin is None else None, capture_output=True, text=True, check=False)
    if p.returncode in (126, 127) and not p.stdout:
        raise HostError("The password was not entered.")
    if p.returncode:
        raise HostError((p.stderr or p.stdout).strip()[-1500:] or "The administrator's part did not work.")
    return p.stdout


# ---------------------------------------------------------------- the file

def _key(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=1 << 16, r=8, p=1, maxmem=1 << 27, dklen=32)


def _cipher(key):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:
        raise HostError("The package python3-cryptography is missing, so a backup can't have a password here.") from e
    return AESGCM(key)


class Locked:
    """Encrypts what is written to it into out. In pieces, each with its number and whether it is the last, so that nothing can be cut off, swapped or changed without
    being noticed. Nothing unencrypted ever gets to the drive. close() writes the last piece, and without it the file counts as damaged."""

    def __init__(self, out, password):
        salt = secrets.token_bytes(16)
        self.out, self.box, self.n, self.held = out, _cipher(_key(password, salt)), 0, bytearray()
        out.write(MAGIC + salt)

    def write(self, data):
        self.held += data
        while len(self.held) > PIECE:           # not at exactly one piece: that could be the last, which is marked as such
            self._piece(PIECE, b"more")
        return len(data)

    def _piece(self, size, mark):
        got = self.box.encrypt(struct.pack(">IQ", 0, self.n), bytes(self.held[:size]), mark)        # the key is new for each backup, so counting is enough
        self.out.write(struct.pack(">I", len(got)) + got)
        del self.held[:size]
        self.n += 1

    def flush(self):
        """gzip asks for it. What is held back can't be written before it is known whether it is the last."""

    def close(self):
        self._piece(len(self.held), b"last")


class Unlocked:
    """Reads what Locked wrote. source stands after MAGIC. Raises HostError for a wrong password and for a damaged file, which look the same."""

    def __init__(self, source, password):
        self.source, self.box, self.n, self.have = source, _cipher(_key(password, source.read(16))), 0, b""
        self.size = source.read(4)
        if len(self.size) != 4:
            raise HostError("The backup is damaged.")

    def read(self, most=-1):
        """The next bytes, at most this many and maybe fewer, or b"" at the end."""
        from cryptography.exceptions import InvalidTag
        while not self.have and self.size:
            if len(self.size) != 4:
                raise HostError("The backup is damaged.")
            got, self.size = self.source.read(min(struct.unpack(">I", self.size)[0], PIECE + 16)), self.source.read(4)
            try:
                self.have = self.box.decrypt(struct.pack(">IQ", 0, self.n), got, b"last" if not self.size else b"more")
            except InvalidTag as e:
                raise HostError("The password is wrong." if self.n == 0 else "The backup is damaged.") from e
            self.n += 1
        if most < 0:
            most = len(self.have)
        out, self.have = self.have[:most], self.have[most:]
        return out


class Counted:
    """An open file that tells how far it is, while something else reads it."""

    def __init__(self, f, tell):
        self.f, self.tell, self.done = f, tell, 0

    def read(self, most=-1):
        got = self.f.read(most)
        self.done += len(got)
        self.tell(self.done)
        return got


def usual_name():
    return f"virtmenu-settings-{socket.gethostname()}-{time.strftime('%Y-%m-%d')}.backup"


def dosbox_size():
    """How much the DOSBox machines have, with their discs. They are only in a backup when somebody wants them there: an uninstall does not touch them, and they can be large."""
    return sum(os.path.getsize(p) for p in files_of("dosbox").values())


def make(path, password="", system=None, dosbox=False, tell=lambda text: None):
    """Write the backup to path, readable only by its owner. password: encrypts it. system: root's part, if somebody has it already. dosbox: also the DOSBox machines.
    tell: gets a line about each step and how far it is. Returns (size, what is not in it).

    Two steps wait for the person, for as long as they like: the administrator's password and a locked keyring. Their windows can be behind others, so tell says it."""
    notes = []
    if not system:
        tell("Reading what belongs to the administrator…" if os.geteuid() == 0 else "Waiting for the administrator's password. Its window can be behind the others…")
        system = ask_root("settings-out").strip()
    settings_root.Kept(base64.b64decode(system))        # it has to be readable before anybody relies on it
    try:
        tell("Reading the saved passwords. If the keyring is locked, its window can be behind the others…")
        logins = keep_secret.every()
    except OSError as e:
        logins = None
        notes.append(f"The saved passwords are not in it. {e}")
    tell("Reading the definitions of VMs, networks and storage…")
    conns = connections()
    try:
        libvirts = {k: definitions(c) for k, c in conns.items()}
    finally:
        for c in conns.values():
            c.close()
    files = {place: here for key in GROUPS if key != "dosbox" for place, here in files_of(key).items()}
    for place, here in list(files.items()):
        if os.path.getsize(here) > LARGE:
            notes.append(f"{here} is not in it, because it is no setting: it has {core.human(os.path.getsize(here))}.")
            del files[place]
    left_out = [] if dosbox or not files_of("dosbox") else ["dosbox"]          # a restore says it
    files |= files_of("dosbox") if dosbox else {}
    about = dict(version=VERSION, program=__version__, host=socket.gethostname(), user=getpass.getuser(), home=os.path.expanduser("~"), at=time.time(), libvirt=libvirts, logins=logins,
                 left_out=left_out)
    everything, before = sum(os.path.getsize(p) for p in files.values()), 0
    clean_up(os.path.dirname(os.path.abspath(path)))
    new = f"{path}.{os.getpid()}.unfinished"
    try:
        with open(new, "wb", opener=lambda p, f: os.open(p, f, 0o600)) as f:
            out = Locked(f, password) if password else f
            # Level 1: settings are small anyway, and for the discs of DOSBox machines the usual level 9 takes much longer and saves little
            with tarfile.open(fileobj=out, mode="w:gz", compresslevel=1) as tar:
                def add(name, data):
                    info = tarfile.TarInfo(name)
                    info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
                    tar.addfile(info, io.BytesIO(data))
                add("about.json", json.dumps(about, indent=1).encode())
                add("system.tar", base64.b64decode(system))
                for place, here in files.items():
                    try:
                        with open(here, "rb") as one:
                            info = tar.gettarinfo(arcname="home/" + place, fileobj=one)
                            info.type, info.linkname = tarfile.REGTYPE, ""          # one with a second name somewhere is an ordinary file here
                            info.size = os.fstat(one.fileno()).st_size
                            told = lambda n, before=before, place=place: tell(f"Copying {core.human(before + n)} of {core.human(everything)}: {os.path.basename(place)}")  # noqa: E731
                            tar.addfile(info, Counted(one, told))
                            before += info.size
                    except PermissionError as e:
                        notes.append(f"{here} is not in it: {e.strerror}")
            if password:
                out.close()
            f.flush()
            tell("Waiting for the drive…")
            os.fsync(f.fileno())
        check(new, password, tell)              # read it once from the drive: a backup that can't be opened is worse than none
        os.replace(new, path)
    except BaseException:
        if os.path.exists(new):
            os.unlink(new)
        raise
    log.info("Backup of the settings: %s, %s", path, notes)
    return os.path.getsize(path), notes


def clean_up(folder):
    """Delete unfinished backups that a program left in a folder when it was cut off, for example by a power failure. The name says which program writes it, and one that
    still runs keeps its file."""
    for name in os.listdir(folder):
        pid = re.search(r"\.(\d+)\.unfinished$", name)
        path = os.path.join(folder, name)
        if not pid or os.path.exists(f"/proc/{pid[1]}") or not os.path.isfile(path) or os.path.islink(path):
            continue
        try:
            with open(path, "rb") as f:
                ours = f.read(len(MAGIC)).startswith((MAGIC, b"\x1f\x8b"))         # one of ours, or packed by gzip
            if ours:
                os.unlink(path)
                log.info("Deleted an unfinished backup: %s", path)
        except OSError as e:
            log.info("An unfinished backup stays: %s", e)


def _opened(f, password):
    """What is in an open backup, still packed: f itself, or its decrypted content."""
    if f.read(len(MAGIC)) == MAGIC:
        return Unlocked(f, password)
    f.seek(0)
    return f


def check(path, password, tell=lambda text: None):
    """Read a whole backup and raise when a part of it is damaged. It is unpacked piece by piece and stored nowhere, so it needs no room."""
    whole = os.path.getsize(path)
    try:
        with open(path, "rb") as f, gzip.GzipFile(fileobj=_opened(f, password)) as packed:
            while packed.read(PIECE):           # gzip compares its checksum at the end
                tell(f"Checking the backup: {100 * f.tell() // whole}%")
    except (gzip.BadGzipFile, zlib.error, EOFError) as e:
        raise HostError(f"The drive did not keep the backup as it was written. Use another drive. ({e})") from e


def is_locked(path):
    with open(path, "rb") as f:
        return f.read(len(MAGIC)) == MAGIC


class Backup:
    """A backup that was opened. Nothing in it is written anywhere until bring() is asked for a part of it."""

    def __init__(self, path, password=""):
        self.path = path
        try:
            # Unpacked into a file without a name, which is gone when this program ends: there, each part can be read by itself. Not in /tmp, which is in the
            # memory on some computers, and DOSBox machines can be larger than that.
            self.tar_file = tempfile.TemporaryFile(dir="/var/tmp")
            with open(path, "rb") as source, gzip.GzipFile(fileobj=_opened(source, password)) as packed:
                shutil.copyfileobj(packed, self.tar_file, PIECE)
            self.tar_file.seek(0)
            self.tar = tarfile.open(fileobj=self.tar_file)
            self.info = {m.name: m for m in self.tar if m.isreg()}
            self.about = json.loads(self.read("about.json"))
            if self.about["version"] > VERSION:
                raise HostError("A newer virtual-virtman made this backup. Install that version first.")
            self.libvirt, self.logins, self.system = self.about["libvirt"], self.about["logins"], self.read("system.tar")
            self.kept = settings_root.Kept(self.system)
        except HostError:
            raise
        except (tarfile.TarError, gzip.BadGzipFile, zlib.error, EOFError, KeyError, ValueError, TypeError) as e:
            raise HostError(f"This is not a backup of virtual-virtman's settings, or it is damaged. ({e})") from e
        except gpu.GpuError as e:
            raise HostError(str(e)) from e

    def read(self, name):
        return self.tar.extractfile(self.info[name]).read()

    def group(self, key):
        """{place: function that opens it} of a group. Only names below the group's own places, and none that lead out of them."""
        return {n[5:]: (lambda n=n: self.tar.extractfile(self.info[n])) for n in self.info if n.startswith("home/") and ".." not in n.split("/")
                and any(n[5:] == p or n[5:].startswith(p + "/") for p in GROUPS[key][1])}


# ---------------------------------------------------------------- comparing

def _short(files):
    """A group of files as text: names, sizes, and the content of the small ones that are text."""
    out = []
    for place in sorted(files):
        size, sha = _digest(files[place]())
        out.append(f"{place}  ({size} bytes, {sha[:12]})")
        secret = place.startswith("ssh/") or "/ssh/" in place or place.endswith(".pem")
        if secret or size >= 200_000:
            continue
        with files[place]() as f:
            data = f.read()
        if b"\0" not in data:
            out += ["    " + x for x in data.decode("utf-8", "replace").splitlines()]
    return "\n".join(out) + "\n"


def _state(there, here):
    return "missing" if here is None else "same" if there == here else "differs"


def _item(key, what, there, here, note="", take=None):
    state = _state(there, here)
    return Item(key, what, state, there, here or "", note, (state != "same") if take is None else take)


def _json(what):
    return json.dumps(what, indent=1, sort_keys=True, ensure_ascii=False) if what else ""


def _vm_text(xml, plan, vm):
    """What counts of a VM, as text: its passthrough, whether it starts by itself, its snapshots, its definition."""
    names = [ET.fromstring(s).findtext("name") for s in vm.get("snapshots", [])]
    return (f"Starts with this computer: {'yes' if vm['autostart'] else 'no'}\nSnapshots: {', '.join(names) or 'none'}\n"
            f"Passthrough by virtual-virtman: {', '.join([*plan.get('devices', []), *(u['vendor'] + ':' + u['product'] for u in plan.get('usb', []))]) or 'none'}\n\n{plain_xml(xml)}")


def look(backup, conns):
    """What is in the backup, compared with this computer: [Item]. conns: see connections()."""
    out = []
    for key, (title, _places) in GROUPS.items():
        there, here = backup.group(key), {p: _reader(f) for p, f in files_of(key).items()}
        if not there:
            continue
        # What only this computer has stays in any case, so it is no difference
        same = {p: d for p, d in here.items() if p in there}
        # Leftovers of a lost folder can be here, such as the definitions of deleted VMs. When all of them are as in the backup, the rest is missing and nothing
        # differs. Calling that a difference would keep the command line from bringing back the settings themselves.
        if len(same) < len(there) and all(_digest(same[p]()) == _digest(there[p]()) for p in same):
            there, same = {p: d for p, d in there.items() if p not in same}, {}
        out.append(_item(key, title, _short(there), _short(same) if same else None))
    if backup.logins:
        try:
            here = {x["vm"]: x["password"] for x in keep_secret.every()}
            both = [{x["vm"]: x["password"] for x in backup.logins}, {x["vm"]: here[x["vm"]] for x in backup.logins if x["vm"] in here}]
            state = "missing" if not both[1] else "same" if both[0] == both[1] else "differs"
            note = ""
        except OSError as e:
            state, note = "missing", str(e)
        names = "\n".join(x["label"] for x in backup.logins) + "\n"
        out.append(Item("logins", f"Saved passwords ({len(backup.logins)})", state, names, "The passwords themselves are not shown.\n" if state == "differs" else "", note, state != "same"))
    now, then = gpu.load_plans(), backup.kept.json(gpu.PLANS, {})
    devs = _try(gpu.scan, {})
    for where, conn in conns.items():
        have, had = definitions(conn), backup.libvirt.get(where, {})
        in_session = " (user session)" if where == "session" else ""
        for kind, (_every, _define, drop, word) in KINDS.items():
            for name, x in had.get(kind, {}).items():
                here = have[kind].get(name)
                text = [plain_xml(v["xml"], *drop) + f"Starts with this computer: {'yes' if v['autostart'] else 'no'}\n" if v else None for v in (x, here)]
                out.append(_item(f"{kind}|{where}|{name}", f"{word} {name}{in_session}", *text))
        names = {v["name"]: u for u, v in have["vms"].items()}
        for uuid, v in had.get("vms", {}).items():
            here, notes, take = have["vms"].get(uuid), [], None
            plan, mine = (then.get(uuid) or {}, now.get(uuid) or {}) if where == "system" else ({}, {})
            if names.get(v["name"], uuid) != uuid:
                notes.append("Another VM has this name here. Rename that one first")
                take = False
            elif here and _try(lambda c=conn, u=uuid: c.lookupByUUIDString(u).isActive()):
                notes.append("Runs now. Shut it down first")
                take = False
            gone = [plan.get("known", {}).get(a, {}).get("name") or a for a in plan.get("devices", []) if a not in gpu.in_place(plan, devs)]
            if gone:
                notes.append(f"This computer does not have its hardware: {', '.join(gone)}. It will not start until you set up passthrough again")
            lost = [p for p, keep in core.disk_paths(ET.fromstring(v["xml"])) if p.startswith("/") and _gone(p)]
            if lost:
                notes.append(f"Its disk is not here: {', '.join(lost)}")
            text = [_vm_text(x["xml"], p, x) if x else None for x, p in ((v, plan), (here, mine))]
            item = _item(f"vms|{where}|{uuid}", f"VM {v['name']}{in_session}", *text, ". ".join(notes))
            item = item if take is None or item.state == "same" else item._replace(take=take)
            out.append(item._replace(undone=item.state == "differs" and item.take and bool(plan) and not mine))
    return out + _root_items(backup, now)


def _gone(path):
    """Whether a file is certainly not there. A folder that this account may not open says nothing."""
    try:
        os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        pass
    return False


def _root_items(backup, _now):
    """The lines for root's part. This account can't read all of it, so some can only say whether it is there."""
    from . import reach
    kept, now, out = backup.kept, settings_root.flags(), []
    words = dict(awake="Cards for VMs stay awake", inside="A card may use more pieces of memory, for VMs in a VM", wheel="The wheel's click counts on the desktop")
    names = [*settings_root.PLAIN, os.path.basename(gpu.SHARES)]
    there = "".join(f"{w}\n" for k, w in words.items() if kept.flags.get(k)) + "".join(f"{n}\n{t}\n" for n in names if (t := kept.text(f"{settings_root.OURS}/{n}").strip()) not in ("", "{}"))
    here = "".join(f"{w}\n" for k, w in words.items() if now[k]) + "".join(f"{n}\n{t}\n" for n in names if (t := gpu.read(f"{settings_root.OURS}/{n}")) not in ("", "{}"))
    if there:
        out.append(_item("extras", "Other settings for hardware", there, here or None))
    if kept.flags.get("vnc") or kept.flags.get("screen"):
        there, here = kept.json(reach.SETTINGS, {}), reach.settings()
        out.append(_item("screen", "Who may see this computer's own screen (Connect, VNC login)", _json(there), _json(here) if here else None))
    if kept.flags.get("account"):
        # Which keys it lets in, only root can read. The list of the computers says as much
        there, here = ("The account virtmenu\n" + text.strip() for text in (kept.text(settings_root.SHARE_HOME + "/computers.json"), gpu.read(settings_root.SHARE_HOME + "/computers.json")))
        out.append(_item("account", "The account through which other computers manage the VMs here", there, here if now["account"] else None, "Turns on this computer's SSH server"))
    return out


def not_coming(backup):
    """What the backup knows of and a restore leaves to the person, as sentences."""
    from . import bridge
    out = []
    if backup.logins is None:
        out.append("The saved passwords are not in this backup, because the keyring was locked.")
    out += [f"{GROUPS[k][0]} were left out of this backup." for k in backup.about.get("left_out", []) if k in GROUPS]
    if backup.kept.flags.get("bridge") and not bridge.exists():
        out.append("There was a network bridge, br0. Make it again under Networking, because it depends on this computer's network. VMs that use it do not start before that.")
    if backup.kept.flags.get("root_login"):
        out.append("Its SSH server let root in with a key. Connect asks for that again when it is needed.")
    if backup.about.get("home") != os.path.expanduser("~"):
        out.append(f"It comes from another home folder, {backup.about.get('home')}. Places of files that you chose there, such as folders of DOSBox, have to be chosen again.")
    return out


def difference(item):
    """Both versions as one text: lines with - are only on this computer, lines with + only in the backup."""
    if item.state == "missing":
        return "This is only in the backup:\n\n" + item.there
    if item.state == "same":
        return "Both are the same:\n\n" + item.there
    lines = list(difflib.unified_diff(item.here.splitlines(), item.there.splitlines(), "This computer (-)", "Backup (+)", lineterm="", n=3))
    return "\n".join(lines) + "\n" if lines else item.here or item.there


# ---------------------------------------------------------------- bringing back

def _bring_group(backup, key, aside):
    """Write a group's files. Those that they replace go to the folder aside first."""
    for place, opened in backup.group(key).items():
        path = real(place)
        if os.path.isfile(path):
            if os.path.getsize(path) == backup.info["home/" + place].size and _digest(open(path, "rb")) == _digest(opened()):
                continue
            old = os.path.join(aside, place)
            os.makedirs(os.path.dirname(old), mode=0o700, exist_ok=True)
            shutil.copy2(path, old)
        folder = os.path.dirname(path)
        os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.realpath(path)           # some people keep these elsewhere and have only a link here, which stays
        new = path + ".new"
        with opened() as data, open(new, "wb", opener=lambda p, f: os.open(p, f, 0o600)) as f:
            shutil.copyfileobj(data, f, PIECE)
            os.fchmod(f.fileno(), backup.info["home/" + place].mode & (0o600 if place.startswith("ssh/") and not place.endswith(".pub") else 0o755) | 0o600)
        os.replace(new, path)
    if key == "ssh":
        ssh_there.write_ways(ssh_there.read_ways())     # the line in the person's own file for SSH, which includes ours


def _with(xml, **values):
    """A definition with these parts from here, such as the uuid of the network that has this name already. None takes the part out."""
    root = ET.fromstring(xml)
    for name, value in values.items():
        e = root.find(name)
        if e is not None and value is None:
            root.remove(e)
        elif value is not None:
            if e is None:
                e = ET.Element(name)
                root.insert(1, e)
            e.text = value
    return ET.tostring(root, encoding="unicode")


def _bring_plain(conn, kind, x, aside):
    """A network or a storage pool. One that runs goes on as it is, and the new definition counts from its next start."""
    every, define, _drop, _word = KINDS[kind]
    old = next((o for o in every(conn) if o.name() == x["name"]), None)
    if old:
        own_files.write_text(os.path.join(aside, "libvirt", kind, x["name"].replace("/", "_") + ".xml"), _defined(old), mode=0o600, folder_mode=0o700)
    new = define(conn, _with(x["xml"], uuid=old.UUIDString()) if old else x["xml"])
    new.setAutostart(int(x["autostart"]))
    if x["autostart"] and not new.isActive():
        new.create()
    if old and new.isActive():
        return f"{x['name']} runs now, so its settings from the backup count from its next start."
    return ""


def _bring_vm(conn, uuid, v):
    """A VM's definition, its snapshots, and whether it starts by itself."""
    old = _try(lambda: conn.lookupByUUIDString(uuid))
    if old is not None:
        if old.isActive():
            raise HostError("It runs now. Shut it down first.")
        core.keep_definition(old)
    dom = conn.defineXMLFlags(v["xml"], 0)
    dom.setAutostart(int(v["autostart"]))
    have, lost = {s.getName() for s in dom.listAllSnapshots()}, 0
    for text in v.get("snapshots", []):         # only the list of them. They themselves are in the disks, which nobody touched
        name = ET.fromstring(text).findtext("name")
        if name in have:
            continue
        flags = libvirt.VIR_DOMAIN_SNAPSHOT_CREATE_REDEFINE | (libvirt.VIR_DOMAIN_SNAPSHOT_CREATE_CURRENT if name == v.get("current") else 0)
        try:
            dom.snapshotCreateXML(text, flags)
        except libvirt.libvirtError as e:
            log.warning("Snapshot %s of %s: %s", name, v["name"], e)
            lost += 1
    return f"{lost} of the snapshots of {v['name']} did not come back." if lost else ""


def root_ask(backup, keys):
    """What root is to bring back, as text for "virtmenu-gpu settings-in", or "" when nothing of that was chosen."""
    vms = [k.split("|")[2] for k in keys if k.startswith("vms|system|")]
    nvram = [n.strip() for u in vms if (n := ET.fromstring(backup.libvirt["system"]["vms"][u]["xml"]).findtext("os/nvram"))]
    parts = {k: k in keys for k in ("extras", "screen", "account")}
    return json.dumps(dict(system=base64.b64encode(backup.system).decode(), vms=vms, nvram=nvram, **parts)) if vms or any(parts.values()) else ""


def bring(backup, keys, conns):
    """Bring back what was chosen, all except root's part, which comes first and for which root_ask() has the words. keys: of the Items.
    Returns (keys that worked, what the person has to know). One that fails does not keep the others from coming back."""
    done, notes = [], []
    aside = os.path.join(own_files.state_dir(), "virtmenu", "before-restore", time.strftime("%Y-%m-%d %H.%M.%S"))
    # Networks and storage before the VMs that need them. The passwords last: a locked keyring waits for the person, and nothing else has to wait with it.
    order = {"networks": 1, "pools": 2, "vms": 3, "logins": 4}
    for key in sorted(keys, key=lambda k: order.get(k.split("|")[0], 0)):
        kind, *args = key.split("|", 2)
        try:
            if kind in GROUPS:
                _bring_group(backup, kind, aside)
            elif kind == "logins":
                keep_secret.put_back(backup.logins or [])
            elif kind in KINDS:
                notes.append(_bring_plain(conns[args[0]], kind, backup.libvirt[args[0]][kind][args[1]], aside))
            elif kind == "vms":
                notes.append(_bring_vm(conns[args[0]], args[1], backup.libvirt[args[0]]["vms"][args[1]]))
            else:
                continue                        # root's
            done.append(key)
        except (OSError, HostError, libvirt.libvirtError, ssh_there.Trouble, KeyError) as e:
            log.warning("Restore of %s: %s", key, e)
            what = backup.libvirt[args[0]][kind][args[1]]["name"] if args else GROUPS[kind][0] if kind in GROUPS else "Saved passwords"
            notes.append(f"{what} did not come back: {e}")
    if "settings" in done:
        from . import backup as whole
        _try_timer(whole)
    if os.path.isdir(aside):
        notes.append(f"The files that were replaced are in {aside}.")
    log.info("Restore from %s: %s, %s", backup.path, done, notes)
    return done, [n for n in notes if n]


def _try_timer(whole):
    """The automatic backups of VMs are a setting in a file, and a timer of the desktop that has to be turned on to match."""
    try:
        whole.set_timer()
    except (HostError, OSError) as e:
        log.warning("The timer for backups: %s", e)


# ---------------------------------------------------------------- the command line

def person(name=""):
    """Whose settings are meant when root runs the command: the account behind sudo, pkexec or su, else the only one on this computer. In a root terminal "~" and the
    keyring are root's, so without this a backup had everything except the person's own settings, keys and passwords, and did not say so. name: from --user."""
    if name:
        try:
            return pwd.getpwnam(name)
        except KeyError:
            raise HostError(f"There is no account {name} on this computer.") from None
    try:
        with open("/proc/self/loginuid", encoding="ascii") as f:
            login = f.read().strip()            # who logged in at the start. It stays the same through su, which leaves no other trace
    except OSError:
        login = ""
    people = {p.pw_uid: p for p in pwd.getpwall() if 1000 <= p.pw_uid < 60000 and not p.pw_shell.endswith(("/nologin", "/false"))}
    for uid in (os.environ.get("SUDO_UID"), os.environ.get("PKEXEC_UID"), login):
        if uid and uid.isdigit() and int(uid) in people:
            return people[int(uid)]
    if len(people) > 1:
        raise HostError(f"Whose settings? Add --user=NAME, with one of these: {', '.join(p.pw_name for p in people.values())}, or root.")
    return next(iter(people.values()), pwd.getpwuid(0))


def as_person(who, what, path, options):
    """The command for somebody else, started by root. Their part runs as them, so that it finds their files and keyring and what it writes is theirs. Root's part runs
    here, where no password is needed. The two meet in a folder in memory that only this person and root can open. Returns the exit code."""
    def run(*cmd, **kw):
        bus = f"/run/user/{who.pw_uid}/bus"     # the way to their keyring, there while they are logged in
        env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "SUDO_", "DBUS_", "PKEXEC_"))}
        env.update(HOME=who.pw_dir, USER=who.pw_name, LOGNAME=who.pw_name)
        if os.path.exists(bus):
            env.update(XDG_RUNTIME_DIR=os.path.dirname(bus), DBUS_SESSION_BUS_ADDRESS=f"unix:path={bus}")
        return subprocess.run(["runuser", "-u", who.pw_name, "--", *cmd], env=env, cwd="/", check=False, **kw).returncode
    place, need = (os.path.dirname(path), "-w") if what == "backup" else (path, "-r")
    if run("test", need, place):
        raise HostError(f"{who.pw_name} can't {'write to' if need == '-w' else 'read'} {place}. " + (
            f"Choose a folder of theirs, such as {who.pw_dir}." if need == "-w" else f"Copy it to {who.pw_dir} and give it to them with chown, or add --user=root for root's own settings."))
    tool = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "data", "virtmenu-settings")
    tool = tool if os.path.exists(tool) else "/usr/bin/virtmenu-settings"         # from the source, or installed
    with tempfile.TemporaryDirectory(dir="/run", prefix="virtmenu-settings.") as d:
        os.chown(d, who.pw_uid, who.pw_gid)
        part = os.path.join(d, "system")
        if what == "backup":
            with open(part, "w", encoding="ascii", opener=lambda p, f: os.open(p, f, 0o600)) as f:
                f.write(ask_root("settings-out"))
            os.chown(part, who.pw_uid, who.pw_gid)
            return run(tool, "backup", path, "--system", part, *options)
        code = run(tool, "restore", path, "--system-out", part, *options)
        if not code and os.path.exists(part):
            os.environ["SUDO_UID"] = str(who.pw_uid)        # passthrough that shows in a window belongs to this account, see settings_root.py
            print(ask_root("settings-in", stdin=_bytes(part).decode("ascii")).strip())
        return code


class Teller:
    """Shows the steps in a terminal. How far one is replaces the line before it, at most a few times a second. Into a file, only the steps are written."""

    def __init__(self):
        self.last, self.step = 0, ""

    def __call__(self, text):
        step, live = text.split(" ", 1)[0], sys.stderr.isatty()
        if step == self.step and (not live or time.monotonic() - self.last < .2):
            return
        wide = shutil.get_terminal_size().columns - 1
        print(("\r\033[K" if step == self.step else "\n" if self.step and live else "") + (text[:wide] if step in ("Copying", "Checking") else text), end="" if live else "\n", file=sys.stderr, flush=True)
        self.step, self.last = step, time.monotonic()

    def end(self):
        if self.step and sys.stderr.isatty():
            print(file=sys.stderr)


def main(argv):
    """virtmenu-settings where
virtmenu-settings backup FILE [--password] [--with-dosbox] [--system FILE]
virtmenu-settings restore FILE [--password] [--replace] [--dry-run] [--system-out FILE]

In a root terminal, it is about the settings of the person who opened it. --user=NAME chooses another account, also root.

where    shows where every setting is stored.
backup   writes all settings into one file. It holds keys and passwords, so --password asks for one to encrypt it with.
         The disks of VMs are never in it. DOSBox machines with their discs only are with --with-dosbox.
restore  brings back everything that is missing here. What is different here stays and is listed; with --replace, the backup counts.
         A VM whose passthrough an uninstall has undone counts as missing.
         --dry-run only lists it.
--system, --system-out: for the installer, which is root already. The first takes the output of "virtmenu-gpu settings-out",
         the second writes what "virtmenu-gpu settings-in" reads, and neither asks for the administrator's password."""
    from . import debug
    args, options = [a for a in argv if not a.startswith("--")], [a for a in argv if a.startswith("--")]
    name = next((o[7:] for o in options if o.startswith("--user=")), "")
    if len(args) > 1 and args[0] == "backup" and os.path.isdir(args[1]):
        args[1] = os.path.join(args[1], usual_name())           # a folder is meant as the place for the file
    options = [o for o in options if not o.startswith("--user=")]
    try:
        if name and os.geteuid():
            raise HostError("--user only works for root, for example with sudo.")
        # The installer brings root's part itself and has chosen the account already
        if os.geteuid() == 0 and len(args) == 2 and args[0] in ("backup", "restore") and not set(options) - {"--password", "--replace", "--dry-run", "--with-dosbox"}:
            who = person(name)
            print(f"The settings of {who.pw_name}, in {who.pw_dir}:", flush=True)
            if who.pw_uid:
                return as_person(who, args[0], os.path.abspath(args[1]), options)
        if args == ["where"]:
            for what, where, inside, after in places():
                print(f"{what}\n    {where}\n    {IN_IT[inside]}; after an uninstall: {after}")
            return 0
        extra = args.pop() if len(args) == 3 and {"--system", "--system-out"} & set(options) else ""
        if len(args) != 2 or args[0] not in ("backup", "restore") or set(options) - {"--password", "--system", "--system-out", "--replace", "--dry-run", "--with-dosbox"}:
            print(main.__doc__)
            return 2
        debug.start("settings")
        for sig in (signal.SIGHUP, signal.SIGTERM):             # a closed terminal ends it like Ctrl+C, and the unfinished file goes, too
            signal.signal(sig, signal.default_int_handler)
        # Without a terminal, the password comes as a line on the input
        ask = (lambda text: getpass.getpass(text)) if sys.stdin.isatty() else (lambda _text: sys.stdin.readline().rstrip("\n"))
        path = args[1]
        password = ask("Password of the backup: ") if "--password" in options or args[0] == "restore" and is_locked(path) else ""
        if args[0] == "backup":
            if "--password" in options and not password:
                raise HostError("The password is empty.")
            dosbox, much, steps = "--with-dosbox" in options, dosbox_size(), Teller()
            try:
                size, notes = make(path, password, _bytes(extra).decode().strip() if "--system" in options else None, dosbox, steps)
            finally:
                steps.end()
            if much and not dosbox:
                notes.append(f"Your DOSBox machines ({core.human(much)}) are not in it. An uninstall does not touch them. --with-dosbox adds them.")
            print("\n".join([*notes, f"{path}  {core.human(size)}"]))
            return 0
        backup, conns = Backup(path, password), connections()
        items = look(backup, conns)
        # take is off for what can't come back now, such as a VM that runs, whatever was asked for
        keys = [i.key for i in items if i.take and (i.state == "missing" or i.undone or "--replace" in options)]
        for i in items:
            print(f"{'+' if i.key in keys else ' '} {i.state:8} {i.what}" + (", with its passthrough" if i.undone else "") + (f"  ({i.note})" if i.note else ""))
        notes = not_coming(backup)
        if "--dry-run" not in options:
            # Root's part first: when the password is not entered, nothing at all has changed
            if text := root_ask(backup, keys):
                if "--system-out" in options:
                    with open(extra, "w", encoding="ascii", opener=lambda p, f: os.open(p, f, 0o600)) as f:
                        f.write(text)
                else:
                    print(ask_root("settings-in", stdin=text).strip())
            notes += bring(backup, keys, conns)[1]
        print("\n".join(notes))
        return 0
    except KeyboardInterrupt:
        print("\nStopped. There is no backup, and nothing is left of it." if args[0] == "backup" else "\nStopped. What was brought back until now stays.", file=sys.stderr)
        return 130
    except IndexError:                          # --system without a file
        print(main.__doc__)
        return 2
    except (HostError, gpu.GpuError, libvirt.libvirtError, OSError) as e:
        print(f"virtmenu-settings: {e}", file=sys.stderr)
        return 1
