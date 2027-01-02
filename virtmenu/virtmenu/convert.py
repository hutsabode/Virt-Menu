"""Makes a copy of a disk image in another format. The original is only read.

Two kinds of images can be read. A file of the person is opened as it is. A disk of a VM belongs to the system, and a VM that runs changes it all the time. So QEMU hands that one
out as it is at one moment, which needs no password. The backups do the same, and this uses their way, see opened() in backup.py.

The copy goes into a folder of the person or into a storage pool. A pool belongs to the system as well, so the copy is sent there through libvirt.

No GTK here."""
import contextlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import types
import xml.etree.ElementTree as ET

import libvirt

from . import backup, core, image_layers, virtualbox
from .core import HostError, _try
from .debug import log
from .image_layers import Stopped, Unreadable

PIECE = 4 << 20
GROWS, FULL, PACKED = "grows", "full", "packed"
# QEMU's name of each format -> (what people call it, who uses it, the end of the file's name, {the kinds of it that can be made: qemu-img's options for that})
FORMATS = {
    "qcow2": ("qcow2", "QEMU and virtual-virtman. The only one here with snapshots", ".qcow2", {GROWS: [], FULL: ["-o", "preallocation=falloc"], PACKED: ["-c"]}),
    "raw": ("Raw", "every program, and for writing to a real drive", ".img", {GROWS: [], FULL: ["-S", "0"]}),
    "vdi": ("VDI", "VirtualBox", ".vdi", {GROWS: [], FULL: ["-o", "static=on"]}),
    "vmdk": ("VMDK", "VMware, and VirtualBox as well", ".vmdk", {GROWS: ["-o", "subformat=monolithicSparse"], FULL: ["-o", "subformat=monolithicFlat"], PACKED: ["-o", "subformat=streamOptimized"]}),
    "vhdx": ("VHDX", "Hyper-V and Windows", ".vhdx", {GROWS: ["-o", "subformat=dynamic"], FULL: ["-o", "subformat=fixed"]}),
    # Without force_size, qemu-img makes the disk up to some MiB larger, because old programs counted in cylinders
    "vpc": ("VHD", "older Hyper-V, Virtual PC and Azure", ".vhd", {GROWS: ["-o", "subformat=dynamic,force_size=on"], FULL: ["-o", "subformat=fixed,force_size=on"]}),
}
KINDS = {GROWS: ("Grows as it fills up", "takes only the room that its contents need"), FULL: ("Full size at once", "a little faster to write to, and takes all its room from the beginning"),
         PACKED: ("Compressed", "the smallest, for keeping or sending. Slower while a VM uses it")}
OTHER_NAMES = {"qed": "QED", "parallels": "Parallels", "qcow": "qcow"}


def name_of(kind):
    return FORMATS[kind][0] if kind in FORMATS else OTHER_NAMES.get(kind, kind)


def vm_disks(h):
    """[(path, name of the VM)] of the disks of all VMs."""
    out = {}
    for d in h.open().listAllDomains():
        text = _try(lambda d=d: d.XMLDesc(libvirt.VIR_DOMAIN_XML_INACTIVE if d.isPersistent() else 0))
        for path, _shared in core.disk_paths(ET.fromstring(text)) if text else ():
            out.setdefault(path, ET.fromstring(text).findtext("title") or d.name())
    return sorted(out.items(), key=lambda x: (x[1].lower(), x[0]))


def _owner(conn, path):
    """(VM, target, <disk>) of the VM that has this disk, one that runs before the others, or None."""
    found = []
    for d in conn.listAllDomains():
        text = _try(lambda d=d: d.XMLDesc(0))
        for target, disk in backup.disks_of(ET.fromstring(text)) if text else ():
            where = disk.find("source").get("file") or disk.find("source").get("dev")
            if where and os.path.realpath(where) == os.path.realpath(path):
                found.append((not d.isActive(), len(found), d, target, disk))
    return min(found)[2:] if found else None


def _as_disk(path, kind):
    """A <disk> for an image that no VM has."""
    block = path.startswith("/dev/")
    disk = ET.Element("disk", type="block" if block else "file", device="disk")
    ET.SubElement(disk, "driver", name="qemu", type=kind)
    ET.SubElement(disk, "source", {"dev" if block else "file": path})
    ET.SubElement(disk, "target", dev="vda", bus="virtio")
    return disk


