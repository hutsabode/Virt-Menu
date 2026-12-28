"""What an installation disc really holds, read from the disc and not guessed from its name."""
import html
import os
import re
import struct
import subprocess
import xml.etree.ElementTree as ET

from . import debug

WIM = b"MSWIM\0\0\0"


def label_of(iso):
    """The volume label, or None when the file is not a disc image."""
    try:
        with open(iso, "rb") as f:
            f.seek(32768)
            head = f.read(2048)
    except OSError:
        return None
    if head[1:6] == b"CD001":
        return head[40:72].decode("ascii", "replace").strip()
    return "" if head[1:6] in (b"BEA01", b"NSR02", b"NSR03") else None


def _listing(iso):
    # Microsoft's discs are UDF, which bsdtar cannot read. 7z reads both kinds.
    r = subprocess.run(["7z", "l", "-slt", "-ba", "--", iso], capture_output=True, text=True, errors="replace")
    return [line[7:].replace("\\", "/") for line in r.stdout.split("\n") if line.startswith("Path = ")]


def medium(path):
    """What an image file is: 'cd', 'floppy', 'stick' for anything else that a computer can start from or keep files on, or '' when it is not there."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(512)
    except OSError:
        return ""
    if label_of(path) is not None and not (head[510:512] == b"\x55\xaa" and path.lower().endswith((".img", ".raw", ".usb"))):
        return "cd"
    if size in FLOPPIES or (size <= 2949120 and head[:1] in (b"\xeb", b"\xe9")):
        return "floppy"
    return "stick"


FLOPPIES = (163840, 184320, 327680, 368640, 737280, 1228800, 1474560, 1720320, 2949120)


def image_format(path):
    """How a disk image is stored: raw, or qcow2 when it says so itself."""
    try:
        with open(path, "rb") as f:
            return "qcow2" if f.read(4) == b"QFI\xfb" else "raw"
    except OSError:
        return "raw"


def starts_with(path):
    """How a computer can start from an image: a set of 'bios' and 'uefi'. Empty when it cannot, None when that is not clear."""
    kind = medium(path)
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
            if kind == "floppy":
                return {"bios"} if head[510:512] == b"\x55\xaa" else set()
            if kind == "stick":
                out = _starts_disk(head)
                if out and "uefi?" in out:
                    out.discard("uefi?")
                    if any(re.match(r"EFI/BOOT/BOOT\w+\.EFI$", n, re.I) for n in _listing(path)):
                        out.add("uefi")
                return out
            if kind != "cd":
                return None
            for n in range(16, 32):             # the list of what the disc has, which names the start record
                f.seek(n * 2048)
                sector = f.read(2048)
                if sector[:7] == b"\0CD001\1" and sector[7:30] == b"EL TORITO SPECIFICATION":
                    f.seek(struct.unpack_from("<I", sector, 71)[0] * 2048)
                    return _starts_cd(f.read(2048))
                if sector[:6] == b"\xffCD001":
                    break
            return {"bios"} if head[510:512] == b"\x55\xaa" else set()
    except OSError:
        return None


def _starts_cd(catalog):
    """El Torito: a first entry for one kind of computer, then sections for others."""
    names, out = {0: "bios", 0xef: "uefi"}, set()
    if len(catalog) < 64 or catalog[0] != 1:
        return None
    if catalog[32] == 0x88:
        out.add(names.get(catalog[1], ""))
    at = 64
    while at + 32 <= len(catalog) and catalog[at] in (0x90, 0x91):
        entries, kind = struct.unpack_from("<H", catalog, at + 2)[0], names.get(catalog[at + 1], "")
        if any(catalog[at + 32 * (i + 1)] == 0x88 for i in range(entries) if at + 32 * (i + 1) < len(catalog)):
            out.add(kind)
        if catalog[at] == 0x91:                 # the last one
            break
        at += 32 * (entries + 1)
    return out - {""}


def _starts_disk(head):
    """How a disk image can be started, from its first sectors: a set of "bios", "uefi" and "uefi?" for perhaps, or None when it is in a format
    that hides them."""
    if head[:4] == b"QFI\xfb" or head[:4] == b"KDMV":  # not a plain image, so it is not looked into
        return None
    if head[510:512] != b"\x55\xaa":
        return set()
    out, types = set(), [head[446 + 16 * i + 4] for i in range(4)]
    if any(head[:440]):
        out.add("bios")
    if 0xef in types or (0xee in types and b"\x28\x73\x2a\xc1\x1f\xf8\xd2\x11\xba\x4b\x00\xa0\xc9\x3e\xc9\x3b" in head):
        out.add("uefi")                         # there is a partition that UEFI starts from
    elif 0xee not in types and any(t in (0x01, 0x04, 0x06, 0x0b, 0x0c, 0x0e) for t in types):
        out.add("uefi?")                        # a FAT stick may have an EFI folder. Its files tell
    return out


def _open(iso, name):
    return subprocess.Popen(["7z", "e", "-so", "-bd", "-bso0", "-bse0", "-bsp0", "--", iso, name], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)


def windows_editions(iso, names=None):
    """[(number, name)] of the Windows editions on an installation disc."""
    return [(i["n"], i["name"]) for i in windows_images(iso, names)]


def windows_images(iso, names=None):
    """The Windows editions on an installation disc: number, name, Microsoft's id for the edition, language, build, kind."""
    return [dict(i) for i in _windows(iso, names)[0]]


