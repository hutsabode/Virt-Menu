"""The displays inside the window, as far as they can be tried without anything to connect to."""
from types import SimpleNamespace

import pytest


def test_the_size_asked_of_rdp_does_not_hide_the_widget_with_the_picture():
    """Pane.screen is the widget with the picture. The size for RDP once had the same name, and the page then asked a pair of numbers where it is."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    from virtmenu import displays
    pane = displays.RdpPane(lambda _m: None, displays.FIT, host="127.0.0.1", screen=[1920, 1080])
    assert pane.source_size() == (1920, 1080) and pane.drawn_at() is None
    pane.close()


def test_a_remote_desktop_takes_the_keyboard_only_when_asked(monkeypatch):
    """Its window comes a while after the page. When the cursor in the list of VMs has opened that page, the keyboard has to stay in the list."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    from virtmenu import displays
    for asked in (False, True):
        pane = displays.RdpPane(lambda _m: None, displays.FIT, host="127.0.0.1", screen=[1920, 1080])
        took = []
        if asked:
            monkeypatch.setattr(displays.GLib, "timeout_add", lambda *_: 0)
            pane.grab()
        pane.area.get_window = lambda: SimpleNamespace(get_xid=lambda: 1)
        pane.x = SimpleNamespace(create_resource_object=lambda *_: SimpleNamespace(query_tree=lambda: SimpleNamespace(children=["its window"])))
        pane._resize, pane.grab = lambda: None, lambda: took.append(1)
        pane._find_child()
        assert pane.child == "its window" and bool(took) == asked
