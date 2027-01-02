"""Files that hold other files, for the file manager: each opens like a folder.

    .iso            7z reads it, with the person's own rights. It can't be changed.
    .ova, .box      A .tar with the disks of a machine. Python reads it. It isn't changed either.
    .vbox, .ovf     They only name the disks of a machine. Those are listed, and each opens in turn.
    disk images     qcow2, VDI, VMDK, VHD, VHDX, raw and so on. libguestfs reads and changes them. That takes the rights of the system, so there is a program of its own, see inside_image.py.

.zip files are in folders.py. A path goes on behind the file: /home/me/disk.vdi/Partition 2 (NTFS, 60 GiB)/Users. A disk with a single part shows its files at once.

No GTK here. Everything that asks the root program can take seconds, so it is not for the thread of the window."""
import functools
import json
import os
import re
import select
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time

from . import core, debug, dos_files, permission, virtualbox
from .core import HostError
from .image_layers import Stopped

DISC, TAR, MACHINE, IMAGE = "disc", "tar", "machine", "image"
ENDS = {".iso": DISC, ".ova": TAR, ".box": TAR, ".vbox": MACHINE, ".ovf": MACHINE}
PIECE = 1 << 20
IDLE = 60                                       # seconds until a disk that nobody looks at is closed
NAMES = {"ntfs": "NTFS", "vfat": "FAT", "exfat": "exFAT", "btrfs": "Btrfs", "xfs": "XFS", "iso9660": "CD", "udf": "UDF", "crypto_LUKS": "encrypted"}


def box_of(place):
    """(path of the file that holds others, the place in it) for a place that is in one, or None for an ordinary folder. The place is "" for the file itself."""
    if not place.startswith("/") or os.path.isdir(place):
        return None
    at = place.rstrip("/")
    while len(at) > 1:
        if os.path.isfile(at):
            return at, place.rstrip("/")[len(at) + 1:]
        if os.path.isdir(at):
            return None
        at = os.path.dirname(at)
    return None


def way(path):
    """How this file is read: one of the four words above."""
    how = ENDS.get(os.path.splitext(path)[1].lower(), IMAGE)
    return IMAGE if how == DISC and not os.access(path, os.R_OK) else how        # a disc in a storage pool, which only the system may read


def changes(path):
    """Whether files in it can be changed."""
    return way(path) == IMAGE and not path.lower().endswith(".iso")


# -- the root program --------------------------------------------------------------

