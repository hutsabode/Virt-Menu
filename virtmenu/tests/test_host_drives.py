"""The hard drives of this computer under their different names, and what the person is told about them."""
import io
import json
import os
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("libvirt")
from virtmenu import builder, core, disk_use, gpu, host_drives  # noqa: E402

FREE = dict(names=[], mounted=[], deep=False, swap=False)


def row(path, size, kind="disk", children=(), **more):
    """One line of lsblk's answer."""
    return dict(dict(name=os.path.basename(path), path=path, type=kind, size=size, model=None, tran=None, fstype=None, label=None, partlabel=None, parttypename=None, pttype=None), **more,
                children=list(children))


ROWS = [
    row("/dev/sda", 10 ** 12, model="Samsung SSD 870 ", tran="sata", pttype="gpt", children=[
        row("/dev/sda1", 5 * 10 ** 11, "part", fstype="ntfs", label="My Games", pttype="gpt"), row("/dev/sda2", 10 ** 9, "part", fstype="vfat", pttype="gpt")]),
    row("/dev/nvme0n1", 2 * 10 ** 12, model="WD Black", tran="nvme", children=[row("/dev/nvme0n1p1", 10 ** 12, "part", fstype="ext4", children=[row("/dev/dm-0", 5, "crypt")])]),
    row("/dev/vdb", 10 ** 9), row("/dev/sdc", 0, model="Card reader"), row("/dev/loop3", 10 ** 9, "loop"), row("/dev/zram0", 10 ** 9), row("/dev/sr0", 10 ** 9, "rom")]
ID = "/dev/disk/by-id/ata-Samsung_1"
NAMED = {"sda": {"id": ID}, "sda1": {"id": ID + "-part1", "uuid": "/dev/disk/by-uuid/01AB", "label": r"/dev/disk/by-label/My\x20Games"}, "sda2": {"id": ID + "-part2", "uuid": "/dev/disk/by-uuid/9C-12"},
         "nvme0n1": {"id": "/dev/disk/by-id/nvme-WD_2"}, "nvme0n1p1": {"id": "/dev/disk/by-id/nvme-WD_2-part1"}}


@pytest.fixture
def places():
    return host_drives.find(ROWS, NAMED, lambda n: dict(FREE, mounted=[("nvme0n1p1", "/")]) if n.startswith("nvme") else FREE)


def words(found):
    return " ".join(text for _style, text in found)


def test_drives_with_their_partitions_and_nothing_else(places):
    assert [p.short for p in places] == ["sda", "sda1", "sda2", "nvme0n1", "nvme0n1p1", "vdb"]
    assert [p.whole for p in places] == [True, False, False, True, False, True]
    assert places[0].drive == "Samsung SSD 870" and "SATA" in host_drives.facts(places[0])


def test_every_kind_of_name(places):
    names = lambda kind: [host_drives.title(p, kind) for p in places[:3]]
    assert names("dev") == ["sda", "sda1", "sda2"]
    assert names("uuid") == ["sda has no UUID", "UUID=01AB", "UUID=9C-12"]
    assert names("label") == ["sda has no label", "My Games", "sda2 has no label"]
    assert names("id") == ["ata-Samsung_1", "ata-Samsung_1-part1", "ata-Samsung_1-part2"]


def test_what_is_saved_is_the_name_that_shows(places):
    assert [host_drives.name_in(places[1], k) for k in ("dev", "uuid", "label", "id")] == ["/dev/sda1", *(NAMED["sda1"][k] for k in ("uuid", "label", "id"))]
    assert host_drives.name_in(places[0], "uuid") == ID         # a whole drive has no UUID, so the safest name that it has
    assert host_drives.name_in(places[5], "label") == "/dev/vdb"        # and this one has no other name at all
    assert "no by-id name" in words(host_drives.warnings(places[5], "id"))


def test_a_drive_is_found_again_by_each_name(places):
    for p in places:
        for k, _t in host_drives.KINDS:
            assert host_drives.at(places, host_drives.name_in(p, k)) is p
    assert host_drives.at(places, "") is None and host_drives.at(places, "/dev/disk/by-id/gone") is None
    assert [host_drives.kind_of(p) for p in ("/dev/sda", ID, "/dev/disk/by-uuid/1", "/dev/disk/by-label/x")] == ["dev", "id", "uuid", "label"]


def test_the_readable_link_of_several(tmp_path):
    (tmp_path / "id").mkdir()
    (tmp_path / "sda").write_text("")
    for n in ("wwn-0x5002", "ata-Samsung_SSD", "scsi-35002"):
        (tmp_path / "id" / n).symlink_to("../sda")
    assert host_drives.links({"id": str(tmp_path / "id"), "uuid": str(tmp_path / "none")}) == {"sda": {"id": str(tmp_path / "id/ata-Samsung_SSD")}}


