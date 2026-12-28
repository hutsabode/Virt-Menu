"""The small pictures on the page that arranges screens."""
import io
import threading
import time

import cairo
import pytest

pytest.importorskip("gi")
from virtmenu import miniatures as mini


def png(w, h, colour):
    s = cairo.ImageSurface(cairo.Format.RGB24, w, h)
    cr = cairo.Context(s)
    cr.set_source_rgb(*colour)
    cr.paint()
    out = io.BytesIO()
    s.write_to_png(out)
    return out.getvalue()


def until(what, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not what():
        time.sleep(0.02)
    return what()


class Memory:
    """One screen as the helper writes it, all in one colour."""
    def __init__(self, w, h, pixel):
        self.size, self.map, self.seq, self.beat = (w, h), pixel * (w * h), 1, 0

    def state(self):
        self.beat += 1
        return self.beat, *self.size, 1, self.seq, 0, 0, 0

    def frame(self, *_):
        return 0


class Helper:
    def __init__(self, screens):
        self.source, self.closed, self.there, self.main = self, False, screens, None

    def state(self, now):
        pass

    def screens(self):
        return dict(self.there)

    def alive(self, _m, _now):
        return True

    def close(self):
        self.closed = True


def test_small_and_in_its_proportions():
    small = mini.of_file(png(1920, 1080, (1, 0, 0)))
    assert (small.get_width(), small.get_height()) == (480, 270)
    assert bytes(small.get_data()[:3]) == b"\0\0\xff"
    assert mini.of_file(b"nothing that is a picture") is None


def test_every_screen_from_the_helper_and_it_ends_when_nobody_asks(monkeypatch):
    monkeypatch.setattr(mini, "FORGET", 0.6)
    monkeypatch.setattr(mini, "EACH", 0.05)
    monkeypatch.setattr(mini, "BEAT", 0.02)
    helper = Helper({0: Memory(64, 36, b"\xff\0\0\0"), 2: Memory(36, 64, b"\0\xff\0\0")})
    asked = threading.Event()
    w = mini.Watcher("vm", lambda: helper, lambda: asked.set() or b"", 0.05, lambda: None)
    w.start()
    assert until(lambda: set(w.shots) == {0, 2})
    first = w.shots[0]
    assert bytes(first.get_data()[:3]) == b"\xff\0\0" and w.shots[2].get_height() == 64
    time.sleep(0.15)
    assert w.shots[0] is first                  # nothing changed there, so nothing was drawn again
    helper.there[0].map, helper.there[0].seq = b"\0\0\xff\0" * (64 * 36), 2
    assert until(lambda: w.shots[0] is not first)
    helper.there.pop(2)
    assert until(lambda: set(w.shots) == {0})   # the VM lost a screen, and its picture goes too
    assert not asked.is_set()                   # QEMU isn't asked for what the helper sends
    w.join(3)
    assert not w.is_alive() and helper.closed


def test_without_a_helper_it_is_the_virtual_screen_and_an_error_takes_it_away(monkeypatch):
    monkeypatch.setattr(mini, "BEAT", 0.02)
    state = {"data": png(80, 60, (0, 1, 0))}

    def virtual():
        if not state["data"]:
            raise OSError("off")
        return state["data"]
    w = mini.Watcher("vm", None, virtual, 0.05, lambda: None)
    w.start()
    assert until(lambda: w.shots.get(None))
    all_ = mini.Miniatures(lambda: None)
    all_.watchers["k"] = w
    assert all_.of("k", 0, True) and all_.of("k", 1, False) is None         # it stands for the main screen, not for the others
    state["data"] = None
    assert until(lambda: not w.shots)
    all_.drop("k")
    w.join(3)
    assert not w.is_alive()
