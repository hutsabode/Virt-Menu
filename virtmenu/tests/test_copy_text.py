"""The texts of the program's own pages can be marked and copied, and clicks still do what they did."""
import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

if not Gtk.init_check([])[0]:
    pytest.skip("needs a display", allow_module_level=True)

from virtmenu import copy_text  # noqa: E402
from virtmenu.ui import Facts, Form, Lines, Page, Table, button, label, row  # noqa: E402


@pytest.fixture
def show():
    """Bring a page into sight, as the program does."""
    windows = []

    def go(w):
        window = Gtk.Window()
        window.add(w)
        window.show_all()
        windows.append(window)
        while Gtk.events_pending():
            Gtk.main_iteration()
        return w
    yield go
    for window in windows:
        window.destroy()


def test_every_text_of_a_page_can_be_marked_without_asking_for_it(show):
    p = Page("A title", "What it is for.")
    text = p.add_row(label("Something is wrong.", "caution"))
    show(p)
    assert text.get_selectable() and all(w.get_selectable() for w in p.box.get_children())
    assert not text.get_can_focus()             # the Tab key passes it by
    text.set_markup('See <a href="https://example.org">this</a>')
    assert text.get_can_focus()                 # but has to reach a link


def test_a_text_that_does_something_at_a_click_keeps_doing_that(show):
    p, inside, names = Page("A title"), label("Press me"), Lines()
    b = Gtk.Button()
    b.add(inside)
    p.add_row(b)
    opens, plain = label("opens a page"), label("only says something")
    names.line(opens, opens=True)
    names.line(plain)
    p.add_row(names)
    fold = p.add_row(Gtk.Expander(label="More"))
    show(p)
    assert not inside.get_selectable() and not opens.get_selectable() and not fold.get_label_widget().get_selectable()
    assert plain.get_selectable()


def test_a_line_on_a_vms_picture_leaves_the_click_to_the_vm(show):
    line, text = Gtk.Box(), label("A monitor is missing")
    line.get_style_context().add_class("picture-line")
    line.add(text)
    show(line)
    assert not text.get_selectable()


def test_a_page_as_text(show):
    """Everything in the order of the screen. No buttons, no passwords, nothing hidden."""
    p, f = Page("Memory", "How much the VM gets."), Form()
    f.entry("size", "Size", "8 GB", "Half of what is here")
    f.entry("word", "Password", "hunter2", secret=True)
    f.check("fast", "Large pages", True)
    p.add_row(f)
    p.add_row(row(label("one"), button("Do it", lambda: None), label("two")))
    p.add_row(Facts([("Disk", "20 GB", None, False)]))
    p.add_row(Table(["Name", "State"], [(("mint", "on"), 1), (("win11", "off"), 2)]))
    p.add_row(label("not now", no_show_all=True))
    show(p)
    assert copy_text.text_of(p).split("\n") == ["Memory", "How much the VM gets.", "Size  8 GB", "Half of what is here", "Password", "[x] Large pages", "one  two", "Disk  20 GB", "mint\ton", "win11\toff"]


def test_ctrl_c_takes_what_is_marked_and_leaves_fields_alone(show):
    p = Page("A title")
    text, field, table = p.add_row(label("Something is wrong.")), p.add_row(Gtk.Entry(text="typed")), p.add_row(Table(["Name"], [(("mint",), 1), (("win11",), 2)], many=True))
    show(p)
    assert copy_text.wanted(None) == ""
    text.select_region(0, 9)
    copy_text.marked = lambda: text
    assert copy_text.wanted(text) == copy_text.wanted(None) == "Something"
    assert copy_text.wanted(field) == ""        # a field copies by itself, and so does everything that isn't known here, above all a VM's screen
    assert copy_text.wanted(Gtk.DrawingArea()) == ""
    table.view.get_selection().select_all()
    assert copy_text.wanted(table.view) == "mint\nwin11"
    copy_text.marked = lambda: None


def test_only_ctrl_c_alone_is_ours():
    """Ctrl+Shift+C belongs to the terminals."""
    window = Gtk.Window()
    ev = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    ev.keyval, ev.state = Gdk.KEY_C, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
    assert copy_text._key(window, ev) is False
    window.destroy()
