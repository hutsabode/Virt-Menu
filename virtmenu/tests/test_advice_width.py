"""The page of the warnings and the buttons that open it."""
from types import SimpleNamespace

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

if not Gtk.init_check()[0]:
    pytest.skip("needs a desktop", allow_module_level=True)

from virtmenu.advice import NEW_VM, WarningsPage, tip  # noqa: E402


ABOUT = "vm", "here", "u"


def page(opened=None):
    return WarningsPage(SimpleNamespace(open_debug=None, open_warnings=lambda: opened.append(1), close_warnings=lambda: opened.append("back"), advised=ABOUT, desks={}, talk_about=lambda _about: (),
                                        warned_vms=lambda: (), on_ask=lambda: False))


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
    """All of them say the same. The colour of the word is that of the worst finding, and a click opens the page."""
    clicks = []
    p = page(clicks)
    early, gone = p.door(), p.door()
    gone.destroy()

    def colours(b):
        return [c for c in ("bad", "caution") if b.get_child().get_style_context().has_class(c)]
    p.read[ABOUT] = {"Careful.", "Broken.", "Choose a disk."}           # what is new has another look, see below
    p.fill([tip("good", "Fine."), tip("tip", "Could be faster.")])
    assert colours(early) == []
    p.fill([tip("caution", "Careful."), tip("bad", "Broken.")])
    late = p.door()
    assert colours(early) == colours(late) == ["bad"] and early.get_child().get_text() == late.get_child().get_text() == "Messages 2"
    assert "1 problem, 1 warning" in early.get_tooltip_text()
    p.fill([tip("todo", "Choose a disk.")])
    assert colours(early) == colours(late) == ["caution"]
    p.fill([])
    assert colours(early) == [] and "nothing to say" in early.get_tooltip_text()
    early.clicked()
    assert clicks == [1]


def test_all_messages_are_behind_one_button_that_shows_what_is_new():
    clicks, did = [], []
    p = page(clicks)
    desk = SimpleNamespace(said=("", ()))
    p.app.desks["here|u"] = desk
    b = p.door()
    wide = b.get_preferred_width()
    new = lambda: b.get_style_context().has_class("news")
    p.fill([tip("good", "Fine.")])
    assert b.get_child().get_text() == "Messages" and not new()
    desk.said = "The helper is old.", (("Renew it", lambda: did.append("renewed")),)
    p.app.talk_about = lambda _about: (("Why?", "Because."), ("And now?", None))
    p.fill([tip("caution", "Careful.")])
    assert b.get_child().get_text() == "Messages 3" and new() and b.get_preferred_width() == wide      # so nothing beside it moves
    w = Gtk.OffscreenWindow()
    w.add(p)
    w.show()                                    # the page opens
    assert not new() and b.get_child().get_text() == "Messages 3"
    w.hide()
    p.act_on_screen(0)
    assert clicks == ["back"] and did == ["renewed"]       # the screen is back before something happens there
    p.app.advised = "vm", "here", "other"
    p.waiting = True
    p.news()
    assert not new()                            # the old findings are not taken for new ones of the other VM
    w.destroy()
