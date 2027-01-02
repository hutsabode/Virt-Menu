import json
import os

import pytest

pytest.importorskip("gi")
pytest.importorskip("libvirt")
from virtmenu import later, possible  # noqa: E402


def one(uuid="u-1", **k):
    return dict(version=1, uuid=uuid, which="ai", uri="qemu:///system", name="w", given={}, xml={}, forms={}, customize=False, when=1.0, now="finish", **k)


def test_kept_and_read_again(tmp_path, monkeypatch):
    monkeypatch.setattr(later, "FOLDER", str(tmp_path / "drafts"))
    assert later.load() == {}
    later.keep(one())
    assert os.stat(later.path_of("u-1")).st_mode & 0o777 == 0o600
    assert later.load()["u-1"]["name"] == "w"
    (tmp_path / "drafts" / "bad.json").write_text("{")
    (tmp_path / "drafts" / "old.json").write_text(json.dumps(dict(version=0)))
    assert list(later.load()) == ["u-1"]                    # one damaged file does not hide the others
    later.drop("u-1")
    later.drop("u-1")
    assert later.load() == {}


def test_what_is_recommended_fits_next_to_running_vms():
    s = dict(system="windows11", title="", cards=["x"], size=100, memory=0, vcpus=0)
    f = dict(memory=64, threads=24, disk=900)
    best = lambda f: {k: next(r[0] for r in rows if r[3]) for k, _t, rows, _u in possible.choices(s, f)}
    assert best(f)["memory"] == 32 * 1024 and best(f)["vcpus"] == 12
    now = best(dict(f, free=14, taken=16))
    assert now["memory"] == 12 * 1024 and now["vcpus"] == 8
    assert best(dict(f, free=0, taken=99))["memory"] >= 4 * 1024      # never less than the system needs


def test_a_folder_for_the_new_disk_comes_back_and_is_missed_when_it_is_gone(tmp_path):
    from virtmenu import boot_files
    folder = str(tmp_path / "disks")
    given = {"kept": {"forms": {"disk": {"pool": folder}}}}
    assert boot_files.kept_folder(given) == folder and boot_files.kept_folder({"pool": folder}) == folder
    assert boot_files.kept_folder({"pool": "fast"}) == boot_files.kept_folder({"kept": {"forms": {}}}) == boot_files.kept_folder({}) == ""
    a = dict(disk="new", pool=folder)
    assert boot_files.free_in(folder) is None
    assert folder in boot_files.gone(a) and boot_files.closed(a).startswith(folder)
    (tmp_path / "disks").mkdir()
    assert not boot_files.gone(a) and not boot_files.gone(dict(disk="new", pool="fast")) and not boot_files.closed(dict(disk="existing", pool=folder))


def test_what_an_image_says_about_the_system_on_it(tmp_path):
    """The VM gets BIOS for a system that was installed for it. An empty image is no system, and what can't be read is not guessed."""
    from virtmenu import boot_files

    def image(name, *kinds, mark=b"\x55\xaa"):
        head = bytearray(1 << 20)
        for i, k in enumerate(kinds):
            head[446 + 16 * i + 4] = k
        head[510:512] = mark
        (tmp_path / name).write_bytes(head)
        return boot_files.look_at(str(tmp_path / name))
    assert image("empty.img", mark=b"\0\0")["system"] is False
    assert image("old.img", 0x83) == dict(system=True, bios=True, hardware="current")
    assert not image("gpt.img", 0xee)["bios"] and not image("esp.img", 0x0c, 0xef)["bios"]
    assert image("os2.img", 0x0a)["hardware"] == "dos"
    assert boot_files.look_at(str(tmp_path / "none.img")) is None


def test_a_folder_becomes_a_storage_pool_once(tmp_path):
    from types import SimpleNamespace

    from virtmenu import core
    made = []

    class Pool:
        def __init__(self, xml):
            self.xml = xml
        def name(self): return core.ET.fromstring(self.xml).findtext("name")        # noqa: E704
        def XMLDesc(self, _f): return self.xml      # noqa: E704
        def isActive(self): return True     # noqa: E704
        def create(self): pass      # noqa: E704
        def setAutostart(self, _on): pass       # noqa: E704

    def define(xml):
        made.append(Pool(xml))
        return made[-1]
    h = SimpleNamespace(local=True, open=lambda: SimpleNamespace(listAllStoragePools=lambda: made, storagePoolDefineXML=define))
    one, two = tmp_path / "My disks & more", tmp_path / "x" / "My disks & more"
    for f in (one, two):
        f.mkdir(parents=True)
    first = core.Host._folder_as_pool(h, str(one))
    assert first.name() == "My-disks-more" and core.Host._folder_as_pool(h, f"{one}/") is first and len(made) == 1
    assert core.Host._folder_as_pool(h, str(two)).name() == "My-disks-more-2"


def test_an_image_of_another_vm_is_never_taken_without_saying_so():
    """Installing over it would destroy that VM's system."""
    from types import SimpleNamespace

    from virtmenu.boot_files import BootFiles
    asked, used = [], []
    pane = SimpleNamespace(app=SimpleNamespace(ask=lambda title, text, *_a, **_k: asked.append(text)), use=lambda *x: used.append(x))
    BootFiles.ask_use(pane, "a.qcow2", "/a.qcow2", dict(system=False), ["Web"])
    BootFiles.ask_use(pane, "a.qcow2", "/a.qcow2", dict(system=True), ["Web", "Mail"])
    assert "Web has this disk" in asked[0] and "Web and Mail have this disk" in asked[1] and not used
    BootFiles.ask_use(pane, "a.qcow2", "/a.qcow2", dict(system=False), [])
    assert len(asked) == 2 and used == [("disk", "/a.qcow2")]
