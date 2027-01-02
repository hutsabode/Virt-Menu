"""The firmware of a VM that exists: BIOS, UEFI or UEFI with Secure Boot, and its TPM. How to change it, and what a change could break.

UEFI keeps its settings in a small file for each VM (NVRAM): the start entries, and with Secure Boot also the keys of those who may sign a system.
That file has to match the firmware. An old file with new firmware would leave Secure Boot without keys, and so switched off, although the VM's
definition says that it is on. libvirt never replaces a file that is there. So each kind of firmware gets a file of its own here, and the
earlier one stays where it is. What belongs to it is noted in the VM's definition. That makes every change here one that can be taken back:
who chooses the earlier firmware again gets it back with its settings.

No GTK is loaded here, because core.py needs parts of this without a window."""
import json
import os
import re
import struct
import xml.etree.ElementTree as ET
import zlib

BIOS, UEFI, SECURE = "bios", "uefi", "secure"
NONE, TPM2, OTHER = "none", "2.0", "other"      # what a VM can have as a TPM. OTHER: an old 1.2, or this computer's own
NS = "https://virtmenu.invalid/firmware"
NOTE = f"{{{NS}}}earlier"                       # where the earlier firmware is noted, below <metadata>
ET.register_namespace("virtmenu-firmware", NS)
MINE = ("firmware", "loader", "nvram")          # the parts of <os> that say which firmware a VM has. The start order is there as well, and stays
NVRAM = "/var/lib/libvirt/qemu/nvram"           # where the system's libvirt keeps these files


class CannotChange(Exception):
    """This VM can't have that firmware. The text says why."""


# ------------------------------------------------------------- what a VM has

def kind(root):
    """BIOS, UEFI or SECURE, as the VM's definition says it.

    Secure Boot counts only with keys. Firmware that could do it, but was given none, starts everything, like plain UEFI."""
    osel, loader = root.find("os"), root.find("os/loader")
    if osel is None or osel.get("firmware") != "efi" and (loader is None or loader.get("type") != "pflash"):
        return BIOS
    on = {f.get("name"): f.get("enabled") for f in osel.findall("firmware/feature")}
    able = on.get("secure-boot") == "yes" or loader is not None and loader.get("secure") == "yes"
    # A definition that says nothing about keys was written by hand. Then what it does say counts.
    return SECURE if able and on.get("enrolled-keys", "yes") == "yes" else UEFI


def tpm(root):
    """NONE, TPM2 or OTHER."""
    el = root.find("devices/tpm")
    if el is None:
        return NONE
    back = el.find("backend")
    # libvirt takes 2.0 for an emulated one when no version is given
    return TPM2 if back is not None and back.get("type") == "emulator" and back.get("version", "2.0") == "2.0" else OTHER


# ------------------------------------------------------------- changing it

def _earlier(root):
    """{kind: the parts of <os> as text} that this VM had before. A copy of a VM brings the note along, but the files belong to the original.
    That is why the note names its VM, and counts only there."""
    el = root.find(f"metadata/{NOTE}")
    try:
        note = json.loads(el.text) if el is not None else {}
        return dict(note["kinds"]) if note.get("vm") == root.findtext("uuid") else {}
    except (ValueError, TypeError, KeyError, AttributeError):
        return {}                               # damaged by hand. Then the VM gets new settings instead of its earlier ones


def _note(root, kinds):
    """Write down the earlier firmware, or remove the note when there is none."""
    meta = root.find("metadata")
    for el in meta.findall(NOTE) if meta is not None else ():
        meta.remove(el)
    if kinds:
        if meta is None:
            meta = ET.Element("metadata")
            root.insert(0, meta)
        ET.SubElement(meta, NOTE).text = json.dumps(dict(vm=root.findtext("uuid"), kinds=kinds))


def files(root):
    """The files with UEFI settings that belong to this VM and that its definition does not use now. They go when the VM is deleted, because
    libvirt only knows the one in use. One that stayed would be taken by the next VM of the same name, with the wrong settings in it."""
    now, out = root.findtext("os/nvram"), []
    for text in _earlier(root).values():
        path = ET.fromstring(text).findtext("nvram")
        if path and path != now:
            out.append(path)
    return out