class Door:
    """The connection to the root program. One order at a time. The person gives the password when it starts, and it stays while somebody needs it."""

    def __init__(self):
        self.lock, self.child, self.wrong = threading.RLock(), None, None
        self.open = {}                          # {path of an image: whether it is open for changes}
        self.parts = {}                         # {path: what look() said about its parts}
        self.wanted = {}                        # {who: the images that they show}
        self.busy = 0                           # pieces of work that go on
        self.last, self.watch = 0, None

    def ask(self, told=None, stopped=None, **what):
        """Give an order and wait for the answer. told(files, bytes): how far it is. stopped(): whether to give it up."""
        with self.lock:
            self.last = time.monotonic()
            if self.child is None or self.child.poll() is not None:
                self._begin()
            try:
                return self._ask(told, stopped, what)
            finally:
                self.last = time.monotonic()

    def _begin(self):
        self._end()
        self.wrong = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
        self.child = permission.popen("look-image", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.wrong, bufsize=0)
        self.rest = b""
        if self.watch is None or not self.watch.is_alive():
            self.watch = threading.Thread(target=self._idle, daemon=True)
            self.watch.start()

    def _ask(self, told, stopped, what):
        asked = False
        try:
            self._send(what)
            while True:
                if stopped and stopped() and not asked:
                    self._send(dict(do="stop"))
                    asked = True
                line = self._line()
                if line is None:
                    continue
                try:
                    said = json.loads(line)
                except ValueError:              # a library that talks
                    debug.log.info("Looking into an image: %s", line)
                    continue
                if "now" in said:
                    if told:
                        told(said["now"]["files"], said["now"]["bytes"])
                elif said.get("stopped"):
                    raise Stopped("It was stopped.")
                elif "error" in said:
                    if said.get("log"):         # too technical for the message, but it helps to find a fault
                        debug.log.warning("%s", said["log"])
                    raise HostError(said["error"])
                else:
                    return said
        except (BrokenPipeError, EOFError):
            code = self.child.wait()
            self.wrong.seek(0)
            text = self.wrong.read().strip()
            debug.log.warning("The program that looks into images ended with %s: %s", code, text)
            self._end()
            raise HostError("The password was not entered." if code in (126, 127) else text[-600:] or "The program that reads the disk ended.") from None

    def _send(self, what):
        self.child.stdin.write(json.dumps(what).encode() + b"\n")

    def _line(self):
        """The next line, or None when there is none yet, so that Stop is seen meanwhile."""
        if b"\n" not in self.rest:
            if not select.select([self.child.stdout], [], [], 0.3)[0]:
                return None
            some = os.read(self.child.stdout.fileno(), 1 << 16)
            if not some:
                raise EOFError
            self.rest += some
            if b"\n" not in self.rest:
                return None
        line, _nl, self.rest = self.rest.partition(b"\n")
        return line.decode()

    def _end(self):
        """End the program. It writes everything to the disks first."""
        child, self.child = self.child, None
        self.open.clear()
        self.parts.clear()
        if child:
            child.stdin.close()
            try:
                child.wait(30)
            except subprocess.TimeoutExpired:
                debug.log.warning("The program that looks into images does not end.")
            child.stdout.close()
        if self.wrong:
            self.wrong.close()
            self.wrong = None

    def image(self, path, form="", write=False):
        """Open an image, and return its parts. One that is open already stays so, unless it has to be opened for changes."""
        with self.lock:
            if self.child is None or self.child.poll() is not None:
                self.open.clear()
            if path not in self.open or write and not self.open[path]:
                self.open.pop(path, None)
                self.parts[path] = self.ask(do="open", path=path, form=form, write=write)["drives"]
                self.open[path] = write
            return self.parts[path]

    def close(self, path):
        with self.lock:
            if path in self.open and self.child and self.child.poll() is None:
                self.open.pop(path)
                self.ask(do="close", path=path)

    def _idle(self):
        """Close what nobody looks at any more, and what was open for changes for a while: until then no VM can start with that disk."""
        while self.child:
            time.sleep(2)
            if not self.busy and self.lock.acquire(blocking=False):
                try:
                    seen = set().union(*self.wanted.values()) if self.wanted else set()
                    late = time.monotonic() - self.last > IDLE
                    if not seen and self.child:
                        self._end()
                    else:
                        for path, write in list(self.open.items()):
                            if path not in seen or write and late:
                                self.close(path)
                except (HostError, OSError) as e:
                    debug.log.warning("An image was not closed: %s", e)
                finally:
                    self.lock.release()

    def before_start(self):
        """A VM starts: let go of the disks that are open for changes. During a copy into one, the start is refused, and says who has the disk."""
        if any(self.open.values()) and not self.busy and self.lock.acquire(timeout=10):
            try:
                for path in [p for p, write in self.open.items() if write]:
                    self.close(path)
            except HostError as e:
                debug.log.warning("An image was not closed before a VM started: %s", e)
            finally:
                self.lock.release()


door = Door()
core.BEFORE_START.append(door.before_start)


class Work:
    """with Work(): the disks stay open between the steps of a longer piece of work, or the person would have to give the password again."""
    def __enter__(self):
        door.busy += 1

    def __exit__(self, *_error):
        door.busy -= 1


# -- disk images ----------------------------------------------------------------------

def part_names(parts):
    """{name: part} of the parts of a disk, as they are listed. The number comes first, because two can be equal otherwise."""
    out = {}
    for p in parts:
        about = ", ".join(x for x in (p["name"].replace("/", "-"), NAMES.get(p["kind"], p["kind"]), core.human(p["size"]) if p["size"] else "") if x)
        out[f"Partition {p['n'] + 1} ({about})"] = p
    return out