@contextlib.contextmanager
def _handed_out(conn, path, kind=None):
    """An address where this disk of the system can be read, as long as the block runs."""
    owner = _owner(conn, path) if kind is None else None
    if owner:
        dom, target, disk = owner
    else:
        if kind is None:
            vol = _try(lambda: conn.storageVolLookupByPath(path))
            if vol is None and not path.startswith("/dev/"):
                raise Unreadable(f"{path} can't be read. It is not yours, and it is in no storage pool.")
            kind = ET.fromstring(vol.XMLDesc(0)).find("target/format").get("type", "raw") if vol is not None and not path.startswith("/dev/") else "raw"
        dom, target, disk = types.SimpleNamespace(isActive=lambda: False), "vda", _as_disk(path, kind)
    work = types.SimpleNamespace(now={}, say=lambda *_a, **_k: None)         # what a backup says about itself, which nobody asks for here
    with backup.opened(work, conn, dom, [(target, disk)]) as at:
        yield at[target]


@contextlib.contextmanager
def source(h, path):
    """The original for qemu-img: (its format, its address), as long as the block runs."""
    conn = h.open()
    if not _owner(conn, path) and not path.startswith("/dev/") and os.access(path, os.R_OK):
        layer = image_layers.open_layer(dict(file=os.path.realpath(path)))
        try:
            if layer.layer:
                raise Unreadable(f"{os.path.basename(path)} is only a layer of a disk: it holds what changed after a snapshot in VirtualBox. Convert the machine's .vbox file instead, which knows the other layers and gives the present state.")
            kind = getattr(layer, "kind", "vdi")
        finally:
            layer.close()
        yield kind, image_layers.address(os.path.realpath(path), kind=kind)
    else:
        with _handed_out(conn, path) as at:
            yield "raw", at                     # QEMU has unpacked it already


def facts(h, path):
    """What the page says about an image before it is converted: dict(kind, full, used, notes). used is None when it isn't known."""
    conn, notes = h.open(), []
    owner, vol = _owner(conn, path), _try(lambda: conn.storageVolLookupByPath(path))
    if owner or not os.access(path, os.R_OK) or path.startswith("/dev/"):
        if owner:
            dom, target, disk = owner
            full, used = dom.blockInfo(target)[:2]
            kind = disk.find("driver").get("type", "raw") if disk.find("driver") is not None else "raw"
            if dom.isActive():
                notes.append(f"{dom.name()} is on. The copy has the disk as it is at the moment when you press Convert.")
        elif vol is not None:
            full, used = vol.info()[1:]
            form = ET.fromstring(vol.XMLDesc(0)).find("target/format")
            kind = form.get("type", "raw") if form is not None and not path.startswith("/dev/") else "raw"
        elif path.startswith("/dev/") and os.path.exists(path):
            name = os.path.basename(os.path.realpath(path))
            with open(f"/sys/class/block/{name}/size", encoding="ascii") as f:
                full = used = int(f.read()) * 512
            kind = "raw"
        else:
            raise Unreadable(f"{path} is not there, or it is in no storage pool.")
        if path.startswith("/dev/"):
            notes.append("This is a real drive or partition. All of it that isn't empty is copied.")
        return dict(kind=kind, full=full, used=used, notes=notes)
    layer = image_layers.open_layer(dict(file=os.path.realpath(path)))
    try:
        kind = getattr(layer, "kind", "vdi")
        if layer.layer:
            notes.append("This is only a layer of a disk from VirtualBox. It can't be converted alone.")
        # Such an image is never what a stranger's download needs, and it would bring that other file along
        if more := layer.files[1:]:
            notes.append(f"It takes a part of its contents from {', '.join(more)}, which comes along into the copy.")
        full, used = layer.size, os.stat(path).st_blocks * 512
    finally:
        layer.close()
    if kind == "qcow2":
        info = json.loads(core.tool(["qemu-img", "info", "-U", "-f", "qcow2", "--output=json", path]))
        if info.get("snapshots"):
            notes.append(f"Its {len(info['snapshots'])} snapshots do not come along. The copy has the present state.")
    return dict(kind=kind, full=full, used=used, notes=notes)


def workshop():
    """A folder of our own for a file on its way, which is deleted afterwards. Not in /tmp, which is often in memory and too small for a disk."""
    os.makedirs(cache := os.path.expanduser("~/.cache/virtmenu"), exist_ok=True)
    return tempfile.TemporaryDirectory(dir=cache, prefix="convert-")


