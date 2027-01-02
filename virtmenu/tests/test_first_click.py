"""A click that only brings the window to the front changed settings on Move Programs."""
import pytest

pytest.importorskip("gi")
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from virtmenu import first_click, ui  # noqa: E402


@pytest.mark.parametrize("active, since, first", [(False, 9_000_000, True), (True, 20_000, True), (True, 2_000_000, False)])
def test_a_press_counts_only_in_a_window_that_was_in_front(active, since, first):
    assert first_click.is_first(active, since) == first


def test_the_empty_line_beside_a_tick_box_is_not_the_tick_box():
    box, look = Gtk.Box(orientation=Gtk.Orientation.VERTICAL), Gtk.RadioButton(label="Looks like a button")
    tick = Gtk.CheckButton(label="Words")
    look.set_mode(False)
    box.pack_start(tick, False, False, 0)
    box.pack_start(look, False, False, 0)
    ui.slim(box)
    assert tick.get_halign() == Gtk.Align.START and look.get_halign() == Gtk.Align.FILL


def test_each_switch_says_what_it_does_on_and_off():
    """The colour shows whether it is on, and the words stay the same, so the tip has to say what each of both means."""
    from virtmenu import core, programs_pages
    for key, text, on, off, does, otherwise in programs_pages.SWITCHES:
        assert core.load_config()[key] in (on, off) and on != off and text and does and otherwise


def test_the_boot_box_says_what_it_did_and_takes_it_back():
    """A box that was hit by accident let a VM start with the computer, and nobody noticed."""
    from types import SimpleNamespace

    from virtmenu.vm_pages import VmPages
    did, said, jobs = [], [], []
    host = SimpleNamespace(start_with_computer=lambda ids, on: did.append((ids, on)))

    def do(doing, fn, then=None):
        jobs.append(doing)
        fn()
        if then:
            then(None)
    app = SimpleNamespace(hosts={"h": host}, do=do, say_boot=lambda what, undo: said.append((what, undo)))
    app.boot_with = lambda *a: VmPages.boot_with(app, *a)
    app.boot_with("h", [dict(uuid="u", name="win", boot=False)], True)
    assert did == [(["u"], True)] and said[0][0] == "win: starts with the computer" and jobs == ["Boot box on for win"]
    said[0][1]()                                # Undo, which says nothing more
    assert did[-1] == (["u"], False) and len(said) == 1