def test_warnings_fit_the_choice(places):
    system, games = places[3], places[1]
    assert host_drives.warnings(system, "id")[0][0] == "bad" and "as /" in host_drives.warnings(system, "id")[0][1]
    assert not any(style == "bad" for style, _t in host_drives.warnings(games, "id"))
    assert "whole drive with everything on it: sda1 (My Games, NTFS), sda2 (FAT)" in words(host_drives.warnings(places[0], "id"))
    assert "After a restart" in words(host_drives.warnings(games, "dev")) and "After a restart" not in words(host_drives.warnings(games, "id"))
    assert "UUID is gone" in words(host_drives.warnings(games, "uuid"))
    assert "by-id name is saved: ata-Samsung_1." in words(host_drives.warnings(places[0], "uuid"))


def test_virt_install_gets_the_backslash_of_a_label():
    assert core.opts(dict(path=r"/dev/disk/by-label/My\x20Games", bus="")) == r"path=/dev/disk/by-label/My\\x20Games"


def spec(system="ubuntu26.04", **settings):
    s = dict(dict(name="x", memory=1, vcpus=1, size=9, format="qcow2", pool="", disk="drive", disk_path=ID), **settings)
    return dict(system=system, settings=s, uuid="u", done=[])


def test_only_ubuntu_needs_root_for_the_disk():
    assert builder.needs_root_at_disk(spec()) and not builder.needs_root_at_disk(spec("windows11")) and not builder.needs_root_at_disk(spec(disk="new"))
    assert ID in dict(builder.steps(spec()))["disk"] and "over everything" in dict(builder.steps(spec()))["disk"]
    assert dict(builder.steps(spec(disk="new", disk_path="")))["disk"] == "Make the disk"
    old = spec()
    del old["settings"]["disk"], old["settings"]["disk_path"]       # a build that an older version began
    assert builder.real_drive(old) == ""


def test_the_root_part_writes_only_what_was_approved(monkeypatch, capsys):
    done = []
    monkeypatch.setattr(host_drives, "write", lambda *a: done.append(a[:2]))
    builder.serve(io.StringIO(json.dumps(dict(plan=None, edits={}, drive=dict(image="/i", path=ID))) + "\ndrive\n"), lambda: None)
    assert done == [("/i", ID)] and capsys.readouterr().out.split() == ["HELLO", "OK"]
    builder.serve(io.StringIO(json.dumps(dict(plan=None, edits={})) + "\ndrive\n"), lambda: None)
    assert len(done) == 1 and "not part of the approved plan" in capsys.readouterr().out


