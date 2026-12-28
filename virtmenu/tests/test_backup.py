"""Backups: when one is due, which ones go, what comes back, and that nothing else is ever deleted."""
import datetime
import json
import os
import shutil
import xml.etree.ElementTree as ET

import pytest

backup = pytest.importorskip("virtmenu.backup")
from virtmenu import core, inside_backup  # noqa: E402

VM = """<domain type='kvm' id='4'><name>win11</name><title>Office</title><uuid>8fb7937f-713e-4130-baa9-622a7b28e15a</uuid>
<os><nvram template='/t'>/var/lib/libvirt/qemu/nvram/win11_VARS.fd</nvram></os><devices>
<disk type='file' device='disk'><driver name='qemu' type='qcow2'/><source file='/i/a.qcow2' index='2'/><backingStore type='file'><source file='/i/base'/></backingStore><target dev='vda' bus='virtio'/></disk>
<disk type='block' device='disk'><driver name='qemu' type='raw'/><source dev='/dev/sdx'/><target dev='sdb' bus='sata'/></disk>
<disk type='file' device='cdrom'><source file='/nowhere/x.iso'/><target dev='sdc' bus='sata'/><readonly/></disk>
<interface type='network'><mac address='52:54:00:11:22:33'/></interface><graphics type='vnc' port='5901' autoport='no'/>
<hostdev type='pci'/><tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm></devices></domain>"""
NOTE = dict(uuid="8fb7937f-713e-4130-baa9-622a7b28e15a", name="Office", real="win11", at=1798300000.0)


@pytest.fixture(autouse=True)
def apart(tmp_path, monkeypatch):
    """Settings and history of its own for each test."""
    monkeypatch.setattr(backup, "STATE", str(tmp_path / "state"))
    monkeypatch.setattr(backup, "SETTINGS", str(tmp_path / "config" / "backup.json"))


def at(day, hour, minute=0):
    return datetime.datetime(2026, 12, day, hour, minute)


@pytest.mark.parametrize("days, last, now, wanted", [
    (0, None, at(20, 21), False),                       # automatic backups are off
    (1, None, at(20, 9), True),                         # never made: at once
    (1, at(20, 20, 5), at(21, 19, 59), False),
    (1, at(20, 20, 5), at(21, 20, 0), True),
    (1, at(21, 0, 30), at(21, 20, 0), True),            # yesterday's was late, after midnight. Today's still comes
    (7, at(13, 20, 5), at(19, 23), False),
    (7, at(13, 20, 5), at(20, 20), True),
    (7, at(1, 20, 5), at(20, 9), True),                 # missed for days: made up for, whatever the hour
])
def test_when_one_is_due(days, last, now, wanted):
    s = {"vms": {"u": {"days": days, "hour": 20}}}
    assert backup.due("u", now, s, {"u": {"ok": last.timestamp()}} if last else {}) is wanted


def test_only_automatic_ones_of_this_vm_are_ever_too_many():
    all_ = [dict(uuid="u", at=n, auto=n % 2 == 0) for n in range(10)] + [dict(uuid="other", at=n, auto=True) for n in range(5)]
    assert [b["at"] for b in backup.surplus("u", 3, all_)] == [2, 0]
    assert len(backup.surplus("u", 0, all_)) == 4       # the newest always stays


def one(folder, vm="Office", when="2026-12-20 20.00", **more):
    d = os.path.join(folder, vm, when)
    os.makedirs(d)
    note = {**NOTE, "disks": [{"file": "vda.qcow2", "target": "vda"}], **more}
    for name, text in ((backup.NOTE, json.dumps(note)), ("vda.qcow2", "x" * 10), ("vm.xml", VM)):
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(text)
    return d


def test_finding_and_deleting_leaves_everything_else(tmp_path):
    folder = str(tmp_path / "b")
    a, b = one(folder), one(folder, when="2026-12-21 20.00", at=1798400000.0)
    os.makedirs(os.path.join(folder, "Photos", "2025"))
    open(os.path.join(a, "mine.txt"), "w").close()
    one(folder, when="2026-12-22 20.00" + backup.UNFINISHED)
    assert [x["dir"] for x in backup.found([folder, folder + "/"])] == [b, a]
    backup.remove(a)
    backup.remove(b)
    assert os.listdir(a) == ["mine.txt"] and not os.path.exists(b) and backup.found([folder]) == []
    with pytest.raises(core.HostError):
        backup.remove(os.path.join(folder, "Photos", "2025"))
    backup.sweep(folder)
    assert sorted(os.listdir(folder)) == ["Office", "Photos"] and os.listdir(os.path.join(folder, "Office")) == ["2026-12-20 20.00"]