def change(root, want, tpm_wanted, system=True):
    """Give the definition this firmware and TPM. Raises CannotChange when that is impossible.

    system: the VM belongs to the system's libvirt, whose folder for the settings is known. In the other case libvirt chooses the place."""
    now = kind(root)
    if want != now:
        _firmware(root, now, want, system)
    if tpm_wanted != tpm(root) and tpm_wanted != OTHER:         # OTHER is only offered to a VM that has it, and means: leave it alone
        _tpm(root, tpm_wanted)


def _firmware(root, now, want, system):
    osel, machine = root.find("os"), root.find("os/type").get("machine", "")
    if want == SECURE and "q35" not in machine and root.find("os/type").get("arch", "x86_64") == "x86_64":
        raise CannotChange("Secure Boot works only with the Q35 chipset. This VM has the older i440FX. "
                           "The safe way is a new VM: choose Windows 11 there, and it gets everything that Windows 11 needs.")
    earlier = _earlier(root)
    # 1. Note what the VM has now. A BIOS has no settings to keep.
    kept = ET.Element("os", {"firmware": osel.get("firmware")} if osel.get("firmware") else {})
    for el in [e for e in osel if e.tag in MINE]:
        osel.remove(el)
        kept.append(el)
    osel.attrib.pop("firmware", None)
    if now != BIOS:
        earlier[now] = ET.tostring(kept, encoding="unicode")
    # 2. Secure Boot needs system management mode, and libvirt turns it on for it. Without Secure Boot nothing needs it.
    smm = root.find("features/smm")
    if now == SECURE and smm is not None:
        root.find("features").remove(smm)
    # 3. The new firmware: what the VM had of this kind before, or a new one that libvirt picks from what is installed.
    new = []
    if want in earlier:
        old = ET.fromstring(earlier.pop(want))
        osel.attrib.update(old.attrib)
        new = list(old)
    elif want != BIOS:
        osel.set("firmware", "efi")
        says = "yes" if want == SECURE else "no"
        features = ET.Element("firmware")
        for name in ("secure-boot", "enrolled-keys"):           # with keys, or Secure Boot would be there, but off
            ET.SubElement(features, "feature", enabled=says, name=name)
        # Without this, libvirt may pick the build for AMD SEV, which forgets its settings. core.py does the same for a new VM.
        new = [features, ET.Element("loader", stateless="no")]
        # A name that no other VM can have, or libvirt would go on with a file that is there already
        folder = os.path.dirname(kept.findtext("nvram") or "") or (NVRAM if system else "")
        if folder:
            new.append(ET.Element("nvram"))
            new[-1].text = f"{folder}/{root.findtext('name')}_{root.findtext('uuid')[:8]}_{want}_VARS.fd"
    for i, el in enumerate(new, list(osel).index(osel.find("type")) + 1):      # where libvirt has them, so that the person sees a short list of changes
        osel.insert(i, el)
    _note(root, earlier)


def _tpm(root, want):
    """Add an emulated TPM 2.0, or take the TPM out. Its contents stay in libvirt's folder for the VM, and are there again if it comes back."""
    devs = root.find("devices")
    for el in devs.findall("tpm"):
        devs.remove(el)
    if want == TPM2:
        # The same model as in a new VM. Only PCs have it.
        pc = root.find("os/type").get("arch", "x86_64") in ("x86_64", "i686")
        el = ET.SubElement(devs, "tpm", model="tpm-crb" if pc else "tpm-tis")
        ET.SubElement(el, "backend", type="emulator", version="2.0")


# ------------------------------------------------------------- what is on the disks

class Unknown(Exception):
    """The disk can't be read from here, or it is kept in a way that is not understood. Nothing is concluded then."""


