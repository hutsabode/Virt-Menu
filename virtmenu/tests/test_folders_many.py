"""Work with several marked files at once in the file manager. See for_each() and new_names() in virtmenu/folders.py."""
import pytest

from virtmenu import folders, ui


def items(*names):
    return [folders.Item(n, f"/x/{n}", size=10) for n in names]


def test_one_that_fails_does_not_stop_the_others():
    seen, told = [], []

    def do(i, tell, _stopped):
        seen.append(i.name)
        tell("Copying", 50)
        if i.name == "b":
            raise PermissionError(13, "Permission denied")
        if i.name == "c":
            raise KeyError("a fault of ours")
        return "/y/" + i.name
    with pytest.raises(folders.Partly) as e:
        folders.for_each(items("a", "b", "c", "d"), do, "copied", lambda what, percent: told.append((what, percent)), lambda: False, [("e", "It is no disk image.")])
    assert seen == ["a", "b", "c", "d"] and e.value.new == ["/y/a", "/y/d"]
    assert str(e.value).startswith("2 of 5 were copied.") and "b: Permission denied" in str(e.value) and "e: It is no" in str(e.value)
    assert told[0][0].startswith("1 of 4") and [p for _w, p in told] == sorted(p for _w, p in told) and told[-1][1] <= 100


def test_all_done_and_stopped():
    assert folders.for_each(items("a", "b"), lambda i, *_a: i.path, "copied", lambda *_a: None, lambda: False) == ["/x/a", "/x/b"]
    made = []
    with pytest.raises(folders.Partly, match="It was stopped. 1 of 3 was moved."):
        folders.for_each(items("a", "b", "c"), lambda i, *_a: made.append(i) or i.path, "moved", lambda *_a: None, lambda: bool(made))


def test_two_images_never_get_the_same_name():
    got = [n for _i, n in folders.new_names(items("a.vdi", "a.vmdk", "b"), ".qcow2")]
    assert got == ["a.qcow2", "a.vmdk.qcow2", "b.qcow2"]
    assert [n for _i, n in folders.new_names([folders.Item("sda", "/dev/disk/by-id/x")])] == ["x.img"]


def test_what_is_together_in_files_and_folders(tmp_path, monkeypatch):
    monkeypatch.setattr(folders, "users", lambda _h: {str(tmp_path.resolve() / "d/vm.img"): (["Games"], [])})
    (tmp_path / "d").mkdir()
    (tmp_path / "d/vm.img").write_text("x")
    (tmp_path / "link").symlink_to(tmp_path / "d")
    x, some = folders.together(None, [folders.Item("f", "/f", size=5), folders.Item("d", str(tmp_path / "d"), "folder"), folders.Item("link", str(tmp_path / "link"), "folder")])
    assert (x.files, x.folders) == (3, 1) and folders.all_of(some).users == ("Games",)
    assert "a disk among these" in folders.warning(folders.all_of(some), "delete")


def test_a_list_with_several_marked_lines():
    t = ui.Table(["Name"], [(["a"], 1), (["b"], 2), (["c"], 3)], many=True)
    t.view.get_selection().select_path(0)
    assert t.selected == 1
    t.view.get_selection().select_path(2)
    assert t.selected is None and t.chosen == [1, 3]
