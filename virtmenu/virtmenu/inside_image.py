"""Looks into disk images for the file manager, and changes files in them. Runs as root, because libguestfs needs the kernel, which Ubuntu lets nobody else read.

The window starts this once with the person's password (virtmenu-gpu look-image) and then asks line by line, in JSON, like inside_backup.py, whose code does the reading. The other end
is image_files.py. It ends when the window closes its end.

An image is opened read-only until something is to be changed in it. libguestfs then reads through a layer of its own, which takes no lock: a VM that uses the image isn't disturbed and can
start at any time. For a change it is opened again for writing. QEMU's lock then keeps every VM away, and refuses the change when a VM has the image. Files on this computer are read and
written with the rights of the person who asked."""
import contextlib
import json
import os
import posixpath
import queue
import stat
import threading

from . import disk_use, image_layers
from .core import HostError, human
from .inside_backup import Inside, as_person, entries

FORMS = ("raw", "qcow2", "vdi", "vmdk", "vpc", "vhdx", "qed", "parallels", "qcow")
ASLEEP = ("This part of the disk can only be read now. Windows does that when it did not shut down completely (Fast Startup): start the VM, hold Shift while you click Shut down, and try again. "
          "A damaged file system is the other reason.")


class Unopened(HostError):
    """An image doesn't open. text: for the person. more: what libguestfs said, for the log."""
    def __init__(self, text, more):
        super().__init__(text)
        self.more = more


