"""Looks into a backup and copies single files out of it. Runs as root, because libguestfs needs the kernel, which Ubuntu lets nobody else read.

Most of the time nobody wants a whole VM back, but one document that was deleted last week. The window starts this once with the person's password (virtmenu-gpu look-in FOLDER) and then
asks it line by line, in JSON, so that a click on a folder is answered at once. It ends when the window closes its end. The backup is only read, and what is copied out is written with the
rights of the person who asked, so it belongs to them and goes nowhere where they may not write."""
import contextlib
import json
import os
import posixpath
import pwd
import stat

from . import backup
from .core import HostError

NO_FILES = {"swap": "swap space", "crypto_LUKS": "encrypted (LUKS)", "BitLocker": "encrypted (BitLocker)", "unknown": "not readable", "": "not readable", "LVM2_member": "a part of LVM"}


def entries(g, path):
    """[dict(name, dir, size, at, other)] of a folder, folders first. other: neither a file nor a folder, such as a link."""
    names = [n for n in g.ls(path) if n not in (".", "..") and "/" not in n]
    out = []
    for name, s in zip(names, g.lstatnslist(path, names) if names else (), strict=True):
        kind = stat.S_IFMT(s["st_mode"])
        out.append(dict(name=name, dir=kind == stat.S_IFDIR, size=s["st_size"], at=s["st_mtime_sec"], other=kind not in (stat.S_IFDIR, stat.S_IFREG)))
    return sorted(out, key=lambda e: (not e["dir"], e["name"].lower()))


def free_name(path):
    """The same name, or with a number when it is taken, so that nothing is ever written over."""
    base, end = os.path.splitext(path)
    n = 2
    while os.path.lexists(path):
        path, n = f"{base} ({n}){end}", n + 1
    return path


@contextlib.contextmanager
def as_person(uid):
    """Write with the rights of this person."""
    if os.geteuid() or not uid:
        yield
        return
    who = pwd.getpwuid(uid)
    groups = os.getgroups()
    os.setgroups(os.getgrouplist(who.pw_name, who.pw_gid))
    os.setegid(who.pw_gid)
    os.seteuid(uid)
    try:
        yield
    finally:
        os.seteuid(0)
        os.setegid(0)
        os.setgroups(groups)


class Inside:
    """An opened backup."""

    def __init__(self, folder, uid):
        """Start the small system that libguestfs reads the disks with."""
        note = backup._read(os.path.join(folder, backup.NOTE), {})
        if not note.get("uuid"):
            raise HostError(f"{folder} is not a complete backup, or the system can't read this drive. Then copy the backup's folder to another drive first, and choose that one.")
        try:
            import guestfs
        except ImportError:
            raise HostError("Install the python3-guestfs package to look into a backup.") from None
        os.environ.setdefault("LIBGUESTFS_BACKEND", "direct")
        self.uid, self.on, self.g = uid, None, guestfs.GuestFS(python_return_dict=True)
        for d in note["disks"]:
            path = os.path.join(folder, os.path.basename(d["file"]))
            backup.image_info(path)
            self.g.add_drive_opts(path, format="qcow2", readonly=True)
        self.g.launch()
        self.drives = self.g.list_filesystems()             # {device: file system}, in the order of the disks

    def look(self):
        """The parts of the disks that hold files, as (number, words), and those that can't be read with the reason."""
        g, out = self.g, []
        for n, (dev, kind) in enumerate(self.drives.items()):
            size = self._ask(lambda dev=dev: g.blockdev_getsize64(g.mountable_device(dev)), 0)
            if self._ask(lambda dev=dev: g.pread_device(g.mountable_device(dev), 11, 0), b"")[3:11] == b"-FVE-FS-":
                kind = "BitLocker"
            name = self._ask(lambda dev=dev: g.vfs_label(dev), "")
            out.append(dict(n=n, name=name, kind=kind, size=size, why=NO_FILES.get(kind, "")))
        return out

    @staticmethod
    def _ask(fn, otherwise):
        try:
            return fn()
        except RuntimeError:
            return otherwise

    def mount(self, n):
        """Open one part of the disks. One at a time, so that a path means the same in all of them."""
        if self.on != n:
            self.g.umount_all()
            self.on = None
            self.g.mount_ro(list(self.drives)[n], "/")
            self.on = n

    def list(self, n, path):
        self.mount(n)
        return entries(self.g, path)

    def copy(self, n, paths, to, tell):
        """Copy files and whole folders out. Returns (files, bytes, [what was left out and why])."""
        self.mount(n)
        g, done, left, mine = self.g, [0, 0], [], lambda: as_person(self.uid)

        def one(path, e, target):
            if e["other"]:
                left.append(f"{path}: a link or a device, not a file")
                return
            try:
                if e["dir"]:
                    with mine():
                        os.mkdir(target)
                    for x in entries(g, path):
                        one(posixpath.join(path, x["name"]), x, os.path.join(target, x["name"]))
                else:
                    with mine():
                        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                    try:                        # libguestfs gets the open file, because it needs its own rights for everything else that it does
                        g.download(path, f"/dev/fd/{fd}")
                    finally:
                        os.close(fd)
                    done[0], done[1] = done[0] + 1, done[1] + e["size"]
                    tell(dict(files=done[0], bytes=done[1]))
                with mine():
                    os.utime(target, (e["at"], e["at"]))
            except (RuntimeError, OSError) as x:    # one damaged file doesn't keep the others
                left.append(f"{path}: {x}")
        for path in paths:
            e = next((x for x in entries(g, posixpath.dirname(path)) if x["name"] == posixpath.basename(path)), None)
            if e:
                with mine():
                    target = free_name(os.path.join(to, e["name"]))
                one(path, e, target)
        return done[0], done[1], left

    def close(self):
        with contextlib.suppress(RuntimeError):
            self.g.shutdown()
        self.g.close()


def serve(folder, asked, say, uid):
    """Answer the window until it closes its end. asked: lines of JSON. say: a function that sends one answer."""
    try:
        it = Inside(folder, uid)
    except (HostError, RuntimeError, OSError) as e:
        say(dict(error=str(e)))
        return 1
    try:
        say(dict(drives=it.look()))
        for line in asked:
            a = json.loads(line)
            try:
                if a["do"] == "list":
                    say(dict(list=it.list(int(a["drive"]), a["path"])))
                elif a["do"] == "copy":
                    files, size, left = it.copy(int(a["drive"]), a["paths"], a["to"], lambda now: say(dict(now=now)))
                    say(dict(copied=dict(files=files, bytes=size, left=left[:200], more=max(0, len(left) - 200))))
            except (RuntimeError, OSError) as e:
                it.on = None
                say(dict(error=str(e)))
    finally:
        it.close()
    return 0
