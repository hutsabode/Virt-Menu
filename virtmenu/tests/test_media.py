import shutil

import pytest

pytest.importorskip("libvirt")
from virtmenu import core, discs, media  # noqa: E402

pytestmark = pytest.mark.skipif(not (shutil.which("mformat") and shutil.which("mkfs.vfat")), reason="needs mtools and dosfstools")


def test_blank_floppy_takes_files(tmp_path):
    f = media.make_floppy(str(tmp_path / "a.img"))
    assert discs.medium(f) == "floppy" and media.listing(f) == []
    (tmp_path / "HELLO.TXT").write_text("hi")
    media.copy_in(f, [str(tmp_path / "HELLO.TXT")])
    assert media.listing(f) == ["HELLO.TXT"]
    with pytest.raises(core.HostError):
        media.make_floppy(f)                    # never over one that is there
    assert media.listing(f) == ["HELLO.TXT"]


@pytest.mark.parametrize("mb", ["64", "512", "16000"])
def test_blank_stick_takes_folders(tmp_path, mb):
    s = media.make_stick(str(tmp_path / "s.img"), mb)
    assert media.inside(s).endswith("@@1048576") and discs.medium(s) == "stick"
    (tmp_path / "my things").mkdir()
    (tmp_path / "my things" / "a long name.txt").write_text("x")
    media.copy_in(s, [str(tmp_path / "my things")])
    assert media.listing(s) == ["my things/"]


def test_too_large_a_file_is_said(tmp_path):
    f = media.make_floppy(str(tmp_path / "a.img"))
    (tmp_path / "big").write_bytes(bytes(2 << 20))
    with pytest.raises(core.HostError):
        media.copy_in(f, [str(tmp_path / "big")])


def test_the_floppies_of_a_set_are_in_order(tmp_path):
    for n in ("Disk 10.img", "Disk 2.img", "Disk 1.img"):
        media.make_floppy(str(tmp_path / n))
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "stick.img").write_bytes(bytes(1 << 23))
    assert [p.rsplit("/")[-1] for p in media.set_of(str(tmp_path / "Disk 2.img"))] == ["Disk 1.img", "Disk 2.img", "Disk 10.img"]


def test_how_an_image_starts_is_read_from_it(tmp_path):
    f = media.make_floppy(str(tmp_path / "f.img"))
    s = media.make_stick(str(tmp_path / "s.img"), "64")
    assert discs.medium(f) == "floppy" and discs.medium(s) == "stick"
    (tmp_path / "t.iso").write_text("just text")
    assert discs.starts_with(str(tmp_path / "t.iso")) == set()
