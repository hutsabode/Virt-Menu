"""Changing the firmware of a VM that exists. What must never happen: old settings under new firmware, a system that stops starting without a
warning, and a disk that is called empty when it is not."""
import shutil
import struct
import subprocess
import uuid
import xml.etree.ElementTree as ET

import pytest

from virtmenu import firmware as fw

ID = "448e7f8c-75f1-4697-8dfe-7c8fb22c34ca"
VARS = "/var/lib/libvirt/qemu/nvram/w_VARS.fd"
LOADER = "<loader readonly='yes' type='pflash' stateless='no' format='raw'>/usr/share/OVMF/OVMF_CODE_4M.fd</loader>"
PLAIN = f"""<firmware><feature enabled='no' name='enrolled-keys'/><feature enabled='no' name='secure-boot'/></firmware>{LOADER}
<nvram template='/usr/share/OVMF/OVMF_VARS_4M.fd'>{VARS}</nvram>"""
TPM = "<tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm>"


def vm(inside=PLAIN, attr="firmware='efi'", machine="pc-q35-10.2", devices="", features="<acpi/>", name="w", uuid_=ID):
    return ET.fromstring(f"<domain><name>{name}</name><uuid>{uuid_}</uuid><os {attr}><type arch='x86_64' machine='{machine}'>hvm</type>{inside}<boot dev='cdrom'/></os>"
                         f"<features>{features}</features><devices>{devices}</devices></domain>")


def text(root):
    return ET.canonicalize(ET.tostring(root, encoding="unicode"), strip_text=True)


SECURE = "<firmware><feature enabled='yes' name='secure-boot'/><feature enabled='{}' name='enrolled-keys'/></firmware>"


@pytest.mark.parametrize("root, kind", [
    (vm(), "uefi"), (vm("", ""), "bios"), (vm(SECURE.format("yes")), "secure"), (vm("<loader type='pflash' secure='yes'>x</loader>", ""), "secure"),
    (vm(SECURE.format("no") + "<loader type='pflash' secure='yes'>x</loader>"), "uefi"),      # able to, but without keys it lets everything start
    (vm("<loader type='rom'>/usr/share/seabios/bios.bin</loader>", ""), "bios"), (vm("<loader type='pflash'>x</loader>", ""), "uefi")])
def test_what_a_vm_has_is_read(root, kind):
    assert fw.kind(root) == kind


@pytest.mark.parametrize("devices, has", [("", "none"), (TPM, "2.0"), ("<tpm><backend type='emulator'/></tpm>", "2.0"), ("<tpm><backend type='emulator' version='1.2'/></tpm>", "other"),
                                          ("<tpm><backend type='passthrough'/></tpm>", "other")])
def test_the_tpm_is_read(devices, has):
    assert fw.tpm(vm(devices=devices)) == has


def test_windows_11_gets_what_it_asks_for():
    root = vm()
    fw.change(root, "secure", "2.0")
    assert fw.kind(root) == "secure" and fw.tpm(root) == "2.0"
    assert {f.get("name"): f.get("enabled") for f in root.findall("os/firmware/feature")} == {"secure-boot": "yes", "enrolled-keys": "yes"}
    assert not root.find("os/loader").text                      # libvirt picks the one that fits
    assert root.findtext("os/nvram") not in (VARS, None)        # the old settings have no keys, and libvirt would go on with them
    assert root.find("os/boot").get("dev") == "cdrom" and root.find("os/type").text == "hvm"
    assert fw.files(root) == [VARS]                             # so that they go when the VM is deleted


@pytest.mark.parametrize("way", [("secure", "uefi"), ("bios", "uefi"), ("secure", "bios", "uefi"), ("bios", "secure", "bios", "uefi")])
def test_every_change_can_be_taken_back(way):
    root = vm()
    before = text(root.find("os"))
    for want in way:
        fw.change(root, want, "none")
        assert fw.kind(root) == want
    assert text(root.find("os")) == before
    assert VARS not in fw.files(root)                           # in use, so nobody may delete it as an old one


def test_secure_boot_returns_with_its_own_settings():
    root = vm()
    fw.change(root, "secure", "none")
    first = root.findtext("os/nvram")
    fw.change(root, "uefi", "none")
    assert fw.files(root) == [first]
    fw.change(root, "secure", "none")
    assert root.findtext("os/nvram") == first


def test_what_only_secure_boot_needs_goes_with_it():
    root = vm(SECURE.format("yes"), features="<acpi/><smm state='on'/>")
    fw.change(root, "bios", "none")
    assert root.find("features/smm") is None and root.find("os").attrib == {} and root.find("os/firmware") is None


