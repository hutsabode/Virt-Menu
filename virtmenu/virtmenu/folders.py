"""The files behind the two panes of the page for converting disk images: what is in a place, and copying, moving, renaming and deleting there.

A place is one of these texts:
    /home/me/disks   a folder. Files are read and written with the person's own rights.
    pool:default     a storage pool of libvirt. Its files belong to the system, so everything goes through libvirt, which needs no password.
    vms:             the disks of all VMs, wherever they are. They can be read, but nothing can be put there.
    drives:          the hard drives of this computer and their partitions. The same is true for them.
    /home/me/a.zip/games    a folder in a .zip file, as if the .zip were a folder itself. It is read only when somebody opens it, and nothing in it is ever changed.
    /home/me/a.vdi/Users    the same in a disk image, a disc or a machine of VirtualBox, see image_files.py. Files in a disk image can be changed.

No GTK here."""
import dataclasses
import lzma
import os
import re
import shutil
import stat
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib

import libvirt

from . import convert, core, debug, disk_use, dos_files, host_drives, image_files, image_layers
from .core import HostError, _try
from .image_layers import Stopped

VMS, DRIVES, POOL = "vms:", "drives:", "pool:"
ZIP = "zip"                                     # the kind of a .zip file. It is opened like a folder, and copied, moved, renamed and deleted like a file
ENDINGS = (".qcow2", ".img", ".raw", ".vdi", ".vmdk", ".vhd", ".vhdx", ".qed", ".hdd", ".qcow")
OTHERS = {".iso": "disc", ".vbox": "VirtualBox machine", ".ova": "VirtualBox export", ".ovf": "VirtualBox export", ".box": "VirtualBox export", ".zip": ZIP}
PIECE = 1 << 20
SMALL = 1 << 16                                 # no image is smaller, only a few descriptions, which are known by the end of their names
# What a folder can have in it besides files and folders. They are shown, too, or it would look as if something were missing, but there is nothing in them to copy
SPECIAL = {stat.S_IFSOCK: "socket", stat.S_IFIFO: "pipe", stat.S_IFCHR: "device", stat.S_IFBLK: "device"}
BROKEN = "broken link"


@dataclasses.dataclass
class Item:
    """One line of a pane."""
    name: str
    path: str
    kind: str = ""                              # "folder", a format of convert.py, or another word for what it is. "" for an ordinary file
    size: int = 0                               # what it takes on the disk
    users: tuple = ()                           # the names of the VMs that have it
    on: tuple = ()                              # those of them that run now
    packed: bool = False                        # it is in a .zip file, a disk image or the like, and path leads through that

    @property
    def image(self):
        """Whether it can be converted."""
        return self.kind in convert.FORMATS or self.kind in convert.OTHER_NAMES

    @property
    def machine(self):
        """Whether it is a whole machine of VirtualBox. Its disks can be converted, too."""
        return self.kind.startswith("VirtualBox")

    @property
    def opens(self):
        """Whether a double click opens it like a folder."""
        return self.path.startswith("/") and not self.path.startswith("/dev/") and (
            self.kind == "folder" or not self.packed and (self.kind == ZIP or self.image or self.kind == "disc" or self.kind.startswith("VirtualBox")))

    @property
    def words(self):
        # The panes are narrow, and the end of the name says already that it is from VirtualBox
        return convert.name_of(self.kind) if self.image else self.kind.removeprefix("VirtualBox ")


def users(h):
    """{real path: ([names of VMs that have it], [those that run])}"""
    out = {}
    for d in h.open().listAllDomains():
        text = _try(lambda d=d: d.XMLDesc(0))
        for path, _shared in core.disk_paths(ET.fromstring(text)) if text else ():
            have, on = out.setdefault(os.path.realpath(path), ([], []))
            have.append(d.name())
            if d.isActive():
                on.append(d.name())
    return out


def _item(path, name, kind, size, used):
    have, on = used.get(os.path.realpath(path), ((), ()))
    return Item(name, path, kind, size, tuple(have), tuple(on))


def zip_of(place):
    """(path of the .zip file, the folder in it) for a place that is in one, or None. The folder is "" for the .zip itself."""
    at = place.rstrip("/")
    while at.startswith("/") and ".zip" in at.lower():
        if dos_files.is_zip(at):                # a real folder can have such a name, too, and is none
            return at, place.rstrip("/")[len(at) + 1:]
        at = os.path.dirname(at)
    return None


def box_of(place):
    """(path of the file, the place in it) for a place in a .zip, a disk image or anything else that opens like a folder, or None."""
    return zip_of(place) or image_files.box_of(place)


