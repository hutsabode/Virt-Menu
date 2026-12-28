"""The key and the click that go to the next VM."""
import types

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk  # noqa: E402

flip = pytest.importorskip("virtmenu.flip")
CTRL, SHIFT, CAPS = Gdk.ModifierType.CONTROL_MASK, Gdk.ModifierType.SHIFT_MASK, Gdk.ModifierType.LOCK_MASK


def test_the_key_is_pause_until_another_one_is_chosen():
    for cfg in ({}, {"next_key": None}, {"next_key": "nonsense"}, {"next_key": {"code": "x"}}):
        assert flip.ways(cfg) == "Pause" and flip.is_key(cfg, 127, 0) and not flip.is_key(cfg, 126, 0)
    cfg = {"next_key": {"code": 68, "mods": 2, "name": "F10"}}
    assert flip.ways(cfg) == "Ctrl+F10" and flip.is_key(cfg, 76, CTRL) and not flip.is_key(cfg, 127, 0)


def test_other_modifiers_make_it_another_key():
    assert not flip.is_key({}, 127, CTRL) and flip.is_key({}, 127, CAPS)        # Caps Lock is no modifier of a shortcut
    cfg = {"next_key": {"code": 68, "mods": 2, "name": "F10"}}
    assert not flip.is_key(cfg, 76, 0) and not flip.is_key(cfg, 76, CTRL | SHIFT)


def window(wheel=True, locked=False, showing=True):
    """Just enough of the main window: a VM's screen of 800 x 600 at 100, 50."""
    view = types.SimpleNamespace(pane=types.SimpleNamespace(locked=locked), get_allocation=lambda: types.SimpleNamespace(width=800, height=600))
    w = types.SimpleNamespace(cfg={"next_wheel": wheel}, showing_screen=lambda: showing, visible_view=lambda: view)
    w.translate_coordinates = lambda _view, x, y: (x - 100, y - 50)
    w.counts = lambda x, y: flip.Flip.wheel_counts(w, x, y)
    return w


def test_the_wheel_counts_only_on_a_vms_screen():
    assert window().counts(500, 300)
    assert not window().counts(50, 300) and not window().counts(500, 700)       # beside it, on the lists
    assert not window(showing=False).counts(500, 300)                           # a page, where it pastes into fields


def test_the_tick_box_and_a_game_give_the_wheel_to_the_vm():
    assert not window(wheel=False).counts(500, 300) and not window(locked=True).counts(500, 300)


def test_a_held_key_counts_once(monkeypatch):
    went, clock = [], [100.0]
    monkeypatch.setattr(flip.time, "monotonic", lambda: clock[0])
    w = types.SimpleNamespace(cfg={}, next_seen=-10.0, get_focus=lambda: None, next_vm=lambda *asked: went.append(asked))
    ev = types.SimpleNamespace(hardware_keycode=127, state=0)
    for _ in range(30):
        assert flip.Flip.next_key(w, ev)
        clock[0] += .1
    assert len(went) == 1
    assert flip.Flip.next_key_up(w, ev) and not flip.Flip.next_key_up(w, ev)    # the second time it was not ours
    flip.Flip.next_key(w, ev)
    assert len(went) == 2                                                       # pressed again at once