def test_a_copy_does_not_take_the_files_of_the_original():
    root = vm()
    fw.change(root, "secure", "none")
    root.find("uuid").text = str(uuid.uuid4())
    assert fw.files(root) == []
    fw.change(root, "uefi", "none")
    assert root.findtext("os/nvram") not in (VARS, None)


def test_a_damaged_note_does_no_harm():
    for bad in ("", "x", "[]", "{}", '{"vm": 1}'):
        root = vm()
        fw.change(root, "secure", "none")
        root.find("metadata")[0].text = bad
        assert fw.files(root) == []
        fw.change(root, "uefi", "none")
        assert fw.kind(root) == "uefi"


def test_without_a_known_folder_libvirt_chooses_the_place():
    root = vm("", "")
    fw.change(root, "uefi", "none", system=False)
    assert root.find("os/nvram") is None


def test_an_old_chipset_says_so():
    root = vm(machine="pc-i440fx-10.2")
    before = text(root)
    with pytest.raises(fw.CannotChange, match="Q35"):
        fw.change(root, "secure", "2.0")
    assert text(root) == before
    fw.change(root, "bios", "2.0")
    assert fw.kind(root) == "bios"


def test_another_tpm_stays_until_it_is_replaced():
    root = vm(devices="<tpm model='tpm-tis'><backend type='emulator' version='1.2'/></tpm>")
    fw.change(root, "secure", "other")
    assert root.find("devices/tpm/backend").get("version") == "1.2"
    fw.change(root, "secure", "2.0")
    assert [t.find("backend").get("version") for t in root.findall("devices/tpm")] == ["2.0"]
    fw.change(root, "secure", "none")
    assert root.find("devices/tpm") is None


# ------------------------------------------------------------- the disks

MIB = 1 << 20


def gpt(*kinds, locked=b"", sector=512):
    """A disk with these partitions, as an installer leaves it."""
    d = bytearray(8 * MIB)
    d[446:462] = bytes([0, 0, 2, 0, 0xEE, 255, 255, 255]) + struct.pack("<II", 1, 0xFFFFFFFF)
    d[510:512] = b"\x55\xaa"
    d[sector:sector + 8] = b"EFI PART"
    struct.pack_into("<QII", d, sector + 72, 2, 128, 128)
    for i, k in enumerate(kinds):
        at = 2 * sector + 128 * i
        d[at:at + 16] = uuid.UUID(k).bytes_le
        struct.pack_into("<Q", d, at + 32, (i + 1) * MIB // sector)
    at = len(kinds) * MIB
    d[at:at + len(locked)] = locked
    return bytes(d)


def mbr(kind=7, program=b"\xfa\x33"):
    d = bytearray(4 * MIB)
    d[:len(program)] = program
    d[446:462] = bytes([0x80, 0, 0, 0, kind, 0, 0, 0]) + struct.pack("<II", 2048, 2048)
    d[510:512] = b"\x55\xaa"
    return bytes(d)


DATA = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
BITLOCKER = b"\xeb\x58\x90-FVE-FS-"


def of(data):
    return lambda at, size: data[at:at + size]


@pytest.mark.parametrize("data, blank, starts, locked", [
    (bytes(MIB), True, set(), ""), (gpt(fw.EFI_PART, DATA), False, {"uefi"}, ""), (gpt(fw.EFI_PART, DATA, sector=4096), False, {"uefi"}, ""),
    (gpt(fw.BIOS_PART, DATA), False, {"bios"}, ""), (gpt(fw.BIOS_PART, fw.EFI_PART, DATA), False, {"bios", "uefi"}, ""), (gpt(DATA), False, set(), ""),
    (mbr(), False, {"bios"}, ""), (mbr(0xEF, b""), False, {"uefi"}, ""), (gpt(fw.EFI_PART, DATA, locked=BITLOCKER), False, {"uefi"}, "BitLocker"),
    (gpt(fw.EFI_PART, DATA, locked=b"LUKS\xba\xbe\0\2"), False, {"uefi"}, "LUKS"), (b"LUKS\xba\xbe" + bytes(MIB), False, set(), "LUKS"), (b"some data" + bytes(MIB), False, set(), "")])
def test_what_is_on_a_disk(data, blank, starts, locked):
    assert fw.look(of(data)) == dict(blank=blank, starts=starts, locked=locked)


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="needs qemu-img")
@pytest.mark.parametrize("options", [(), ("-c",), ("-o", "compat=0.10"), ("-o", "cluster_size=4096"), ("-o", "cluster_size=2M"), ("-c", "-o", "cluster_size=4096")])
def test_a_qcow2_shows_the_same_as_the_disk_in_it(tmp_path, options):
    data = gpt(fw.EFI_PART, DATA, locked=BITLOCKER)
    (tmp_path / "raw").write_bytes(data)
    subprocess.run(["qemu-img", "convert", "-O", "qcow2", *options, tmp_path / "raw", tmp_path / "q"], check=True)
    see = fw.contents("qcow2", of((tmp_path / "q").read_bytes()))
    assert see(0, len(data)) == data
    assert see(1000, 70000) == data[1000:71000]
    assert fw.look(see)["locked"] == "BitLocker"


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="needs qemu-img")
def test_unusual_images_are_not_judged(tmp_path):
    def make(*a):
        subprocess.run(["qemu-img", "create", "-q", *a, tmp_path / "x", "64M"], check=True)
        return of((tmp_path / "x").read_bytes())
    assert fw.look(fw.contents("qcow2", make("-f", "qcow2")))["blank"]
    (tmp_path / "base").write_bytes(gpt(fw.EFI_PART))
    for read, form in ((make("-f", "qcow2", "-b", tmp_path / "base", "-F", "raw"), "qcow2"), (make("-f", "vmdk"), "vmdk"), (of(b""), "qcow2")):
        with pytest.raises(fw.Unknown):
            fw.contents(form, read)