def image_of(place):
    """The same only for a disk image whose files can be changed."""
    found = image_files.box_of(place)
    return found if found and not zip_of(place) and image_files.changes(found[0]) else None


def fixed(place):
    """Why files at this place can't be changed, moved or deleted, or "". Only for what is in another file."""
    found = box_of(place)
    if not found or image_of(place):
        return ""
    name = os.path.basename(found[0])
    return f"What is in {name} can only be read. " + ("Open one of the disks in the list to change files on it." if image_files.way(found[0]) == image_files.MACHINE and not zip_of(place) else "Copy brings it to the other side.")


def _form(h, path):
    """What libvirt knows about the format of an image that the person may not read, or "". It is better than a guess by the contents, which a VM could have written itself."""
    if os.access(path, os.R_OK):
        return ""
    text = _try(lambda: h.open().storageVolLookupByPath(path).XMLDesc(0))
    form = ET.fromstring(text).find("target/format") if text else None
    kind = form.get("type", "") if form is not None else ""
    return "raw" if kind == "iso" else kind if kind in convert.FORMATS or kind in convert.OTHER_NAMES else ""


def _in_box(h, path, inside):
    """[Item] of what is at a place in an image, a disc or a machine."""
    if image_files.way(path) == image_files.MACHINE:        # it only names its disks, so these are the real files
        used, out = users(h), []
        for f in image_files.disks_of(path):
            if os.path.isfile(f):
                out.append(_item(f, os.path.basename(f), kind_of(f), os.stat(f).st_blocks * 512, used))
            else:
                out.append(Item(os.path.basename(f), f, BROKEN))
        return out
    return [Item(name, f"{path}/{inside + '/' if inside else ''}{name}", kind, size, packed=True) for name, kind, size in image_files.look(path, inside, _form(h, path))]