HOLE = []                                       # stands for a description that is there, but holds only zeros
_seen = {}                                      # (file, size, time) -> what was found, because it takes a while


def _windows(iso, names=None):
    """(the editions that can be installed, the images of Setup itself)"""
    st = os.stat(iso)
    key = (os.path.abspath(iso), st.st_size, st.st_mtime_ns)
    if key not in _seen:
        found = _images_in_file(iso)
        how = "straight from the file"
        if not found[0]:
            # An empty description does not prove a damaged file: the disc may keep a large install.wim in pieces, and then the place that its header
            # names lies elsewhere. 7z follows the pieces. So the file is called damaged only when 7z finds nothing there, too.
            again = _images_through_7z(iso, _listing(iso) if names is None else names)
            holes = () if again[0] else again[2:] or found[2:]      # 7z may not be able to read the file at all
            found, how = (again[0], found[1] or again[1], *holes), "through 7z"
        debug.log.info("Windows disc %s: read %s, %d editions %s, setup %s", os.path.basename(iso), how, len(found[0]),
                       [(i["n"], i["name"], i["build"], i["kind"]) for i in found[0]], [(i["name"], i["build"]) for i in found[1]])
        _seen[key] = found                      # the key changes with the file, so a new download is read afresh
        if not found[0]:                        # leave a trace in the debug report
            debug.log.warning("No editions found on %s. In its sources folder: %s", os.path.basename(iso),
                              [n for n in _listing(iso) if re.search(r"\.(wim|esd|swm)$", n, re.I)][:20])
    return _seen[key]


# What the first bytes of the files say that a Windows disc starts and installs from. Without the first two there is no start at all:
# Windows Boot Manager then stops with "The Boot Configuration Data for your PC is missing or contains errors".
STARTS = (("efi/microsoft/boot/bcd", b"regf"), ("efi/boot/bootx64.efi", b"MZ"), ("sources/boot.wim", WIM), ("sources/install.wim", WIM), ("sources/install.esd", WIM))
_broken = {}                                    # (file, size, time) -> the files that are broken


def broken_files(iso):
    """The files on a Windows disc that Windows needs and that do not hold what they must. An interrupted download often has the right size, with
    zeros where data is missing, so only looking inside shows it. A file that is not on the disc is no fault: discs differ."""
    st = os.stat(iso)
    key = (os.path.abspath(iso), st.st_size, st.st_mtime_ns)
    if key not in _broken:
        names, out = {n.lower(): n for n in _listing(iso)}, []
        for name, begins in STARTS:
            if name not in names:
                continue
            p = _open(iso, names[name])
            try:
                head = p.stdout.read(len(begins))
            finally:                            # the rest can be gigabytes, and nobody needs it
                p.kill()
                p.communicate()
            if head != begins:
                debug.log.warning("%s on %s begins with %s instead of %s", name, os.path.basename(iso), head.hex() or "nothing", begins.hex())
                out.append(name)
        _broken[key] = out
    return _broken[key]


def damaged(iso):
    """Whether a part of a Windows disc is empty or broken that Windows needs. Such a file is usually damaged or not completely downloaded."""
    try:
        return "hole" in _windows(iso)[2:] or bool(broken_files(iso))
    except OSError:
        return False