def contents(form, read):
    """A function (at, size) that gives bytes as the VM sees them on its disk.

    form: "raw" or "qcow2". read(at, size): bytes of the image file. Of a qcow2 only what is needed is looked up, so that it takes a moment
    whatever the size of the disk. The numbers are from QEMU's docs/interop/qcow2.txt."""
    if form == "raw":
        return read
    if form != "qcow2":
        raise Unknown(form)
    head = read(0, 104)
    if len(head) < 104 or head[:4] != b"QFI\xfb":
        raise Unknown("no qcow2 file")
    version, backing, _length, bits, _size, crypt, _l1_size, l1_at = struct.unpack_from(">IQIIQIIQ", head, 4)
    other = struct.unpack_from(">Q", head, 72)[0] if version >= 3 else 0
    if backing or crypt or other & ~3:          # on top of another file, encrypted, or a newer way that is not understood here. 3: marks of a crash
        raise Unknown("a qcow2 file of a special kind")
    cluster, place = 1 << bits, (1 << 56) - (1 << 9)

    def piece(n):
        """One cluster of the disk. b"" stands for one that was never written."""
        l2 = struct.unpack(">Q", read(l1_at + n // (cluster // 8) * 8, 8))[0] & place
        entry = struct.unpack(">Q", read(l2 + n % (cluster // 8) * 8, 8))[0] if l2 else 0
        if entry >> 62 & 1:                     # compressed, as in a downloaded image: the place and the number of sectors share the entry
            shift = 62 - (bits - 8)
            at = entry & ((1 << shift) - 1)
            sectors = (entry >> shift & ((1 << (bits - 8)) - 1)) + 1
            try:
                return zlib.decompressobj(-15).decompress(read(at, sectors * 512 - at % 512), cluster)
            except zlib.error as e:
                raise Unknown(str(e)) from e
        return b"" if entry & 1 or not entry & place else read(entry & place, cluster)

    def see(at, size):
        out = b""
        while len(out) < size:
            n, inside = divmod(at + len(out), cluster)
            out += piece(n).ljust(cluster, b"\0")[inside:inside + size - len(out)]
        return out
    return see


EFI_PART, BIOS_PART = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "21686148-6449-6e6f-744e-656564454649"


def _guid(b):
    """The id of a kind of partition as text. Its first three numbers are kept the other way round."""
    a, c, d = struct.unpack_from("<IHH", b)
    return f"{a:08x}-{c:04x}-{d:04x}-{b[8:10].hex()}-{b[10:16].hex()}"


def look(see):
    """What is on a disk: dict(blank, starts, locked).

    blank: nothing was ever written to its start, so no system is installed.
    starts: a set of BIOS and UEFI, how a system on it can start. Empty when it holds something, but nothing to start from.
    locked: "BitLocker" or "LUKS" when a part of it is encrypted, else "". Their keys are often kept in the TPM, which gives them out only as long
    as the firmware is the same."""
    start = see(0, 1 << 16)
    if not any(start):
        return dict(blank=True, starts=set(), locked="")
    starts, parts = set(), []
    sector = next((s for s in (512, 4096) if start[s:s + 8] == b"EFI PART"), 0)
    if sector:                                  # GPT, the newer partition table
        first, count, size = struct.unpack_from("<QII", start, sector + 72)
        if not 128 <= size <= 4096 or count > 1024:
            raise Unknown("a strange partition table")
        table = see(first * sector, min(count, 128) * size)
        for i in range(0, len(table), size):
            if any(table[i:i + 16]):
                what = _guid(table[i:i + 16])
                starts |= {EFI_PART: {UEFI}, BIOS_PART: {BIOS}}.get(what, set())
                parts.append(struct.unpack_from("<Q", table, i + 32)[0] * sector)
        # Legacy start from a disk with GPT without that partition: a mark in the old table that is kept for old programs
        if any(start[446 + 16 * i] == 0x80 for i in range(4)) and any(start[:440]):
            starts.add(BIOS)
    elif start[510:512] == b"\x55\xaa" and all(start[446 + 16 * i] in (0, 0x80) for i in range(4)):     # MBR, the old one
        for i in range(4):
            what, at = start[446 + 16 * i + 4], struct.unpack_from("<I", start, 446 + 16 * i + 8)[0]
            if what:
                parts.append(at * 512)
                starts |= {UEFI} if what == 0xEF else set()
        if any(start[:440]):                    # a program that a BIOS runs
            starts.add(BIOS)
    locked = ""
    for at in [0, *parts]:
        begin = see(at, 512)
        locked = locked or ("BitLocker" if begin[3:11] == b"-FVE-FS-" else "LUKS" if begin[:6] in (b"LUKS\xba\xbe", b"SKUL\xba\xbe") else "")
    return dict(blank=False, starts=starts, locked=locked)


def together(found):
    """What the disks of a VM say together. found: the answers of look(), None for a disk that can't be read.
    dict(empty, starts, locked, unread). empty is True only when that is certain, and also for a VM without disks."""
    seen = [x for x in found if x]
    return dict(empty=len(seen) == len(found) and all(x["blank"] for x in seen), starts=set().union(*(x["starts"] for x in seen)),
                locked=next((x["locked"] for x in seen if x["locked"]), ""), unread=len(seen) < len(found))


# ------------------------------------------------------------- what to say about it

NAMES = {BIOS: "BIOS", UEFI: "UEFI", SECURE: "UEFI with Secure Boot"}
BACK = "If it does not start, come back here and choose the earlier firmware. It returns with its settings."


def notes(root, want, tpm_wanted, disks, windows, plan=None, direct=lambda _root: ""):
    """[(level, text)] about a change, before it is made. A "bad" one can stop an installed system from starting, so the person is asked first.

    disks: what together() says, None while it is not known yet. windows: Windows runs in the VM, as far as its definition says. plan: its
    passthrough plan. direct(root): why the picture of its card needs the private network, or "" (gpu.needs_link)."""
    now, had, out = kind(root), tpm(root), []
    new, gone = want != now, had != NONE and tpm_wanted == NONE
    if not new and tpm_wanted == had:
        return []
    if new and want == SECURE and "q35" not in root.find("os/type").get("machine", "") and root.find("os/type").get("arch", "x86_64") == "x86_64":
        return [("bad", "This VM has the i440FX chipset, and Secure Boot works only with Q35. The safe way is a new VM. virtual-virtman changes the chipset of this one only together with a virtual IOMMU, on the page Nested Virtualization.")]
    if disks is None:
        return [("note", "Looking at the VM's disks, to see what this change means for them…")]
    if disks["empty"]:
        out.append(("good", "The VM has no system on its disks that this change could harm."))
    else:
        old, coming = BIOS if now == BIOS else UEFI, BIOS if want == BIOS else UEFI
        if new and old != coming:
            if disks["starts"] and coming not in disks["starts"]:
                out.append(("bad", f"The system on the VM's disk was installed for {old.upper()} and will not start with {coming.upper()}. "
                            f"Install it again after the change, or leave this as it is. {BACK}"))
            elif coming not in disks["starts"]:     # nothing to start from was found, or a disk could not be read
                out.append(("bad", f"virtual-virtman can't tell how the system on the VM's disks was installed. One that was installed for {old.upper()} does not start with {coming.upper()}. {BACK}"))
        elif new and not windows:
            out.append(("caution", "The VM gets new UEFI settings, so it forgets its start entries. Ubuntu and Windows are found all the same. Some other systems are not. " + BACK))
        if new and want == SECURE and not windows:
            out.append(("caution", "Secure Boot starts only signed systems, such as Windows, Ubuntu, Debian and Fedora. In Linux, drivers that were built inside the VM, "
                        "as NVIDIA's often are, load only after you have signed them."))
        # A TPM that comes new holds no key yet, so only a TPM that was there can lock something
        if (new or gone) and had != NONE and (disks["locked"] or disks["unread"]):
            what = "The VM's disk is encrypted" if disks["locked"] else "One of the VM's disks can't be read from here. If it is encrypted"
            key = "the BitLocker recovery key. Have it ready, or pause BitLocker in Windows first" if disks["locked"] == "BitLocker" or windows else \
                "its password. Make sure that you know it"
            out.append(("bad", f"{what}{', and' if disks['locked'] else ','} after this change it can ask for {key}. The TPM gives out its key only while the firmware and the TPM stay the same."))
        if gone and windows:
            out.append(("caution", "Without the TPM, a Windows PIN stops working. Sign in with the password once, and set a new PIN."))
    if (plan or {}).get("window") and not plan["window"].get("link") and new and want == SECURE and not direct(root):
        out.append(("caution", "Direct Access shows this VM's card through shared memory, and Secure Boot closes that way. After the change, press Add Deskflow on the page "
                    "Direct Access. virtual-virtman then offers the private network instead."))
    if had == OTHER and tpm_wanted == TPM2:
        out.append(("caution", "The new TPM starts empty. What the system kept in the one that it has now is not in it."))
    return out


def is_windows(root):
    return bool(re.search(r"microsoft\.com/win", ET.tostring(root, encoding="unicode"))) or root.find("features/hyperv") is not None