def _all_in_zip(path):
    """[dos_files.Item] of everything in a .zip. dos_files.listing() is for DOS, which knows no difference between README and readme, and leaves out what a Mac adds. Here every file has to show.
    Names that lead out of the folder are made safe in the same way."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
    except (zipfile.BadZipFile, NotImplementedError, ValueError) as e:
        raise HostError(f"{os.path.basename(path)} can't be read as a .zip file: {e}.") from e
    out = {}
    for info in infos:
        name = dos_files._safe(info.filename)
        if not name:
            continue
        for n, c in enumerate(name):            # folders that the .zip doesn't name itself
            if c == "/":
                out[name[:n]] = dos_files.Item(name[:n])
        if info.filename.endswith(("/", "\\")):
            out[name] = dos_files.Item(name)
        elif name not in out or out[name].info:     # a file with the name of a folder can't be there beside it
            out[name] = dos_files.Item(name, info.file_size, info)
    return list(out.values())


def _in_zip(path, folder):
    """[Item] of what is in one folder of a .zip file."""
    items, start = _all_in_zip(path), folder + "/" if folder else ""
    if folder and not any(x.name == folder and not x.info for x in items):
        raise HostError(f"There is no folder {folder} in {os.path.basename(path)}.")
    # Only what is right in this folder. A list of all that is below would hide the few lines that somebody looks for
    here = [x for x in items if x.name.startswith(start) and "/" not in x.name[len(start):]]
    return [Item(x.name[len(start):], f"{path}/{x.name}", "" if x.info else "folder", x.size, packed=True) for x in here]


def _from_zip(item):
    """(path of the .zip, the name in it, the dos_files.Items that belong to it: the file itself, or the folder and all below)."""
    path, name = zip_of(item.path) or (None, None)
    if not path:
        raise HostError("The .zip file is not there any more.")
    return path, name, [x for x in _all_in_zip(path) if x.name == name or item.kind == "folder" and x.name.startswith(name + "/")]


def _unpack(item, place, name, told, stopped):
    """Copy a file or folder out of a .zip into the folder place. It is made under another name and gets its own at the end, so that nothing unfinished can be taken for the whole."""
    path, inner, items = _from_zip(item)
    if not items:
        raise HostError(f"{item.name} is not in the .zip file any more.")
    whole, done, above = sum(x.size for x in items) or 1, 0, inner.rpartition("/")[0]
    if whole > (free := shutil.disk_usage(place).free):         # said before, because a small .zip can hold very much
        raise HostError(f"It needs {core.human(whole)}, and only {core.human(free)} are free in {place}.")
    if any(x.info and x.info.flag_bits & 1 for x in items):
        raise HostError(f"{os.path.basename(path)} has a password. Unpack it with a program that asks for that.")

    def piece(n):
        nonlocal done
        done += n
        if stopped():
            raise Stopped("It was stopped.")
        told("Unpacking", min(100, done * 100 / whole))
    with tempfile.TemporaryDirectory(prefix=".virtmenu-", dir=place) as d:
        piece(0)
        try:
            with zipfile.ZipFile(path) as z:
                for x in items:
                    to = os.path.join(d, x.name[len(above) + 1:] if above else x.name)
                    os.makedirs(os.path.dirname(to) if x.info else to, exist_ok=True)
                    if x.info and x.info.compress_type in dos_files.OUR_WAYS:
                        with z.open(x.info) as f, open(to, "xb") as g:
                            while some := f.read(PIECE):
                                g.write(some)
                                piece(len(some))
                    elif x.info:                # packed in DOS times
                        dos_files.unpack(path, [x], d, above)
                        piece(x.size)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, ValueError, zlib.error, lzma.LZMAError) as e:
            raise HostError(f"{os.path.basename(path)} is damaged: {e}.") from e
        except dos_files.dosbox.DosError as e:
            raise HostError(str(e)) from e
        made = os.path.join(d, inner.rpartition("/")[2])
        for x in reversed(items):               # the times from the .zip. What is in a folder goes first, because it changes the folder's own
            if x.info:
                try:
                    when = time.mktime((*x.info.date_time, 0, 0, -1))
                    os.utime(os.path.join(made, x.name[len(inner) + 1:]) if x.name != inner else made, (when, when))
                except (OverflowError, ValueError):     # old packers wrote impossible dates
                    pass
        target = os.path.join(place, name)
        if os.path.lexists(target):
            raise HostError(f"{name} is there already. Choose another name.")
        os.rename(made, target)
    return target


def look(h, place):
    """[Item] of what is there, folders first. Raises HostError or OSError with words for the person."""
    if found := zip_of(place):
        return sorted(_in_zip(*found), key=lambda i: (i.kind not in ("folder", ZIP), i.name.lower()))
    if found := image_files.box_of(place):
        # The parts of a disk stay in the order that they have there, also those that can't be opened
        got = _in_box(h, *found)
        return got if any(i.name.startswith("Partition 1 (") for i in got) else sorted(got, key=lambda i: (i.kind not in ("folder", ZIP), i.name.lower()))
    conn, used = h.open(), users(h)
    if place == VMS:
        out = []
        for path, vm in convert.vm_disks(h):
            info = _try(lambda path=path: convert.facts(h, path)) or dict(kind="raw", used=0)
            out.append(_item(path, f"{vm}: {os.path.basename(path)}", info["kind"], info["used"] or 0, used))
        return out
    if place == DRIVES:
        return [_item(host_drives.name_in(p, "id"), p.short + f"  {p.drive if p.whole else p.holds}".rstrip(), "raw", p.size, used) for p in host_drives.find()]
    if place.startswith(POOL):
        pool, out = conn.storagePoolLookupByName(place[len(POOL):]), []
        _try(lambda: pool.refresh(0))           # files can come and go without libvirt
        for v in pool.listAllVolumes():
            form = ET.fromstring(v.XMLDesc(0)).find("target/format")
            form = form.get("type", "") if form is not None else "raw"
            out.append(_item(v.path(), v.name(), "folder" if v.info()[0] == libvirt.VIR_STORAGE_VOL_DIR else "disc" if form == "iso" else ZIP if v.name().lower().endswith(".zip") else form, v.info()[2], used))
        # libvirt leaves out hidden files and the like. Where the person may look into the folder, those are shown as well
        folder = ET.fromstring(pool.XMLDesc(0)).findtext("target/path") or ""
        if os.path.isdir(folder) and os.access(folder, os.R_OK | os.X_OK):
            out += _in_folder(folder, used, {i.name for i in out})
        return sorted(out, key=lambda i: (i.kind not in ("folder", ZIP), i.name.lower()))
    return sorted(_in_folder(place, used), key=lambda i: (i.kind not in ("folder", ZIP), i.name.lower()))


def _in_folder(place, used, known=()):
    """[Item] of everything in a folder, in no order. Nothing is left out: hidden files, files that can't be read and those that are no real files are all there. known: names that are listed already."""
    out, real = [], os.path.realpath(place)
    with os.scandir(place) as there:
        for e in there:
            if e.name in known:
                continue
            try:
                st = e.stat()
            except FileNotFoundError:
                if e.is_symlink():              # otherwise it was deleted just now
                    out.append(Item(e.name, e.path, BROKEN))
                continue
            except OSError:                     # there is something, and that is all that can be known
                out.append(Item(e.name, e.path))
                continue
            if stat.S_ISDIR(st.st_mode):
                out.append(Item(e.name, e.path, "folder"))
            elif kind := SPECIAL.get(stat.S_IFMT(st.st_mode)):
                out.append(Item(e.name, e.path, kind))
            else:
                have, on = used.get(os.path.realpath(e.path) if e.is_symlink() else os.path.join(real, e.name), ((), ()))
                out.append(Item(e.name, e.path, kind_of(e.path, st.st_size), st.st_blocks * 512, tuple(have), tuple(on)))
    return out


