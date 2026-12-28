"""Questions inside the window: they wait for an answer, always have a way out, and leave everything as it was."""
import os

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

if not Gtk.init_check()[0]:
    pytest.skip("needs a desktop", allow_module_level=True)

from virtmenu.cards import Card, CardPlace, ask_card, choose_path, yes_or_cancel  # noqa: E402
from virtmenu.ui import make_menu  # noqa: E402

OK, CANCEL, CLOSE = Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL, Gtk.ResponseType.CLOSE


class Window(Gtk.Window, CardPlace):
    """A window with one page and what the cards need of the real one."""
    full = None

    def __init__(self):
        super().__init__()
        self.page, self.back, self.leave = Gtk.Entry(), Gtk.Button(), Gtk.Button()
        self.add(self.make_layers(self.page))
        self.show_all()

    def visible_view(self):
        return None


def question(w):
    c = Card("Delete it?", w)
    c.add_buttons("Cancel", CANCEL, "Delete", OK)
    return c


def test_it_waits_for_the_answer_and_the_page_comes_back():
    w = Window()
    c = question(w)
    GLib.idle_add(lambda: (w.layers.get_visible_child_name() == "card" and c.buttons[1][0].clicked()) and False)
    assert c.run() == OK
    c.destroy()
    assert not w.cards and w.layers.get_visible_child_name() == "main"


def test_one_question_on_top_of_another():
    w = Window()
    first, second = question(w), question(w)
    first.show_all()
    second.show_all()
    assert second.get_visible() and not first.get_visible()
    second.destroy()
    assert first.get_visible() and w.cards == (first,)


def test_leaving_is_cancel_but_not_while_it_works():
    w, seen = Window(), []
    c = Card("Working", w)
    end = c.add_button("Close", CLOSE)
    c.connect("response", lambda _c, r: seen.append(r))
    end.set_sensitive(False)
    c.show_all()
    c.leave()
    assert not seen and c.hint.get_text()
    end.set_sensitive(True)
    c.leave()
    assert seen == [CLOSE]


def test_closing_the_program_ends_the_wait():
    w = Window()
    c = question(w)
    GLib.idle_add(lambda: w.destroy() and False)
    assert c.run() == Gtk.ResponseType.DELETE_EVENT


def test_another_window_gets_a_dialog():
    other = Gtk.Window()
    inside = Gtk.Label()
    other.add(inside)
    assert isinstance(ask_card("Go to line", inside), Gtk.Dialog)


def test_the_buttons_of_a_question():
    w = Window()
    harmless, danger, open_ended = Card("Go?", w), Card("Delete?", w), Card("Bring back?", w)
    yes = yes_or_cancel(harmless, "Go")
    assert [a for _b, a in harmless.buttons] == [CANCEL, OK] and harmless.default is yes
    yes = yes_or_cancel(danger, "Delete", "destructive-action", CANCEL, "Only the definition")
    assert [a for _b, a in danger.buttons] == [CANCEL, Gtk.ResponseType.NO, OK], "the third answer stands between the two"
    assert danger.default is danger.buttons[0][0], "Enter leaves everything as it was"
    assert yes.get_style_context().has_class("destructive-action") and not yes.get_style_context().has_class("suggested-action")
    assert yes_or_cancel(open_ended, "Bring it back", enter=None).get_style_context().has_class("suggested-action") and open_ended.default is None


def choose(w, answer, before=lambda files: None, **how):
    """What choose_path() gives when the person clicks this answer."""
    def click():
        card = w.cards[-1]
        before(card.files)
        GLib.timeout_add(400, lambda: card.response(answer) and False)
    GLib.timeout_add(100, lambda: click() and False)
    found = choose_path("Which one?", w, **how)
    assert not w.cards
    return found


def test_choosing_a_folder_or_files(tmp_path):
    (tmp_path / "a.iso").write_text("")
    w, one = Window(), dict(action=Gtk.FileChooserAction.OPEN, folder=str(tmp_path))
    mark = lambda files: files.select_filename(str(tmp_path / "a.iso"))         # noqa: E731
    assert choose(w, OK, mark, **one) == str(tmp_path / "a.iso")
    assert choose(w, CANCEL, mark, **one) is None and choose(w, CANCEL, mark, several=True, **one) == []
    assert choose(w, OK, mark, several=True, **one) == [str(tmp_path / "a.iso")]
    assert choose(w, OK, folder=str(tmp_path)) == str(tmp_path), "the folder where it begins is chosen until the person goes elsewhere"
    assert choose(w, OK, action=Gtk.FileChooserAction.SAVE, folder=str(tmp_path), name="b.csv") == os.path.join(tmp_path, "b.csv")


def test_a_menu_has_lines_and_grey_entries():
    did = []
    m = make_menu([("One", lambda: did.append(1)), None, ("Two", lambda: did.append(2), False), ("Three", lambda: did.append(3), True)])
    one, line, two, three = m.get_children()
    assert isinstance(line, Gtk.SeparatorMenuItem) and one.get_sensitive() and not two.get_sensitive() and three.get_sensitive()
    one.activate()
    three.activate()
    assert did == [1, 3], "each entry does its own"
