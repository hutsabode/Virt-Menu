"""Backups of whole VMs: a copy of a VM's disks and of everything that it needs to start, in a folder of the person's choice, and the way back.

A snapshot lives inside the disk that it protects, so it is gone together with that disk. A backup is a copy somewhere else. It is made of ordinary files that also work
without virtual-virtman: each disk is a qcow2 image, and vm.xml is the VM's definition.

How a disk is read: its image belongs to the system, and while the VM runs it changes all the time. So QEMU itself hands out the disk as it was at one moment (libvirt calls that a
backup in pull mode), and qemu-img, which runs as the person, stores it. That is why no password is needed, a drive that only the person may use works, and the VM goes on running.
For a VM that is off, a second, paused QEMU without a system opens the disks, only to read. So there is one way for both.

All of it runs in a program of its own (virtmenu-backup), so that closing the window ends nothing, and so that a timer can start it. The window only reads the files that this program
writes in STATE. No GTK here."""
import contextlib
import datetime
import fcntl
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid as uuids
import xml.etree.ElementTree as ET

import libvirt

from . import core, debug, own_files
from .core import HostError, _try
from .debug import log

STATE = os.path.join(os.path.dirname(core.DELETED), "backup")
SETTINGS = os.path.join(os.path.dirname(core.CONFIG), "backup.json")
NOTE = "virtmenu-backup.json"                   # the file in a backup's folder that says what it is. A folder without it is never touched
PREFIX = core.OWN_HELPERS.rstrip("-")                   # the beginning of the names of the paused helper, of the storage pools and of the exports, so that leftovers can be told apart
UNFINISHED = ".unfinished"                      # the end of a folder's name while it is being filled
TPM = "/var/lib/libvirt/swtpm"                  # where the system's libvirt keeps what the VMs' TPMs remember, in a folder for each VM
TIMER = "virtmenu-backup.timer"
PERIODS = [(0, "Never"), (1, "Every day"), (7, "Every week"), (30, "Every 30 days")]
USUAL = dict(folder="", mount="", folders=[], verify=True, vms={})
# quiet: no reminder until the person asks for one. Many VMs are only for trying things out and quickly made again, and advice about each of them would hide the advice that matters.
# An automatic backup that failed is always said, because the person counts on it.
USUAL_VM = dict(days=0, hour=20, keep=3, skip=[], quiet=True)


class Stopped(HostError):
    """The person stopped it."""


class WentOff(HostError):
    """The VM was switched off or on in the middle, so the way of reading its disks is gone."""


# -- settings and what happened -----------------------------------------------

_read = own_files.read_json


def _write(path, what):
    """Several backups and the window can write at once, in one program or in several, so each has a name of its own for the new file."""
    own_files.write_json(path, what, folder_mode=0o700, aside=f".{os.getpid()}.{threading.get_ident()}.tmp")


def settings():
    return {**USUAL, "folders": [], "vms": {}, **_read(SETTINGS, {})}


def of_vm(uuid, s=None):
    """What was chosen for one VM."""
    return {**USUAL_VM, **((s or settings())["vms"].get(uuid) or {})}


def keep_settings(**new):
    _write(SETTINGS, {**settings(), **new})


def keep_vm(uuid, **new):
    s = settings()
    keep_settings(vms={**s["vms"], uuid: {**(s["vms"].get(uuid) or {}), **new}})


def history():
    """{uuid: dict(ok=when the last good backup began, tried=…, error=what went wrong since, told=…)}"""
    return _read(os.path.join(STATE, "history.json"), {})


def remember(uuid, **new):
    h = history()
    h[uuid] = {**h.get(uuid, {}), **new}
    _write(os.path.join(STATE, "history.json"), h)


def running():
    """What is being done now: dict(pid, uuid, name, job, step, percent, live, at), or {}. A note that a crash left behind doesn't count."""
    now = _read(os.path.join(STATE, "now.json"), {})
    return now if now and ours(now.get("pid")) else {}


def ours(pid):
    """Whether this process is there and is this program. Numbers of processes come round again."""
    try:
        with open(f"/proc/{int(pid)}/cmdline", "rb") as f:
            return b"virtmenu-backup" in f.read()
    except (OSError, TypeError, ValueError):
        return False


# -- the folder ---------------------------------------------------------------

def mount_of(path):
    """Where the drive with this folder is mounted."""
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path


def folder_trouble(folder, mount=""):
    """Why nothing can be stored there now, or "". mount: where its drive was mounted when the person chose it. A drive that is not plugged in can leave its empty folder behind, and
    the backups would fill this computer's own disk without anybody noticing."""
    if not folder:
        return "No folder for backups is chosen yet."
    if not os.path.isdir(folder):
        return f"The folder {folder} is not there. Is its drive plugged in and switched on?"
    if mount and mount_of(folder) != mount:
        return f"The drive with the folder {folder} is not connected now."
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"You may not write into {folder}. Choose a folder that belongs to you."
    return ""


def kind_of_drive(folder):
    """The file system of a folder, such as ext4 or vfat."""
    try:
        return core.tool(["stat", "-f", "-c", "%T", folder], timeout=10).strip()
    except HostError:
        return ""


def drives_of(path):
    """The names of the real drives below a folder, such as {"nvme0n1"}, also through encryption, LVM and RAID. Empty for a network folder."""
    try:
        dev = os.stat(path).st_dev
        source = core.tool(["findmnt", "-n", "-o", "SOURCE", "-T", path], timeout=10).strip().split("[")[0]
        at = os.path.realpath(source) if source.startswith("/dev/") else f"/dev/block/{os.major(dev)}:{os.minor(dev)}"
        out = core.tool(["lsblk", "-n", "-s", "-r", "-o", "NAME,TYPE", at], timeout=10)
    except (OSError, HostError):
        return set()
    return {line.split()[0] for line in out.splitlines() if line.split()[1:] == ["disk"]}


