"""What is in a folder or a .zip file, for the import into DOSBox. A .zip counts as a folder, because most DOS programs that people keep today are packed like that.

Python reads the list of every .zip, and unpacks those that are packed as usual today. PKZIP 1 from DOS times packed in other ways (Shrink, Reduce and Implode), which only 7z still knows.
The .zip itself is never changed. Where a file goes is worked out here, for both ways: the names in a .zip can say anything, also a place outside the folder that is meant.

There is no GTK in this file. The list that the person sees is in dos_file_list.py."""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile
from typing import NamedTuple

from . import dosbox

PROGRAMS = (".exe", ".com", ".bat")
# Programs that come along with others and are rarely the one that somebody wants to start
HELPERS = re.compile(r"(un)?(setup|inst|config|cfg)|set(sound|snd|blast|main|enh)|snd|sound|read|help|order|catalog|view|list|unzip|pkunzip|dos4g|dos32|cwsdpmi|himem|emm|mouse|ipx|ser(setup)?$|modem|vesa|univbe|deice|patch|update|file_id")
NEAR, PATIENCE = 2000, 1.0                      # after so many files, or seconds, the search for programs in a folder ends, see near()
IMAGES = (".img", ".ima", ".vfd", ".flp", ".dsk", ".iso", ".cue", ".mds", ".ccd")       # what is taken for an image by its name. .bin is not, because many games have files of that name
LISTS = (".cue", ".mds", ".ccd")                # these only describe a CD, whose contents are in the files beside them
DRIVES = {"floppy": "a", "disk": "c", "cd": "d"}   # the kinds of images, and where each goes
OUR_WAYS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA)
WHAT = {"folder": "folder", "program": "program", "floppy": "floppy", "disk": "hard disk", "cd": "CD", "conf": "DOSBox setup", "zip": ".zip file", "": ""}


class Item(NamedTuple):
    """One line of the list. name: with / between folders, and nothing in it that leads elsewhere. info: what Python knows about a file in a .zip, True for one in a folder, and None for a folder itself."""
    name: str
    size: int = 0
    info: object = None

    @property
    def kind(self):
        """A key of WHAT."""
        end = os.path.splitext(self.name)[1].lower()
        if not self.info:
            return "folder"
        if end in PROGRAMS:
            return "program"
        if end == ".conf":
            return "conf"
        if end == ".zip" and self.info is True:     # one in another .zip would have to be unpacked first, so that is a file like any other
            return "zip"
        if end in IMAGES:
            return "cd" if end in (".iso", *LISTS) else "floppy" if self.size % 1024 == 0 and self.size // 1024 in dosbox.FLOPPIES else "disk"
        return ""


def is_zip(path):
    return path.lower().endswith(".zip") and os.path.isfile(path)


def _safe(name):
    """The name without anything that leads out of a folder. Some programs of DOS times wrote \\ between folders, and a drive in front."""
    parts = name.replace("\\", "/").split("/")
    if len(parts[0]) == 2 and parts[0][1] == ":":
        parts = parts[1:]
    return "/".join(x for x in parts if x not in ("", ".", ".."))


