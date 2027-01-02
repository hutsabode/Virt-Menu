"""DOSBox machines: DOS programs, folders and disk images that run in DOSBox and not in QEMU, but stand in the list of VMs and show where a VM's screen shows.

libvirt knows nothing about DOSBox, so everything that libvirt does for a VM is done here: where a machine's settings are kept, how it is started and stopped, and whether it
runs. What the person sees of that is in dos_pages.py, and its screen in dos_pane.py.

What is on the disk, for each machine a folder of its own:
- machine.json has what virtual-virtman needs to know: the name, the drives, what to start.
- dosbox.conf has the settings of DOSBox itself. After an import it is a copy of the person's own file, with its comments, so nothing is lost that virtual-virtman has no field for.
- c is drive C:, unless the person chose something else for that.

How it runs: a small program, run() below, stands between virtual-virtman and DOSBox. It makes a screen in memory (Xvfb), starts DOSBox on that, and tells whoever connects which part
of the picture is new. It also hands on the keys and the mouse. So a machine goes on when virtual-virtman closes, as a VM does, and DOSBox never has a window of its own.
The picture itself is not sent: Xvfb keeps it in a file in memory, which virtual-virtman reads directly.

There is no GTK in this file, because run() has no use for it and the tests need no window."""
import fcntl
import json
import os
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
import uuid as uuids

from . import own_files, x_screen

SCREEN = "Xvfb"                                 # the program that makes a screen in memory
SCREEN_PACKAGE, PACKAGE = "xvfb", "dosbox"      # Ubuntu's names, see distro.package()
WIDE, HIGH = 1920, 1440                         # the screen in memory. DOSBox's window is never larger than the picture of the DOS program, twice as large for small ones
PROGRAMS = ("dosbox", "dosbox-x", "dosbox-staging")
OWN = "own"                                     # "start": DOSBox's own DOS. Otherwise the drive to boot from, "a" or "c"
MODES = ("free", "held")                        # what the mouse does, see force()
FLOPPIES = {160, 180, 200, 320, 360, 400, 720, 1200, 1440, 1680, 1720, 2880}        # the sizes of floppies in KiB
NOT_PLAIN = {b"QFI\xfb": "QCOW2", b"KDMV": "VMDK", b"# Di": "VMDK", b"conn": "VHD", b"cone": "VHD", b"vhdx": "VHDX", b"<<< ": "VirtualBox"}      # how other kinds of images begin
# What DOSBox calls a keyboard, for this computer's names of them. Where they are the same, they are not in this list.
KEYBOARDS = {"gb": "uk", "de": "gr", "es": "sp", "latam": "la", "pt": "po", "se": "sv", "fi": "su", "ca": "cf", "ch": "sg", "cz": "cz243", "gr": "gk"}
SAME = ("us", "fr", "it", "dk", "no", "nl", "be", "br", "pl", "hu", "ru", "tr")


class DosError(Exception):
    """Something that the person has to hear about. Its text is for them."""


# ------------------------------------------------ DOSBox's settings, a text that people edit, too

def _find(lines, section):
    """(the first line after the heading of a section, the line after its last one), or None. Names of sections count without their case."""
    start = next((i for i, x in enumerate(lines) if x.strip().lower() == f"[{section.lower()}]"), None)
    if start is None:
        return None
    # Everything below [autoexec] is a DOS command. One of those can begin with a bracket only in theory, and DOSBox itself takes that for a heading, too
    end = next((i for i in range(start + 1, len(lines)) if re.match(r"\s*\[[^\]]+\]\s*$", lines[i])), len(lines))
    return start + 1, end


def _line_of(lines, place, key):
    """The number of the line that sets this. The last one counts, as in DOSBox."""
    return next((i for i in range(place[1] - 1, place[0] - 1, -1)
                 if not lines[i].lstrip().startswith(("#", "%")) and lines[i].partition("=")[0].strip().lower() == key.lower() and "=" in lines[i]), None)


def get(text, section, key, otherwise=""):
    """What a setting is in the text of a .conf file."""
    lines = text.splitlines()
    place = _find(lines, section)
    at = _line_of(lines, place, key) if place else None
    return otherwise if at is None else lines[at].partition("=")[2].strip()


def put(text, section, key, value):
    """The text with one setting changed. Everything else stays as it is, with the person's comments."""
    lines, new = text.splitlines(), f"{key}={value}"
    place = _find(lines, section)
    if place is None:
        at = _find(lines, "autoexec")           # that one stays the last, where people look for it
        at = at[0] - 1 if at else len(lines)
        lines[at:at] = [f"[{section}]", new, ""]
    else:
        at = _line_of(lines, place, key)
        if at is not None:
            lines[at] = new
        else:
            lines.insert(place[0], new)
    return "\n".join(lines) + "\n"