def kind_of(path, size=None):
    """What a file is: a format by what is in it, else a word by the end of its name. A file with nothing to see in it counts as a raw image only when it is called like one.
    size: when it is known already. Small files with any other name are not opened, because in a folder with thousands of them that takes long on a hard disk."""
    end = os.path.splitext(path)[1].lower()
    if end in OTHERS:
        return OTHERS[end]
    size, kind = os.path.getsize(path) if size is None else size, None
    if size >= (512 if end in ENDINGS else SMALL):
        try:
            kind = image_layers.kind_of(path)
        except OSError:                         # it may not be read. Its name and size are still known
            pass
    return kind if kind and kind != "raw" else "raw" if end in ENDINGS else ""


def above(place):
    """The folder around this one. The other places have none."""
    return os.path.dirname(place.rstrip("/")) or "/" if place.startswith("/") else place


def can_write(place):
    """Why nothing can be put there, or ""."""
    if place in (VMS, DRIVES):
        return "This list only shows what can be read. Choose a folder or a storage pool on the other side."
    if why := fixed(place):
        return why.partition(". ")[0] + ". Choose a folder on the other side."
    if image_of(place):
        return ""
    return "" if place.startswith(POOL) or os.access(place, os.W_OK) else f"You can't write to {place}. Choose another folder, or a storage pool."


def exists(h, place, name):
    if place.startswith(POOL):
        return name in h.open().storagePoolLookupByName(place[len(POOL):]).listVolumes()
    if image_of(place):
        return any(i.name == name for i in look(h, place))
    return os.path.lexists(os.path.join(place, name))


class Kept(HostError):
    """Something went wrong at the end, but the copy is there and complete."""


class Partly(Kept):
    """Of several files, some are done and some are not. new: the paths of those that were made."""
    def __init__(self, text, new):
        super().__init__(text)
        self.new = new


def for_each(items, do, done, told, stopped, left=()):
    """Do the same with several files, and return [what do() returned]. A file that fails doesn't keep the others from their turn: Partly says at the end which ones and why.
    do(item, told, stopped). done: the word for the message, such as "copied". left: [(name, why)] of those that were left out from the start."""
    new, wrong, over = [], [], False
    sizes = [max(i.size, PIECE) for i in items]         # the bar goes by the sizes. A small file takes a moment, too
    whole, before = sum(sizes) or 1, 0
    for n, (i, size) in enumerate(zip(items, sizes), 1):
        def tell(what, percent, n=n, size=size, before=before):
            told(f"{n} of {len(items)}, {what[:1].lower()}{what[1:]}", (before + size * percent / 100) * 100 / whole)
        try:
            if stopped():
                raise Stopped("It was stopped.")
            tell(i.name, 0)
            made = do(i, tell, stopped)
            new.append(made[0] if isinstance(made, list) else made)      # a machine can have several disks. The first one stands for it in the number at the end
        except Stopped:
            over = True
            break
        except (HostError, OSError, libvirt.libvirtError) as e:
            wrong.append((i.name, getattr(e, "strerror", None) or str(e)))
        except Exception as e:                  # nobody foresaw it, but the other files still get their turn
            debug.log.exception("%s: not %s", i.path, done)
            wrong.append((i.name, str(e) or type(e).__name__))
        before += size
    wrong += left
    if not wrong and not over:
        return new
    for name, why in wrong:                     # the window shows only the first ones
        debug.log.warning("Not %s: %s: %s", done, name, why)
    text = ("It was stopped. " if over else "") + f"{len(new)} of {len(items) + len(left)} {'was' if len(new) == 1 else 'were'} {done}."
    if wrong:
        text += f" Not {done}:\n" + "\n".join(f"{name}: {why}" for name, why in wrong[:12]) + (f"\nand {len(wrong) - 12} more, which are in the log" if len(wrong) > 12 else "")
    raise Partly(text, [n for n in new if n])       # deleting makes nothing


@dataclasses.dataclass
class Inside:
    """What a folder has in it, also further down."""
    files: int = 0
    folders: int = 0                            # of several marked entries, how many are folders
    size: int = 0                               # what it takes on the disk
    unread: int = 0                             # folders in it that could not be looked into
    drives: tuple = ()                          # folders in it where another drive is mounted


