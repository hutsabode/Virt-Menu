"""Reading machines of VirtualBox and their disks. The files are made here, byte by byte, so that no VirtualBox is needed."""
import io
import os
import shutil
import struct
import tarfile
import uuid
import xml.etree.ElementTree as ET

import pytest

from virtmenu import convert, folders, image_layers, vbox_xml, virtualbox
from virtmenu.image_layers import Unreadable

MIB = 1 << 20


def vdi(path, blocks, size=8 * MIB, me=None, parent=None):
    """A .vdi file. blocks: {number of the MiB: the byte that fills it}, None for one that was discarded and reads as zeros. parent: the uuid of the image below, for a snapshot."""
    count = size // MIB
    table = [0xffffffff] * count
    data = b""
    for n, (at, byte) in enumerate((k, v) for k, v in sorted(blocks.items())):
        if byte is None:
            table[at] = 0xfffffffe
        else:
            table[at] = len(data) // MIB
            data += bytes([byte]) * MIB
    me, parent = me or uuid.uuid4(), parent or uuid.UUID(int=0)
    head = b"<<< Oracle VM VirtualBox Disk Image >>>\n".ljust(64, b"\0")
    head += struct.pack("<II", 0xbeda107f, 0x00010001) + struct.pack("<III", 400, 4 if parent.int else 1, 0) + bytes(256)
    head += struct.pack("<II", 512, 1024) + struct.pack("<IIII", 0, 0, 0, 512) + struct.pack("<I", 0) + struct.pack("<Q", size) + struct.pack("<IIII", MIB, 0, count, len(data) // MIB)
    head += me.bytes_le + uuid.uuid4().bytes_le + parent.bytes_le + bytes(16)
    with open(path, "wb") as f:
        f.write(head.ljust(512, b"\0") + struct.pack(f"<{count}I", *table).ljust(512, b"\0") + data)
    return me


VBOX = """<?xml version="1.0"?>
<VirtualBox xmlns="http://www.virtualbox.org/" version="1.19-linux">
  <Machine uuid="{{{me}}}" name="My machine" OSType="{ostype}" snapshotFolder="Snapshots">
    <MediaRegistry><HardDisks>{disks}</HardDisks></MediaRegistry>
    <Hardware>
      <CPU count="{cpus}"/><Memory RAMSize="{ram}"/>{firmware}
      <Display controller="{screen}"/>
      <Network><Adapter slot="0" enabled="true" MACAddress="080027AABBCC" type="{nic}"><NAT/></Adapter></Network>
      <AudioAdapter controller="{sound}" enabled="true"/>
      <StorageControllers><StorageController name="c" type="{controller}" PortCount="2" Bootable="true">
        <AttachedDevice type="HardDisk" port="0" device="0"><Image uuid="{{{disk}}}"/></AttachedDevice>
      </StorageController></StorageControllers>
    </Hardware>
  </Machine>
</VirtualBox>"""


def machine(folder, ostype="Windows10_64", controller="AHCI", cpus=2, ram=4096, firmware="", nic="82540EM", sound="HDA", screen="VBoxSVGA", snapshot=False):
    """A whole machine in a folder. snapshot: its disk is in two layers."""
    base = vdi(folder / "disk.vdi", {0: 1, 2: 2, 3: 3})
    disks, now = f'<HardDisk uuid="{{{base}}}" location="disk.vdi" format="VDI" type="Normal"/>', base
    if snapshot:
        os.makedirs(folder / "Snapshots")
        now = uuid.uuid4()
        vdi(folder / "Snapshots" / f"{{{now}}}.vdi", {2: 9, 3: None, 5: 7}, me=now, parent=base)
        disks = f'<HardDisk uuid="{{{base}}}" location="disk.vdi" format="VDI" type="Normal"><HardDisk uuid="{{{now}}}" location="Snapshots/{{{now}}}.vdi" format="VDI"/></HardDisk>'
    file = folder / "My machine.vbox"
    file.write_text(VBOX.format(me=uuid.uuid4(), ostype=ostype, disks=disks, disk=now, controller=controller, cpus=cpus, ram=ram, firmware=firmware, nic=nic, sound=sound, screen=screen))
    return str(file)


@pytest.fixture(autouse=True)
def no_program(monkeypatch, tmp_path_factory):
    """VirtualBox's own list on the computer of whoever runs the tests has nothing to do with them."""
    monkeypatch.setenv("VBOX_USER_HOME", str(tmp_path_factory.mktemp("none")))


# -- the settings ---------------------------------------------------------------

def test_the_settings_come_from_the_file(tmp_path):
    m = virtualbox.read(machine(tmp_path, cpus=3, ram=3000))
    assert (m["name"], m["memory"], m["vcpus"], m["os"], m["firmware"], m["nic"], m["mac"], m["sound"]) == ("My machine", 3000, 3, "win10", "bios", "e1000", "08:00:27:aa:bb:cc", "ich6")
    assert m["disks"][0]["bus"] == "sata" and m["disks"][0]["known"] and not m["bare"]


def test_uefi_is_seen(tmp_path):
    assert virtualbox.read(machine(tmp_path, firmware='<Firmware type="EFI"/>'))["firmware"] == "uefi"


def test_os2_gets_what_it_is_known_to_need(tmp_path):
    m = virtualbox.read(machine(tmp_path, ostype="OS2Warp45", controller="PIIX4", nic="Am79C973", sound="SB16", cpus=1, ram=256))
    assert (m["hardware"], m["processor"], m["acpi"], m["disks"][0]["bus"], m["nic"], m["sound"], m["os"]) == ("dos", "pentium3", False, "ide", "pcnet", "sb16", "")
    assert any("OS/2" in text for _l, text in m["notes"])


def test_acpi_that_was_off_stays_off(tmp_path):
    assert virtualbox.read(machine(tmp_path, ostype="Windows98", firmware='<BIOS><ACPI enabled="false"/></BIOS>'))["acpi"] is False
    other = tmp_path / "b"
    other.mkdir()
    assert virtualbox.read(machine(other))["acpi"] is True


def test_the_hardware_clock_shows_what_it_did(tmp_path):
    """Windows and DOS keep the local time in it, Linux mostly UTC. VirtualBox only writes it down when it is UTC."""
    assert virtualbox.read(machine(tmp_path))["offset"] == "localtime"
    other = tmp_path / "b"
    other.mkdir()
    assert virtualbox.read(machine(other, firmware='<RTC localOrUTC="UTC"/>'))["offset"] == "utc"


def test_a_controller_that_qemu_does_not_have_is_told(tmp_path):
    m = virtualbox.read(machine(tmp_path, controller="LsiLogic"))
    assert m["disks"][0]["bus"] == "sata" and not m["disks"][0]["known"]
    assert any("LsiLogic" in text for _l, text in m["notes"])


def test_a_file_from_another_computer_finds_its_disk(tmp_path):
    file = machine(tmp_path)
    text = open(file, encoding="utf-8").read().replace('location="disk.vdi"', 'location="C:\\Users\\Someone\\VirtualBox VMs\\My machine\\disk.vdi"')
    open(file, "w", encoding="utf-8").write(text)
    assert virtualbox.read(file)["disks"][0]["layers"][0]["file"] == str(tmp_path / "disk.vdi")


def test_a_missing_disk_is_said(tmp_path):
    file = machine(tmp_path)
    os.unlink(tmp_path / "disk.vdi")
    with pytest.raises(Unreadable):
        virtualbox.read(file)


# -- the disks ------------------------------------------------------------------

def test_a_snapshot_lies_over_the_disk(tmp_path):
    m = virtualbox.read(machine(tmp_path, snapshot=True))
    assert len(m["disks"][0]["layers"]) == 2 and not m["direct"]
    with image_layers.Disk(m["disks"][0]["layers"]) as d:
        assert [d.read(n * MIB, 1)[0] for n in range(8)] == [1, 0, 9, 0, 0, 7, 0, 0]       # MiB 2 is newer above, MiB 3 was discarded there


def test_a_snapshot_alone_is_refused(tmp_path):
    vdi(tmp_path / "x.vdi", {0: 1}, parent=uuid.uuid4())
    with pytest.raises(Unreadable):
        virtualbox.read(str(tmp_path / "x.vdi"))


def test_a_vbox_file_can_not_name_a_plain_file(tmp_path):
    """A prepared file could otherwise bring any file of the person into the VM."""
    file = machine(tmp_path)
    (tmp_path / "disk.vdi").write_bytes(b"secret" * 1000)
    with pytest.raises(Unreadable):
        virtualbox.read(file)


def boot_disk(path, kind, first=b"", active=0x80):
    """A disk with one partition of this kind, which begins with this text."""
    head = bytearray(512)
    head[0] = 0xfa
    head[446:462] = bytes([active, 0, 0, 0, kind, 0, 0, 0]) + struct.pack("<II", 63, 10000)
    head[510:512] = b"\x55\xaa"
    data = bytes(head) + bytes(62 * 512) + first
    vdi(path, {0: 0})
    with open(path, "r+b") as f:
        f.seek(1024)
        f.write(data)


@pytest.mark.parametrize("kind, first, hardware", [
    (0x06, b"\xeb\x3c\x90MSDOS5.0", "dos"), (0x0b, b"\xeb\x58\x90MSWIN4.1", "dos"), (0x0b, b"\xeb\x58\x90MSDOS5.0" + bytes(300) + b"NTLDR", "older"),
    (0x07, b"\xeb\x52\x90NTFS    " + bytes(300) + b"NTLDR is missing", "older"), (0x07, b"\xeb\x52\x90NTFS    " + bytes(300) + b"BOOTMGR is missing", "current"),
    (0x0b, b"\xeb\x58\x90FrLdr1.0" + bytes(400) + b"FREELDR SYS", "older"), (0x0a, b"", "dos"), (0x35, b"", "dos"), (0x81, b"", "older"), (0x83, b"", "current"), (0xa5, b"", "current")])
def test_a_bare_disk_tells_how_old_its_system_is(tmp_path, kind, first, hardware):
    boot_disk(tmp_path / "x.vdi", kind, first)
    m = virtualbox.read(str(tmp_path / "x.vdi"))
    assert m["hardware"] == hardware and m["bare"]
    assert m["disks"][0]["bus"] == ("sata" if hardware == "current" else "ide")


# -- exports ----------------------------------------------------------------------

def test_an_export_can_not_reach_outside_of_itself(tmp_path):
    """The .ovf in an .ova names its disk by a path. One that leads out of the file is refused."""
    ovf = b"""<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1">
      <References><File ovf:id="f" ovf:href="../../etc/passwd"/></References><DiskSection><Disk ovf:diskId="d" ovf:fileRef="f" ovf:capacity="100"/></DiskSection>
      <VirtualSystem ovf:id="x"/></Envelope>"""
    with tarfile.open(tmp_path / "x.ova", "w") as t:
        i = tarfile.TarInfo("x.ovf")
        i.size = len(ovf)
        t.addfile(i, io.BytesIO(ovf))
    with pytest.raises(Unreadable):
        virtualbox.read(str(tmp_path / "x.ova"))


# -- the two panes ------------------------------------------------------------------

def test_the_format_is_what_is_in_the_file(tmp_path):
    vdi(tmp_path / "x.img", {0: 1})
    (tmp_path / "y.img").write_bytes(bytes(4096))
    (tmp_path / "letter.txt").write_bytes(b"hello" * 1000)
    (tmp_path / "cd.iso").write_bytes(bytes(4096))
    assert [folders.kind_of(str(tmp_path / n)) for n in ("x.img", "y.img", "letter.txt", "cd.iso")] == ["vdi", "raw", "", "disc"]


def test_warnings_name_the_vm():
    free, off, on = folders.Item("a", "/a"), folders.Item("a", "/a", users=("one",)), folders.Item("a", "/a", users=("one",), on=("one",))
    assert folders.warning(free, "delete") == ""
    assert "one" in folders.warning(off, "delete") and "is on now" not in folders.warning(off, "delete")
    assert "is on now" in folders.warning(on, "move")


def test_copying_leaves_out_what_is_empty(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_bytes(b"x" * 100 + bytes(20 * MIB) + b"y" * 100 + bytes(5 * MIB))
    folders._copy_file(str(a), str(b), lambda *_: None, lambda: False)
    assert b.read_bytes() == a.read_bytes() and b.stat().st_blocks * 512 < 5 * MIB


def test_renaming_never_writes_over_a_file(tmp_path):
    (tmp_path / "a").write_text("a")
    (tmp_path / "b").write_text("b")
    with pytest.raises(Exception, match="already"):
        folders.rename(None, folders.Item("a", str(tmp_path / "a")), str(tmp_path / "b"))
    assert (tmp_path / "b").read_text() == "b"


class NoVms:
    """A host without any VM."""
    def open(self):
        return self

    def listAllDomains(self):
        return []


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="no qemu-img here")
@pytest.mark.parametrize("form, kind", [(f, k) for f, x in convert.FORMATS.items() for k in x[3]])
def test_every_format_keeps_the_contents(tmp_path, form, kind):
    vdi(tmp_path / "x.vdi", {0: 1, 5: 6})
    new = convert.convert(NoVms(), str(tmp_path / "x.vdi"), form, kind, "new" + convert.FORMATS[form][2], str(tmp_path))
    with image_layers.Disk([dict(file=new)]) as d:
        assert [d.read(n * MIB, 1)[0] for n in range(8)] == [1, 0, 0, 0, 0, 6, 0, 0] and d.size == 8 * MIB
    with pytest.raises(Exception, match="already"):            # and it never writes over a file
        convert.convert(NoVms(), str(tmp_path / "x.vdi"), form, kind, "new" + convert.FORMATS[form][2], str(tmp_path))


def test_stopping_leaves_nothing_behind(tmp_path):
    vdi(tmp_path / "x.vdi", {n: 1 for n in range(8)})
    with pytest.raises(image_layers.Stopped):
        convert.convert(NoVms(), str(tmp_path / "x.vdi"), "qcow2", "grows", "new.qcow2", str(tmp_path), stopped=lambda: True)
    assert os.listdir(tmp_path) == ["x.vdi"]


def test_import_is_beside_storage_and_not_hidden_in_it():
    """Rows inside a closed branch are not seen, and that is why somebody did not find this page. It is in the same category as Storage, for every host. Converting has a button of its own below
    the list of VMs, and the person wants nothing here that is on such a button."""
    from types import SimpleNamespace

    from virtmenu import menu

    def rows(local):
        app = SimpleNamespace(hosts={"other:": SimpleNamespace(local=local, label="Other")}, data={"other:": dict(pools=[])}, problems=[])
        return {i: parent for i, parent, _text, _icon in menu.Menu.rows_pc(app)}
    for rows_of in (rows(True), rows(False)):
        assert rows_of["virtualbox|other:|"] == rows_of["pools|other:"] == "cat|files" and "convert|other:" not in rows_of


# -- converting a whole machine, without making a VM ----------------------------------

def bytes_of(file):
    with image_layers.Disk([dict(file=file)]) as d:
        return [d.read(n * MIB, 1)[0] for n in range(8)]


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="no qemu-img here")
def test_a_machine_with_snapshots_gives_its_present_state(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    assert convert.machine(NoVms(), machine(tmp_path, snapshot=True), "qcow2", "grows", "new.qcow2", str(out)) == [str(out / "new.qcow2")]
    assert bytes_of(str(out / "new.qcow2")) == [1, 0, 9, 0, 0, 7, 0, 0]
    assert os.listdir(out) == ["new.qcow2"]             # and the file for the way is gone


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="no qemu-img here")
def test_what_a_system_wrote_at_the_start_of_its_disk_does_not_choose_the_format(tmp_path):
    """A disk whose first bytes look like a qcow2 file, which could name any file of this computer as its lower layer."""
    file, out = machine(tmp_path, snapshot=True), tmp_path / "out"
    out.mkdir()
    with open(tmp_path / "disk.vdi", "r+b") as f:
        f.seek(1024)
        f.write(b"QFI\xfb\0\0\0\3")
    new = convert.machine(NoVms(), file, "raw", "full", "new.img", str(out))[0]
    with open(new, "rb") as f:
        assert f.read(8) == b"QFI\xfb\0\0\0\3" and os.path.getsize(new) == 8 * MIB