def folder_notes(folder, images=("/var/lib/libvirt/images",)):
    """What the person should know about this folder. Nothing here forbids it."""
    out = []
    if drives_of(folder) & set().union(*(drives_of(i) for i in images)):
        out.append("This folder is on the same drive as the VMs. A backup there helps when a VM is damaged, but if the drive fails, both are gone. Another drive is safer.")
    if kind_of_drive(folder) in ("msdos", "vfat"):
        out.append("This drive is formatted with FAT, which can't hold files over 4 GiB, so a backup of most VMs will fail there. exFAT, NTFS and ext4 can.")
    return out


# -- what there is -------------------------------------------------------------

def safe(name):
    """A VM's name as the name of a folder that every file system takes."""
    return re.sub(r"[^\w.+ &(),'-]", "_", name).strip(". ") or "VM"


def found(folders=None):
    """All backups in the folders that were ever chosen, the newest first: the note of each, with "dir" for its folder and "size" in bytes. Only reads."""
    out, seen = [], set()
    s = settings()
    for folder in folders if folders is not None else {s["folder"], *s["folders"]} - {""}:
        for vm in _try_list(folder):
            for one in _try_list(os.path.join(folder, vm)):
                d = os.path.join(folder, vm, one)
                if one.endswith(UNFINISHED) or os.path.realpath(d) in seen:
                    continue
                note = _read(os.path.join(d, NOTE), {})
                if note.get("uuid") and isinstance(note.get("at"), (int, float)):
                    seen.add(os.path.realpath(d))
                    out.append({**note, "dir": d, "size": sum(_size(e) for e in _try_list(d, True))})
    return sorted(out, key=lambda b: -b["at"])


def _try_list(folder, whole=False):
    try:
        return [os.path.join(folder, n) if whole else n for n in sorted(os.listdir(folder))]
    except OSError:                             # its drive is not there, or it is a file
        return []


def _size(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return 0


def remove(folder):
    """Delete one backup. Only the files that a backup consists of, so that nothing else goes that somebody has put there."""
    note = _read(os.path.join(folder, NOTE), {})
    if not note.get("uuid"):
        raise HostError(f"{folder} is not a backup.")
    os.unlink(os.path.join(folder, NOTE))       # first, so that half a backup never counts as one
    _clear(folder, note)


def sweep(folder):
    """Clear away what a backup had copied when its program was killed or the power failed. Only call it when no backup runs. Only files with the names that a backup uses are deleted."""
    for vm in _try_list(folder):
        for one in _try_list(os.path.join(folder, vm)):
            if one.endswith(UNFINISHED):
                part = os.path.join(folder, vm, one)
                log.info("Backup: %s was never finished, so it goes", part)
                _clear(part, {"disks": [{"file": f} for f in _try_list(part) if f == NOTE or re.fullmatch(r"[a-z]+\d*\.qcow2", f)]})


def _clear(folder, note):
    for name in {"vm.xml", "nvram.fd", "tpm.state", *(d["file"] for d in note.get("disks", ()))}:
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(folder, os.path.basename(name)))
    for d in (folder, os.path.dirname(folder)):
        with contextlib.suppress(OSError):
            os.rmdir(d)                         # stays when something else is in it


# -- the automatic ones ---------------------------------------------------------

def slot(now, hour):
    """The last time that this hour began, up to now."""
    at = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    return at if at <= now else at - datetime.timedelta(days=1)


def due(uuid, now, s=None, h=None):
    """Whether an automatic backup of this VM is to be made now. now: a datetime. One that was missed, because the computer was off or the drive wasn't there, is made as soon as it can be."""
    v, last = of_vm(uuid, s), (h if h is not None else history()).get(uuid, {}).get("ok")
    if not v["days"]:
        return False
    if not last:
        return True
    return (slot(now, v["hour"]).date() - slot(datetime.datetime.fromtimestamp(last), v["hour"]).date()).days >= v["days"]


def surplus(uuid, keep, backups):
    """The automatic backups of a VM that are more than the person wants to keep, all but the newest ones. Those that the person made by hand are never among them."""
    return [b for b in sorted(backups, key=lambda b: -b["at"]) if b["uuid"] == uuid and b.get("auto")][max(keep, 1):]


def set_timer():
    """Turn the timer on when a VM has automatic backups, and off when none has. It belongs to the person and not to the system, so it needs no password, and runs while they are signed in."""
    on = any(of_vm(u)["days"] for u in settings()["vms"])
    core.tool(["systemctl", "--user", *(["enable", "--now"] if on else ["disable", "--now"]), TIMER], timeout=30)