def commands(text):
    """The DOS commands below [autoexec], as lines."""
    lines = text.splitlines()
    place = _find(lines, "autoexec")
    return [x for x in lines[slice(*place)] if x.strip()] if place else []


def with_commands(text, new):
    """The text with these commands in place of those it has."""
    lines = text.splitlines()
    place = _find(lines, "autoexec")
    if place is None:
        lines += ["[autoexec]"]
        place = len(lines), len(lines)
    lines[slice(*place)] = [*new, ""]
    return "\n".join(lines) + "\n"


def join(first, second):
    """Two .conf files as one, as DOSBox reads them: a setting of the second one counts more, and its commands come after those of the first. Many games that are sold today
    come with two."""
    section, out = "", first
    for line in second.splitlines():
        heading = re.match(r"\s*\[([^\]]+)\]\s*$", line)
        if heading:
            section = heading[1].lower()
        elif section and section != "autoexec" and "=" in line and not line.lstrip().startswith(("#", "%")):
            key, _, value = line.partition("=")
            out = put(out, section, key.strip(), value.strip())
    return with_commands(out, [*commands(first), *commands(second)])


def fresh_conf(layout="us"):
    """The settings of a new machine. What is not in here has DOSBox's own default. layout: this computer's keyboard, as Linux calls it."""
    layout = layout.split(",")[0]
    keyboard = KEYBOARDS.get(layout, layout if layout in SAME else "auto")
    return f"""# The settings of this DOSBox machine. virtual-virtman's page for it changes them here, and everything else that DOSBox knows can be added by hand.
# Some lines have no effect, because the screen shows in virtual-virtman: output, fullscreen, the size of the window and autolock below [sdl].

[dosbox]
machine=svga_s3
memsize=16

[render]
# The picture gets the shape that it had on a monitor of that time
aspect=true

[cpu]
cputype=auto
core=auto
cycles=auto

[sblaster]
sbtype=sb16

[dos]
keyboardlayout={keyboard}

# Below [autoexec] come DOS commands that run at each start, after the drives are there. Each line there is a command, so a remark needs REM.
[autoexec]
"""


# ------------------------------------------------ which DOSBox there is

_kinds = {}                                     # {(path, when it changed): what it is}, because asking starts the program


def kind_of(path):
    """"staging", "x", "classic", or "unknown" for what does not call itself DOSBox: three programs with the same name and some other settings. Fedora and openSUSE have DOSBox Staging, and Ubuntu has the first one."""
    try:
        key = path, os.stat(path).st_mtime_ns
    except OSError:
        return "classic"
    if key not in _kinds:
        try:
            # DOSBox-X says it as an error message, the others as their answer
            said = subprocess.run([path, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=10, env=dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy"),
                                  stdin=subprocess.DEVNULL, check=False).stdout.lower()
        except (OSError, subprocess.SubprocessError):
            said = ""
        _kinds[key] = "staging" if "staging" in said else "x" if "dosbox-x" in said else "classic" if "dosbox" in said else "unknown"
    return _kinds[key]


def name_of(path):
    """What a DOSBox calls itself."""
    return {"staging": "DOSBox Staging", "x": "DOSBox-X", "classic": "DOSBox"}.get(kind_of(path), os.path.basename(path))


def programs():
    """The path of every DOSBox that this computer finds by itself, the usual one first. Only to suggest them: the person says which one virtual-virtman uses."""
    found = [p for p in map(shutil.which, PROGRAMS) if p]
    out = {}
    for p in found:                             # one can be there under two names
        out.setdefault(os.path.realpath(p), p)
    return list(out.values())


def trouble(program):
    """Why no machine could start with this DOSBox, or ""."""
    if not program:
        return "Tell virtual-virtman first where DOSBox is, under Settings > DOSBox."
    if not os.path.isfile(program):
        return f"{program} is not there. Choose where DOSBox is, under Settings > DOSBox."
    if not os.access(program, os.X_OK):
        return f"{program} is not a program that can be started. Choose where DOSBox is, under Settings > DOSBox."
    if not shutil.which(SCREEN):
        from . import distro
        return f"DOSBox is there, but {SCREEN}, which brings its picture into virtual-virtman, is not. In a terminal: {distro.how_to_install(SCREEN_PACKAGE)}"
    return ""


# ------------------------------------------------ the machines

def home():
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "virtmenu", "dosbox")


def folder(uuid):
    """What belongs to a machine. basename: whatever comes in as a name can't lead out of our own folder."""
    return os.path.join(home(), os.path.basename(uuid))