def _images_of(xml):
    """The images that a WIM's own description lists."""
    if xml and not any(xml):
        debug.log.warning("The description of a WIM is empty: %d bytes of zeros", len(xml))
        return HOLE
    text = xml.decode("utf-16", "replace")
    begin, stop = text.find("<WIM"), text.rfind("</WIM>")
    if begin == -1:
        debug.log.warning("The description of a WIM is not text: %d bytes, starting with %s", len(xml), xml[:32].hex())
        return []
    out = []
    try:
        root = ET.fromstring(text[begin:stop + 6] if stop > begin else text[begin:])
    except ET.ParseError as e:                  # take what can be read, piece by piece
        debug.log.warning("The description of a WIM has a mistake (%s), so it is read piece by piece", e)

        def value(piece, tag):
            m = re.search(rf"<{tag}>([^<]*)</{tag}>", piece)
            return html.unescape(m[1]) if m else ""
        root = ET.Element("WIM")
        for n, piece in re.findall(r"<IMAGE\s+INDEX\s*=\s*[\"'](\d+)[\"']\s*>(.*?)</IMAGE>", text, re.S):
            i = ET.SubElement(root, "IMAGE", INDEX=n)
            w = ET.SubElement(i, "WINDOWS")
            for tag in ("DISPLAYNAME", "NAME", "DESCRIPTION"):
                ET.SubElement(i, tag).text = value(piece, tag)
            for tag in ("EDITIONID", "INSTALLATIONTYPE"):
                ET.SubElement(w, tag).text = value(piece, tag)
            ET.SubElement(ET.SubElement(w, "VERSION"), "BUILD").text = value(piece, "BUILD")
            ET.SubElement(ET.SubElement(w, "LANGUAGES"), "DEFAULT").text = value(piece, "DEFAULT") or value(piece, "LANGUAGE")
    for i in root.iter("IMAGE"):
        build = i.findtext("WINDOWS/VERSION/BUILD") or ""
        out.append(dict(n=int(i.get("INDEX") or 0), name=(i.findtext("DISPLAYNAME") or i.findtext("NAME") or i.findtext("DESCRIPTION") or "Windows").strip(),
                        id=i.findtext("WINDOWS/EDITIONID") or "", language=i.findtext("WINDOWS/LANGUAGES/DEFAULT") or i.findtext("WINDOWS/LANGUAGES/LANGUAGE") or "",
                        build=int(build) if build.isdigit() else 0, kind=i.findtext("WINDOWS/INSTALLATIONTYPE") or ""))
    return out


def _sorted_out(lists):
    """Setup's own images apart from the ones that are installed, and "hole" when a description was empty."""
    todo, setup = [], []
    for images in lists:
        own = images and all(i["kind"].lower() == "windowspe" or i["id"].lower() == "windowspe" or re.search(r"windows (pe|setup)\b", i["name"], re.I) for i in images)
        if own:
            setup = setup or images
        elif len(images) > len(todo):
            todo = images
    return (todo, setup, "hole") if not todo and any(x is HOLE for x in lists) else (todo, setup)


def _where(head):
    """(size, place) of the description that a WIM's header points to."""
    size, at = struct.unpack_from("<Q", head, 72)[0] & (1 << 56) - 1, struct.unpack_from("<Q", head, 80)[0]
    if 0 < size <= 256 << 20 and at >= 208:
        return size, at
    debug.log.warning("The header of a WIM names no usable description: %s", head[:120].hex())
    return 0, 0


def _images_in_file(iso):
    """Look for the WIM files in the disc image itself. They are nearly always stored in one piece, so this is quick and needs no other program.
    For the others there is _images_through_7z()."""
    lists, block = [], 8 << 20
    with open(iso, "rb") as f:
        end, pos = os.fstat(f.fileno()).st_size, 0
        while pos < end:
            f.seek(pos)
            data = f.read(block)
            if not data:
                break
            here = data.find(WIM)
            while here != -1 and here % 2048:       # files begin where a sector of the disc begins
                here = data.find(WIM, here + 1)
            if here == -1:
                pos += block
                continue
            start = pos + here
            pos = start + 2048
            f.seek(start)
            head = f.read(208)
            size, at = _where(head) if len(head) == 208 else (0, 0)
            if size and start + at + size > end:
                debug.log.warning("A WIM at %d would end after the disc image does: %d + %d of %d bytes. Is the file complete?", start, at, size, end)
            elif size:
                f.seek(start + at)
                images = _images_of(f.read(size))
                if images or images is HOLE:
                    lists.append(images)
                    pos = (start + at + size + 2047) // 2048 * 2048
    return _sorted_out(lists)


def _images_through_7z(iso, names):
    """The same for a disc image that keeps its files in pieces."""
    lists = []
    for name in (n for n in names if re.search(r"(^|/)sources/(install|boot)\.(wim|esd|swm)$", n, re.I)):
        p = _open(iso, name)
        try:
            head = p.stdout.read(208)
            size, at = _where(head) if len(head) == 208 and head[:8] == WIM else (0, 0)
            if head[:8] != WIM:
                debug.log.warning("7z gave %d bytes for %s, starting with %s", len(head), name, head[:16].hex())
            left = at - len(head)
            while size and left > 0:            # the description is at the end, so read the file through once
                chunk = p.stdout.read(min(left, 4 << 20))
                if not chunk:
                    debug.log.warning("7z stopped %d bytes before the description of %s", left, name)
                    size = 0
                    break
                left -= len(chunk)
            if size:
                lists.append(_images_of(p.stdout.read(size)))
        finally:
            p.kill()
            p.communicate()
    return _sorted_out(lists)