def state_of(uuid, now=None):
    """(level, sentence) about how well a VM is protected, for the advice: "none", "old", "failed" or "good"."""
    h, v = history().get(uuid, {}), of_vm(uuid)
    now = now or time.time()
    if h.get("error") and v["days"]:
        return "failed", f"Its last automatic backup did not work: {h['error']}"
    if not h.get("ok"):
        return "none", "It has no backup. If its disk is damaged or deleted, everything in the VM is gone."
    days = int((now - h["ok"]) // 86400)
    if days > max(30, 2 * v["days"]):
        return "old", f"Its last backup is {days} days old."
    return "good", f"Its last backup is from {when(h['ok'])}."


def when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


# -- the program that does it ---------------------------------------------------

class Work:
    """One job, from its beginning to its end: what it says about itself, how it is stopped, and what it has to put right afterwards."""

    def __init__(self, uuid, name, job):
        self.now = dict(pid=os.getpid(), uuid=uuid, name=name, job=job, step="Waiting for another backup to finish", percent=0, live=False, at=time.time())
        self.child, self.stop, self.said = None, False, 0

    def __enter__(self):
        """One at a time, because two would only make each other slow. The next one waits here."""
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        signal.signal(signal.SIGTERM, self.end)
        signal.signal(signal.SIGINT, self.end)
        self.lock = open(os.path.join(STATE, "lock"), "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.waits = os.path.join(STATE, f"waits-{os.getpid()}.json")
            _write(self.waits, self.now)
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX)
            finally:
                os.unlink(self.waits)
        self.say("Beginning", force=True)
        return self

    def __exit__(self, *_):
        with contextlib.suppress(OSError):
            os.unlink(os.path.join(STATE, "now.json"))
        self.lock.close()

    def end(self, *_):
        """The person stopped it, or the computer shuts down."""
        self.stop = True
        if self.child:
            with contextlib.suppress(OSError):
                self.child.terminate()
        raise Stopped("It was stopped.")

    def say(self, step=None, percent=0.0, force=False, **more):
        """Tell the window how far it is. Not more than twice a second."""
        new = step is not None and step != self.now["step"]
        self.now.update(more, percent=round(percent, 1), **({"step": step} if step else {}))
        if force or new or time.monotonic() - self.said > 0.5:
            self.said = time.monotonic()
            _write(os.path.join(STATE, "now.json"), self.now)

    def image_tool(self, step, *args):
        """Run qemu-img, pass its progress on, and return its exit code and what it said. It goes to the back of every queue for the processor and the drives, so that work and games come first."""
        self.say(step, 0, force=True)
        cmd = ["nice", "-n", "15", *(["ionice", "-c", "3"] if shutil.which("ionice") else []), "qemu-img", args[0], "-p", *args[1:]]
        log.info("Backup: %s", " ".join(cmd))
        self.child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        said = []
        reader = threading.Thread(target=lambda: said.append(self.child.stderr.read()))
        reader.start()                          # apart, or a long error would fill its pipe and stop both
        rest = b""
        try:
            while some := self.child.stdout.read1(4096):
                rest = (rest + some)[-200:]
                if hits := re.findall(rb"\((\d+\.\d+)/100%\)", rest):
                    self.say(percent=float(hits[-1]))
            code = self.child.wait()
        except BaseException:
            self.child.kill()
            self.child.wait()
            raise
        finally:
            reader.join()
            self.child = None
        return code, said[0].decode(errors="replace").strip()


def waiting():
    """The jobs that wait for the one that runs."""
    out = [_read(p, {}) for p in _try_list(STATE, True) if os.path.basename(p).startswith("waits-")]
    return [w for w in out if w and ours(w.get("pid"))]


@contextlib.contextmanager
def pool(conn, folder, build=False):
    """A storage pool of libvirt for a folder, for as long as it is needed. libvirt can read and write there with the rights of the system. build: make the folder when it is missing.
    libvirt refuses a second pool for a folder, so one that is there already is used."""
    folder = folder.rstrip("/")
    for p in conn.listAllStoragePools(libvirt.VIR_CONNECT_LIST_STORAGE_POOLS_ACTIVE):
        if (ET.fromstring(p.XMLDesc(0)).findtext("target/path") or "").rstrip("/") == folder:
            p.refresh()
            yield p
            return
    root = ET.Element("pool", type="dir")
    ET.SubElement(root, "name").text = f"{PREFIX}-{uuids.uuid4().hex[:8]}"
    ET.SubElement(ET.SubElement(root, "target"), "path").text = folder
    p = conn.storagePoolCreateXML(ET.tostring(root, encoding="unicode"), libvirt.VIR_STORAGE_POOL_CREATE_WITH_BUILD if build else 0)
    try:
        yield p
    finally:
        _try(p.destroy)


def fetch(conn, path, to):
    """Copy a small file that belongs to the system, such as the memory of a VM's firmware. False when there is none."""
    try:
        with pool(conn, os.path.dirname(path)) as p:
            vol = p.storageVolLookupByName(os.path.basename(path))
            stream = conn.newStream(0)
            vol.download(stream, 0, 0, 0)
            with open(to, "wb", opener=lambda n, f: os.open(n, f, 0o600)) as f:
                while some := stream.recv(1 << 18):
                    f.write(some)
            stream.finish()
        return True
    except libvirt.libvirtError as e:
        log.info("Backup: %s can't be read: %s", path, e)
        return False


def put(conn, source, path, build=False):
    """The way back for such a file. One that is there is written over, and keeps its owner."""
    with open(source, "rb") as f:
        data = f.read()
    with pool(conn, os.path.dirname(path), build) as p:
        vol, owner = _try(lambda: p.storageVolLookupByName(os.path.basename(path))), None
        if vol is not None and vol.info()[1] != len(data):
            # A TPM's file changes its size with what it remembers, and libvirt refuses a size below the room that the file takes on the drive, which is counted in whole blocks. So even
            # a larger one can fail. The file is made anew instead, for the same owner. bring_back() has a copy of the old one.
            owner = ET.fromstring(vol.XMLDesc(0)).find("target/permissions")
            vol.delete(0)
            vol = None
        if vol is None:
            root = ET.Element("volume")
            ET.SubElement(root, "name").text = os.path.basename(path)
            ET.SubElement(root, "capacity").text = str(len(data))
            target = ET.SubElement(root, "target")
            ET.SubElement(target, "format", type="raw")
            rights = ET.SubElement(target, "permissions")
            ET.SubElement(rights, "mode").text = "0600"
            for tag in ("owner", "group"):
                if owner is not None and owner.findtext(tag):
                    ET.SubElement(rights, tag).text = owner.findtext(tag)
            vol = p.createXML(ET.tostring(root, encoding="unicode"), 0)
        stream = conn.newStream(0)
        vol.upload(stream, 0, len(data), 0)
        for i in range(0, len(data), 1 << 18):
            stream.send(data[i:i + (1 << 18)])
        stream.finish()


def tpm_file(root):
    """Where the TPM of a VM keeps what it remembers, or "". BitLocker's key and Windows' PIN depend on it."""
    if root.find("devices/tpm/backend[@type='emulator']") is None:
        return ""
    return f"{TPM}/{root.findtext('uuid')}/tpm2/tpm2-00.permall"


def disks_of(root):
    """The VM's own disks: [(target, <disk>)]. Without CD drives and floppies, whose discs are not part of the VM, and without disks that it can only read."""
    out = []
    for d in root.findall("devices/disk"):
        if d.get("device", "disk") in ("disk", "lun") and d.find("readonly") is None and d.find("source") is not None and d.find("target") is not None:
            out.append((d.find("target").get("dev"), d))
    return out


def place_of(disk):
    """Where a disk is, in one line for people."""
    s = disk.find("source")
    return s.get("file") or s.get("dev") or "/".join(filter(None, (s.get("pool"), s.get("volume")))) or f"{s.get('protocol', '')} {s.get('name', '')}".strip()


def real_drive(disk):
    """Whether it is a whole drive or partition of this computer instead of an image file."""
    return disk.get("type") == "block"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def reader_xml(disks):
    """The definition of the paused helper that opens the disks of a VM that is off. It has no system, no network and no screen, and never runs one instruction."""
    root = ET.fromstring(f"<domain type='qemu'><name>{PREFIX}-{uuids.uuid4().hex[:8]}</name><memory unit='MiB'>64</memory><vcpu>1</vcpu><os><type arch='x86_64' machine='q35'>hvm</type></os>"
                         "<devices><controller type='usb' model='none'/><memballoon model='none'/></devices></domain>")
    names = {}
    for n, (target, d) in enumerate(disks):
        new = ET.SubElement(root.find("devices"), "disk", type=d.get("type", "file"), device="disk")
        driver, source = d.find("driver"), ET.fromstring(ET.tostring(d.find("source")))
        ET.SubElement(new, "driver", name="qemu", type=driver.get("type", "raw") if driver is not None else "raw")
        source.attrib.pop("startupPolicy", None)
        source.attrib.pop("index", None)
        new.append(source)
        names[f"vd{chr(97 + n)}"] = target
        ET.SubElement(new, "target", dev=f"vd{chr(97 + n)}", bus="virtio")
        ET.SubElement(new, "readonly")          # so QEMU can't change the disks, whatever happens
    return ET.tostring(root, encoding="unicode"), names


@contextlib.contextmanager
def opened(work, conn, dom, disks):
    """Hand out the disks as they are at this moment, as long as the block runs: {target: address for qemu-img}. The VM goes on meanwhile. What it changes is set aside in a scratch
    file beside its disk, which goes away at the end."""
    live, helper = bool(dom.isActive()), None
    names = {t: t for t, _d in disks}
    if not live:
        text, back = reader_xml(disks)
        helper = conn.createXML(text, libvirt.VIR_DOMAIN_START_PAUSED | libvirt.VIR_DOMAIN_START_AUTODESTROY)       # it also ends when this program dies
        names = {t: n for n, t in back.items()}
    work.say(live=live, force=True)
    source, port = helper or dom, free_port()
    root = ET.Element("domainbackup", mode="pull")
    # Only this computer reaches the address. Like the VMs' VNC, it is open to the other people who are signed in here, as long as the backup runs, and it can only be read.
    ET.SubElement(root, "server", transport="tcp", name="127.0.0.1", port=str(port))
    listed = ET.SubElement(root, "disks")
    every = {d.find("target").get("dev") for d in ET.fromstring(source.XMLDesc(0)).findall("devices/disk")}
    exports = {t: f"{PREFIX}-{uuids.uuid4().hex}" for t in names}
    for t, n in names.items():
        ET.SubElement(listed, "disk", name=n, backup="yes", type="file", exportname=exports[t])
    for n in every - set(names.values()):
        ET.SubElement(listed, "disk", name=n, backup="no")
    begun = False
    try:
        # The guest agent lets the system write everything down and hold still for this moment. Without it, the copy is like after a power cut, which today's file systems survive.
        work.now["calm"] = not live
        if live and _try(lambda: dom.fsFreeze()) is not None:
            work.now["calm"] = True
        try:
            source.backupBegin(ET.tostring(root, encoding="unicode"), None, 0)
            begun = True
        finally:
            if live and work.now["calm"]:
                for _again in range(3):         # a system that stays frozen would hang
                    if _try(lambda: dom.fsThaw()) is not None:
                        break
        yield {t: f"nbd://127.0.0.1:{port}/{x}" for t, x in exports.items()}
    finally:
        if begun:
            _try(source.abortJob)
        if helper is not None:
            _try(helper.destroy)


def tidy(conn):
    """End what a backup left behind whose program was killed. In a VM that runs, its scratch file would grow for ever. Only call it when no backup runs."""
    for d in conn.listAllDomains(libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE):
        if d.name().startswith(PREFIX):
            _try(d.destroy)
        elif PREFIX in (_try(lambda d=d: d.backupGetXMLDesc(0)) or ""):
            log.info("Backup: ending one that was left behind in %s", d.name())
            _try(d.abortJob)


def make(uri, uuid, auto=False):
    """Back up one VM. Returns the new backup's folder."""
    s = settings()
    conn = libvirt.open(uri)
    dom = conn.lookupByUUIDString(uuid)
    flags = libvirt.VIR_DOMAIN_XML_SECURE | (libvirt.VIR_DOMAIN_XML_INACTIVE if dom.isPersistent() else 0)
    title = lambda: ET.fromstring(dom.XMLDesc(flags)).findtext("title") or dom.name()
    with Work(uuid, title(), "backup") as work:
        remember(uuid, tried=time.time())
        try:
            for last in (False, True):
                try:
                    out = _make(work, conn, dom, flags, s, auto)
                    break
                except WentOff:
                    if last:
                        raise
                    log.info("Backup: %s was switched on or off meanwhile, once more from the beginning", work.now["name"])
        except Stopped:
            raise
        except Exception as e:
            remember(uuid, error=str(e))
            raise
        remember(uuid, ok=work.now["began"], error="", told="")
        for old in surplus(uuid, of_vm(uuid, s)["keep"], found([s["folder"]])) if auto else ():
            log.info("Backup: %s is older than those to keep, so it goes", old["dir"])
            with contextlib.suppress(OSError):
                remove(old["dir"])
        return out


def _number(dom):
    """libvirt's number for this run of the VM, or -1 while it is off."""
    return dom.ID() if dom.isActive() else -1


def switched(dom, number):
    """Whether the VM was switched on or off since it had this number. QEMU is gone a moment before libvirt says so, hence the patience."""
    for _again in range(10):
        if _number(dom) != number:
            return True
        time.sleep(0.5)
    return False


def _make(work, conn, dom, flags, s, auto):
    if trouble := folder_trouble(s["folder"], s["mount"]):
        raise HostError(trouble)
    tidy(conn)
    uuid, chosen = dom.UUIDString(), of_vm(dom.UUIDString(), s)
    text = dom.XMLDesc(flags)
    root = ET.fromstring(text)
    current = dict(disks_of(ET.fromstring(dom.XMLDesc(0)))) if dom.isActive() else dict(disks_of(root))
    mine = disks_of(root)
    disks = [(t, current[t]) for t, _d in mine if t in current and t not in chosen["skip"]]
    if not disks:
        raise HostError("This VM has no disk that can be copied. A drive that it has through its own controller can't be read from here.")
    left = [dict(target=t, place=place_of(d), why="not ticked" if t in chosen["skip"] else "new, and only there from the VM's next start") for t, d in mine if t not in dict(disks)]
    began, number = time.time(), _number(dom)
    work.now["began"] = began
    sweep(s["folder"])
    first = os.path.join(s["folder"], safe(work.now["name"]), time.strftime("%Y-%m-%d %H.%M", time.localtime(began)))
    folder = next(f for f in (first, *(f"{first} ({n})" for n in range(2, 10000))) if not os.path.exists(f))
    part = folder + UNFINISHED
    note = dict(uuid=uuid, uri=conn.getURI(), name=work.now["name"], real=dom.name(), at=began, auto=auto, live=bool(dom.isActive()), left=left, disks=[], version=1)
    for t, d in disks:
        note["disks"].append(dict(target=t, file=f"{t}.qcow2", place=place_of(d), format=(d.find("driver").get("type") if d.find("driver") is not None else None) or "raw", drive=real_drive(d)))
    os.makedirs(part, mode=0o700)
    done = False
    try:
        with open(os.path.join(part, "vm.xml"), "w", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)) as f:
            f.write(text)                       # it can hold the password of a screen
        nvram = root.findtext("os/nvram") or (root.find("os/nvram/source").get("file") if root.find("os/nvram/source") is not None else "")
        try:
            with opened(work, conn, dom, disks) as at:
                note["calm"] = work.now["calm"]
                # right after the moment that the disks are from, so that all of it fits together
                note["nvram"] = bool(nvram and fetch(conn, nvram, os.path.join(part, "nvram.fd")))
                tpm = tpm_file(root)
                note["tpm"] = bool(tpm and fetch(conn, tpm, os.path.join(part, "tpm.state")))
                for n, d in enumerate(note["disks"], 1):
                    which, to = f"disk {n} of {len(disks)}" if len(disks) > 1 else "the disk", os.path.join(part, d["file"])
                    # -f raw: what comes out of QEMU is the contents. If qemu-img were to guess, a VM could write the beginning of an image file on its disk, and qemu-img would follow what that says.
                    code, said = work.image_tool(f"Copying {which}", "convert", "-f", "raw", "-O", "qcow2", "-c", "-o", "compression_type=zstd", "-W", "-m", "8", at[d["target"]], to)
                    if not code and s["verify"]:
                        code, said = work.image_tool(f"Comparing {which} with the VM", "compare", "-f", "raw", "-F", "qcow2", at[d["target"]], to)
                    if code:
                        if switched(dom, number):
                            raise WentOff("The VM was switched on or off during the backup.")
                        raise HostError(why(said, s["folder"]))
        except libvirt.libvirtError as e:
            if switched(dom, number):
                raise WentOff("The VM was switched on or off during the backup.") from e
            raise HostError(f"libvirt could not hand out the VM's disks: {e}") from e
        note["checked"], note["took"] = bool(s["verify"]), round(time.time() - began)
        work.say("Writing everything to the drive", 100, force=True)
        with open(os.path.join(part, NOTE), "w", encoding="utf-8") as f:
            json.dump(note, f, indent=1)
        for p in _try_list(part, True):         # a drive that is pulled out right afterwards must have all of it
            fd = os.open(p, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        os.rename(part, folder)
        done = True
    finally:
        if not done:
            _clear(part, {"disks": [*note["disks"], {"file": NOTE}]})
    return folder


def why(said, folder):
    """The reason in words, where qemu-img's own don't help."""
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return f"The drive with the backups went away in the middle: {said}"
    if "No space left" in said or free < 1 << 24:
        return "The drive with the backups is full. Delete older backups, or choose another drive."
    if "File too large" in said:
        return "The drive with the backups can't hold files this large. It is probably formatted with FAT."
    return said or "The copy differs from the VM's disk, so it was thrown away."


# -- the way back ---------------------------------------------------------------

def fresh_name(conn, name):
    """A name that no VM has yet."""
    taken = {d.name() for d in conn.listAllDomains()}
    return next(n for n in (name, *(f"{name}-{i}" for i in range(2, 10000))) if n not in taken)


def set_source(disk, path, form):
    """Let a disk of a definition use this image file."""
    for tag in ("source", "backingStore", "mirror", "encryption", "auth"):
        for e in disk.findall(tag):
            disk.remove(e)
    disk.set("type", "file")
    disk.set("device", "disk")
    driver = disk.find("driver")
    if driver is None:
        driver = ET.Element("driver", name="qemu")
        disk.insert(0, driver)
    driver.set("type", form)
    disk.insert(list(disk).index(driver) + 1, ET.Element("source", file=path))


def restored_xml(text, note, paths, beside=None, hardware=True):
    """The definition of the VM that comes back. paths: {target: (image file, format)}. beside: (name, uuid, nvram) for a VM of its own beside the first one, or None for the VM itself."""
    root = ET.fromstring(text)
    devices = root.find("devices")
    root.attrib.pop("id", None)
    for t, d in disks_of(root):
        if t in paths:
            set_source(d, *paths[t])
        elif beside:                            # it was left out of the backup, and two VMs must not write to one disk
            devices.remove(d)
    for d in devices.findall("disk"):
        source = d.find("source")
        path = source.get("file") if source is not None else None
        if d.get("device") in ("cdrom", "floppy") and path and os.access(os.path.dirname(path), os.X_OK) and not os.path.exists(path):
            d.remove(source)                    # a disc that is gone by now would keep the VM from starting
    if not hardware:
        for h in devices.findall("hostdev"):
            devices.remove(h)
    if beside:
        name, uuid, nvram = beside
        root.find("name").text, root.find("uuid").text = name, uuid
        if root.find("title") is not None:
            root.find("title").text = f"{note['name']} ({when(note['at'])})"
        for i in devices.findall("interface"):  # two VMs with one address would take the network from each other
            for mac in i.findall("mac"):
                i.remove(mac)
        for g in devices.findall("graphics"):   # and with one port, only one of them could start
            if g.get("autoport") != "yes":
                g.set("autoport", "yes")
                g.attrib.pop("port", None)
        for e in root.findall("os/nvram"):
            for child in list(e):
                e.remove(child)
            e.text = nvram or None
    return root


def bring_back(folder, beside=False, hardware=True, drop=False):
    """Make a VM from a backup. Returns (its uuid, notes for the person).

    beside: a new VM next to the one that is there. Otherwise the VM itself becomes what it was then, or comes back when it was deleted. In both cases the disks are new files, and what
    the VM has now is only let go when everything else is done, so a failure on the way changes nothing. drop: delete the disks that the VM has now, at the very end."""
    note = _read(os.path.join(folder, NOTE), {})
    if not note.get("uuid"):
        raise HostError(f"{folder} is not a complete backup.")
    h = core.Host(note.get("uri") or "qemu:///system")
    conn = h.open()
    with Work(note["uuid"], note["name"], "restore") as work:
        there = _try(lambda: conn.lookupByUUIDString(note["uuid"]))
        if there is not None and there.isActive() and not beside:
            raise HostError("Shut the VM down first. Its disks can't be exchanged while it runs.")
        with open(os.path.join(folder, "vm.xml"), encoding="utf-8") as f:
            text = f.read()
        missing = [d["file"] for d in note["disks"] if not os.path.exists(os.path.join(folder, d["file"]))]
        if missing:
            raise HostError(f"The backup lacks {', '.join(missing)}.")
        stamp, paths, made, notes = time.strftime("%Y%m%d-%H%M%S"), {}, [], []
        real = fresh_name(conn, f"{safe(note['real'])}-restored") if beside else there.name() if there is not None else fresh_name(conn, note["real"])
        home = conn.storagePoolLookupByName(h.pool_for_new_disks().name())
        try:
            for n, d in enumerate(note["disks"], 1):
                form = d["format"] if d["format"] in ("raw", "qcow2") else "qcow2"
                name = f"{safe(real).replace(' ', '_')}-{d['target']}-{stamp}-{uuids.uuid4().hex[:4]}.{'img' if form == 'raw' else 'qcow2'}"
                # beside the disk that it replaces, if that is a file in a folder that is still there, otherwise where new disks go
                spot = os.path.dirname(d["place"]) if not d["drive"] and d["place"].startswith("/") and os.path.isdir(os.path.dirname(d["place"])) else ""
                step = f"Copying disk {n} of {len(note['disks'])} back" if len(note["disks"]) > 1 else "Copying the disk back"
                with pool(conn, spot) if spot else contextlib.nullcontext(home) as to:
                    vol = _copy_back(work, note.get("uri"), conn, os.path.join(folder, d["file"]), to, name, form, step)
                    made.append(vol.path())
                    paths[d["target"]] = (vol.path(), form)
                if d["drive"]:
                    notes.append(f"Its disk {d['target']} was the drive {d['place']}. It is an image file now, and the drive itself was not touched.")
            work.say("Putting the VM together", 100, force=True)
            uuid = str(uuids.uuid4()) if beside else note["uuid"]
            old = ET.fromstring(text)
            nvram = old.findtext("os/nvram") or ""
            if beside and nvram:
                nvram = os.path.join(os.path.dirname(nvram), f"{safe(real).replace(' ', '_')}_VARS{os.path.splitext(nvram)[1] or '.fd'}")
            root = restored_xml(text, note, paths, (real, uuid, nvram) if beside else None, hardware)
            root.find("name").text = real
            was = h.xml(uuid) if there is not None and not beside else None
            old_disks = {x["path"]: x["keep"] for x in h.storage(uuid)} if was is not None else {}
            if was is not None:                 # what it is now can be had again by hand: its definition, its firmware's memory and its TPM
                keep = os.path.join(STATE, "before", f"{safe(real)}-{stamp}")
                os.makedirs(keep, mode=0o700)
                core.keep_definition(there)
                for path, name in ((was.findtext("os/nvram"), "nvram.fd"), (tpm_file(was), "tpm.state")):
                    if path:
                        fetch(conn, path, os.path.join(keep, name))
                if there.hasManagedSaveImage(0):
                    there.managedSaveRemove(0)  # the memory of a system that sleeps on the old disks would destroy the new ones
                snapshots = there.listAllSnapshots()
                if snapshots:                   # they are inside the old disks, and libvirt would look for them in the new ones
                    notes.append(f"Its {len(snapshots)} snapshot{'s' * (len(snapshots) > 1)} belonged to the disks that it had until now, so the list of them is empty.")
                    for x in snapshots:
                        x.delete(libvirt.VIR_DOMAIN_SNAPSHOT_DELETE_METADATA_ONLY)
            h.define(root)
        except BaseException:
            for path in made:                   # nothing uses these copies yet
                _try(lambda path=path: h._delete_file(path))
            raise
        # The VM has its old disks again by now. If one of these fails, that has to be said, but it must not look as if nothing had come back
        for there_is, file, path, what in ((note.get("nvram"), "nvram.fd", nvram, "The memory of its firmware could not be put back, so it may forget the order of its start: {}"),
                                           (note.get("tpm"), "tpm.state", tpm_file(root), "What its TPM remembers could not be put back, so Windows may ask for the BitLocker recovery key or a new PIN: {}")):
            if there_is and path:
                try:
                    put(conn, os.path.join(folder, file), path, build=file == "tpm.state")
                except (libvirt.libvirtError, OSError) as e:
                    log.warning("Backup: %s was not put back to %s: %s", file, path, e)
                    notes.append(what.format(e))
        if was is not None:
            replaced = {d.find("source").get("file") for t, d in disks_of(was) if t in paths} - {None}
            for path in sorted(replaced):
                stays = old_disks.get(path, "it could not be looked at")       # such as "win10 uses it"
                if drop and not stays:
                    try:
                        h._delete_file(path)
                        continue
                    except libvirt.libvirtError as e:
                        stays = str(e)
                notes.append(f"The disk that it had until now is still there: {path}" + (f" ({stays})" if drop else ""))
        remember(uuid, **({} if beside else dict(restored=time.time())))
        return uuid, notes


def image_info(source):
    """What qemu-img says about an image of a backup. One that points to another file is refused: what opens it has the rights of the system, and it could bring any file of this computer into a VM."""
    info = json.loads(core.tool(["qemu-img", "info", "-U", "-f", "qcow2", "--output=json", source]))
    if info.get("backing-filename") or (info.get("format-specific") or {}).get("data", {}).get("data-file"):
        raise HostError(f"{source} is not an image that virtual-virtman made.")
    return info


def _copy_back(work, uri, conn, source, to, name, form, step):
    """Copy an image from the backup into a storage pool and unpack it on the way. libvirt runs qemu-img for this with the rights of the system. How far it is shows in how much room the new file takes."""
    work.say(step, 0, force=True)
    info = image_info(source)
    root = ET.Element("volume")
    ET.SubElement(root, "name").text = name
    ET.SubElement(root, "capacity").text = str(info["virtual-size"])
    ET.SubElement(root, "allocation").text = "0"
    ET.SubElement(ET.SubElement(root, "target"), "format", type=form)
    text = ET.tostring(root, encoding="unicode")
    # How much there is to unpack: what the image holds, without its empty parts
    held = sum(x["length"] for x in json.loads(core.tool(["qemu-img", "map", "-U", "--output=json", source])) if x["data"]) or 1
    path, over = os.path.join(ET.fromstring(to.XMLDesc(0)).findtext("target/path") or "", name), threading.Event()

    def watch():
        while not over.wait(1):
            with contextlib.suppress(OSError):
                work.say(percent=min(99.0, os.stat(path).st_blocks * 512 * 100 / held))
    threading.Thread(target=watch, daemon=True).start()
    try:
        with pool(conn, os.path.dirname(source)) as there:
            vol = _try(lambda: there.storageVolLookupByName(os.path.basename(source)))
            if vol is not None:
                return to.createXMLFrom(text, vol, 0)
    except libvirt.libvirtError as e:
        if e.get_error_code() not in (libvirt.VIR_ERR_NO_STORAGE_VOL, libvirt.VIR_ERR_OPERATION_FAILED, libvirt.VIR_ERR_SYSTEM_ERROR) or _try(lambda: to.storageVolLookupByName(name)) is not None:
            raise
        log.info("Backup: the system can't read %s: %s", source, e)
    finally:
        over.set()
    # A drive that only the person can read, such as a network folder opened in Files: this program reads it and hands it over, and libvirt unpacks it afterwards.
    packed = ET.fromstring(text)
    packed.find("name").text = name + ".packed"
    packed.find("target/format").set("type", "raw")
    packed.find("capacity").text = str(size := os.path.getsize(source))
    vol = to.createXML(ET.tostring(packed, encoding="unicode"), 0)
    try:
        stream, sent = conn.newStream(0), 0
        vol.upload(stream, 0, size, 0)
        with open(source, "rb") as f:
            while some := f.read(1 << 18):
                stream.send(some)
                sent += len(some)
                work.say(percent=sent * 50 / size)
        stream.finish()
        to.refresh()
        return to.createXMLFrom(text, to.storageVolLookupByName(name + ".packed"), 0)
    finally:
        _try(lambda: vol.delete(0))


# -- the command line -------------------------------------------------------------

def notify(title, text):
    """A message of the desktop, for a backup that failed while nobody looked."""
    if shutil.which("gdbus"):
        with contextlib.suppress(HostError):
            core.tool(["gdbus", "call", "--session", "--dest=org.freedesktop.Notifications", "--object-path=/org/freedesktop/Notifications", "--method=org.freedesktop.Notifications.Notify",
                       "--", "virtual-virtman", "uint32 0", "virtmenu", json.dumps(title), json.dumps(text), "@as []", "@a{sv} {}", "int32 -1"], timeout=10)


def run_due(uri="qemu:///system"):
    """What the timer starts every hour: back up the VMs whose time has come. One that fails doesn't keep the others from theirs, and is tried again an hour later."""
    s, bad = settings(), 0
    for uuid in s["vms"]:
        if not due(uuid, datetime.datetime.now(), s):
            continue
        name = "A VM"
        try:
            conn = libvirt.open(uri)
            dom = _try(lambda conn=conn, uuid=uuid: conn.lookupByUUIDString(uuid))
            if dom is None:                     # deleted. Its backups stay, and so does what was chosen for it, in case it comes back
                continue
            name = ET.fromstring(dom.XMLDesc(0)).findtext("title") or dom.name()
            make(uri, uuid, auto=True)
        except Stopped:
            raise
        except Exception as e:
            log.warning("Automatic backup of %s failed: %s", name, e)
            bad += 1
            today = time.strftime("%Y-%m-%d")
            if history().get(uuid, {}).get("told") != today:        # once a day is enough
                remember(uuid, told=today, error=str(e))
                notify(f"No backup of {name}", str(e))
    return bad


def start(*args):
    """Begin a job in a program of its own. It gets its own session, so that it goes on when the window closes. Returns the process."""
    exe = "/usr/bin/virtmenu-backup"
    here = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "virtmenu-backup")        # started from the source
    cmd = [sys.executable, here if os.path.exists(here) else exe, *args]
    keep_awake = ["systemd-inhibit", "--what=sleep", "--who=virtual-virtman", "--why=A backup is running"]
    if shutil.which("systemd-inhibit") and os.path.isdir("/run/systemd/system"):
        cmd = keep_awake + cmd
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)


