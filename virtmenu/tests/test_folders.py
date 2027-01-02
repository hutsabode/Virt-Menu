"""Work with whole folders in the file manager. See virtmenu/folders.py."""
import os

import pytest

from virtmenu import folders


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A folder with files, a folder in it, an empty file, and a link that leads out of it."""
    monkeypatch.setattr(folders, "users", lambda _h: {os.path.realpath(tmp_path / "a/sub/vm.img"): (["Games"], ["Games"]), os.path.realpath(tmp_path / "ab.img"): (["Other"], [])})
    (tmp_path / "a/sub/empty").mkdir(parents=True)
    (tmp_path / "a/one.txt").write_text("one")
    (tmp_path / "a/none.txt").write_text("")
    (tmp_path / "a/sub/vm.img").write_bytes(b"x" * 5000 + bytes(3 << 20) + b"y")
    (tmp_path / "out").mkdir()
    (tmp_path / "out/dear.txt").write_text("keep me")
    (tmp_path / "a/link").symlink_to(tmp_path / "out")
    (tmp_path / "to").mkdir()
    return tmp_path


def item(path):
    return folders.Item(os.path.basename(path), str(path), "folder")


def quiet(*_a):
    return False


class Host:
    """No libvirt is needed for the person's own files."""
    def open(self):
        return None


def test_what_is_in_a_folder_and_whose_disks(tree):
    x, i = folders.inside(Host(), item(tree / "a"))
    assert x.files == 4 and not x.drives and i.users == i.on == ("Games",)
    assert "a disk in this folder" in folders.warning(i, "delete")
    assert folders.inside(Host(), item(tree / "out"))[1].users == ()


def test_a_folder_is_copied_whole_and_links_stay_links(tree):
    seen = []
    new = folders.copy(Host(), item(tree / "a"), str(tree / "to"), "b", lambda _w, percent: seen.append(percent), quiet)
    assert (tree / "to/b/sub/vm.img").read_bytes() == (tree / "a/sub/vm.img").read_bytes() and os.path.isdir(new + "/sub/empty")
    assert os.path.islink(new + "/link") and (tree / "to/b/none.txt").read_text() == "" and max(seen) <= 100.01


def test_a_copy_that_stops_leaves_nothing_and_a_folder_never_goes_into_itself(tree):
    with pytest.raises(folders.Stopped):
        folders.copy(Host(), item(tree / "a"), str(tree / "to"), "b", quiet, lambda: True)
    assert not (tree / "to/b").exists() and (tree / "a/one.txt").exists()
    with pytest.raises(folders.HostError):
        folders.copy(Host(), item(tree / "a"), str(tree / "a/sub"), "b", quiet, quiet)


def test_a_storage_pool_takes_no_folder(tree, monkeypatch):
    monkeypatch.setattr(folders, "exists", lambda *_a: False)
    with pytest.raises(folders.HostError, match="no folders"):
        folders.copy(Host(), item(tree / "a"), "pool:default", "b", quiet, quiet)


def test_deleting_a_folder_does_not_follow_its_links(tree):
    folders.delete(Host(), item(tree / "a"))
    assert not (tree / "a").exists() and (tree / "out/dear.txt").read_text() == "keep me"


def test_a_drive_that_is_mounted_in_a_folder_is_safe(tree, monkeypatch):
    real = folders._stat

    def other(path):
        st = real(path)
        return type("St", (), dict(st_dev=-1, st_blocks=0, st_size=0)) if path.endswith("/sub") else st
    monkeypatch.setattr(folders, "_stat", other)
    with pytest.raises(folders.HostError, match="mounted"):
        folders.delete(Host(), item(tree / "a"))
    monkeypatch.setattr(folders, "_stat", real)             # the same drive, mounted there a second time
    monkeypatch.setattr(folders, "mounted", lambda: ["/", os.path.realpath(tree / "a/sub")])
    with pytest.raises(folders.HostError, match="mounted"):
        folders.delete(Host(), item(tree / "a"))
    assert (tree / "a/one.txt").exists() and (tree / "a/sub/vm.img").exists()


def test_a_move_whose_original_can_not_go_keeps_the_copy(tree, monkeypatch):
    monkeypatch.setattr(folders.os, "access", lambda path, how: how != os.W_OK or path != str(tree))
    with pytest.raises(folders.Kept, match="copy is complete"):
        monkeypatch.setattr(folders, "_volume", lambda _h, _p: (_ for _ in ()).throw(folders.HostError("no")))
        folders.move(Host(), item(tree / "a"), str(tree / "to"), "b", quiet, quiet)
    assert (tree / "to/b/one.txt").exists() and (tree / "a/one.txt").exists()


class NoVms:
    """A computer whose libvirt has no VMs."""
    def open(self):
        return self

    def listAllDomains(self):
        return []


def test_everything_in_a_folder_is_listed(tmp_path):
    """Somebody opened a folder and files were missing. Nothing may be left out, whatever it is."""
    for n in (b"a.txt", b".hidden", b"caf\xe9.txt", b"z.txt"):
        with open(os.path.join(os.fsencode(tmp_path), n), "w") as f:
            f.write("x")
    os.mkfifo(tmp_path / "pipe")
    (tmp_path / "lost").symlink_to("/nowhere")
    (tmp_path / ".cache").mkdir()
    got = {i.name: i for i in folders.look(NoVms(), str(tmp_path))}
    assert sorted(got) == sorted(os.listdir(tmp_path)) and len(got) == 7
    assert got["pipe"].kind == "pipe" and got["lost"].kind == folders.BROKEN and got[".cache"].kind == "folder"
    for name in ("pipe", "lost"):                           # a pipe would be read for ever
        with pytest.raises(folders.HostError):
            folders.copy(NoVms(), got[name], str(tmp_path), "new", quiet, quiet)


def test_a_very_full_folder_is_listed_whole(tmp_path):
    for n in range(6000):
        (tmp_path / str(n)).touch()
    assert len(folders.look(NoVms(), str(tmp_path))) == 6000


def test_a_name_that_can_not_be_shown_does_not_end_the_list():
    from virtmenu import ui
    t = ui.Table(["Name"], [(["a"], 1), ([os.fsdecode(b"caf\xe9")], 2), (["z"], 3)])
    assert [r[1] for r in t.store] == [1, 2, 3] and ui.readable("Müller & Söhne") == "Müller & Söhne"
