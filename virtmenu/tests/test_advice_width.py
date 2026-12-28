"""The page of the warnings and the buttons that open it."""
from types import SimpleNamespace

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

if not Gtk.init_check()[0]:
    pytest.skip("needs a desktop", allow_module_level=True)

from virtmenu.advice import NEW_VM, WarningsPage, tip  # noqa: E402


def page(opened=None):
    return WarningsPage(SimpleNamespace(open_debug=None, open_warnings=lambda: opened.append(1)))


def test_no_text_makes_the_window_larger():
    p = page()
    before = p.get_preferred_height_for_width(500)[0], p.get_preferred_width()[0]
    p.fill([tip("bad", "A long text. " * 40), tip("caution", "Another. " * 40)])
    p.say("Saved. " * 30)
    assert (p.get_preferred_height_for_width(500)[0], p.get_preferred_width()[0]) == before


def test_a_question_about_a_vm_is_no_wish_for_another_one():
    assert NEW_VM.search("create a new VM with Windows 11") and NEW_VM.search("I want another virtual machine")
    assert not NEW_VM.search("I need Windows drivers") and not NEW_VM.search("give this VM more memory")


def test_the_buttons_show_that_something_is_wrong():
    """The word stays the same on all of them. Its colour is that of the worst finding, and a click opens the page."""
    clicks = []
    p = page(clicks)
    early, gone = p.door(), p.door()
    gone.destroy()

    def colours(b):
        return [c for c in ("bad", "caution") if b.get_child().get_style_context().has_class(c)]
    p.fill([tip("good", "Fine."), tip("tip", "Could be faster.")])
    assert colours(early) == []
    p.fill([tip("caution", "Careful."), tip("bad", "Broken.")])
    late = p.door()
    assert colours(early) == colours(late) == ["bad"] and early.get_label() == late.get_label() == "Warnings"
    assert "1 problem, 1 warning" in early.get_tooltip_text()
    p.fill([tip("todo", "Choose a disk.")])
    assert colours(early) == colours(late) == ["caution"]
    p.fill([])
    assert colours(early) == [] and "nothing to say" in early.get_tooltip_text()
    early.clicked()
    assert clicks == [1]