def test_empty_only_when_all_disks_are_known():
    blank, full = dict(blank=True, starts=set(), locked=""), dict(blank=False, starts={"uefi"}, locked="")
    assert fw.together([blank, blank])["empty"] and fw.together([])["empty"]
    assert not fw.together([blank, full])["empty"] and not fw.together([blank, None])["empty"] and not fw.together([None])["empty"]


# ------------------------------------------------------------- the warnings

EMPTY = dict(empty=True, starts=set(), locked="", unread=False)


def on(*starts, locked="", unread=False):
    return dict(empty=False, starts=set(starts), locked=locked, unread=unread)


def levels(*a, **k):
    return [level for level, _t in fw.notes(*a, **k)]


def words(*a, **k):
    return " ".join(t for _l, t in fw.notes(*a, **k))


def test_nothing_is_said_before_a_choice():
    assert fw.notes(vm(), "uefi", "none", on("uefi"), True) == []


def test_an_empty_disk_needs_no_warning():
    assert levels(vm(), "secure", "2.0", EMPTY, True) == ["good"] and levels(vm(), "bios", "none", EMPTY, True) == ["good"]


@pytest.mark.parametrize("root, want, disks, bad", [
    (vm(), "bios", on("uefi"), True), (vm("", ""), "uefi", on("bios"), True), (vm("", ""), "secure", on("bios"), True), (vm("", ""), "uefi", on("bios", "uefi"), False),
    (vm(), "bios", on(), True), (vm("", ""), "uefi", on(unread=True), True), (vm(), "secure", on("uefi"), False)])
def test_a_system_that_would_not_start_is_a_warning(root, want, disks, bad):
    assert ("bad" in levels(root, want, "none", disks, True)) == bad


def test_an_encrypted_disk_and_its_tpm():
    with_tpm = vm(devices=TPM)
    for want, chip in (("secure", "2.0"), ("uefi", "none")):
        assert "BitLocker recovery key" in words(with_tpm, want, chip, on("uefi", locked="BitLocker"), True)
    assert "recovery key" not in words(with_tpm, "secure", "2.0", on("uefi"), True)
    assert "bad" not in levels(vm(), "uefi", "2.0", on("uefi", locked="BitLocker"), True)       # a new TPM can't have locked anything
    assert "password" in words(with_tpm, "secure", "2.0", on("uefi", locked="LUKS"), False)


def test_direct_access_over_shared_memory():
    plan = dict(window=dict(mib=64))
    assert "Add Deskflow" in words(vm(), "secure", "none", on("uefi"), False, plan)
    assert "Add Deskflow" not in words(vm(), "secure", "none", on("uefi"), False, dict(window=dict(link=3)))
    assert "Add Deskflow" not in words(vm(), "secure", "none", on("uefi"), True, plan, lambda _r: "Windows never uses it")


def test_the_old_chipset_is_explained_when_secure_boot_is_chosen():
    old = vm(machine="pc-i440fx-10.2")
    assert "i440FX" in words(old, "secure", "none", None, False) and fw.notes(old, "uefi", "none", None, False) == []