def listing(path):
    """Everything in a .zip as a list of Items, folders before what is in them. Folders that a .zip doesn't name itself are there, too. For a folder, see entries()."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
    except (OSError, zipfile.BadZipFile, NotImplementedError, ValueError) as e:
        raise dosbox.DosError(f"{os.path.basename(path)} can't be read as a .zip file: {e}.") from e
    out, names = {}, {}                         # names: {name in small letters: as it came first}
    for info in infos:
        parts, here = _safe(info.filename).split("/"), ""
        # __MACOSX is what a Mac adds beside the real files
        if parts[0] in ("", "__MACOSX") or stat.S_ISLNK(info.external_attr >> 16):     # a link could lead anywhere, and DOS has none
            continue
        folder = info.filename.endswith(("/", "\\"))
        for i, part in enumerate(parts):
            # DOS makes no difference between Game and GAME, and Linux would make two folders of them
            here = names.setdefault(f"{here}/{part}".strip("/").lower(), f"{here}/{part}".strip("/"))
            if i < len(parts) - 1 or folder:
                out.setdefault(here, Item(here))
            elif here not in out or out[here].info:     # a file with the name of a folder can't be there beside it
                out[here] = Item(here, info.file_size, info)
    return sorted(out.values(), key=lambda x: x.name.lower().split("/"))


def entries(path, below=""):
    """What is directly in a folder, all of it: also hidden files, links that lead nowhere, and names that can't be shown. Folders and .zip files come first, and nothing looks into them.
    below: a folder in there, whose name then stands before the names, as in listing()."""
    out = []
    try:
        with os.scandir(os.path.join(path, below)) as found:
            for e in found:
                name = f"{below}/{e.name}" if below else e.name
                try:
                    out.append(Item(name) if e.is_dir() else Item(name, e.stat().st_size, True))
                except OSError:                 # there is something, and that is all that can be known
                    out.append(Item(name, 0, True))
    except OSError as e:
        raise dosbox.DosError(f"{os.path.basename(os.path.join(path, below).rstrip('/'))} can't be read: {e.strerror}.") from e
    return sorted(out, key=lambda x: (x.kind not in ("folder", "zip"), x.name.lower()))


def near(path, below=""):
    """What is in a folder and in those in it, the nearest first, to find programs that could be started. It gives up after a while, because the folder can be somebody's whole collection:
    this is only for a suggestion, and the list that the person sees doesn't come from here. It does not look into .zip files."""
    out, todo, until = [], [below], time.monotonic() + PATIENCE
    while todo and len(out) < NEAR and time.monotonic() < until:
        try:
            new = entries(path, todo.pop(0))
        except dosbox.DosError:                 # one that may not be read
            continue
        out += new
        todo += [x.name for x in new if x.kind == "folder" and not os.path.islink(os.path.join(path, x.name))]       # a link could lead round in a circle
    return out


def root(items):
    """The one folder that everything is in, or "". Many a .zip has such a folder with the name of the game. It becomes drive C: itself, and not a folder on that."""
    tops = {x.name.split("/")[0] for x in items}
    top = tops.pop() if len(tops) == 1 else ""
    return top if any(x.name == top and not x.info for x in items) else ""


def inside(items, folder):
    """The items below a folder. "" is all of it."""
    return [x for x in items if not folder or x.name.startswith(folder + "/")]


def short(name):
    """What DOSBox calls a file or folder whose name is too long for DOS: MYGAME~1 for "My Game (1990)". With several of the same beginning the number can be another one."""
    plain = name.upper().replace(" ", "")
    first, dot, end = plain.partition(".")
    if len(end) > 3:
        plain = plain.lstrip(".")
        first, dot, end = plain.partition(".")
    if plain == name.upper() and len(first) <= 8 and len(end) <= 3:
        return plain
    return first[:6] + "~1" + (dot + plain.rpartition(".")[2][:3] if dot else "")


def command(program, top=""):
    """How DOS calls a program, once the folder top is drive C:."""
    return "\\".join(map(short, (program[len(top) + 1:] if top else program).split("/")))


def _fits(stem, title):
    """How well the name of a program fits a title, such as the name of the .zip: 0 for not at all. DOS had room for 8 letters, so people left some out."""
    title = re.sub(r"\(.*?\)|\[.*?\]", " ", title)       # (1990) or [a1] is not part of the name
    title = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", title)      # CommanderKeen is two words
    stem, words = re.sub(r"[^a-z0-9]", "", stem.lower()), re.findall(r"[a-z]+|[0-9]+", title.lower())
    whole = "".join(words)
    if not stem or not whole:
        return 0
    if stem == whole or len(stem) == 8 and whole.startswith(stem):
        return 6
    if len(stem) >= 3 and whole.startswith(stem) or len(whole) >= 3 and stem.startswith(whole):       # DOOM for "Doom Shareware", and KEEN4E for "keen4"
        return 5
    if any(len(w) >= 3 and (stem.startswith(w) or len(stem) >= 3 and w.startswith(stem)) for w in words):      # KEEN1 for "Commander Keen"
        return 4
    initials = "".join(w if w.isdigit() else w[0] for w in words)
    if len(stem) >= 2 and len(initials) >= 2 and (initials.startswith(stem) or stem.startswith(initials)):       # POP for "Prince of Persia", MI2 for "Monkey Island 2"
        return 3
    rest = iter(whole)
    if len(stem) >= 4 and stem[0] == whole[0] and all(c in rest for c in stem):       # PRNCPRSA, letters left out of the middle
        return 2
    return 0