def _part(path, inside, form="", write=False):
    """(number of the part of the disk, the path in it) of a place in an image. (None, "") is the list of the parts."""
    parts = door.image(path, form, write)
    if not parts:
        raise HostError(f"Nothing that can be read is on {os.path.basename(path)}. It is empty, encrypted, or has a file system that Linux doesn't know.")
    if len(parts) == 1:
        if parts[0]["why"]:
            raise HostError(f"What is on {os.path.basename(path)} can't be shown: {parts[0]['why']}.")
        return 0, "/" + inside
    if not inside:
        return None, ""
    first, _slash, rest = inside.partition("/")
    # By the number: the label can have been changed since
    number = re.match(r"Partition (\d+)", first)
    if not number or not 0 < int(number[1]) <= len(parts):
        raise HostError(f"There is no {first} on {os.path.basename(path)}.")
    return int(number[1]) - 1, "/" + rest


# -- .iso and .tar ------------------------------------------------------------------------

@functools.lru_cache(8)
def _all_in(path, _mark):
    """{name: size, or None for a folder} of everything in an .iso or .tar. _mark: changes with the file, so that the list isn't an old one."""
    out = {}
    if way(path) == TAR:
        try:
            with tarfile.open(path) as t:
                for m in t:
                    if name := dos_files._safe(m.name):
                        out[name] = None if m.isdir() else m.size
        except (tarfile.TarError, EOFError, OSError) as e:
            raise HostError(f"{os.path.basename(path)} can't be read: {e}.") from e
    else:
        r = subprocess.run(["7z", "l", "-slt", "-ba", "--", path], capture_output=True, text=True, errors="surrogateescape", check=False)
        for block in r.stdout.split("\n\n"):
            facts = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
            if name := facts.get("Path", "").strip("/"):
                out[name] = None if facts.get("Folder") == "+" or facts.get("Attributes", "").startswith("D") else int(facts.get("Size") or 0)
        if not out and r.returncode:
            raise HostError(f"{os.path.basename(path)} can't be read as a disc.")
    for name in list(out):                      # folders that are not named themselves
        while "/" in name:
            name = name.rpartition("/")[0]
            out.setdefault(name, None)
    return out


def _mark(path):
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size


# -- for folders.py: the same words for all of them -----------------------------------------

def look(path, inside, form=""):
    """[(name, kind, size)] of a place in such a file. kind: "folder", "" for a file, "link", or why a part of a disk can't be opened."""
    how = way(path)
    if how == IMAGE:
        n, at = _part(path, inside, form)
        if n is None:
            return [(name, p["why"] or "folder", p["size"]) for name, p in part_names(door.image(path)).items()]
        return [(e["name"], "folder" if e["dir"] else "link" if e.get("link") else "device" if e["other"] else "", e["size"]) for e in door.ask(do="list", path=path, drive=n, at=at)["list"]]
    there = _all_in(path, _mark(path))
    if inside and there.get(inside, 0) is not None:
        raise HostError(f"There is no folder {inside} in {os.path.basename(path)}.")
    start = inside + "/" if inside else ""
    return [(name[len(start):], "folder" if size is None else "", size or 0) for name, size in there.items() if name.startswith(start) and "/" not in name[len(start):]]


def disks_of(path):
    """The files with the disks of a machine, from its .vbox or .ovf file."""
    try:
        m = virtualbox.read_vbox(path) if path.lower().endswith(".vbox") else virtualbox.read_ovf(path)
    except (KeyError, ValueError, SyntaxError) as e:
        raise HostError(f"{os.path.basename(path)} can't be read: {e}") from e
    return list(dict.fromkeys(x["file"] for d in m["disks"] for x in d["layers"]))


def amount(path, inside, folder=True):
    """(files, bytes) of a file or folder in it."""
    if way(path) == IMAGE:
        n, at = _part(path, inside)
        if n is None:
            raise HostError("Open one of its partitions first.")
        said = door.ask(do="amount", path=path, drive=n, paths=[at])
        return said["files"], said["bytes"]
    some = [size for name, size in _all_in(path, _mark(path)).items() if size is not None and (name == inside or folder and name.startswith(inside + "/"))]
    return len(some), sum(some)


