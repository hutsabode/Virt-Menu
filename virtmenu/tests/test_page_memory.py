"""What a page holds must go with the page. GTK 3 leaves the contents of a scrolling part alone when that is destroyed, see ui.Scroll."""
import os
import re

import pytest

import virtmenu


def test_the_contents_of_a_page_hear_that_it_closed():
    """Timers and connections end in a "destroy" handler. In a page, that was never called, so they went on for ever."""
    gi = pytest.importorskip("gi")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    from virtmenu.ui import Page, Scroll
    p, gone = Page("A page"), []
    inner, deep = Scroll(), Gtk.Label(label="deep inside")        # a scrolling part within the page, as in Boot messages
    inner.add(deep)
    p.add_row(inner)
    for name, w in (("page", p), ("inner", inner), ("deep", deep)):
        w.connect("destroy", lambda *_, name=name: gone.append(name))
    p.destroy()
    assert sorted(gone) == ["deep", "inner", "page"]


def test_everything_that_scrolls_takes_its_contents_along():
    """One of GTK's own would bring the fault back, only in one place, where nobody notices it."""
    folder = os.path.dirname(virtmenu.__file__)
    own = [f for f in sorted(os.listdir(folder)) if f.endswith(".py") and f != "mesh_screen_check.py"      # that one runs by itself on other computers, with GTK 4
           and re.search(r"Gtk\.ScrolledWindow\(|class (?!Scroll\()\w+\(Gtk\.ScrolledWindow", open(os.path.join(folder, f), encoding="utf-8").read())]
    assert own == []