def test_a_locked_disk_is_not_converted(tmp_path, monkeypatch):
    file = machine(tmp_path)
    m = virtualbox.read(file)
    m["disks"][0]["locked"] = True
    monkeypatch.setattr(virtualbox, "read", lambda _p: m)
    with pytest.raises(Exception, match="encrypted"):
        convert.machine(NoVms(), file, "qcow2", "grows", "new.qcow2", str(tmp_path))


def test_stopping_a_machine_leaves_nothing_behind(tmp_path):
    file, out = machine(tmp_path, snapshot=True), tmp_path / "out"
    out.mkdir()
    with pytest.raises(image_layers.Stopped):
        convert.machine(NoVms(), file, "qcow2", "grows", "new.qcow2", str(out), stopped=lambda: True)
    assert os.listdir(out) == []


CFG, FACTS, NETS = dict(cpu="host-passthrough", screens="both"), dict(memory=32, threads=8, disk=65536), [("network=default", "x"), ("none", "y")]


def test_virt_xml_gets_what_the_machine_had(tmp_path):
    a = vbox_xml.answers(virtualbox.read(machine(tmp_path, cpus=3, ram=3000, controller="PIIX4")), "vm", CFG, FACTS, NETS, {"win10"})
    assert (a["memory"], a["vcpus"], a["os"], a["bus"], a["machine"], a["firmware"], a["network"]) == (3000, 3, "win10", "ide", "pc", "bios", "network=default")


