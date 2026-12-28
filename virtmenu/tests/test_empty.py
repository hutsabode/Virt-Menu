"""Whether a VM's disk is empty. Saying so when it is not would be the worse mistake, so everything unusual counts as not empty."""
import shutil
import subprocess

import pytest

from virtmenu import empty

pytestmark = pytest.mark.skipif(not shutil.which("qemu-img"), reason="needs qemu-img")


def make(path, kind, *options):
    subprocess.run(["qemu-img", "create", "-q", "-f", kind, *options, str(path), "64M"], check=True)
    return path


def blank(path, kind):
    return empty.blank(kind, empty.reader(path))


def written(tmp_path, *convert):
    """A disk with something at its start, as a partition table is."""
    raw = tmp_path / "full.raw"
    raw.write_bytes(bytes(510) + b"\x55\xaa" + bytes((8 << 20) - 512))
    out = tmp_path / "full.qcow2"
    subprocess.run(["qemu-img", "convert", "-O", "qcow2", *convert, str(raw), str(out)], check=True)
    return raw, out


@pytest.mark.parametrize("options", [(), ("-o", "preallocation=metadata"), ("-o", "preallocation=falloc"), ("-o", "compat=0.10"), ("-o", "cluster_size=4096")])
def test_a_new_disk_is_blank(tmp_path, options):
    assert blank(make(tmp_path / "a", "qcow2", *options), "qcow2")


def test_a_new_raw_disk_is_blank(tmp_path):
    assert blank(make(tmp_path / "a", "raw"), "raw")


@pytest.mark.parametrize("convert", [(), ("-c",), ("-o", "compat=0.10"), ("-o", "cluster_size=4096")])
def test_a_partition_table_is_seen(tmp_path, convert):
    raw, out = written(tmp_path, *convert)
    assert not blank(raw, "raw") and not blank(out, "qcow2")


def test_a_snapshot_is_never_called_blank(tmp_path):
    """Its own file holds nothing yet, but the system is in the file below it."""
    _raw, out = written(tmp_path)
    over = tmp_path / "over"
    subprocess.run(["qemu-img", "create", "-q", "-f", "qcow2", "-b", str(out), "-F", "qcow2", str(over)], check=True)
    assert not blank(over, "qcow2")


def test_other_kinds_of_images_are_not_judged(tmp_path):
    assert not blank(make(tmp_path / "a", "vmdk"), "vmdk")


DISK = "<disk type='{}' device='{}'><driver type='raw'/><source {}/><target dev='{}' bus='sata'/></disk>"


@pytest.mark.parametrize("disks, storage, nothing", [
    ([("file", "disk", "sda")], False, True), ([("file", "disk", "sda")], True, False),                 # a real drive can hold the system
    ([("file", "disk", "sda"), ("file", "disk", "sdb")], False, False),                             # it is on the second one
    ([("file", "disk", "sda"), ("volume", "disk", "sdc")], False, False), ([("file", "cdrom", "sdd")], False, False), ([], False, False)])
def test_all_disks_have_to_be_empty(tmp_path, disks, storage, nothing):
    for name in ("sda", "sdb", "sdd"):
        (tmp_path / name).write_bytes((b"x" if name == "sdb" else b"\0") * 100000)
    xml = "".join(DISK.format(kind, device, "pool='p' volume='v'" if kind == "volume" else f"file='{tmp_path / name}'", name) for kind, device, name in disks)
    assert empty.no_system(f"<domain><devices>{xml}</devices></domain>", storage) == nothing


def test_a_disk_that_cannot_be_read_is_not_called_empty():
    assert not empty.no_system(f"<domain><devices>{DISK.format('file', 'disk', "file='/nowhere'", 'sda')}</devices></domain>")