def windows_version(images, setup, hint=""):
    """(system, title) of a Windows disc. system is 'windows' when the disc does not say which Windows it is.
    The names of the editions come first, then the build number, then the name of the file."""
    names = [i["name"] for i in images]
    title = next((m[0] for n in names if (m := re.search(r"Windows (Server )?(\d+(\.\d+)?|Vista|XP)", n, re.I))), "")
    build = max([i["build"] for i in images] or [i["build"] for i in setup] or [0])
    server = any("server" in f"{i['kind']} {i['name']} {i['id']}".lower() for i in images) or (not images and re.search(r"server", hint, re.I))
    if not title and server:
        title = "Windows Server"
    if not title and images and build:
        title = "Windows 11" if build >= 22000 else "Windows 10" if build >= 10240 else ""
    if not title and (m := re.search(r"win(?:dows)?[ _.-]*(10|11)(?!\d)", hint, re.I)) and (not build or (build >= 22000) == (m[1] == "11")):
        title = f"Windows {m[1]}"
    return {"windows 11": "windows11", "windows 10": "windows10", "": "windows"}.get(title.lower(), "other"), title or "Windows"


def setup_key(iso, edition):
    """The key that this disc itself lists for installing an edition, or ''. It only selects the edition. It does not activate Windows."""
    name = next((n for n in _listing(iso) if n.lower() == "sources/product.ini"), None)
    if name is None or not edition:
        return ""
    data = _open(iso, name).communicate()[0]
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "latin-1", "replace")
    m = re.search(rf"^\s*{re.escape(edition)}\s*=\s*((?:[A-Z0-9]{{5}}-){{4}}[A-Z0-9]{{5}})\s*$", text, re.M | re.I)
    return m[1].upper() if m else ""


def identify(iso):
    """(system, title) of an installation disc. system is a key of assistant.SYSTEMS, 'windows' when it does not say which one, 'other', or '' when it is no such disc."""
    if not os.path.isfile(iso):
        return "", "There is no such file."
    label = label_of(iso)
    if label is None:
        return "", "This file is not a disc image."
    names = _listing(iso)
    if any(re.search(r"(^|/)sources/(install\.(wim|esd|swm)|boot\.wim)$", n, re.I) for n in names):
        return windows_version(*_windows(iso, names)[:2], f"{os.path.basename(iso)} {label}")
    text = label
    if ".disk/info" in names:                   # Ubuntu, Debian and what is made from them
        p = _open(iso, ".disk/info")
        text = p.communicate()[0].decode("utf-8", "replace").strip() or label
    title = re.split(r'\s+["-]|\s+\(', text)[0].strip() or "a system without a name"
    for key, words in (("ubuntu26.04", r"(X|K)?ubuntu(-\w+)? 26\.04"), ("ubuntu24.04", r"(X|K)?ubuntu(-\w+)? 24\.04"), ("mint", r"linux mint"),
                       ("debian", r"debian"), ("fedora", r"fedora"), ("arch", r"arch_")):
        if re.match(words, text, re.I):
            return key, title.replace("_", " ")
    return "other", title


def maybe_windows11(path):
    """Could this disc be Windows 11, although identify() did not recognize it? True also when it could not be looked into. The person chose
    Windows 11 for it, and a VM without Secure Boot would be refused by Setup in the middle of the installation."""
    return not _listing(path) or osinfo(path) == "win11" or bool(re.search(r"win(dows)?[ _.-]*11(?!\d)", f"{os.path.basename(path)} {label_of(path) or ''}", re.I))


def osinfo(path):
    """What Ubuntu's own list of discs calls the system on it, or ''."""
    try:
        r = subprocess.run(["osinfo-detect", path], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    m = re.search(r"OS '([^']+)'", r.stdout)
    return m[1] if m else ""


def named_in(text, isos):
    """The .iso files that a person's text names: (path or '', the name as written)."""
    out = []
    for word in re.findall(r"[^\s\"'“”<>|]+\.iso\b", text, re.I):
        path = os.path.expanduser(word)
        if not (os.path.isabs(path) and os.path.isfile(path)):
            path = next((p for p in isos if os.path.basename(p).lower() == os.path.basename(word).lower()), "")
        out.append((path, os.path.basename(word)))
    return out