class Image(Inside):
    """An opened disk image. Inside has the reading: look(), list() and copy()."""

    def __init__(self, path, form, write, uid, tell=lambda _now: None):
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise HostError(f"{path} is no file.")
        form = form or image_layers.kind_of(path)
        if form not in FORMS:
            raise HostError(f"virtual-virtman can't look into this format: {form}.")
        # QEMU's lock is not enough: VirtualBox has none, and a VM can have a raw image that is marked as shared
        if write and (who := [x[1] for x in disk_use.programs(path)]):
            raise HostError(f"{' and '.join(dict.fromkeys(who))} {'have' if len(set(who)) > 1 else 'has'} {os.path.basename(path)} open. Two that write to one disk destroy it, so nothing was changed.")
        import guestfs
        os.environ.setdefault("LIBGUESTFS_BACKEND", "direct")
        self.path, self.write, self.uid, self.on, self.g = path, write, uid, None, guestfs.GuestFS(python_return_dict=True)
        self.before, self.size, self.tell = [0, 0], 0, tell      # for the progress inside of a large file
        try:
            self.g.add_drive_opts(path, format=form, readonly=not write)
            self.g.launch()
            self.g.set_event_callback(self._moved, guestfs.EVENT_PROGRESS)
            self.drives = {d: k for d, k in self.g.list_filesystems().items()}
        except RuntimeError as e:
            self.g.close()
            raise Unopened(f"{os.path.basename(path)} can't be opened" + (" for changes" if write else "") + f". {self.why(form, write)}", str(e)) from e

    @staticmethod
    def why(form, write):
        """What can be behind an image that doesn't open. libguestfs only says that its small system did not start, and how to look for a fault in it. That is for the log, see serve()."""
        return ("It is a snapshot of VirtualBox, a VM uses it, or it is damaged." if form == "vdi" else "A VM or another program uses it, or it is damaged." if write else
                "It may be damaged, or an image that it builds on is not there any more.")

    def _moved(self, _event, _handle, _buf, numbers):
        """libguestfs tells how far a file is."""
        if len(numbers) == 4 and numbers[3]:
            self.tell(dict(files=self.before[0], bytes=self.before[1] + int(self.size * numbers[2] / numbers[3])))

    def mount(self, n):
        if self.on != n:
            self.g.umount_all()
            self.on = None
            (self.g.mount if self.write else self.g.mount_ro)(list(self.drives)[n], "/")
            self.on = n

    def list(self, n, path):
        """The same as in a backup. A link also says where it leads."""
        out = super().list(n, path)
        for e in out:
            if e["other"]:
                e["link"] = self._ask(lambda e=e: self.g.readlink(posixpath.join(path, e["name"])), "")
        return out

    def amount(self, n, paths):
        """(files, bytes) of these files and folders with all that is in them."""
        self.mount(n)
        files = size = 0
        rest = []
        for p in paths:
            s = self.g.lstatns(p)
            if stat.S_ISDIR(s["st_mode"]):
                rest.append(p)
            else:
                files, size = files + 1, size + s["st_size"]
        while rest:
            at = rest.pop()
            for e in entries(self.g, at):
                if e["dir"]:
                    rest.append(posixpath.join(at, e["name"]))
                else:
                    files, size = files + 1, size + e["size"]
        return files, size

    def put(self, n, source, to, name, tell, need=0):
        """Copy a file or a whole folder of this computer into the folder to of the image. Returns (files, bytes, [what was left out and why]). Nothing is ever written over.
        need: how many bytes it is, to say before the copy when there is no room."""
        self.mount(n)
        g, top, done, left = self.g, posixpath.join(to, name), self.before, []
        done[:] = 0, 0
        if g.is_file(top) or g.is_dir(top) or g.is_symlink(top):
            raise HostError(f"{name} is there already. Choose another name.")
        room = self._ask(lambda: g.statvfs("/"), None)
        if room and need > room["bavail"] * room["frsize"]:
            raise HostError(f"It needs {human(need)}, and only {human(room['bavail'] * room['frsize'])} are free on that disk.")
        own = g.statns(to)

        def like(path, st):
            """Give it the time and the rights of the original, and the owner of the folder it is in: the person in the VM is somebody else than the one here. FAT and NTFS know less, which is fine."""
            for fn in (lambda: g.chown(own["st_uid"], own["st_gid"], path), lambda: g.chmod(stat.S_IMODE(st.st_mode) & 0o777, path),
                       lambda: g.utimens(path, int(st.st_atime), 0, int(st.st_mtime), 0)):
                self._ask(fn, None)

        def one(path, target):
            with as_person(self.uid):
                st = os.lstat(path)
                names = os.listdir(path) if stat.S_ISDIR(st.st_mode) else ()
                leads = os.readlink(path) if stat.S_ISLNK(st.st_mode) and path != source else ""
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK) if not leads and stat.S_ISREG(os.stat(path).st_mode) else -1
            if names or stat.S_ISDIR(st.st_mode):
                g.mkdir(target)
                for x in names:
                    try:
                        one(os.path.join(path, x), posixpath.join(target, x))
                    except OSError as e:        # it can't be read here. The others still go
                        left.append(f"{x}: {e.strerror}")
                like(target, st)
            elif fd >= 0:
                try:
                    st = os.fstat(fd)
                    self.size = st.st_size
                    g.upload(f"/dev/fd/{fd}", target)
                finally:
                    os.close(fd)
                done[0], done[1], self.size = done[0] + 1, done[1] + st.st_size, 0
                like(target, st)
                tell(dict(files=done[0], bytes=done[1]))
            elif leads:
                try:
                    g.ln_s(leads, target)
                except RuntimeError:
                    left.append(f"{os.path.basename(path)}: this file system has no links")
            else:
                left.append(f"{os.path.basename(path)}: neither a file nor a folder")
        try:
            one(source, top)
        except BaseException:                   # nothing half done stays. The disk was full, or the person stopped it
            self._ask(lambda: g.rm_rf(top), None)
            self._ask(g.sync, None)
            raise
        g.sync()
        return done[0], done[1], left

    def copy(self, n, paths, to, tell):
        self.before[:] = 0, 0

        def told(now):
            self.before[:], self.size = (now["files"], now["bytes"]), 0
            tell(now)
        self.mount(n)
        self.size = self._ask(lambda: self.g.lstatns(paths[0])["st_size"], 0)
        return super().copy(n, paths, to, told)

    def delete(self, n, path):
        if posixpath.normpath(path) == "/":
            raise HostError("The whole disk can't be deleted here.")
        self.mount(n)
        self.g.rm_rf(path)                      # never follows a link
        self.g.sync()

    def rename(self, n, path, new):
        self.mount(n)
        if self.g.exists(new) and new.lower() != path.lower():       # mv would write over it. Another way to write the same name is fine
            raise HostError(f"{posixpath.basename(new)} is there already. Choose another name.")
        self.g.mv(path, new)
        self.g.sync()

    def mkdir(self, n, path):
        self.mount(n)
        self.g.mkdir(path)
        own = self.g.statns(posixpath.dirname(path))
        self._ask(lambda: self.g.chown(own["st_uid"], own["st_gid"], path), None)
        self.g.sync()