def stop(uuid=None):
    """Stop the job that runs, or the one for this VM, also one that only waits. What it has copied so far is thrown away."""
    for w in [running(), *waiting()]:
        if w and (uuid is None or w["uuid"] == uuid):
            os.kill(w["pid"], signal.SIGTERM)


def main(argv):
    """virtmenu-backup run URI UUID | due | list | restore FOLDER [beside] [bare] [drop]. The last line is JSON for the window: what came out of it, or {"error": …}."""
    cmd, args = (argv[0] if argv else "help"), argv[1:]
    debug.start("backup")                       # a log of its own, because the window may write in its one at the same time
    try:
        if cmd == "run" and len(args) == 2:
            print(json.dumps(dict(dir=make(*args))))
        elif cmd == "due":
            return 1 if run_due() else 0
        elif cmd == "list":
            for b in found():
                print(f"{when(b['at'])}  {core.human(b['size']):>10}  {b['name']}  {b['dir']}")
        elif cmd == "restore" and args and set(args[1:]) <= {"beside", "bare", "drop"}:
            uuid, notes = bring_back(args[0], "beside" in args, "bare" not in args, "drop" in args)
            print(json.dumps(dict(uuid=uuid, notes=notes)))
        else:
            print(main.__doc__)
            return 0 if cmd in ("help", "-h", "--help") else 2
    except Stopped:
        print(json.dumps(dict(stopped=True)))
        return 3
    except (HostError, libvirt.libvirtError, OSError) as e:
        log.warning("Backup, %s: %s", cmd, e)
        print(json.dumps(dict(error=str(e))))
        return 1
    return 0