def programs(items, title, folder=""):
    """The programs below a folder, the likeliest first. title: the name of the .zip or folder, which decides before anything else.

    A program that only helps others comes behind the rest, also when a part of its name fits. An .exe or .com goes before a .bat."""
    def order(x):
        stem, end = os.path.splitext(x.name.rpartition("/")[2].lower())
        fits, helper = max(_fits(stem, title), _fits(stem, folder.rpartition("/")[2])), bool(HELPERS.match(stem))
        return helper and fits < 4, end == ".bat", -fits, x.name.count("/"), -x.size, x.name.lower()
    return sorted((x for x in inside(items, folder) if x.kind == "program"), key=order)


def likely(items, title, folder="", surely=False):
    """What to mark in the list before the person does: the likeliest program, or a disk image when there is only that. None for all of it.

    surely: only a program that is directly in the folder, or fits its name, or is the only one. A folder can hold many games, also as .zip files, and one of them by chance would be no help."""
    found = programs(items, title, folder)
    if surely and (len(found) > 1 or any(x.kind == "zip" for x in inside(items, folder))):
        def sure(x):
            name = x.name[len(folder) + 1:] if folder else x.name
            return "/" not in name or not HELPERS.match(stem := os.path.splitext(name.rpartition("/")[2].lower())[0]) and _fits(stem, title) >= 4
        found = [x for x in found if sure(x)]
        if found:
            return found[0]
    found = found or [x for x in inside(items, folder) if x.kind in ("floppy", "disk", "cd")]
    return found[0] if found and (found[0].kind == "program" or len(found) == 1) else None


def title_of(path):
    """The name of a .zip or a folder without its ending."""
    name = os.path.basename(path.rstrip("/"))
    return name if os.path.isdir(path) else os.path.splitext(name)[0]


def _read(path, z, item, to):
    """Unpack one file."""
    info = item.info
    if info.flag_bits & 1:
        raise dosbox.DosError(f"{os.path.basename(path)} has a password. Unpack it with a program that asks for that, and import the folder.")
    if info.compress_type in OUR_WAYS:
        with z.open(info) as f, open(to, "wb") as out:
            shutil.copyfileobj(f, out, 1 << 20)
        return
    with open(to, "wb") as out:
        # -spd: a name with a star in it is only a name
        done = subprocess.run(["7z", "e", "-so", "-spd", "-bd", "-bso0", "-bse0", "-bsp0", "--", os.path.abspath(path), info.filename], stdout=out, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, check=False).returncode
    if done or os.path.getsize(to) != info.file_size:
        raise dosbox.DosError(f"{info.filename} is packed in an old way, and 7z could not unpack it.")


def unpack(path, items, where, folder="", stopped=lambda: False):
    """Unpack these items into the folder where. folder: the one in the .zip whose contents they are, which leaves its own name away. stopped: asked before each file whether to give up."""
    need, free = sum(x.size for x in items), shutil.disk_usage(where).free
    if need > free:                             # said before, because a small .zip can hold very much
        raise dosbox.DosError(f"It needs {need // 1000000 + 1} MB, and only {free // 1000000} MB are free in {where}.")
    try:
        with zipfile.ZipFile(path) as z:
            for x in items:
                if stopped():
                    raise dosbox.DosError("Stopped.")
                to = os.path.join(where, *(x.name[len(folder) + 1:] if folder else x.name).split("/"))
                os.makedirs(os.path.dirname(to) if x.info else to, exist_ok=True)
                if x.info:
                    _read(path, z, x, to)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, ValueError) as e:       # what Python's zipfile and zlib raise for a damaged one
        raise dosbox.DosError(f"{os.path.basename(path)} is damaged: {e}.") from e


def take(path, name, kind, where, stopped=lambda: False):
    """Put into the folder of a new machine what the person chose in a .zip, and say which fields of the machine follow from that. For dosbox.create().

    name: what was chosen, "" for all of it. kind: "floppy", "disk" or "cd" for an image, as the person decided, and otherwise what Item.kind says. stopped: see unpack()."""
    items = listing(path)
    if kind in ("floppy", "disk", "cd"):
        beside = name.rpartition("/")[0]
        # What describes a CD needs the files beside it. An image needs nothing else
        some = [x for x in inside(items, beside) if x.info and (x.name == name or name.lower().endswith(LISTS) and x.name.rpartition("/")[0] == beside)]
        unpack(path, some, where, beside, stopped)
        return {DRIVES[kind]: os.path.join(where, name.rpartition("/")[2])}
    if kind == "conf":
        files = os.path.join(where, "files")    # as they were packed, since the setup counts on that
        os.makedirs(files)
        unpack(path, items, files, stopped=stopped)
        at = os.path.join(files, *name.split("/"))
        return {"conf": dosbox.read_conf(at), "cwd": os.path.dirname(at)}
    folder, to = name if kind == "folder" and name else root(items), os.path.join(where, "c")
    os.makedirs(to)
    unpack(path, inside(items, folder), to, folder, stopped)
    return {"c": to}


