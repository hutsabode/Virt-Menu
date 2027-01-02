"""Discs for a VM on another computer: its files are shown, and an image of this computer is copied there."""
import types

import pytest

from virtmenu import core

FAR = "qemu+ssh://root@far/system"


class Volume:
    def __init__(self, pool, name, size, used):
        self.pool, self.called, self.size, self.used, self.got = pool, name, size, used, b""

    name = lambda self: self.called                     # noqa: E731
    path = lambda self: f"/images/{self.called}"        # noqa: E731
    info = lambda self: (self.pool.kinds.get(self.called, 0), self.size, self.used)     # noqa: E731

    def delete(self, _flags=0):
        self.pool.volumes.remove(self)

    def upload(self, stream, _at, _size, _flags):
        stream.to = self


class Stream:
    """Takes only a part of each piece, as libvirt may."""
    ended = ""

    def send(self, data):
        if self.fails:
            raise OSError("the line is down")
        part = data[:70000]
        self.to.got += part
        self.to.used = len(self.to.got)
        return len(part)

    def finish(self):
        self.ended = "finished"

    def abort(self):
        self.ended = "aborted"


class Pool:
    def __init__(self, *volumes):
        self.kinds, self.volumes = {}, [Volume(self, *v) for v in volumes]

    refresh = lambda self: None                         # noqa: E731
    listAllVolumes = lambda self: list(self.volumes)    # noqa: E731

    def createXML(self, text, _flags):
        root = core.ET.fromstring(text)
        self.volumes.append(Volume(self, root.findtext("name"), int(root.findtext("capacity")), 0))
        return self.volumes[-1]


def far(pool, fails=False):
    h = core.Host(FAR)
    stream = Stream()
    stream.fails = fails
    h.pool_for_new_disks = lambda: pool
    h.open = lambda: types.SimpleNamespace(newStream=lambda _f: stream)
    h.stream = stream
    return h


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "a.iso"
    path.write_bytes(bytes(range(256)) * 2000)
    return path


def test_an_image_arrives_whole_and_the_progress_is_told(image):
    pool, told = Pool(), []
    h = far(pool)
    assert h.bring(str(image), told=lambda *x: told.append(x)) == "/images/a.iso"
    assert pool.volumes[0].got == image.read_bytes() and told[-1] == (512000, 512000) and h.stream.ended == "finished"


@pytest.mark.parametrize("there, sent, name", [
    (("a.iso", 512000, 512000), False, "a.iso"),        # it is there already
    (("a.iso", 512000, 4096), True, "a-2.iso"),         # it can be left from a copy that was cut off, but also be a VM's disk that is mostly empty. So it stays
    (("a.iso", 7, 7), True, "a-2.iso")])                # another one of the same name stays as it is
def test_what_is_there_already_is_used_or_left_alone(image, there, sent, name):
    pool = Pool(there)
    assert far(pool).bring(str(image)) == f"/images/{name}"
    assert [bool(v.got) for v in pool.volumes if v.called == name] == [sent]
    assert len(pool.volumes) == (2 if name == "a-2.iso" else 1)


def test_only_a_cut_off_copy_of_our_own_disc_is_made_anew(image):
    name = "virtmenu-helper-0123456789ab.iso"
    pool = Pool((name, 512000, 4096))
    assert far(pool).bring(str(image), name) == f"/images/{name}"
    assert len(pool.volumes) == 1 and pool.volumes[0].got


def test_a_copy_that_fails_leaves_nothing_behind(image):
    pool = Pool()
    h = far(pool, fails=True)
    with pytest.raises(OSError):
        h.bring(str(image))
    assert not pool.volumes and h.stream.ended == "aborted"


def test_our_own_disc_there_comes_before_ours(image):
    h = far(Pool())
    h._is_there = lambda _path: True
    assert h.bring_ours(str(image), "helper") == str(image)
    h._is_there = lambda _path: False
    path = h.bring_ours(str(image), "helper")
    assert core.ours(path) and path.startswith("/images/virtmenu-helper-") and not core.ours("/images/virtmenu-helper-mine.iso")
    with pytest.raises(core.HostError):
        h.bring_ours("/nowhere.iso", "drivers")
    assert core.Host("qemu:///system").bring_ours("/x.iso", "helper") == "/x.iso"


def test_folders_and_files_of_the_other_computer_are_told_apart():
    pool = Pool(("b.iso", 5, 5), ("Games", 0, 0), ("A.iso", 6, 6))
    pool.kinds["Games"] = core.libvirt.VIR_STORAGE_VOL_DIR
    h = far(pool)
    h._folder = lambda _path: core.contextlib.nullcontext(pool)
    assert h.look_into("/isos") == (["Games"], [("A.iso", 6), ("b.iso", 5)])