def take(path, inside, where, told, stopped):
    """Copy a file or folder out of it into the folder where, which belongs to this work alone. Returns (its path there, [what was left out and why])."""
    name, how = inside.rpartition("/")[2], way(path)
    if stopped():
        raise Stopped("It was stopped.")
    files, whole = amount(path, inside)
    if whole > (free := shutil.disk_usage(where).free):
        raise HostError(f"It needs {core.human(whole)}, and only {core.human(free)} are free in {where}.")
    made = os.path.join(where, name)
    if how == IMAGE:
        n, at = _part(path, inside)
        if at == "/":
            raise HostError("Open the partition, and copy what is in it.")
        said = door.ask(lambda _files, done: told("Copying", min(100, done * 100 / (whole or 1))), stopped, do="copy", path=path, drive=n, paths=[at], to=where)
        if not os.path.lexists(made):
            raise HostError("; ".join(said["left"]) or f"{name} is not there any more.")
        return made, said["left"] + ([f"and {said['more']} more"] if said["more"] else [])
    if how == TAR:
        done = 0
        with tarfile.open(path) as t:
            for m in t:
                own = dos_files._safe(m.name)
                if own != inside and not own.startswith(inside + "/"):
                    continue
                to = os.path.join(where, name, own[len(inside) + 1:]).rstrip("/")
                os.makedirs(to if m.isdir() else os.path.dirname(to), exist_ok=True)
                if not m.isfile():
                    continue
                with t.extractfile(m) as f, open(to, "xb") as g:
                    while some := f.read(PIECE):
                        if stopped():
                            raise Stopped("It was stopped.")
                        g.write(some)
                        done += len(some)
                        told("Copying", done * 100 / (whole or 1))
                os.utime(to, (m.mtime, m.mtime))
        return made, []
    # 7z makes the folders above it as well. -spd: a name with a star in it is only a name
    with subprocess.Popen(["7z", "x", "-y", "-spd", "-bd", "-bso0", "-bsp1", f"-o{where}/x", "--", path, inside], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as p:
        said = b""
        while True:
            if stopped():
                p.kill()
                raise Stopped("It was stopped.")
            if not select.select([p.stdout], [], [], 0.3)[0]:
                continue
            some = os.read(p.stdout.fileno(), 4096)
            if not some:
                break
            said = (said + some)[-3000:]
            if far := re.findall(rb"(\d+)%", some):
                told("Copying", int(far[-1]))
    if p.returncode:
        raise HostError(re.sub(r"\s+", " ", said.decode(errors="replace")).strip()[-300:] or "7z could not read it.")
    os.rename(os.path.join(where, "x", inside), made)
    return made, []


def put(source, path, inside, name, told, stopped):
    """Copy a file or folder of this computer into a place in an image. Returns [what was left out and why]."""
    n, at = _writable(path, inside)
    whole = sum(os.lstat(os.path.join(d, f)).st_size for d, _n, files in os.walk(source) for f in files) if os.path.isdir(source) else os.path.getsize(source)
    said = door.ask(lambda _files, done: told("Copying", min(100, done * 100 / (whole or 1))), stopped, do="put", path=path, write=True, drive=n, at=at, source=os.path.abspath(source), name=name, need=whole)
    return said["left"] + ([f"and {said['more']} more"] if said["more"] else [])


def _writable(path, inside):
    if not changes(path):
        raise HostError(f"What is in {os.path.basename(path)} can't be changed.")
    n, at = _part(path, inside, write=True)
    if n is None:
        raise HostError("Open one of its partitions first.")
    return n, at


def change(do, path, inside, **more):
    """delete, mkdir, or rename with new= the whole new place in the image."""
    n, at = _writable(path, inside)
    if "new" in more:
        more["new"] = _part(path, more["new"])[1]
    door.ask(do=do, path=path, write=True, drive=n, at=at, **more)
