"""Disk images, discs and machines of VirtualBox are opened like folders in the file manager. See virtmenu/folders.py and virtmenu/image_files.py.

The root program that reads a disk needs a kernel and a password, so a stand-in with the same words answers here for it."""
import io
import os
import tarfile
import types

import pytest

from virtmenu import folders, image_files
from virtmenu.core import HostError

ROOT = dict(n=1, name="root", kind="ext4", size=3 << 30, why="")


class NoVms:
    def open(self):
        return self

    def listAllDomains(self):
        return []


class Door:
    """A disk with these parts and one file, and a list of what was asked."""
    def __init__(self, parts):
        self.parts, self.asked, self.open = parts, [], {}

    def image(self, path, form="", write=False):
        self.asked.append(("open", path, write))
        return self.parts

    def ask(self, told=None, stopped=None, **what):
        self.asked.append((what["do"], what.get("drive"), what.get("at")))
        return dict(list=[dict(name="etc", dir=True, link="", other=False, size=0), dict(name="a.txt", dir=False, link="", other=False, size=5)])


@pytest.fixture
def disk(tmp_path, monkeypatch):
    (tmp_path / "d.qcow2").write_bytes(b"QFI\xfb" + bytes(600))
    door = Door([dict(n=0, name="EFI", kind="vfat", size=1 << 20, why=""), ROOT, dict(n=2, name="", kind="swap", size=1 << 20, why="swap space")])
    monkeypatch.setattr(image_files, "door", door)
    return types.SimpleNamespace(path=str(tmp_path / "d.qcow2"), door=door)


def rows(place):
    return [(i.name, i.kind) for i in folders.look(NoVms(), str(place))]


def test_a_disk_shows_its_parts_first(disk):
    assert [n for n, _k in rows(disk.path)] == ["Partition 1 (EFI, FAT, 1.0 MiB)", "Partition 2 (root, ext4, 3.0 GiB)", "Partition 3 (swap, 1.0 MiB)"]
    assert rows(disk.path)[2][1] == "swap space"        # why it can't be opened


def test_a_part_is_found_by_its_number(disk):
    """Its label is in the name, too, and can change between two looks."""
    assert rows(disk.path + "/Partition 2 (old name)/srv") == [("etc", "folder"), ("a.txt", "")]
    assert disk.door.asked[-1] == ("list", 1, "/srv")
    with pytest.raises(HostError, match="no Partition 9"):
        rows(disk.path + "/Partition 9 (x)")


def test_a_single_part_needs_no_line_of_its_own(disk):
    disk.door.parts = [dict(ROOT, n=0)]
    assert rows(disk.path) == [("etc", "folder"), ("a.txt", "")]


def test_looking_never_opens_a_disk_for_changes(disk):
    rows(disk.path)
    rows(disk.path + "/Partition 2 (root)")
    assert not any(a[0] == "open" and a[2] for a in disk.door.asked)


def test_a_line_opens_and_is_still_an_image(disk):
    """A double click goes into it, and a mark is enough to convert it."""
    i = next(i for i in folders.look(NoVms(), os.path.dirname(disk.path)) if i.name == "d.qcow2")
    assert i.opens and i.image


def test_an_export_opens_like_a_folder_and_is_never_changed(tmp_path):
    with tarfile.open(tmp_path / "m.ova", "w") as t:
        for name in ("m.ovf", "m-disk1.vmdk", "sub/x", "../out"):
            info = tarfile.TarInfo(name)
            info.size = 3
            t.addfile(info, io.BytesIO(b"abc"))
    place = str(tmp_path / "m.ova")
    found = dict(rows(place))
    assert {"m.ovf", "m-disk1.vmdk", "sub"} <= set(found) and found["sub"] == "folder" and not any(".." in n for n in found)
    assert folders.can_write(place)                     # why not
    (tmp_path / "out").mkdir()
    i = next(i for i in folders.look(NoVms(), place) if i.name == "m.ovf")
    folders.copy(NoVms(), i, str(tmp_path / "out"), "new.ovf", lambda *_a: None, lambda: False)
    assert (tmp_path / "out/new.ovf").read_bytes() == b"abc"


def test_a_folder_with_the_ending_of_an_image_is_a_folder(tmp_path):
    (tmp_path / "x.vdi").mkdir()
    assert folders.box_of(str(tmp_path / "x.vdi")) is None


def test_why_an_image_does_not_open_is_short_and_the_rest_goes_to_the_log():
    """libguestfs adds several lines about finding a fault in itself, which say nothing to the person."""
    from virtmenu import inside_image
    e = inside_image.Unopened("d.qcow2 can't be opened for changes. " + inside_image.Image.why("qcow2", True), "guestfs_launch failed. LIBGUESTFS_DEBUG=1")
    assert "LIBGUESTFS" not in str(e) and "A VM or another program uses it" in str(e) and "LIBGUESTFS" in e.more