def together(h, items):
    """(Inside of all these files and folders, the items with their sizes and VMs). A folder's size and VMs are only known after looking into it."""
    total, out, used = Inside(), [], users(h) if any(i.kind == "folder" for i in items) else {}
    for i in items:
        if i.kind != "folder" or not i.packed and os.path.islink(i.path):       # of a link only the link is meant, not what is in the other folder
            total.files += 1
            total.size += i.size
        else:
            total.folders += 1
            try:
                x, i = inside(h, i, used)
            except OSError:                     # it says why when its turn comes
                x = Inside(unread=1)
            i = dataclasses.replace(i, size=x.size)
            total.files, total.size, total.unread, total.drives = total.files + x.files, total.size + x.size, total.unread + x.unread, total.drives + x.drives
        out.append(i)
    return total, out


def all_of(items):
    """Several items as one for warning(): with the VMs of all of them."""
    return Item("", "", "many", 0, tuple(dict.fromkeys(v for i in items for v in i.users)), tuple(dict.fromkeys(v for i in items for v in i.on)))


MACHINES = (".vbox", ".ova", ".ovf", ".box")


def new_names(items, end=None):
    """[(item, its name on the other side)]. end: the ending of a new format. Two images whose names differ only in that, such as a.vdi and a.vmdk, get different ones."""
    out, there = [], set()
    for i in items:
        base = os.path.basename(i.path) + (".img" if i.path.startswith("/dev/") and end is None else "")
        stem, old = os.path.splitext(base)
        name = base if end is None else (stem if old.lower() in (*ENDINGS, *MACHINES) else base) + end
        if end is not None and name in there:
            name = base + end
        there.add(name)
        out.append((i, name))
    return out


def inside(h, item, used=None):
    """(Inside, the same item with the VMs that have a disk in that folder). It can take a while, so it is not for the thread of the window."""
    if item.packed and not zip_of(item.path):
        found = image_files.box_of(item.path)
        files, size = image_files.amount(*found)
        return Inside(files, size=size), item
    if item.packed:
        some = [x for x in _from_zip(item)[2] if x.info]
        return Inside(len(some), sum(x.size for x in some)), item
    real, found, drives, home = os.path.realpath(item.path), Inside(), [], os.stat(item.path).st_dev

    def missed(_e):
        found.unread += 1
    for at, names, files in os.walk(item.path, onerror=missed):
        for n in list(names):
            path = os.path.join(at, n)
            if os.path.islink(path):            # only the link belongs to this folder. os.walk() doesn't go there either
                found.files += 1
            elif (_stat(path) or os.stat(at)).st_dev != home:
                drives.append(path)
                names.remove(n)
        for n in files:
            st = _stat(os.path.join(at, n))
            found.files += 1
            found.size += st.st_blocks * 512 if st else 0
    # A part of the same drive can be mounted there as well, which has the same number. Only the list of what is mounted shows that
    drives += [m for m in mounted() if m.startswith(real + "/") and m not in drives]
    found.drives = tuple(drives)
    have, on = [], []
    for path, (those, running) in (users(h) if used is None else used).items():
        if path.startswith(real + "/"):
            have += [v for v in those if v not in have]
            on += [v for v in running if v not in on]
    return found, dataclasses.replace(item, users=tuple(have), on=tuple(on))


def mounted():
    """All places where something is mounted. The kernel writes a space and the like as numbers, such as \\040."""
    try:
        with open("/proc/self/mounts", encoding="utf-8", errors="surrogateescape") as f:
            return [re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[1]) for line in f]
    except OSError:
        return []


def _stat(path):
    try:
        return os.lstat(path)
    except OSError:                             # it went away meanwhile
        return None


def _copy_folder(item, place, name, told, stopped):
    """Copy a folder with all that is in it. Links stay links. When it is stopped or fails, what was made is deleted again."""
    target = os.path.join(place, name)
    if (os.path.realpath(place) + "/").startswith(os.path.realpath(item.path) + "/"):
        raise HostError("A folder can't be copied into itself.")
    whole = sum((st.st_size for at, _n, files in os.walk(item.path) for f in files if (st := _stat(os.path.join(at, f)))), 0) or 1
    done = 0

    def fail(e):
        raise e                                 # a folder that can't be read must not be missing from the copy without a word
    os.mkdir(target)
    try:
        for at, names, files in os.walk(item.path, onerror=fail):
            there = os.path.join(target, os.path.relpath(at, item.path))
            for n in names + files:
                a, b = os.path.join(at, n), os.path.join(there, n)
                if os.path.islink(a):
                    os.symlink(os.readlink(a), b)
                elif os.path.isdir(a):
                    os.mkdir(b)
                elif os.path.isfile(a):
                    size = os.path.getsize(a)
                    if size:
                        _copy_file(a, b, lambda _w, percent, size=size: told(f"Copying {n}", (done + percent * size / 100) * 100 / whole), stopped)
                    else:
                        open(b, "xb").close()
                        shutil.copystat(a, b)
                    done += size
                else:                           # a socket or the like, which no copy can stand in for
                    raise HostError(f"{a} is no ordinary file, so the folder can't be copied as a whole.")
        for at, _names, _files in os.walk(item.path, topdown=False):        # last, or a folder that may not be written to could not be filled
            shutil.copystat(at, os.path.join(target, os.path.relpath(at, item.path)))
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target