class Runner:
    """Runs qemu-img for one job, and ends it when the person stops the job."""

    def __init__(self, told, stopped):
        """told(what, percent), stopped(): whether the person pressed Stop."""
        self.told, self.stopped = told, stopped

    def run(self, what, *args, wrong=(0,)):
        """qemu-img with its progress. It goes to the back of the queue for the processor, so that the VMs come first. wrong: the exit codes that are answers. Returns (code, what it said)."""
        cmd = ["nice", "-n", "15", "qemu-img", args[0], "-p", *args[1:]]
        log.info("Convert: %s", " ".join(cmd))
        self.told(what, 0)
        with tempfile.TemporaryFile() as errors:
            child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors)
            over = threading.Event()

            def watch():
                """The reading below waits for qemu-img, which can be silent for a while. So another thread listens to the person."""
                while not over.wait(0.2):
                    if self.stopped():
                        child.terminate()
                        return
            threading.Thread(target=watch, daemon=True).start()
            try:
                rest = b""
                while some := child.stdout.read1(4096):
                    rest = (rest + some)[-200:]
                    if hits := re.findall(rb"\((\d+\.\d+)/100%\)", rest):
                        self.told(what, float(hits[-1]))
                code = child.wait()
            finally:
                over.set()
                child.stdout.close()
                if child.poll() is None:
                    child.kill()
                    child.wait()
            errors.seek(0)
            said = errors.read().decode(errors="replace").strip()
        if self.stopped():
            raise Stopped("It was stopped.")
        if code not in wrong:
            raise HostError(said[-600:] or f"qemu-img ended with the number {code}.")
        return code, said


def pieces_of(target, form, kind):
    """The files that a copy has. A .vmdk of full size keeps its contents in a second one."""
    stem = target.removesuffix(".vmdk")
    return [target, *([f"{stem}-flat.vmdk"] if form == "vmdk" and kind == FULL else [])]


def convert(h, path, form, kind, name, folder="", pool="", check=True, told=lambda what, percent: None, stopped=lambda: False, plain=False):
    """Copy the image at path into another format. form, kind: see FORMATS. name: of the new file, which goes into folder or into this storage pool. check: compare the two afterwards. plain: the file is known to be
    a disk byte by byte. Then nothing is guessed from its first bytes, which the system on that disk could have chosen to look like another format.
    Returns where the copy is. When it fails, nothing stays behind."""
    options, runner, conn = FORMATS[form][3][kind], Runner(told, stopped), h.open()
    if not name or "/" in name or name in (".", ".."):
        raise HostError("Give the new file a name without a slash.")

    def same(kind_a, a, kind_b, b):
        """Compare the contents. QEMU counts zeros at the end of a larger one as the same."""
        code, said = runner.run("Comparing the copy with the original", "compare", "-f", kind_a, "-F", kind_b, a, b, wrong=(0, 1))
        if code:
            raise HostError(f"The copy differs from the original, so it was deleted. The drive may be failing. {said}".strip())
    with contextlib.nullcontext(("raw", path)) if plain else source(h, path) as (was, at):
        plain = was if not at.startswith("json:") else None         # an address in JSON has the format in it, and qemu-img takes no second word for that

        def said_kind():
            return ["-f", plain] if plain else []
        if folder:
            target = os.path.join(folder, name)
            files = pieces_of(target, form, kind)
            if there := next((f for f in files if os.path.lexists(f)), None):
                raise HostError(f"{there} is there already. Choose another name.")
            if not os.access(folder, os.W_OK):
                raise HostError(f"You can't write to {folder}. Choose another folder, or a storage pool of virtual-virtman.")
            try:
                runner.run("Converting", "convert", *said_kind(), "-O", form, *options, at, target)
                if check:
                    if plain:
                        same(plain, at, form, target)
                    else:                       # both as JSON, because the words for the format count for both
                        _compare_json(runner, at, image_layers.address(target, kind=form))
            except BaseException:
                for f in files:
                    with contextlib.suppress(OSError):
                        os.unlink(f)
                raise
            return target
        to = conn.storagePoolLookupByName(pool)
        if name in to.listVolumes():
            raise HostError(f"{name} is in {pool} already. Choose another name.")
        # On the way there is a finished copy in the person's own folder, because only a finished file can be sent in every format
        with workshop() as work:
            middle = os.path.join(work, name)
            if len(pieces_of(middle, form, kind)) > 1:
                raise HostError("A VMDK of full size is two files, which a storage pool can't take. Choose a folder, or let it grow.")
            runner.run("Converting", "convert", *said_kind(), "-O", form, *options, at, middle)
            if check:
                if plain:
                    same(plain, at, form, middle)
                else:
                    _compare_json(runner, at, image_layers.address(middle, kind=form))
            told("Putting it into the storage pool", 0)
            return _send(conn, to, name, middle, told, stopped)


