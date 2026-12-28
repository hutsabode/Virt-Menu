"""Floppies and USB sticks that are files: making blank ones, copying files into them, and finding the next one of a set."""
import os
import re
import struct

from . import core, discs

FOLDER = os.path.expanduser("~/virtmenu-media")
FLOPPY = {"720": "720 KB", "1440": "1.44 MB", "2880": "2.88 MB"}
STICK = {"64": "64 MB", "512": "512 MB", "2000": "2 GB", "16000": "16 GB", "32000": "32 GB"}
START = 1 << 20             # where the partition of a new stick begins
# openSUSE has set mtools to write DOS names in small letters. A name shall look the same on every system, and as DOS itself shows it.
os.environ["MTOOLS_LOWER_CASE"] = "0"


def new_name(folder, stem, ext="img"):
    """The first free file name such as floppy.img, floppy-2.img."""
    names = [f"{stem}.{ext}", *(f"{stem}-{i}.{ext}" for i in range(2, 9999))]
    return next(os.path.join(folder, n) for n in names if not os.path.lexists(os.path.join(folder, n)))


def make_floppy(path, kind="1440"):
    """An empty, formatted floppy."""
    _create(path, int(kind) * 1024)
    return _or_remove(path, lambda: core.tool(["mformat", "-i", path, "-f", kind, "::"]))


def make_stick(path, mb):
    """An empty USB stick with one partition that DOS, Windows, Linux and macOS can read."""
    size = int(mb) * 1000 * 1000 // 512 * 512
    _create(path, size)
    fat = "16" if size < 1 << 31 else "32"
    sectors = (size - START) // 512

    def fill():
        # The numbers for cylinders and heads are the usual "too large, look at the sector numbers"
        entry = struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", 0x0e if fat == "16" else 0x0c, b"\xfe\xff\xff", START // 512, sectors)
        with open(path, "r+b") as f:
            f.seek(446)
            f.write(entry + bytes(48) + b"\x55\xaa")
        core.tool(["mkfs.vfat", "-F", fat, "-n", "STICK", "-h", str(START // 512), "--offset", str(START // 512), path, str(sectors // 2)])
    return _or_remove(path, fill)


def _create(path, size):
    """Make an empty file of this size. It takes no room on the disk until something is written to it."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "xb") as f:             # never over a file that is there already
            f.truncate(size)
    except FileExistsError:
        raise core.HostError(f"{path} is there already. Choose another name.") from None
    except OSError as e:
        raise core.HostError(f"{path} cannot be made: {e.strerror}.") from None


def _or_remove(path, work):
    """Fill a new file. When that fails, the file goes again, or a broken image would lie about under a good name."""
    try:
        work()
    except Exception:
        os.remove(path)
        raise
    return path


def inside(path):
    """The image as mtools wants it: with the place of the first partition that DOS could read, if there are partitions."""
    with open(path, "rb") as f:
        head = f.read(512)
    if len(head) == 512 and head[510:] == b"\x55\xaa" and head[54:59] not in (b"FAT12", b"FAT16") and head[82:87] != b"FAT32":
        for i in range(4):
            kind, start = head[446 + 16 * i + 4], struct.unpack_from("<I", head, 446 + 16 * i + 8)[0]
            if kind in (0x01, 0x04, 0x06, 0x0b, 0x0c, 0x0e, 0xef) and start:
                return f"{path}@@{start * 512}"
    return path


def copy_in(path, files):
    """Copy files and folders of this computer into an image. No VM may be using it."""
    if not os.access(path, os.R_OK | os.W_OK):
        raise core.HostError(f"You may not write to {path}. Copy it into your home folder and use the copy.")
    core.tool(["mcopy", "-s", "-o", "-m", "-i", inside(path), *files, "::/"])


def listing(path):
    """What is in an image, one name per line, or None when it cannot be read as a DOS disk."""
    try:
        return [x for x in core.tool(["mdir", "-b", "-i", inside(path), "::/"], timeout=20).replace("::/", "").splitlines() if x.strip()]
    except (core.HostError, OSError):
        return None


def set_of(path):
    """The images that belong to the same set as this one: those of the same kind in its folder, in the order of their numbers."""
    folder, kind = os.path.dirname(path), discs.medium(path)
    try:
        names = [n for n in os.listdir(folder) if n.lower().endswith((".img", ".ima", ".vfd", ".flp", ".dsk", ".iso", ".raw")) or os.path.join(folder, n) == path]
    except OSError:
        return [path]
    names.sort(key=lambda n: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", n)])
    return [p for p in (os.path.join(folder, n) for n in names) if p == path or discs.medium(p) == kind][:200]
