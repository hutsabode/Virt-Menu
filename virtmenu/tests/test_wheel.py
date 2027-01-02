"""The click with the wheel on this computer's desktop: the service that takes it from the mouse, and virtual-virtman's end of the line."""
import os
import selectors
import socket
import threading
import time

import pytest

from virtmenu import gpu, wheel_root as w


class Mouse:
    """The kernel's table of one mouse. Its events come through a pipe."""

    def __init__(self, path, key=w.BTN_MIDDLE):
        self.path, self.key = path, key
        os.mkfifo(path)
        self.end = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    def press(self, value, code=w.NOTHING):
        os.write(self.end, w.EVENT.pack(0, 0, w.EV_KEY, code, value))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A place with mice instead of /dev/input. desk(name) plugs one in."""
    mice = {}

    def table(fd):
        return mice[os.readlink(f"/proc/self/fd/{fd}")]

    def change(fd, key):
        table(fd).key = key
    monkeypatch.setattr(w, "key_of_button", lambda fd: table(fd).key)
    monkeypatch.setattr(w, "change", change)
    monkeypatch.setattr(w, "new", lambda _path: False)
    monkeypatch.setattr(w.glob, "glob", lambda _p: list(mice))

    def plug(name, key=w.BTN_MIDDLE):
        path = str(tmp_path / name)
        mice[path] = Mouse(path, key)
        return mice[path]
    yield plug
    for m in mice.values():
        os.close(m.end)


def test_only_a_mouse_with_the_usual_button_is_taken(desk):
    mouse, keyboard, own = desk("event1"), desk("event2", None), desk("event3", 0x113)
    mice = w.Mice(selectors.DefaultSelector())
    mice.take()
    assert (mouse.key, keyboard.key, own.key) == (w.NOTHING, None, 0x113)
    assert mice.give() and mouse.key == w.BTN_MIDDLE


def test_a_click_counts_at_its_end_and_is_given_back_after_it(desk):
    mouse = desk("event1")
    mice = w.Mice(selectors.DefaultSelector())
    mice.take()
    mouse.press(1)
    mouse.press(1, 0x110)                       # the left button at the same time is none of our business
    assert mice.clicks(mouse.path) == 0
    assert not mice.give() and mouse.key == w.NOTHING       # still down
    mouse.press(0)
    assert mice.clicks(mouse.path) == 1
    assert mice.give() and mouse.key == w.BTN_MIDDLE


def test_what_a_killed_service_left_is_put_back(desk):
    left, own = desk("event1", w.NOTHING), desk("event2", 0x113)
    w.put_back()
    assert (left.key, own.key) == (w.BTN_MIDDLE, 0x113)


def test_a_mouse_that_was_just_plugged_in_waits(tmp_path):
    path = tmp_path / "event1"
    path.touch()
    assert w.new(path)
    assert w.new(tmp_path / "gone")


def test_the_service_from_connection_to_connection(desk, tmp_path, monkeypatch):
    mouse, path = desk("event1"), str(tmp_path / "socket")
    monkeypatch.setattr(w.signal, "signal", lambda *_: None)            # only the main thread may do that
    monkeypatch.setattr(w, "AGAIN", .05)
    threading.Thread(target=w.serve, args=(os.getuid(), path), daemon=True).start()

    def until(true):
        end = time.monotonic() + 5
        while not true() and time.monotonic() < end:
            time.sleep(.02)
        assert true()

    def connect():
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(path)
        return s
    until(lambda: os.path.exists(path) and os.stat(path).st_mode & 0o777 == 0o600)
    until(lambda: mouse.key == w.BTN_MIDDLE)
    s = connect()
    until(lambda: mouse.key == w.NOTHING)
    mouse.press(1)
    mouse.press(0)
    assert s.recv(9) == b"w"
    s.close()                                   # the same as a virtual-virtman that crashed
    until(lambda: mouse.key == w.BTN_MIDDLE)
    first, second = connect(), connect()
    assert first.recv(9) == b""                 # the one that came last has it
    until(lambda: mouse.key == w.NOTHING)
    second.close()
    until(lambda: mouse.key == w.BTN_MIDDLE)


def test_the_unit_is_for_the_person_who_asked(tmp_path, monkeypatch):
    ran = []
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(gpu, "run", lambda *cmd, **_: ran.append(cmd[1]) or (0, ""))
    monkeypatch.setenv("PKEXEC_UID", "1000")
    gpu.wheel(True)
    unit = tmp_path / gpu.WHEEL_UNIT[1:]
    assert "wheel_root.py serve 1000\n" in unit.read_text() and ran == ["daemon-reload", "enable", "restart"]
    gpu.wheel(False)
    assert not unit.exists()


def test_virt_menus_end_of_the_line(tmp_path, monkeypatch):
    here = pytest.importorskip("virtmenu.here")
    monkeypatch.setattr(w, "SOCKET", str(tmp_path / "socket"))
    clicks = []
    line = here.WheelHere(lambda: clicks.append(1))
    line.want(True)                             # no service: nothing happens, and the next look may ask again
    assert line.line is None and not line.ready()
    door = socket.socket(socket.AF_UNIX)
    door.bind(w.SOCKET)
    door.listen(1)
    assert line.ready()
    line.want(True)
    other, _who = door.accept()
    turn = here.GLib.MainContext.default().iteration
    other.send(b"ww")
    for _ in range(20):                         # something else can be waiting in the loop first, as with Fedora's newer Python
        if not clicks:
            turn(True)
    assert clicks == [1]
    other.close()
    for _ in range(20):
        if line.line is not None:
            turn(True)
    assert line.line is None
    line.want(True)
    line.want(False)
    assert line.line is None
