"""A .zip file is opened like a folder in the file manager. See virtmenu/folders.py."""
import os
import zipfile

import pytest

from virtmenu import folders


@pytest.fixture
def box(tmp_path):
    with zipfile.ZipFile(tmp_path / "Games.ZIP", "w", zipfile.ZIP_DEFLATED) as z:
        for name in ("Doom/DOOM.EXE", "Doom/maps/e1.wad", "README", "readme", "__MACOSX/x", "../out.txt", "inner.zip"):
            z.writestr(name, name * 9)
    (tmp_path / "damaged.zip").write_text("no zip")
    (tmp_path / "real.zip").mkdir()
    (tmp_path / "real.zip/file").touch()
    return tmp_path


class NoVms:
    def open(self):
        return self

    def listAllDomains(self):
        return []


def names(place):
    return [i.name for i in folders.look(NoVms(), str(place))]


def one(place, name):
    return next(i for i in folders.look(NoVms(), str(place)) if i.name == name)


def quiet(*_a):
    return False


def test_a_zip_is_one_line_and_is_not_read_until_it_is_opened(box, monkeypatch):
    monkeypatch.setattr(folders, "_all_in_zip", lambda *_a, **_k: pytest.fail("it was read"))
    assert names(box) == ["damaged.zip", "Games.ZIP", "real.zip"] and one(box, "Games.ZIP").kind == folders.ZIP


def test_each_folder_in_it_shows_only_its_own_and_everything(box):
    z = box / "Games.ZIP"
    assert names(z) == ["__MACOSX", "Doom", "inner.zip", "out.txt", "README", "readme"]
    assert names(z / "Doom") == ["maps", "DOOM.EXE"] and folders.above(str(z / "Doom")) == str(z) and folders.above(str(z)) == str(box)
    assert names(box / "real.zip") == ["file"] and folders.zip_of(str(box / "real.zip")) is None
    for wrong in (z / "nothing", z / "README", box / "damaged.zip"):
        with pytest.raises(folders.HostError):
            names(wrong)


def test_copying_out(box):
    z, before = box / "Games.ZIP", (box / "Games.ZIP").read_bytes()
    folders.copy(NoVms(), one(z, "Doom"), str(box), "D", quiet, quiet)
    assert (box / "D/maps/e1.wad").read_text() == "Doom/maps/e1.wad" * 9
    folders.copy(NoVms(), one(z / "Doom", "DOOM.EXE"), str(box), "d.exe", quiet, quiet)
    folders.copy(NoVms(), one(z, "readme"), str(box), "r", quiet, quiet)
    assert (box / "d.exe").exists() and (box / "r").read_text() == "readme" * 9
    folders.copy(NoVms(), one(z, "out.txt"), str(box), "o", quiet, quiet)            # it wanted to go outside
    assert not (box.parent / "out.txt").exists() and z.read_bytes() == before
    assert folders.inside(NoVms(), one(z, "Doom"))[0].files == 2 and folders.can_write(str(z))
    with pytest.raises(folders.Stopped):
        folders.copy(NoVms(), one(z, "Doom"), str(box), "E", quiet, lambda: True)
    assert not [n for n in os.listdir(box) if n == "E" or n.startswith(".virtmenu")]