def machine(h, path, form, kind, name, folder="", pool="", check=True, told=lambda what, percent: None, stopped=lambda: False):
    """Convert the disks of a machine of VirtualBox without making a VM: from its .vbox, .ova, .ovf or .box file. name: of the new file. A second disk gets a number behind it. A machine with
    snapshots gives its present state. The rest is as in convert(). Returns [where the copies are]."""
    disks, out = virtualbox.read(path)["disks"], []
    stem, end = os.path.splitext(name)
    try:
        for n, d in enumerate(disks, 1):
            if d["locked"]:
                raise HostError(f"{d['name']} is encrypted by VirtualBox. Only VirtualBox can read it, so remove the encryption there first.")
            own = name if n == 1 else f"{stem} disk {n}{end}"

            def tell(what, percent, n=n, share=1.0, before=0.0):
                told(f"Disk {n} of {len(disks)}: {what[:1].lower()}{what[1:]}" if len(disks) > 1 else what, (n - 1 + (before + share * percent / 100)) * 100 / len(disks))
            if len(d["layers"]) == 1 and "at" not in d["layers"][0]:       # an image of its own, which qemu-img reads
                out.append(convert(h, d["layers"][0]["file"], form, kind, own, folder, pool, check, tell, stopped))
                continue
            # Snapshots and disks inside of an .ova are nothing that qemu-img knows. So the disk is put together in a file for the way, beside the new one, where the room is
            with tempfile.TemporaryDirectory(prefix=".virtmenu-", dir=folder) if folder else workshop() as work, image_layers.Disk(d["layers"]) as image:
                middle, done, whole = os.path.join(work, "disk.img"), 0, image.used() or 1
                if image.used() > (free := shutil.disk_usage(work).free):
                    raise HostError(f"It needs {core.human(image.used())}, and only {core.human(free)} are free in {folder or work}.")
                with open(middle, "xb") as f:
                    for at, some in image.pieces():
                        if stopped():
                            raise Stopped("It was stopped.")
                        f.seek(at)
                        f.write(some)
                        done += len(some)
                        tell("Reading the disk", min(100, done * 100 / whole), share=0.5)
                    f.truncate(image.size)
                out.append(convert(h, middle, form, kind, own, folder, pool, check, lambda what, percent, tell=tell: tell(what, percent, share=0.5, before=0.5), stopped, plain=True))
    except BaseException as e:
        if out and isinstance(e, HostError):    # a finished disk is worth keeping, and the person has to know that it is there
            raise HostError(f"{e}\n\nFinished before that: {', '.join(out)}") from e
        raise
    return out


def _compare_json(runner, a, b):
    code, said = runner.run("Comparing the copy with the original", "compare", a, b, wrong=(0, 1))
    if code:
        raise HostError(f"The copy differs from the original, so it was deleted. The drive may be failing. {said}".strip())


def _send(conn, pool, name, file, told, stopped, what="Putting it into the storage pool"):
    """Put a finished file into a storage pool, byte by byte. Returns its place there."""
    size, sent = os.path.getsize(file), 0
    kind = ET.fromstring(pool.XMLDesc(0)).get("type")
    files = kind in ("dir", "fs", "netfs", "gluster")
    root = ET.Element("volume")
    ET.SubElement(root, "name").text = name
    ET.SubElement(root, "capacity", unit="bytes").text = str(size)
    if files:
        ET.SubElement(root, "allocation").text = "0"
        ET.SubElement(ET.SubElement(root, "target"), "format", type="raw")      # as it is. libvirt sees what it is afterwards
    vol = pool.createXML(ET.tostring(root, encoding="unicode"), 0)
    empty = bytes(PIECE)

    def runs(f):
        """(where, how long) of the parts that aren't empty. Only those are sent into a file, so that an image that grows stays small. A drive or an LVM volume may have old contents,
        so there everything is sent."""
        at, begin = 0, None if files else 0
        while some := f.read(PIECE):
            full = not files or some != empty[:len(some)]
            if full and begin is None:
                begin = at
            elif not full and begin is not None:
                yield begin, at - begin
                begin = None
            at += len(some)
        if begin is not None and at > begin:
            yield begin, at - begin
    try:
        with open(file, "rb") as f, open(file, "rb") as again:
            for start, length in runs(f):
                again.seek(start)
                with image_layers._Sender(conn, vol, start, length) as out:
                    while length:
                        if stopped():
                            raise Stopped("It was stopped.")
                        some = again.read(min(PIECE, length))
                        out.send(some)
                        length -= len(some)
                        sent = again.tell()
                        told(what, sent * 100 / max(size, 1))
        _try(lambda: pool.refresh(0))
        return vol.path()
    except BaseException:
        _try(lambda: vol.delete(0))
        raise
