"""A MeshCentral computer on a monitor that a VM lends."""
import ctypes

import pytest
from gi.repository import GdkPixbuf
from test_lend import room, until  # noqa: F401

from virtmenu import lend_mesh, wall
from virtmenu.picture_memory import BUTTON, KEY, MOVE_TO, WHEEL


class Link:
    """What mesh.Screen would do."""
    made = []

    def __init__(self, _server, _node, heard, quality, pause, _display=None):
        self.heard, self.did = heard, []
        Link.made.append(self)

    def __getattr__(self, name):
        return lambda *a, **k: self.did.append((name, *a, *k.values()))


@pytest.fixture
def link(monkeypatch):
    monkeypatch.setattr(lend_mesh.mesh, "Screen", Link)
    return lambda: Link.made[-1]


def jpeg(w, h, colour):
    pix = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, w, h)
    pix.fill(colour)
    return bytes(pix.save_to_bufferv("jpeg", ["quality"], ["100"])[1])


def pixel(state, x, y):
    _n, w, _h, at = state
    return tuple(ctypes.string_at(at + (y * w + x) * 4, 3))


def test_the_tiles_become_a_picture(link):
    said = []
    s = lend_mesh.FromMesh(None, "n", say=said.append)
    assert s.state(1) is None
    link().heard("size", (64, 32))
    assert s.state(1) is None                   # nothing has been painted yet, and a black screen would look broken
    link().heard("tile", (32, 0, jpeg(32, 32, 0xff0000ff)))
    b, g, r = pixel(s.state(2), 40, 10)
    assert r > 240 and g < 15 and b < 15
    link().heard("copy", (32, 0, 0, 0, 32, 32))
    assert pixel(s.state(2.01), 1, 1)[2] > 240 and s.state(2.01)[0] == 1     # painted, but not told again so soon
    assert s.state(3)[0] == 2
    link().heard("tile", (0, 0, b"no picture"))
    link().heard("size", (16, 16))
    link().heard("tile", (0, 0, jpeg(16, 16, 0x00ff00ff)))
    assert s.state(4)[1:3] == (16, 16)
    link().heard("say", "Somebody has to agree.")
    assert said == ["Somebody has to agree."]
    link().heard("lost", "This computer has stopped answering.")
    with pytest.raises(OSError, match="stopped"):
        s.state(5)


def test_mouse_and_keys_and_nothing_stays_down(link):
    s = lend_mesh.FromMesh(None, "n")
    link().heard("size", (100, 50))
    s.send(MOVE_TO, 500, 20, 1)
    s.send(BUTTON, 1, 1, 0)
    s.send(WHEEL, -120, 0, 0)
    s.send(KEY | 30 << 16, 0x1e, 1, 0)          # A
    s.send(KEY | 30 << 16, 0x1e, 0, 0)
    s.send(KEY | 105 << 16, 0x4b, 1, 1)         # Left, still down when it ends
    assert link().did[1:] == [("mouse", 99, 20), ("mouse", 99, 20, 1, True), ("mouse", 99, 20, -120), ("key", 65, True, False), ("key", 65, False, False), ("key", 37, True, True)]
    s.close()
    assert link().did[-3:] == [("key", 37, False, True), ("mouse", 99, 20, 1, False), ("close",)]
    shape, pixels = s.pointer()
    assert len(pixels()) == shape[6] * shape[7] * 4 and shape[2:4] == (99, 20)


def test_it_goes_to_the_vm(link, room):  # noqa: F811
    vm, why = room.helper(), []
    loan = room.guest().lend(0, lambda: lend_mesh.FromMesh(None, "n"), why.append)
    until(lambda: loan.source)
    link().heard("size", (64, 32))
    link().heard("tile", (0, 0, jpeg(64, 32, 0x0000ffff)))
    until(lambda: loan.pictures)
    assert vm.size == (64, 32) and vm.picture[0] > 240
    link().heard("end", "It is off.")
    until(lambda: why)
    assert why == ["It is off."]


def test_the_plan_lends_a_monitor_for_it():
    p = wall.Piece("k", "Dell", (0, 0), (1920, 1080), "", "u", 1)
    source = wall.mesh_source("1", "node//x")
    assert wall.plan([p], {"k": source}) == ([], [("u", 1, source)])