class Given(Exception):
    """The person pressed Stop. Neither a RuntimeError nor an OSError, because those only count for one file."""


class Images:
    """All images that are open now, and the answers to the window."""

    def __init__(self, say, uid):
        self.say, self.uid, self.open = say, uid, {}
        self.stop = threading.Event()

    def now(self, told):
        """How far a copy is. Called after each file, so this is also where it ends when it was stopped."""
        if self.stop.is_set():
            raise Given
        self.say(dict(now=told))

    def image(self, path, form="", write=False):
        """The opened image. One that is open for changes also serves for reading."""
        at = self.open.get(path)
        if at and (at.write or not write):
            return at
        if at:
            self.close(path)
        self.open[path] = at = Image(path, form, write, self.uid, lambda told: self.say(dict(now=told)))
        return at

    def close(self, path):
        if at := self.open.pop(path, None):
            at.close()                          # writes everything to the disk first

    def answer(self, a):
        do, path = a["do"], os.path.realpath(a.get("path", "/"))
        if do == "close":
            self.close(path)
            return dict(ok=True)
        it = self.image(path, a.get("form", ""), bool(a.get("write")))
        n, at = int(a.get("drive", 0)), a.get("at", "/")
        if do == "open":
            return dict(drives=it.look())
        if do == "list":
            return dict(list=it.list(n, at))
        if do == "amount":
            files, size = it.amount(n, a["paths"])
            return dict(files=files, bytes=size)
        if do in ("copy", "put"):
            files, size, left = it.copy(n, a["paths"], a["to"], self.now) if do == "copy" else it.put(n, a["source"], at, a["name"], self.now, int(a.get("need", 0)))
            return dict(files=files, bytes=size, left=left[:200], more=max(0, len(left) - 200))
        if do in ("delete", "mkdir"):
            getattr(it, do)(n, at)
        elif do == "rename":
            it.rename(n, at, a["new"])
        else:
            raise HostError(f"Unknown order: {do}")
        return dict(ok=True)


def serve(asked, say, uid):
    """Answer the window until it closes its end. asked: lines of JSON. say: a function that sends one answer. The lines are read beside the work, so that "stop" is heard during a long copy."""
    try:
        import guestfs  # noqa: F401
    except ImportError:
        say(dict(error="Install the python3-guestfs package to look into a disk image."))
        return 1
    them, lines = Images(say, uid), queue.Queue()

    def listen():
        for line in asked:
            a = json.loads(line)
            if a["do"] == "stop":
                them.stop.set()
                for at in list(them.open.values()):
                    at.g.user_cancel()          # may be called while another thread works with it
            else:
                lines.put(a)
        lines.put(None)
    threading.Thread(target=listen, daemon=True).start()
    try:
        while (a := lines.get()) is not None:
            them.stop.clear()
            try:
                said = them.answer(a)
                say(dict(stopped=True) if them.stop.is_set() and a["do"] in ("copy", "put") else said)
            except (Given, HostError, RuntimeError, OSError, UnicodeError) as e:
                if at := them.open.get(os.path.realpath(a.get("path", "/"))):
                    at.on = None                # whatever is mounted now, begin anew
                text = getattr(e, "strerror", None) or str(e)
                say(dict(stopped=True) if them.stop.is_set() else dict(error=ASLEEP if "ead-only file system" in text else text, log=getattr(e, "more", "")))
    finally:
        for path in list(them.open):
            with contextlib.suppress(Exception):       # the next one must be closed as well
                them.close(path)
    return 0