def run_path(uuid):
    """Where run_folder() is, or would be."""
    return os.path.join(os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache"), "virtmenu-dosbox", os.path.basename(uuid))


def run_folder(uuid):
    """What is only there while it runs, in memory. Only the person may look into it, because it has the picture and takes keys. It is made if it is not there."""
    path = run_path(uuid)
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


EMPTY = dict(name="", a="", c="", d="", start=OWN, run="", leave=False, mouse="free", cwd="", source="")       # what a machine.json has. cwd: where relative paths begin, for an imported .conf. source: the .zip that it came from, see source_of()


def load(uuid):
    """A machine as {"uuid": …} and what EMPTY has, or None."""
    m = own_files.read_json(os.path.join(folder(uuid), "machine.json"), {})
    # A field of another kind, from a file that somebody edited, gets its default. Otherwise a page would fail at it
    return {"uuid": os.path.basename(uuid), **{k: m[k] if isinstance(m.get(k), type(v)) else v for k, v in EMPTY.items()}} if m.get("name") else None


def source_of(path):
    """How a machine notes down the .zip that it came from, so that a mass import knows it again. Only to compare: a name that isn't valid Unicode is written in another way."""
    return os.path.realpath(path).encode("utf-8", "surrogateescape").decode("utf-8", "backslashreplace")


_read = {}                                      # {uuid: (what its file was like, the machine as load() gave it)}, see every()


def every():
    """All machines, by their names. The window asks each second, and there can be thousands. So a file is only read again after it has changed: every
    save makes a new file (see own_files.write_text()), which has another number, and one that somebody edited in place has another time or size."""
    global _read
    try:
        names = os.listdir(home())
    except OSError:
        return []
    found = {}
    for n in names:
        try:
            s = os.stat(os.path.join(folder(n), "machine.json"))
        except OSError:                         # not a machine, or it is being deleted
            continue
        now, before = (s.st_ino, s.st_mtime_ns, s.st_size), _read.get(n)
        found[n] = before if before and before[0] == now else (now, load(n))
    _read = found                               # in one step, because another thread may ask at the same time. Machines that are gone are forgotten with it
    # Copies, so that whoever changes a machine before saving it does not change what is remembered here
    return sorted((dict(m) for _was, m in found.values() if m), key=lambda m: (m["name"].lower(), m["uuid"]))


def read_conf(path):
    """The text of a .conf file. Old ones can have letters in DOS's own code, which come back the same when the text is saved, see save_conf()."""
    with open(path, encoding="utf-8-sig", errors="surrogateescape") as f:
        return f.read()


def conf(uuid):
    """The settings of a machine."""
    try:
        return read_conf(os.path.join(folder(uuid), "dosbox.conf"))
    except OSError:
        return fresh_conf()


def save_conf(uuid, text):
    path = os.path.join(folder(uuid), "dosbox.conf")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(text)
    os.replace(path + ".new", path)


def save(m):
    own_files.write_json(os.path.join(folder(m["uuid"]), "machine.json"), {k: m[k] for k in EMPTY}, plain=False)


def create(m, text, copy=(), fill=None):
    """Make a machine. m: as in EMPTY. text: its dosbox.conf. copy: the drives, of "a", "c" and "d", whose folder or image virtual-virtman shall copy, so that the original stays as it is.
    fill: a function that puts files into the machine's new folder, and returns the fields that follow from them, with "conf" for the text, see dos_files.take().
    Returns its uuid. When something fails, nothing stays behind."""
    m = {**EMPTY, **m, "uuid": str(uuids.uuid4())}
    where = folder(m["uuid"])
    os.makedirs(where)
    try:
        if fill:
            more = fill(where)
            text = more.pop("conf", text)
            m.update(more)
        for drive in copy:
            if m[drive]:
                m[drive] = _copied(m[drive], where, drive)
        if not m["c"] and not any(re.match(r"@?\s*(img)?mount\s+c\b", x.strip(), re.I) for x in commands(text)):
            m["c"] = os.path.join(where, "c")       # a DOS without any place to save something would be of little use
            os.makedirs(m["c"])
        save_conf(m["uuid"], text)
        save(m)                                 # last, because this makes it a machine
    except BaseException:
        shutil.rmtree(where, ignore_errors=True)
        raise
    return m["uuid"]


def _copied(source, where, drive):
    """Copy a folder or an image into the machine's folder. Returns the path of the copy."""
    if os.path.isdir(source):
        to = os.path.join(where, drive)
        # Or it would copy itself into itself, without an end
        if os.path.commonpath([os.path.realpath(source), os.path.realpath(where)]) == os.path.realpath(source):
            raise DosError(f"{source} contains virtual-virtman's own folder, so it can't be copied into that. Choose a folder with DOS programs.")
        shutil.copytree(source, to, symlinks=False, ignore_dangling_symlinks=True)
        return to
    to = os.path.join(where, os.path.basename(source))
    for part in [source, *_tracks(source)]:
        new = os.path.join(where, os.path.basename(part))
        shutil.copy2(part, new)
        os.chmod(new, os.stat(new).st_mode | 0o600)     # one from a CD is read-only, and DOS wants to write
    return to


def _tracks(cue):
    """The files that a .cue names. It only lists what is on a CD, and the contents lie beside it."""
    if not cue.lower().endswith(".cue"):
        return []
    with open(cue, encoding="utf-8", errors="replace") as f:
        names = re.findall(r'^\s*FILE\s+(?:"([^"]+)"|(\S+))', f.read(), re.M | re.I)
    beside = [os.path.join(os.path.dirname(cue), os.path.basename((a or b).replace("\\", "/"))) for a, b in names]
    return [p for p in beside if os.path.isfile(p)]


def own_drives(m):
    """Drives whose files lie in the machine's folder, so that they go with it when it is deleted."""
    inside = folder(m["uuid"]) + os.sep
    return [d for d in "acd" if m[d].startswith(inside)]


def delete(uuid):
    if running(uuid):
        raise DosError("It is still running. Shut it down first.")
    shutil.rmtree(folder(uuid))
    shutil.rmtree(run_folder(uuid), ignore_errors=True)


# ------------------------------------------------ images

def what_is(path):
    """What a file or folder can be for DOSBox: "folder", "floppy", "cd", "disk" or "conf". By its name and size, as a suggestion for the page. The person decides."""
    if os.path.isdir(path):
        return "folder"
    end = os.path.splitext(path)[1].lower()
    if end == ".conf":
        return "conf"
    if end in (".iso", ".cue", ".mds", ".ccd"):
        return "cd"
    try:
        size = os.path.getsize(path)
    except OSError:
        return "disk"
    return "floppy" if size % 1024 == 0 and size // 1024 in FLOPPIES else "disk"


def doubt(path):
    """Why DOSBox will probably not be able to read this image, or "". It takes plain ones only, and a wrong one just leaves a drive missing, with a line that is easy to overlook."""
    if not os.path.isfile(path):
        return "" if os.path.isdir(path) else f"{path} is not there."
    with open(path, "rb") as f:
        return doubt_of(path, f.read(4))


def doubt_of(path, begins):
    """The same from the first four bytes, for an image that is still in a .zip file."""
    if begins[:4] == b"PK\3\4":
        return f"{os.path.basename(path)} is a .zip file, which DOSBox can't open. Create imports what is in it as a new machine."
    kind = NOT_PLAIN.get(begins[:4])
    return f"{os.path.basename(path)} is a {kind} image. DOSBox only reads plain (raw) disk images, so convert it to raw first." if kind else ""


def geometry(path):
    """(sectors in a track, heads, cylinders) of a hard disk image. The first DOSBox wants to be told, and an image only starts with those that it was made with.
    The table of partitions knows them: a partition ends with the last sector of a track, on the last head."""
    tracks, heads = 63, 16
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        first = f.read(512)
    if first[510:] == b"\x55\xaa":
        for at in range(446, 510, 16):
            entry = first[at:at + 16]
            if entry[0] in (0, 0x80) and entry[4] and entry[6] & 63:
                heads, tracks = entry[5] + 1, entry[6] & 63
                break
    return tracks, heads, max(size // 512 // tracks // heads, 1)


def boots(path):
    """Whether a floppy or hard disk image has a DOS or Windows of its own on it, by the files that each of them begins with. For the suggestion on the page."""
    places = [0]
    try:
        with open(path, "rb") as f:
            first = f.read(512)
    except OSError:
        return False
    if what_is(path) == "disk":
        places = [struct.unpack("<I", first[at + 8:at + 12])[0] * 512 for at in range(446, 510, 16) if len(first) == 512 and first[at + 4]] or [0]
    for at in places[:1]:
        try:
            # MTOOLS_SKIP_CHECK: old floppies often have a first sector that is not quite as it should be
            said = subprocess.run(["mdir", "-a", "-b", "-i", f"{path}@@{at}", "::/"], capture_output=True, text=True, errors="replace", timeout=10, check=False, stdin=subprocess.DEVNULL,
                                  env=dict(os.environ, MTOOLS_SKIP_CHECK="1"))
        except (OSError, subprocess.SubprocessError):
            return False
        # Without any files for DOS, but with the mark of something that a PC can start: a game or another system that needs no DOS at all
        if said.returncode and first[510:] == b"\x55\xaa":
            return True
        if re.search(r"/(IO\.SYS|IBMBIO\.COM|KERNEL\.SYS|DRBIOS\.SYS|WINBOOT\.SYS)\s*$", said.stdout.upper(), re.M):
            return True
    return False


# ------------------------------------------------ what DOSBox gets at the start

def _path(path):
    """A path for a DOSBox command."""
    if '"' in path or "%" in path:
        raise DosError(f"DOSBox can't open {path}, because of the {'quotation mark' if chr(34) in path else 'percent sign'} in the name. Rename it, and choose it again.")
    if not os.path.exists(path):
        raise DosError(f"{path} is not there any more. Choose another one in the settings of this machine.")
    return f'"{path}"'


def script(m, own, kind="classic"):
    """Every DOS command of a start, as lines: the drives, the person's own commands (own), and what to start. kind: which DOSBox it is for, see kind_of()."""
    out = []
    for drive, how, image in (("a", " -t floppy", " -t floppy"), ("c", "", ""), ("d", " -t cdrom", " -t iso")):
        path = m[drive]
        if not path:
            continue
        if os.path.isdir(path):
            out.append(f"mount {drive} {_path(path)}{how}")
        elif drive == "c":
            shape = "512,{},{},{}".format(*geometry(path)) if os.path.isfile(path) else ""
            # 2 is the first hard disk as the BIOS of a PC counts them. DOSBox's own DOS wants a letter, and a system of its own on the disk wants the number
            out.append(f"imgmount 2 {_path(path)} -size {shape} -fs none" if m["start"] == "c" else f"imgmount c {_path(path)} -size {shape}")
        elif not (drive == "a" and m["start"] == "a"):          # boot takes the floppy itself
            out.append(f"imgmount {drive} {_path(path)}{image}")
    if m["c"] and m["start"] == OWN:
        out.append("c:")
    out += own
    if m["start"] == "a":
        if not os.path.isfile(m["a"]):
            raise DosError("It is set to start from floppy A:, but there is no floppy image in that drive. Change that in the settings of this machine.")
        out.append(f"boot {_path(m['a'])}")
    elif m["start"] == "c":
        if not os.path.isfile(m["c"]):
            raise DosError("It is set to start from hard disk C:, but C: is not a disk image. Change that in the settings of this machine.")
        out.append("boot c:" if kind == "x" else "boot -l c")      # DOSBox-X takes the C of the other way for the name of an image
    elif m["run"]:
        out += starting(m["run"])
        if m["leave"]:
            out.append("exit")
    return out


def starting(run):
    """The commands for a program such as GAMES\\DOOM\\DOOM.EXE -skill 4. It gets its own folder first, because most DOS programs look for their files where they are started."""
    path, gap, more = run.strip().partition(" ")
    drive, path = re.match(r"([A-Za-z]:)?(.*)", path.replace("/", "\\")).groups()
    where, _, name = path.rpartition("\\")
    # call: a batch file would otherwise end ours, and nothing after it would run
    return [*([drive] if drive else []), *([f"cd \\{where.strip(chr(92))}"] if where.strip("\\") else []), ("call " if name.lower().endswith(".bat") else "") + name + gap + more]


def force(text, kind, mouse):
    """The settings that have to be like this for the picture to come into virtual-virtman, in place of what the person's file says.

    mouse: "free" means that DOSBox takes the place of the mouse as it is, so it goes in and out of the picture. "held" is for programs that only count how far the
    mouse moves, such as games that look around with it: a click then holds it."""
    held = mouse == "held"
    for section, key, value in [
            ("sdl", "fullscreen", "false"),
            ("sdl", "output", "texture" if kind == "staging" else "surface"),       # drawn by the processor. The others need a graphics card, which a screen in memory has not
            *([("sdl", "texture_renderer", "software")] if kind == "staging" else []),
            ("sdl", "windowresolution", "original" if kind != "staging" else "640x480"),
            ("sdl", "waitonerror", "false"),        # it would wait for a key in a terminal that is not there
            *([("sdl", "autolock", str(held).lower()), ("sdl", "usescancodes", "true")] if kind != "staging" else [("mouse", "mouse_capture", "onclick" if held else "seamless")]),
            *([("sdl", "showmenu", "false"), ("dosbox", "quit warning", "false")] if kind == "x" else [])]:
        text = put(text, section, key, value)
    return text


# ------------------------------------------------ starting, stopping, asking

def running(uuid):
    """Whether it runs. Its program holds a lock for as long as it lives, and the kernel takes that back however it ended. A number of a process could belong to another one later."""
    try:
        # Without making the folder: this is asked each second about every machine, and most of them have not run since the person logged in
        with open(os.path.join(run_path(uuid), "lock"), "r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def state(uuid):
    """What the program of a machine wrote down last: {"ready": True}, or {"ended": why} after the end."""
    return own_files.read_json(os.path.join(run_folder(uuid), "state.json"), {})


def door(uuid):
    """Where its program listens. A name in our own folder can be too long for a socket, so whoever connects goes through the folder's number, see connect()."""
    return os.path.join(run_folder(uuid), "door")


def connect(uuid):
    """A connection to the program of a running machine."""
    s, where = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC), os.open(run_folder(uuid), os.O_PATH | os.O_DIRECTORY)
    try:
        s.connect(f"/proc/self/fd/{where}/door")
    except OSError:
        s.close()
        raise
    finally:
        os.close(where)
    return s


def picture_file(uuid):
    """The file with the pixels of its screen, in the old format XWD of X11."""
    return os.path.join(run_folder(uuid), "Xvfb_screen0")


def prepare(uuid, program):
    """(machine, its settings file, the DOS commands of its start). What would keep it from starting, such as a drive whose folder is gone, is an error here, before anything happens."""
    m = load(uuid)
    if not m:
        raise DosError("This machine is not there any more.")
    wrong = trouble(program)
    if wrong:
        raise DosError(wrong)
    text = conf(uuid)
    return m, text, script(m, commands(text), kind_of(program))


def start_alone(uuid, program):
    """Start a machine in place of those that run. They are only closed once it is sure that this one has all it needs, so that nobody loses a game for a start that can't work."""
    if not running(uuid):
        prepare(uuid, program)
    for other in every():
        if other["uuid"] != uuid and running(other["uuid"]):
            stop(other["uuid"])                 # waits until it is gone, so its files are complete if the new machine uses the same folder
    start(uuid, program)


def start(uuid, program):
    """Start a machine with this DOSBox and wait until its screen is there. Others go on beside it."""
    if running(uuid):
        return
    m, text, lines = prepare(uuid, program)
    place = run_folder(uuid)
    state_file = os.path.join(place, "state.json")
    if os.path.exists(state_file):
        os.unlink(state_file)
    ready = with_commands(force(text, kind_of(program), m["mouse"]), lines)
    with open(os.path.join(place, "run.conf"), "w", encoding="utf-8", errors="surrogateescape") as f:
        f.write(ready)
    go = f"import sys; sys.path.insert(0, {os.path.dirname(os.path.dirname(os.path.abspath(__file__)))!r}); from virtmenu.dosbox import run; sys.exit(run(*sys.argv[1:]))"
    # A session of its own, so that it goes on when virtual-virtman ends, and gets no Ctrl+C that is meant for virtual-virtman
    p = subprocess.Popen([sys.executable, "-c", go, uuid, program, m["cwd"] if os.path.isdir(m["cwd"]) else folder(uuid)], start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    until = time.monotonic() + 20
    while time.monotonic() < until:
        now = state(uuid)
        if now.get("ready"):
            return
        if "ended" in now or p.poll() is not None:
            raise DosError(now.get("ended") or "DOSBox did not start.")
        time.sleep(0.05)
    raise DosError("DOSBox did not show anything within 20 seconds.")


def stop(uuid, wait=8):
    """End a machine. DOSBox gets the same word as from the button that closes its window, so it still writes its files to the end. DOS itself has no shutting down."""
    until = time.monotonic() + wait
    while running(uuid):
        try:                                    # again and again, because one that has only begun to start does not listen yet
            with connect(uuid) as s:
                s.sendall(b'["end"]\n')
                s.settimeout(wait)
                while s.recv(4096):             # until the other side is gone. If we left at once, it could drop the line before it has read it
                    pass
        except OSError:
            pass
        if time.monotonic() > until:
            raise DosError("DOSBox does not end.")
        time.sleep(0.05)


def output(uuid, most=3000):
    """The last of what DOSBox printed."""
    try:
        with open(os.path.join(run_folder(uuid), "output.txt"), encoding="utf-8", errors="replace") as f:
            return f.read()[-most:].strip()
    except OSError:
        return ""


# ------------------------------------------------ the program beside each running machine

class Runner:
    """The screen in memory, DOSBox on it, and the connections of those who look."""
    TICK = 1 / 75                               # seconds between two messages about the picture. DOS programs draw 70 times a second

    def __init__(self, uuid):
        self.uuid, self.place = uuid, run_folder(uuid)
        self.server = self.box = self.x = self.window = self.door = None
        self.size, self.dirty, self.lines = (0, 0), None, {}    # lines: {connection: [what it sent and is not a whole line yet, the keys and buttons that it holds down]}
        self.asked = False                      # whether somebody wanted the end, which is then no failure

    def note(self, **what):
        own_files.write_json(os.path.join(self.place, "state.json"), what)

    def start(self, program, cwd):
        """The screen first, then the door, and then DOSBox."""
        from Xlib import X, display
        from Xlib.ext import damage

        key = os.path.join(self.place, "key")
        for old in (key, door(self.uuid), picture_file(self.uuid)):
            if os.path.lexists(old):
                os.unlink(old)
        x_screen.permit(key)                       # so that no other user of this computer can look at the screen or type into it
        number, tell = os.pipe()
        try:
            # No pointer in the picture: virtual-virtman shows this computer's own one above it
            self.server = subprocess.Popen([SCREEN, "-displayfd", str(tell), "-screen", "0", f"{WIDE}x{HIGH}x24", "-fbdir", self.place, "-auth", key, "-nolisten", "tcp", "-nocursor", "-noreset"],
                                           pass_fds=(tell,), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.close(tell)
            tell = None
            screen = x_screen.number(number, SCREEN)
        finally:
            os.close(number)
            if tell is not None:
                os.close(tell)
        os.environ.update(DISPLAY=f":{screen}", XAUTHORITY=key, SDL_VIDEODRIVER="x11")
        for name in ("WAYLAND_DISPLAY", "SDL_VIDEO_DRIVER", "SDL_WINDOWID"):
            os.environ.pop(name, None)
        self.x = display.Display()
        self.root = self.x.screen().root
        self.root.change_attributes(event_mask=X.SubstructureNotifyMask)
        self.x.damage_query_version()
        self.root.damage_create(damage.DamageReportRawRectangles)       # of the whole screen, so that it stays when DOSBox makes another window
        self.x.sync()
        self.door = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM | socket.SOCK_CLOEXEC | socket.SOCK_NONBLOCK)
        os.chdir(self.place)                    # the whole path can be too long for a socket
        self.door.bind("door")
        self.door.listen(8)
        with open("output.txt", "wb") as out:
            self.box = subprocess.Popen([program, "-conf", os.path.join(self.place, "run.conf")], cwd=cwd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)

    def find_window(self):
        """Look for DOSBox's window, the largest one that shows. Nothing on this screen moves windows about or gives them the keyboard, as a desktop does, so that is done here."""
        from Xlib import X, error
        best = None
        for w in self.root.query_tree().children:
            try:
                a, g = w.get_attributes(), w.get_geometry()
            except error.XError:                # it has just closed
                continue
            if a.map_state == X.IsViewable and g.width > 32 and (best is None or g.width * g.height > best[1].width * best[1].height):
                best = w, g
        if not best:
            return
        w, g = best
        try:
            if (g.x, g.y) != (0, 0):
                w.configure(x=0, y=0)
            w.set_input_focus(X.RevertToParent, X.CurrentTime, onerror=lambda *_: None)
            self.x.sync()
        except error.XError:
            return
        self.window, size = w, (min(g.width, WIDE), min(g.height, HIGH))
        if size != self.size:
            self.size = size
            at = self.root.query_pointer()
            if at.root_x >= size[0] or at.root_y >= size[1]:       # beside the window, where it also begins. A click would miss DOSBox there
                self.root.warp_pointer(size[0] // 2, size[1] // 2)
                self.x.sync()
            self.tell(["size", *size])
            self.note(ready=True)
        self.dirty = (0, 0, *size)

    def tell(self, what, only=None):
        """Send a line to everybody who looks. Whoever does not read any more is let go, instead of holding up the machine."""
        line = json.dumps(what).encode() + b"\n"
        for s in [only] if only else list(self.lines):
            try:
                if s.send(line) != len(line):
                    self.drop(s)
            except OSError:
                self.drop(s)

    def drop(self, s):
        """A connection is over. What it held down goes up, or DOS would go on typing it."""
        _rest, held = self.lines.pop(s, (b"", set()))
        s.close()
        for kind, number in held:
            self.press(kind, number, False)

    def press(self, kind, number, down):
        from Xlib import X
        from Xlib.ext import xtest
        if kind == "key":
            xtest.fake_input(self.x, X.KeyPress if down else X.KeyRelease, number + 8)     # X11 counts the same keys as Linux, from 8 on
        else:
            xtest.fake_input(self.x, X.ButtonPress if down else X.ButtonRelease, number)

    def obey(self, s, what):
        """One line from somebody who looks: ["move", x, y], ["shift", dx, dy], ["hold"], ["key" or "button", number, whether it is down], ["end"]."""
        from Xlib import X
        from Xlib.ext import xtest
        kind, *args = what
        if kind == "end":
            self.end()
        elif kind == "look":                    # somebody looks again, and may have missed something
            self.grow(0, 0, *self.size)
        elif kind == "move":
            xtest.fake_input(self.x, X.MotionNotify, x=max(0, min(int(args[0]), self.size[0] - 1)), y=max(0, min(int(args[1]), self.size[1] - 1)))
        elif kind == "shift":
            xtest.fake_input(self.x, X.MotionNotify, detail=1, x=int(args[0]), y=int(args[1]))
        elif kind == "hold":
            # DOSBox counts moves only after a click of its own, which it keeps from the DOS program. When it holds the mouse already, a click would reach that program, as a shot
            # in a game for example. Who holds it is only known by trying to take it.
            if self.root.grab_pointer(False, 0, X.GrabModeAsync, X.GrabModeAsync, X.NONE, X.NONE, X.CurrentTime) == X.GrabSuccess:
                self.x.ungrab_pointer(X.CurrentTime)
                self.x.sync()
                self.press("button", 1, True)
                self.press("button", 1, False)
        elif kind in ("key", "button"):
            number, down, held = int(args[0]), bool(args[1]), self.lines[s][1]
            if not 0 < number < 248:
                return
            if down and (kind, number) in held:     # the desktop repeats a key that stays down. DOS does that by itself
                return
            (held.add if down else held.discard)((kind, number))
            self.press(kind, number, down)

    def end(self, *_):
        self.asked = True
        if self.box and self.box.poll() is None:
            self.box.terminate()

    def loop(self):
        """Until DOSBox ends."""
        from Xlib import X
        looked, last, since = 0.0, 0.0, time.monotonic()
        began = again = since
        changed, killed = True, False           # changed: a window came, went or moved
        while self.box.poll() is None:
            now = time.monotonic()
            if self.asked and not killed:
                since, killed, again = now, True, now
            elif killed and now - since > 5:
                self.box.kill()
            elif killed and now - began < 4 and now - again > 0.4:
                # DOSBox 0.74 loses the word when it comes in its first second, so it is said again. Not to one that has run for longer: it has heard, and a second word
                # while it closes its files would end it in the middle of that
                again = now
                self.box.terminate()
            if changed and now - looked > 0.02:
                changed, looked = False, now
                self.find_window()
            if self.dirty and now - last >= self.TICK:
                x, y, w, h = self.dirty
                self.dirty, last = None, now
                self.tell(["area", x, y, w, h])
            wait = self.TICK if self.dirty or changed else 0.25
            if not self.x.pending_events():
                self.x.flush()
                ready = select.select([self.x, self.door, *self.lines], [], [], wait)[0]
            else:
                ready = [self.x]
            for s in ready:
                if s is self.x:
                    while self.x.pending_events():
                        e = self.x.next_event()
                        area = getattr(e, "area", None)
                        if area is not None:    # new pixels. Many in a row become one message with a rectangle around all of them
                            self.grow(area.x, area.y, area.width, area.height)
                        elif e.type in (X.MapNotify, X.UnmapNotify, X.DestroyNotify, X.ConfigureNotify):
                            changed = True
                elif s is self.door:
                    new = s.accept()[0]
                    new.setblocking(False)
                    self.lines[new] = [b"", set()]
                    self.tell(["size", *self.size], new)
                elif s in self.lines:
                    self.hear(s)
        return self.box.returncode

    def grow(self, x, y, w, h):
        """Add a rectangle to what is new, as far as it is in DOSBox's window."""
        right, low = min(x + w, self.size[0]), min(y + h, self.size[1])
        if right <= x or low <= y:
            return
        if self.dirty:
            a, b, c, d = self.dirty
            x, y, right, low = min(x, a), min(y, b), max(right, a + c), max(low, b + d)
        self.dirty = x, y, right - x, low - y

    def hear(self, s):
        try:
            data = s.recv(65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.drop(s)
            return
        *whole, rest = (self.lines[s][0] + data).split(b"\n")
        self.lines[s][0] = rest[:65536]
        for line in whole:
            try:
                self.obey(s, json.loads(line))
            except (ValueError, TypeError, IndexError):     # not from virtual-virtman, or from a newer one
                continue
            if s not in self.lines:
                return

    def close(self):
        for s in [*self.lines, *([self.door] if self.door else [])]:
            s.close()
        for p in (self.box, self.server):
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
        for name in ("door", "key", "Xvfb_screen0"):       # the picture takes some megabytes of memory
            try:
                os.unlink(os.path.join(self.place, name))
            except FileNotFoundError:
                pass


def run(uuid, program, cwd):
    """The main function of that program. It holds the lock from its first moment to its last, see running()."""
    lock = open(os.path.join(run_folder(uuid), "lock"), "a")        # never closed: the end of the program does that
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:                     # two clicks at once
        return 0
    one = Runner(uuid)
    signal.signal(signal.SIGTERM, one.end)
    why = ""
    try:
        one.start(program, cwd)
        code = one.loop()
        # DOSBox's own word for a failure is a number, and its words are in what it printed
        why = "" if one.asked or code == 0 else f"DOSBox ended with an error ({code}).\n\n{output(uuid, 800)}".strip()
        if not one.size[0] and not one.asked:
            why = why or f"DOSBox ended before it showed anything.\n\n{output(uuid, 800)}".strip()
    except Exception as e:
        why = f"DOSBox could not start: {e or type(e).__name__}"
    finally:
        one.close()
        one.note(ended=why)
    return 0
