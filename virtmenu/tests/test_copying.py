"""Copy and paste between this computer and a VM: what goes over, and when."""
import socket
import time

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import GLib  # noqa: E402

from virtmenu import copying, share  # noqa: E402


class Clipboard:
    """This computer's clipboard."""
    text = "ubuntu"

    def connect(self, _signal, fn):
        self.fn = fn

    def request_text(self, fn):
        fn(self, self.text)

    def set_text(self, text, _n):
        self.text = text
        self.fn()


class Vm:
    """A connection to a helper."""
    left, sock = float("-inf"), True

    def __init__(self, name):
        self.uuid, self.got, self.asked = name, [], 0

    def alive(self):
        return True

    def text(self, data):
        self.got.append(data.decode())

    def leave(self, texts):
        self.asked += texts


@pytest.fixture
def two():
    vms = {"a": Vm("a"), "b": Vm("b")}
    board = Clipboard()
    return copying.Copies(vms.get, board, {}), vms, board


def test_text_goes_in_and_comes_back(two):
    c, vms, board = two
    c.look("a")
    c.look("a")
    assert vms["a"].got == ["ubuntu"] and not vms["b"].got
    c.look("")
    assert vms["a"].asked == 1 and c.take(vms["a"], "windows") and board.text == "windows"
    c.look("a")
    assert vms["a"].got == ["ubuntu"]           # it has this already
    c.look("b")
    assert vms["b"].got == ["windows"]


def test_what_is_copied_here_while_the_vm_has_the_keyboard_goes_over_too(two):
    c, vms, board = two
    c.look("a")
    board.set_text("later", -1)
    assert vms["a"].got == ["ubuntu", "later"]


def test_a_vm_cannot_change_the_clipboard_unasked(two):
    c, vms, board = two
    assert not c.take(vms["a"], "x")
    c.look("a")
    assert not c.take(vms["a"], "x")            # it has the keyboard, but nobody asked it
    c.look("")
    vms["a"].left = time.monotonic() - share.SILENT - 1
    assert not c.take(vms["a"], "x") and board.text == "ubuntu"


def test_what_was_copied_here_meanwhile_stays(two):
    c, vms, board = two
    c.look("a")
    c.look("")
    board.set_text("newer", -1)
    c.take(vms["a"], "old")
    assert board.text == "newer"


def test_the_window_tells_the_program_that_shares_the_mouse(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    heard = []
    ear = copying.listen(lambda *a: heard.append(a))
    for data in (b'{"front": "10.213.77.3", "shown": "10.213.77.3"}', b"nonsense", b'{"front": "8.8.8.8", "shown": ""}'):
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(data, copying.note_path())
    end = time.monotonic() + 0.5
    while time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
    assert heard == [("10.213.77.3", "10.213.77.3")]
    ear.close()