def test_a_drive_that_is_not_there_is_not_replaced_by_its_empty_folder(tmp_path):
    assert backup.folder_trouble("")
    assert "plugged in" in backup.folder_trouble(str(tmp_path / "gone"))
    assert backup.folder_trouble(str(tmp_path), backup.mount_of(str(tmp_path))) == ""
    assert "not connected" in backup.folder_trouble(str(tmp_path), "/media/somebody/drive")


def test_a_new_vm_beside_the_first_shares_nothing_with_it():
    root = backup.restored_xml(VM, NOTE, {"vda": ("/i/new.qcow2", "qcow2")}, ("win11-restored", "new-uuid", "/n/new_VARS.fd"))
    text = ET.tostring(root, encoding="unicode")
    assert root.findtext("name") == "win11-restored" and root.findtext("uuid") == "new-uuid" and root.findtext("title").startswith("Office (")
    assert "/i/a.qcow2" not in text and "/dev/sdx" not in text and "52:54:00:11:22:33" not in text and "win11_VARS" not in text and "/i/base" not in text
    assert root.find("devices/graphics").get("port") is None and root.find("devices/hostdev") is not None and root.get("id") is None
    assert backup.restored_xml(VM, NOTE, {}, ("a", "b", ""), hardware=False).find("devices/hostdev") is None


def test_in_its_own_place_a_vm_stays_itself():
    root = backup.restored_xml(VM, NOTE, {"vda": ("/i/new.qcow2", "qcow2")})
    assert root.findtext("uuid") == NOTE["uuid"] and root.find("devices/interface/mac").get("address") == "52:54:00:11:22:33"
    assert [s.get("file") or s.get("dev") for s in root.findall("devices/disk/source")] == ["/i/new.qcow2", "/dev/sdx", "/nowhere/x.iso"]


def test_the_helper_can_only_read():
    text, names = backup.reader_xml(backup.disks_of(ET.fromstring(VM)))
    root = ET.fromstring(text)
    assert names == {"vda": "vda", "vdb": "sdb"} and len(root.findall("devices/disk")) == len(root.findall("devices/disk/readonly")) == 2
    assert root.findtext("name").startswith(core.OWN_HELPERS) and not root.findall("devices/interface")


@pytest.mark.skipif(not shutil.which("qemu-img"), reason="needs qemu-img")
def test_an_image_that_points_to_another_file_is_refused(tmp_path):
    a, b = str(tmp_path / "a.qcow2"), str(tmp_path / "b.qcow2")
    core.tool(["qemu-img", "create", "-f", "qcow2", a, "1M"])
    core.tool(["qemu-img", "create", "-f", "qcow2", "-b", a, "-F", "qcow2", b])
    assert backup.image_info(a)["virtual-size"] == 1 << 20
    with pytest.raises(core.HostError):
        backup.image_info(b)


def test_what_the_advice_says():
    day = 86400
    assert backup.state_of("u")[0] == "none"
    backup.remember("u", ok=1000 * day)
    assert backup.state_of("u", 1001 * day)[0] == "good" and backup.state_of("u", 1040 * day)[0] == "old"
    backup.remember("u", error="full")
    assert backup.state_of("u", 1001 * day)[0] == "good"        # by hand it was said at once
    backup.keep_vm("u", days=1)
    assert backup.state_of("u", 1001 * day)[0] == "failed"


def test_a_note_of_a_dead_program_is_no_running_backup():
    backup._write(os.path.join(backup.STATE, "now.json"), dict(pid=os.getpid(), uuid="u"))
    assert backup.running() == {}                               # this process is not the backup program


def test_names():
    assert backup.safe("Client: Smith/Jones ") == "Client_ Smith_Jones" and backup.safe("...") == "VM"


def test_copies_never_replace_a_file(tmp_path):
    p = str(tmp_path / "a.txt")
    assert inside_backup.free_name(p) == p
    open(p, "w").close()
    assert inside_backup.free_name(p).endswith("a (2).txt")