def _volume(h, path):
    vol = _try(lambda: h.open().storageVolLookupByPath(path))
    if vol is None:
        raise HostError(f"{path} is not yours, and it is in no storage pool. Add its folder as a pool under Settings, Storage and files.")
    return vol


def _take(item, place, name, told, stopped):
    """Copy a file or folder out of an image or a disc into the folder place. Like _unpack(), it gets its name at the end."""
    with tempfile.TemporaryDirectory(prefix=".virtmenu-", dir=place) as d:
        made, left = image_files.take(*image_files.box_of(item.path), d, told, stopped)
        target = os.path.join(place, name)
        if os.path.lexists(target):
            raise HostError(f"{name} is there already. Choose another name.")
        os.rename(made, target)
    _left(target, left)
    return target


def _left(target, left):
    """Say what a copy has not got. It is no reason to throw the copy away, but a move must not delete the original then."""
    if left:
        for x in left:
            debug.log.warning("Not copied: %s", x)
        raise Kept(f"The copy is {target}, but without this:\n" + "\n".join(left[:12]) + (f"\nand {len(left) - 12} more, which are in the log" if len(left) > 12 else ""))


def _put(h, item, place, name, told, stopped):
    """Copy something into a disk image."""
    path, inside = image_of(place)
    if item.kind == "folder" and not item.packed and (os.path.realpath(path) + "/").startswith(os.path.realpath(item.path) + "/"):
        raise HostError("The disk image is in this folder, so the folder can't be copied into it.")
    # From another image, out of a storage pool, or a disk that is in use now: by way of a folder of our own
    if item.packed or item.on or item.path.startswith("/dev/") or not os.access(item.path, os.R_OK):
        with convert.workshop() as work:
            middle = copy(h, item, work, name, lambda what, percent: told(what, percent / 2), stopped)
            left = image_files.put(middle, path, inside, name, lambda what, percent: told(what, 50 + percent / 2), stopped)
    else:
        left = image_files.put(item.path, path, inside, name, told, stopped)
    _left(f"{place.rstrip('/')}/{name}", left)
    return f"{place.rstrip('/')}/{name}"


def new_folder(place, name):
    """Make a folder. Returns its path."""
    new = f"{place.rstrip('/')}/{name}"
    if found := image_of(place):
        image_files.change("mkdir", found[0], f"{found[1]}/{name}".strip("/"))
    else:
        os.mkdir(new)
    return new


def risks(h, path):
    """What stands against changing files in this image: (why it can't be done at all, what the person has to know before). Both are "" when there is nothing.

    A VM that runs with it is a firm no, see the top of disk_use.py: two that write to one disk destroy everything on it."""
    root = ET.Element("domain")
    disk = ET.SubElement(ET.SubElement(root, "devices"), "disk", type="file", device="disk")
    ET.SubElement(disk, "source", file=path)
    ET.SubElement(disk, "driver", type="raw")   # the images that it builds on are only read
    conn, name = h.open(), os.path.basename(path)
    uses = disk_use.find(root, "", conn, [o for d in conn.listAllDomains() if (o := _try(lambda d=d: disk_use.other(d, "", conn, True)))], True)
    if image_files.door.open.get(path):         # it is open for changes here already, and QEMU's lock is our own
        uses = [u for u in uses if u.how != "program"]
    if firm := [u for u in uses if u.firm]:
        who = " and ".join(dict.fromkeys(u.name for u in firm if u.name)) or "Another program"
        return f"{who} {'is running and ' if any(u.how == 'runs' for u in firm) else ''}has {name} open. If something else writes to it now, that destroys the files on it. Shut the VM down first. You can still open the disk and copy files out.", ""
    text = []
    if saved := [u.name for u in uses if u.how == "saved"]:
        text.append(f"{' and '.join(dict.fromkeys(saved))} was saved while it ran, and remembers what was on this disk. If you change files now, it goes on with a wrong picture, and that can destroy files. Start it and shut it down normally first.")
    if based := [u.name for u in uses if u.how == "based"]:
        text.append(f"The disk of {' and '.join(dict.fromkeys(based))} builds on this image and holds only what is different from it. After a change here, the two no longer fit together, and its files can be lost.")
    if machine := _snapshots_on(path):
        text.append(f"Snapshots of the VirtualBox machine {machine} build on this disk. After a change here they no longer fit, and their files can be lost.")
    return "", "\n\n".join(text)