def test_virt_xml_of_a_lone_disk_gets_the_usual(tmp_path):
    vdi(tmp_path / "x.vdi", {})
    a = vbox_xml.answers(virtualbox.read(str(tmp_path / "x.vdi")), "vm", CFG, FACTS, NETS, set())
    assert a["memory"] and a["vcpus"] and a["machine"] == "q35" and a["bus"] == "sata"


class Previews(NoVms):
    """A host whose preview has one disk in a storage pool, as virt-install would write it."""
    def preview(self, _a):
        return ET.fromstring("<domain><os firmware='efi'><type>hvm</type><loader/></os><devices><disk type='volume' device='disk'><source pool='p' volume='v'/><target dev='sda'/></disk><disk type='file' device='cdrom'/></devices></domain>")


@pytest.mark.parametrize("take, form", [("copy", "qcow2"), ("itself", "vdi")])
def test_virt_xml_names_the_right_disk(tmp_path, take, form):
    if take == "copy" and not shutil.which("qemu-img"):
        pytest.skip("no qemu-img here")
    out = tmp_path / "out"
    out.mkdir()
    new = vbox_xml.write(Previews(), machine(tmp_path), take, "m.xml", lambda m: m, str(out))
    osel = ET.parse(new[0]).find("os")
    assert not osel.attrib and [e.tag for e in osel] == ["type"], "it was a machine with BIOS"
    disk = ET.parse(new[0]).find("devices/disk")
    assert disk.get("type") == "file" and disk.find("driver").get("type") == form and len(disk.findall("source")) == 1
    assert disk.find("source").attrib == {"file": new[1]} and new[1] == str(out / "m.qcow2" if take == "copy" else tmp_path / "disk.vdi")


def test_only_the_xml_is_refused_when_the_disk_has_layers(tmp_path):
    with pytest.raises(Exception, match="snapshots"):
        vbox_xml.write(Previews(), machine(tmp_path, snapshot=True), "itself", "m.xml", lambda m: m, str(tmp_path))


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="no qemu-img here")
def test_a_disk_that_was_converted_before_is_not_in_the_way(tmp_path):
    (tmp_path / "m.qcow2").write_text("old")
    new = vbox_xml.write(Previews(), machine(tmp_path), "copy", "m.xml", lambda m: m, str(tmp_path))
    assert new == [str(tmp_path / "m.xml"), str(tmp_path / "m-2.qcow2")] and (tmp_path / "m.qcow2").read_text() == "old"
