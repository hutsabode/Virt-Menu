"""Keys such as Super go to the VM while the pointer is over its picture, and to this computer's desktop otherwise."""
import types

import gi
import pytest

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from virtmenu import displays  # noqa: E402


class Seat:
    taken = 0

    def grab(self, *_):
        self.taken += 1
        return Gdk.GrabStatus.SUCCESS

    def ungrab(self):
        self.taken = 0


def test_every_key_goes_to_the_vm_only_while_the_pointer_is_over_it(monkeypatch):
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    seat, state = Seat(), {"focus": True, "active": True}
    top = Gtk.Window()
    monkeypatch.setattr(top, "is_active", lambda: state["active"])
    keys = displays.HoldKeys(Gtk.DrawingArea())
    keys.w = types.SimpleNamespace(get_toplevel=lambda: top, has_focus=lambda: state["focus"], get_window=lambda: None)
    monkeypatch.setattr(keys, "_seat", lambda: seat)
    cross = lambda over, mode=Gdk.CrossingMode.NORMAL: keys._crossed(None, types.SimpleNamespace(mode=mode), over)  # noqa: E731
    cross(True)
    assert keys.held and seat.taken == 1
    cross(False, Gdk.CrossingMode.GRAB)         # the grab itself makes this one up
    assert keys.held
    keys.look()
    assert seat.taken == 1
    keys.look(True)                             # the pointer's own grab ended it
    assert seat.taken == 2
    cross(False)
    assert not keys.held and not seat.taken
    cross(True)
    for what in ("focus", "active"):            # another window came in front, or a button has the keyboard
        state[what] = False
        keys.look()
        assert not keys.held and not seat.taken
        state[what] = True
        keys.look()
        assert keys.held
    monkeypatch.setattr(keys, "_in_front", lambda: False)      # a click elsewhere, of which XWayland said nothing
    assert keys._check() is False and not keys.held and not seat.taken
    keys._moved()                               # back over the picture, also without a word
    assert keys.held
    keys.pause = True                           # Scroll Lock takes mouse and keyboard together
    keys.look()
    assert not keys.held
