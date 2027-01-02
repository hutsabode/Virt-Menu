"""Every yes or no is one button that changes its colour, see ui.OnOff."""
import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from virtmenu import look, ui  # noqa: E402


@pytest.mark.parametrize("words, page", [("#2e3436", "#f6f5f4"), ("#3d3d3d", "#fafafa"), ("#eeeeec", "#353535"), ("#f7f7f7", "#2c2c2c"), ("#ffffff", "#1e1e1e")])
def test_on_and_off_differ_strongly_in_brightness(words, page):
    """In a dark theme the desktop's own colour for a pressed button is hardly brighter than one that is off."""
    on, text = look.pressed(look.rgb(words), look.rgb(page))
    assert look.contrast(on, look.rgb(page)) >= 6.9 and look.contrast(on, text) >= 7


def test_a_yes_or_no_in_a_form_is_a_button_without_a_check_mark():
    f = ui.Form()
    b = f.check("a", "Share copied text", True)
    assert isinstance(b, ui.OnOff) and not b.get_mode() and b.get_style_context().has_class("lit")
    assert f["a"] is True and b.get_child().get_text() == "Share copied text"
    b.set_active(False)
    assert f["a"] is False and b.get_child().get_text() == "Share copied text"


def test_a_line_of_a_list_keeps_its_tick_box():
    b = ui.Form().check("a", "Copy the disk vda", True, of_many=True)
    assert type(b) is Gtk.CheckButton and b.get_mode()
