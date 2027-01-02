"""Each moved program gets its own button on a Windows VM's taskbar, with its own icon. See virtmenu/app_icons.py."""
import struct
import threading
from types import SimpleNamespace

import pytest

from virtmenu import app_icons, lend
from virtmenu.programs import Window


@pytest.fixture
def icons(monkeypatch):
    """Icons that know the two programs GNOME lists, without a real GNOME. What the thread hands to the window's own one is done at once."""
    listed = [Window(1, "Files", "", (), False, False), Window(2, "Kodi", "", (), False, False), Window(5, "Files", "", (), False, False),
              Window(7, "Terminal", "", (), False, False, False, "term.desktop", "utilities-terminal"), Window(8, "Terminal", "", (), False, False, False, "root-term.desktop", "root-terminal")]
    monkeypatch.setattr(app_icons.programs, "look", lambda: (listed, {}))
    monkeypatch.setattr(app_icons.GLib, "idle_add", lambda do, *a: do(*a))
    one = app_icons.Icons()
    monkeypatch.setattr(one, "_dress", lambda p: app_icons.Dress(len(p[0]), app_icons.key_of(p[0]), []))
    return one


def ask(icons, them):
    icons.of(them)
    for t in threading.enumerate():
        if t.name == "icons":
            t.join(5)
    return icons.of(them)


def test_the_name_for_windows_has_no_spaces_and_stays_different():
    assert app_icons.key_of("Kodi") == "VirtualVirtman.Kodi"
    a, b = app_icons.key_of("Übung"), app_icons.key_of("bung")
    assert a != b and all(" " not in k and len(k.encode()) < 64 for k in (a, app_icons.key_of("A very long name of a program " * 9)))


def test_windows_of_one_program_share_a_button_and_a_dialog_goes_with_its_program(icons):
    at = 0, 0, 9, 9
    got = ask(icons, [(1, at, 3, ""), (2, at, 3, ""), (3, at, 3, "a dialog of Kodi"), (4, at, 0, "a menu"), (5, at, 3, "")])
    assert got[1] == got[5] != got[2] == got[3] and 4 not in got


def test_two_programs_with_the_same_name_have_two_buttons(icons):
    """Ubuntu's terminal and one for root are both called Terminal, and shared a button in Windows."""
    at = 0, 0, 9, 9
    got = ask(icons, [(7, at, 3, ""), (8, at, 3, "")])
    assert got[7].key != got[8].key


def test_an_icon_that_is_not_square_stands_in_the_middle_in_the_order_of_windows():
    from gi.repository import GdkPixbuf, GLib
    pic = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes((10, 20, 30, 255)) * 32 * 16), GdkPixbuf.Colorspace.RGB, True, 8, 32, 16, 128)
    out = app_icons.pixels(pic, 32)
    assert len(out) == 32 * 32 * 4 and out[:4] == bytes(4) and out[16 * 32 * 4:][:4] == bytes((30, 20, 10, 255))


def test_the_vm_hears_of_each_window_once():
    said, dress = [], app_icons.Dress(1, "VirtualVirtman.Kodi", [(16, b"x" * 1024)])
    guest = SimpleNamespace(can=lend.CAN_DRESS, lender=SimpleNamespace(dress=lambda them: {7: dress}), dressed={}, say=lambda *a: said.append(a))
    loan = SimpleNamespace(guest=guest, source=SimpleNamespace(programs=lambda: [(7, (0, 0, 9, 9), 3, "")]))
    lend.Loan._dress(loan)
    lend.Loan._dress(loan)
    (kind, _mon, number, count, data), = said
    assert (kind, number, count) == (lend.DRESS, 7, 1) and data[:64].rstrip(b"\0") == b"VirtualVirtman.Kodi" and struct.unpack_from("<I", data, 64) == (16,) and len(data) == 64 + 4 + 1024
    guest.can, dressed = lend.CAN_DRESS | lend.CAN_NAMES, dress._replace(name="Text Editor")      # a Linux desktop shows the name to people
    guest.lender.dress = lambda them: {7: dressed}
    guest.dressed.clear()
    lend.Loan._dress(loan)
    assert said.pop()[4][:64].rstrip(b"\0") == b"Text Editor"
    guest.can = 0                               # an older helper would not know the message
    guest.dressed.clear()
    lend.Loan._dress(loan)
    assert len(said) == 1