def _snapshots_on(path):
    """The name of the .vbox file by which snapshots build on this disk, or "". VirtualBox keeps the machine beside its first disk, and the snapshots one folder below."""
    near = os.path.dirname(os.path.realpath(path))
    for d in (near, os.path.dirname(near)):
        for n in (_try_os(lambda d=d: os.listdir(d)) or ()):
            if n.lower().endswith(".vbox"):
                try:
                    root = ET.parse(os.path.join(d, n)).getroot()
                except (OSError, ET.ParseError):
                    continue
                for e in root.iter():
                    if e.tag.endswith("}HardDisk") and e.get("location", "").replace("\\", "/").rpartition("/")[2] == os.path.basename(path) and any(c.tag.endswith("}HardDisk") for c in e):
                        return n
    return ""


def _try_os(fn):
    try:
        return fn()
    except OSError:
        return None


def copy(h, item, place, name, told, stopped):
    """Copy a file as it is, byte by byte, so that snapshots in it stay. A disk of a VM that runs is another matter, see copy_words(). Returns the new path."""
    if item.packed and item.kind not in ("", "folder"):
        raise HostError("It is a link. Copy what it leads to." if item.kind == "link" else f"It has no files that can be copied: {item.kind}.")
    if item.kind in SPECIAL.values():
        raise HostError(f"It is a {item.kind} and has no contents that could be copied." + (" The hard drives are under “Hard drives of this computer” above the list." if item.kind == "device" else ""))
    if exists(h, place, name):
        raise HostError(f"{name} is there already. Choose another name.")
    if item.kind == BROKEN:
        raise HostError(f"It is a link to {os.readlink(item.path) if os.path.islink(item.path) else item.path}, which isn't there.")
    if image_of(place):
        return _put(h, item, place, name, told, stopped)
    out_of = _unpack if item.packed and zip_of(item.path) else _take
    if item.packed and place.startswith("/"):
        return out_of(item, place, name, told, stopped)
    if item.packed and item.kind != "folder":       # libvirt takes only a file that is unpacked
        with convert.workshop() as work:
            middle = out_of(item, work, "file", told, stopped)
            return convert._send(h.open(), h.open().storagePoolLookupByName(place[len(POOL):]), name, middle, told, stopped, "Copying")
    if item.kind == "folder":
        if not place.startswith("/") or not item.path.startswith("/"):
            raise HostError("A storage pool has no folders. Choose a folder on the other side.")
        return _copy_folder(item, place, name, told, stopped)
    if item.on or item.path.startswith("/dev/"):
        return convert.convert(h, item.path, item.kind, convert.GROWS, name, *into(place), True, told, stopped)
    conn, mine = h.open(), os.access(item.path, os.R_OK)
    if place.startswith(POOL):
        pool = conn.storagePoolLookupByName(place[len(POOL):])
        if mine:
            told("Copying", 0)
            return convert._send(conn, pool, name, item.path, told, stopped, "Copying")
        # From one pool into another it goes by way of a file of our own, because libvirt only copies between volumes that it converts
        with convert.workshop() as work:
            middle = os.path.join(work, name)
            _fetch(conn, _volume(h, item.path), middle, told, stopped)
            return convert._send(conn, pool, name, middle, told, stopped, "Copying")
    target = os.path.join(place, name)
    try:
        if mine:
            _copy_file(item.path, target, told, stopped)
        else:
            _fetch(conn, _volume(h, item.path), target, told, stopped)
    except BaseException:
        _try(lambda: os.unlink(target))
        raise
    return target


def into(place):
    """The two words of convert.convert() for a place: (folder, pool)."""
    return ("", place[len(POOL):]) if place.startswith(POOL) else (place, "")


def _copy_file(a, b, told, stopped):
    """Copy a file and leave out what is empty, so that a disk that grows doesn't become as large as it could be."""
    size, done, nothing = os.path.getsize(a), 0, bytes(PIECE)
    with open(a, "rb") as f, open(b, "xb") as g:
        while some := f.read(PIECE):
            if stopped():
                raise Stopped("It was stopped.")
            if some == nothing[:len(some)]:
                g.seek(len(some), os.SEEK_CUR)
            else:
                g.write(some)
            done += len(some)
            told("Copying", done * 100 / size)
        g.truncate(size)
        g.flush()
        os.fsync(g.fileno())                    # when it is moved, the original goes next. Without this, a power failure could take both
    shutil.copystat(a, b)