def test_nothing_is_written_to_a_file_or_a_drive_in_use(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(host_drives.subprocess, "run", lambda *a, **k: ran.append(a))
    (tmp_path / "f").write_text("x")
    for path in (str(tmp_path / "f"), "/dev/null"):
        with pytest.raises(gpu.GpuError):
            host_drives.write("/i", path, None, None)

    class Conn:
        def listAllDomains(self):
            return []
    monkeypatch.setattr(disk_use, "key", lambda _p: ("drive", 1))
    with pytest.raises(core.HostError, match="another drive"):      # nothing says which drive was approved
        host_drives.write("/i", "/dev/sda", Conn(), None)
    monkeypatch.setattr(host_drives, "same_drive", lambda _p, mark: mark == "mark")
    monkeypatch.setattr(disk_use, "ubuntus", lambda p, what, hook=False: [disk_use.Use(p, what, "host", drives=dict(FREE, mounted=[("sda1", "/home")]))])
    with pytest.raises(core.HostError, match="as /home"):
        host_drives.write("/i", "/dev/sda", Conn(), "mark")
    monkeypatch.setattr(disk_use, "ubuntus", lambda *a, **k: [])
    monkeypatch.setattr(disk_use, "claimed", lambda _p: True)
    with pytest.raises(core.HostError, match="ZFS"):
        host_drives.write("/i", "/dev/sda", Conn(), "mark")
    assert not ran


def test_nothing_yet_only_saves_the_vm_and_the_network_needs_no_file(monkeypatch):
    h = core.Host.__new__(core.Host)
    begun = []

    class Dom:
        create = None

        def UUIDString(self):
            return "u"
    h.uri, h.open = "qemu:///system", lambda: type("C", (), dict(listAllDomains=lambda _s: [], lookupByName=lambda _s, _n: Dom()))()
    for name, answer in dict(_settings=lambda a: [], _medium=lambda a: ["--import"], _more_media=lambda a: [], define=lambda x: Dom(), begin=lambda *a, **k: begun.append(a),
                             _place=lambda a: {}, virt=lambda *a: "<domain><os/></domain>").items():
        monkeypatch.setattr(h, name, answer, raising=False)
    monkeypatch.setattr(core.Host, "local", False, raising=False)
    a = dict(name="x", source="", method="manual", disk="drive", disk_path=ID, customize=False)
    assert h.create_vm(a) == "u" and not begun
    assert h.create_vm(dict(a, method="pxe")) == "u"


def test_the_list_on_the_page(places, monkeypatch):
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    if not Gtk.init_check()[0]:
        pytest.skip("needs a display")
    from virtmenu.later import put, values
    from virtmenu.pick_drive import DrivePicker
    from virtmenu.ui import Form
    monkeypatch.setattr(host_drives, "find", lambda: places)

    class App:
        def bg(self, fn, done=None, failed=None):
            done(fn())
    clicks, f = [], Form()
    p = f.drive("drive", "Hard drive", DrivePicker(App(), changed=lambda: clicks.append(1)))
    assert f["drive"] == "" and all(w.get_sensitive() for w in p.lines.values())        # nothing is chosen by itself, and nothing is locked
    p.lines["/dev/sda1"].clicked()
    assert f["drive"] == ID + "-part1"
    p.kinds["label"].clicked()                          # another kind of name keeps the drive
    assert f["drive"] == NAMED["sda1"]["label"] and p.lines["/dev/sda1"].get_active() and values(f) == {"drive": f["drive"]}
    at = p.list.get_children()
    assert at.index(p.said) == at.index(p.lines["/dev/sda1"]) + 1        # the warning is right below the line that it is about
    kept, g = f["drive"], Form()                        # a VM that was kept for later
    q = g.drive("drive", "Hard drive", DrivePicker(App()))
    put(g, "drive", kept)
    assert g["drive"] == kept and q.kind == "label" and q.place() is places[1]
    q.choose("/dev/disk/by-id/usb-gone")                # its drive is not plugged in: the choice stays, and the page says so
    assert q.get() == "/dev/disk/by-id/usb-gone" and "is not there now" in q.said.get_children()[0].get_text()


def test_the_definition_counts_as_chosen():
    from virtmenu import made
    root = ET.fromstring(f"<domain><name>x</name><memory unit='MiB'>1024</memory><vcpu>1</vcpu><os><type machine='q35'>hvm</type></os><devices><disk type='block' device='disk'><source dev='{ID}'/>"
                         "<target dev='sda' bus='sata'/></disk></devices></domain>")
    want = dict(name="x", memory=1024, vcpus=1, disk="drive", disk_path=ID, network="none", firmware="bios", machine="q35", tpm=False, graphics="none")
    assert next(ok for title, _t, ok, _p in made.compare(want, root) if title == "Disk")


def test_the_approval_is_for_one_drive_and_not_for_a_name(tmp_path):
    """The computer restarts while a build waits, and sda and sdb come up the other way round."""
    sys, dev, ids = tmp_path / "sys", tmp_path / "dev", tmp_path / "id"
    for name, seq in (("sda", 3), ("sdb", 4)):
        (sys / name).mkdir(parents=True)
        (sys / name / "diskseq").write_text(str(seq))
    dev.mkdir()
    ids.mkdir()
    for name in ("sda", "sdb"):
        (dev / name).write_text("")
    boot = tmp_path / "boot"
    boot.write_text("one")
    places = dict(by={"id": str(ids)}, sys=str(sys), boot=str(boot))
    sda = str(dev / "sda")

    seen = host_drives.mark(sda, **places)                          # no by-id name: only the kernel's count tells
    assert not seen["id"] and host_drives.same_drive(sda, seen, **places)
    (sys / "sda" / "diskseq").write_text("9")                       # pulled out, and another one plugged in
    assert not host_drives.same_drive(sda, seen, **places)
    (sys / "sda" / "diskseq").write_text("3")
    boot.write_text("two")                                          # the same count after a restart says nothing
    assert not host_drives.same_drive(sda, seen, **places)

    (ids / "ata-Good_123").symlink_to(dev / "sda")
    seen = host_drives.mark(sda, **places)
    boot.write_text("three")
    assert seen["id"].endswith("Good_123") and host_drives.same_drive(sda, seen, **places) and host_drives.same_drive(seen["id"], seen, **places)
    (ids / "ata-Good_123").unlink()
    assert not host_drives.same_drive(sda, seen, **places)          # it is unplugged, and sda is something else
    (ids / "ata-Good_123").symlink_to(dev / "sdb")
    assert not host_drives.same_drive(sda, seen, **places)
    assert not host_drives.same_drive(sda, None) and not host_drives.same_drive(str(dev / "sdc"), seen)


def test_a_name_that_gets_erased_is_not_saved():
    place = host_drives.Place("/dev/sdb1", 1, "D", names=dict(uuid="/dev/disk/by-uuid/1", id="/dev/disk/by-id/ata-D-part1"))
    assert host_drives.lasting(place, "/dev/disk/by-uuid/1") == "/dev/disk/by-id/ata-D-part1"
    assert host_drives.lasting(place, "/dev/sdb1") == "/dev/sdb1"
    place.names.pop("id")
    assert host_drives.lasting(place, "/dev/disk/by-uuid/1") == "/dev/sdb1"