class Plan(NamedTuple):
    """What a mass import would make of a .zip. kind, name: as for take(). run: the DOS command that starts the program. size: of what is unpacked, in bytes.
    note: what the person should know, "" for nothing. sure: whether the program was more than a guess. broken: it can't work."""
    path: str
    kind: str = "folder"
    name: str = ""
    run: str = ""
    size: int = 0
    note: str = ""
    sure: bool = False
    broken: bool = False


def _bare(name):
    return re.sub(r"\(.*?\)|\[.*?\]", " ", name)


def namesake(items, title):
    """The folder in a .zip that is called like the .zip itself, or "". The outermost one, when there are several. DOS may have cut its name to 8 letters."""
    found = [x.name for x in items if x.kind == "folder" and _fits(_bare(x.name.rpartition("/")[2]), title) == 6]
    return min(found, key=lambda n: (n.count("/"), n.lower()), default="")


def plan(path):
    """Decide without the person what to make of a .zip: the folder that is called like it, or else all of it, and the program to start.

    That is an .exe or .com directly in there, which for the whole .zip is its root directory: the one that fits the name of the .zip best. Only without one it is a .bat or something from further down, and then counts as a guess."""
    title = title_of(path)
    try:
        items = listing(path)
    except dosbox.DosError as e:
        return Plan(path, note=str(e), broken=True)
    if any(x.info and x.info.flag_bits & 1 for x in items):
        return Plan(path, note="It has a password. Unpack it first, and import the folder", broken=True)
    if not items:
        return Plan(path, note="It is empty", broken=True)
    folder = namesake(items, title)
    if not programs(items, title, folder):      # a folder with that name can also have only pictures or texts in it
        folder = ""
    top = folder or root(items)
    def stem(x):
        return os.path.splitext(x.name.rpartition("/")[2].lower())[0]
    direct = [x for x in programs(items, title, top) if "/" not in x.name[len(top) + 1 if top else 0:] and not x.name.lower().endswith(".bat")]
    # A program with the very name of the .zip counts also when it is called like a helper, such as SETUP.EXE in setup.zip
    direct = [x for x in direct if _fits(stem(x), title) == 6] or [x for x in direct if not HELPERS.match(stem(x))]
    best, size = direct[0] if direct else likely(items, title, top), sum(x.size for x in inside(items, top))
    if best is None:
        return Plan(path, name=folder, size=size, note="No program found")
    if best.kind != "program":
        beside = best.name.rpartition("/")[0]
        size = sum(x.size for x in items if x.name.rpartition("/")[0] == beside) if best.name.lower().endswith(LISTS) else best.size
        return Plan(path, best.kind, best.name, size=size, sure=True)
    sure = bool(direct) and (len(direct) == 1 or _fits(stem(best), title) >= 4)
    note = "" if sure else "A guess: several programs, and none fits the name" if direct else "A guess: no .exe or .com in the root directory"
    return Plan(path, name=folder, run=command(best.name, top), size=size, note=note, sure=sure)


def take_plan(p, where, stopped):
    """take() for a Plan. An image that has a system on it is what the machine starts from."""
    fields = take(p.path, p.name, p.kind, where, stopped)
    drive = DRIVES.get(p.kind)
    if drive in ("a", "c") and dosbox.boots(fields[drive]):
        fields["start"] = drive
    return fields


def doubt(path, item):
    """Why DOSBox will probably not be able to read an image that is still packed, or "", see dosbox.doubt()."""
    if item.info.compress_type not in OUR_WAYS or item.info.flag_bits & 1:       # from DOS times, when there were only plain ones, or it fails later with its own message
        return ""
    with zipfile.ZipFile(path) as z, z.open(item.info) as f:
        return dosbox.doubt_of(item.name, f.read(4))


def look(path, item, ask):
    """Ask something about an image that is still packed, such as dosbox.boots(). ask: a function that gets the path of a copy, which is gone afterwards."""
    with tempfile.TemporaryDirectory(prefix="virtmenu-") as d, zipfile.ZipFile(path) as z:
        to = os.path.join(d, os.path.basename(item.name))
        _read(path, z, item, to)
        return ask(to)