def _fetch(conn, vol, target, told, stopped):
    """Bring a file out of a storage pool."""
    whole = vol.info()[2] or 1                  # for the bar only. libvirt sends as much as there is
    done, nothing = 0, bytes(PIECE)
    stream = conn.newStream(0)
    vol.download(stream, 0, 0, 0)
    try:
        with open(target, "xb") as g:
            rest = b""
            while some := stream.recv(1 << 18):
                if stopped():
                    raise Stopped("It was stopped.")
                rest += some
                while len(rest) >= PIECE:
                    part, rest = rest[:PIECE], rest[PIECE:]
                    g.seek(PIECE, os.SEEK_CUR) if part == nothing else g.write(part)
                done += len(some)
                told("Copying", min(100, done * 100 / whole))
            g.write(rest)
            g.truncate(g.tell())
            g.flush()
            os.fsync(g.fileno())                # for the same reason as in _copy_file()
        stream.finish()
    except BaseException:
        _try(stream.abort)
        raise


def move(h, item, place, name, told, stopped):
    """The same, and the original goes away. Within one file system only the name changes, which takes no time."""
    if (a := image_of(item.path)) and item.packed and (b := image_of(place)) and a[0] == b[0] and a[1].partition("/")[0] == b[1].partition("/")[0] and "/" in a[1] and b[1]:
        rename(h, item, f"{place.rstrip('/')}/{name}")          # within one part of a disk
        return f"{place.rstrip('/')}/{name}"
    if place.startswith("/") and not item.packed and not box_of(place) and os.access(os.path.dirname(item.path), os.W_OK) and os.stat(os.path.dirname(item.path)).st_dev == os.stat(place).st_dev:
        rename(h, item, os.path.join(place, name))
        return os.path.join(place, name)
    if item.kind == "folder" and not item.packed and (drives := inside(h, item)[0].drives):
        raise HostError(f"Another drive is mounted in it, at {drives[0]}. Unmount that first.")
    new = copy(h, item, place, name, told, stopped)
    told("Deleting the original", 100)
    try:
        delete(h, item)
    except (HostError, OSError, libvirt.libvirtError) as e:
        raise Kept(f"The copy is complete: {new}. But the original, or a part of it, could not be deleted: {e}") from None
    return new


def rename(h, item, new):
    """new: the whole path. Never writes over another file."""
    if item.packed:
        path, inside_it = image_files.box_of(item.path)
        image_files.change("rename", path, inside_it, new=new[len(path) + 1:])
        return
    if not os.access(os.path.dirname(item.path), os.W_OK):
        raise HostError("A storage pool can't give a file another name. Copy it under the new name, and delete the old one.")
    if os.path.lexists(new):
        raise HostError(f"{os.path.basename(new)} is there already. Choose another name.")
    os.rename(item.path, new)


def delete(h, item):
    """For good, a folder with all that is in it. The window has said before how much that is, see Commander.delete()."""
    if item.packed:
        if why := fixed(item.path):
            raise HostError(why)
        image_files.change("delete", *image_files.box_of(item.path))
        return
    if os.access(os.path.dirname(item.path), os.W_OK) and not item.path.startswith("/dev/"):
        if item.kind == "folder" and not os.path.islink(item.path):
            # A drive that is mounted somewhere in it is not a part of this folder. Deleting would empty it, too
            if drives := inside(h, item)[0].drives:
                raise HostError(f"Another drive is mounted in it, at {drives[0]}. Unmount that first.")
            shutil.rmtree(item.path)            # it never follows a link out of the folder
        else:
            os.unlink(item.path)
    else:
        _volume(h, item.path).delete(0)


def warning(item, doing):
    """What happens to the VMs that have this disk, before it is moved, renamed or deleted. "" when none has it. doing: "delete", or anything else."""
    if not item.users:
        return ""
    names = " and ".join(item.users)
    disk = "a disk in this folder" if item.kind == "folder" else "a disk among these" if item.kind == "many" else "this disk"
    if doing == "delete":
        text = f"{names} {'use' if len(item.users) > 1 else 'uses'} {disk}. Without it, {'they' if len(item.users) > 1 else 'the VM'} can't start any more, and everything on it is lost."
    else:
        text = f"{names} {'use' if len(item.users) > 1 else 'uses'} {disk} and will not find it any more. Until you give {'them' if len(item.users) > 1 else 'the VM'} the new place under Disks, {'they' if len(item.users) > 1 else 'it'} can't start."
    if item.on:
        text += f" {' and '.join(item.on)} {'are' if len(item.on) > 1 else 'is'} on now, and what it writes from now on is lost at the next shutdown. Shut it down first."
    return text
