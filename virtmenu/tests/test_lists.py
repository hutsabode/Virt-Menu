"""Every list has the same frame, the same space in its lines, and is highlighted by a click."""
import os
import re

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from virtmenu import look, ui  # noqa: E402

HERE = os.path.dirname(look.__file__)
needs_screen = pytest.mark.skipif(not Gtk.init_check(None)[0], reason="needs a display, such as xvfb-run")
DARK = ((1, 1, 1), (0.17, 0.17, 0.17), (0.15, 0.15, 0.15), (0.91, 0.33, 0.13), (1, 1, 1))
LIGHT = ((0.2, 0.2, 0.2), (0.98, 0.98, 0.98), (1, 1, 1), (0.91, 0.33, 0.13), (1, 1, 1))


def test_no_page_makes_a_list_without_the_frame():
    """A new list has to go through ui.py. These are the ones that need GTK's list itself, and each of them is put in a Sunken by hand."""
    by_hand = {"dos_file_list.py": 1, "start_program.py": 1, "usb_panel.py": 1, "vm_pages.py": 1, "menu.py": 1, "vm_hardware_add.py": 1, "vm_hardware_pages.py": 2}
    for name in sorted(os.listdir(HERE)):
        if name.endswith(".py") and name != "ui.py":
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                text = f.read()
            assert len(re.findall(r"Gtk\.(?:ListBox|TreeView)\(", text)) == by_hand.get(name, 0), name
            assert name not in by_hand or "Sunken(" in text, name


@pytest.mark.parametrize("colours", (DARK, LIGHT))
def test_words_stand_out_from_the_floor_of_the_opening(colours):
    css = look.sheet(*colours)
    floor = re.search(r"\.sunken\.floor \{[^}]*background-color: (#\w+)", css).group(1)
    soft = re.search(r"label\.dim-label \{ opacity: 1; color: (#\w+)", css).group(1)
    assert look.contrast(look.rgb(soft), look.rgb(floor)) >= 6.9
    assert look.contrast(colours[0], look.rgb(floor)) >= 7


def test_the_frame_has_no_colours_of_its_own():
    """All of them come from the theme, so a theme in other colours gets a frame in those."""
    red, blue = look.frames((1, 0.9, 0.9), (0.3, 0.05, 0.05), (0.2, 0.03, 0.03)), look.frames((0.9, 0.9, 1), (0.05, 0.05, 0.3), (0.03, 0.03, 0.2))
    for css, most in ((red, 0), (blue, 2)):
        for c in map(look.rgb, re.findall(r"#\w{6}", css)):
            assert c[most] == max(c) and max(c) > min(c)


@needs_screen
@pytest.mark.parametrize("colours", (DARK, LIGHT))
def test_gtk_understands_the_style(colours):
    Gtk.CssProvider().load_from_data(look.sheet(*colours).encode())        # raises when anything is wrong


@needs_screen
def test_the_lines_of_all_lists_have_the_same_space():
    facts = ui.Facts([("Memory", "16 GiB", lambda: None, False), ("Network", "none", None, False)])
    lines = facts.list.get_children()
    assert [w.get_activatable() for w in lines] == [True, False]
    assert {(w.get_child().get_margin_start(), w.get_child().get_margin_top()) for w in lines} == {(ui.SIDE, ui.ABOVE)}
    table = ui.Table(["Name"], [(["a"], 1)])
    cell = table.view.get_column(0).get_cells()[0]
    assert (cell.get_property("xpad"), cell.get_property("ypad")) == (ui.SIDE, ui.ABOVE)


@needs_screen
def test_any_line_can_be_highlighted_also_one_that_opens_nothing():
    facts = ui.Facts([("Memory", "16 GiB", lambda: None, False), ("Network", "none", None, False)])
    facts.list.select_row(facts.list.get_row_at_index(1))
    assert facts.list.get_selected_row().what == "Network"


@needs_screen
def test_the_edge_is_painted_over_a_highlighted_line():
    """The shadow falls on the list, and the corners show the panel behind it."""
    css = Gtk.CssProvider()
    css.load_from_data((look.sheet(*LIGHT) + ".sunken row { background: #0000ff; min-height: 60px; }").encode())
    screen = Gtk.Window().get_screen()
    Gtk.StyleContext.add_provider_for_screen(screen, css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    try:
        w = Gtk.OffscreenWindow()
        facts = ui.Facts([("a", "", None, False)])
        facts.list.set_selection_mode(Gtk.SelectionMode.NONE)       # GTK highlights the first line as soon as the keyboard is in the list
        w.add(facts)
        w.set_default_size(200, 80)
        w.show_all()
        while Gtk.events_pending():
            Gtk.main_iteration()
        picture = w.get_pixbuf()
        high, wide = picture.get_height(), picture.get_width()
        at = lambda x, y: tuple(picture.get_pixels()[y * picture.get_rowstride() + x * picture.get_n_channels() + i] for i in range(3))
        assert at(wide // 2, high // 2) == (0, 0, 255)
        assert at(5, high // 2)[2] < 250         # in the shadow of the left edge
    finally:
        Gtk.StyleContext.remove_provider_for_screen(screen, css)


@pytest.mark.parametrize("accent", ((0.91, 0.33, 0.13), (0.0, 0.45, 0.9), (0.4, 0.46, 0.42), (0.08, 0.33, 0.62), (0.2, 0.55, 0.25)))
@pytest.mark.parametrize("colours", (DARK, LIGHT))
def test_the_names_of_vms_can_be_read_on_every_line(colours, accent):
    css = look.sheet(*colours[:3], accent, (1, 1, 1))
    c = {k: look.rgb(v) for k, v in re.findall(r"@define-color (vm_\w+) (#\w+)", css)}
    assert look.contrast(c["vm_off"], colours[2]) >= 6.9 and look.contrast(c["vm_on"], c["vm_bar"]) >= 6.9
    assert look.contrast(c["vm_both_on"], c["vm_both"]) >= 5
    assert c["vm_off"][2] == max(c["vm_off"]) and c["vm_on"][1] == max(c["vm_on"])       # blue and green in every theme


@needs_screen
def test_a_running_vm_keeps_its_bar_and_other_lines_have_none():
    css = Gtk.CssProvider()
    css.load_from_data(look.sheet(*DARK).encode())
    screen = Gtk.Window().get_screen()
    Gtk.StyleContext.add_provider_for_screen(screen, css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    try:
        view, cell = Gtk.TreeView(), Gtk.CellRendererText()
        got = []
        for chosen, running in ((False, True), (True, True), (False, False), (False, None)):       # one cell for all lines, as GTK does it
            ui.vm_look(view, cell, "a & b", chosen, running)
            marks = cell.get_property("attributes")
            got.append((cell.get_property("cell-background-set"), len(marks.get_attributes()) if marks else 0))
            assert cell.get_property("text") == "a & b"
        assert got == [(True, 2), (False, 1), (False, 1), (False, 0)]        # colour and bold; bold, the rest is in the style; colour; nothing
    finally:
        Gtk.StyleContext.remove_provider_for_screen(screen, css)


@pytest.mark.parametrize("accent, red", (((0.91, 0.33, 0.13), True), ((0.0, 0.45, 0.9), True), ((0.7, 0.3, 0.67), True), ((0.01, 0.52, 0.36), True), ((0.85, 0.2, 0.31), False)))
def test_the_cursor_on_a_running_vm_is_red_unless_every_cursor_is(accent, red):
    colour, text = look.over_running(accent)
    assert (colour == look.RED) == red and look.contrast(text, colour) >= 5
    assert sum(abs(x - y) for x, y in zip(colour, accent)) > 0.3


@needs_screen
def test_the_cursor_changes_when_the_vm_under_it_starts_or_stops():
    table = ui.Table(["Name"], [(["a"], dict(on=True)), (["b"], dict(on=False))], running=lambda v: v["on"])
    marked = lambda: table.view.get_style_context().has_class("cursor-on-running")
    table.select(0)
    assert marked()
    table.select(1)
    assert not marked()
    table.store[1][1] = dict(on=True)
    assert marked()


def test_only_a_name_without_room_shows_in_full_under_the_mouse():
    """Also one with an "&", which GTK's own way takes for markup and then shows nothing. A password never shows."""
    from gi.repository import Gtk

    from virtmenu import ui
    long = "Tom & Jerry <old> " * 6 + ".vdi"
    table = ui.Table(["Name", "Size"], [((long, "1"), 0), (("a.vdi", "2"), 1)])
    name = table.view.get_column(0)
    name.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
    name.set_fixed_width(120)
    secret, field = Gtk.Entry(text=long, visibility=False, width_chars=8), Gtk.Entry(text=long, width_chars=8)
    cut, whole = ui.label(long), ui.label("short")
    for w in (cut, whole):
        w.set_line_wrap(False)
        w.set_ellipsize(2)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    for w in (table, secret, field, cut, whole):
        box.pack_start(w, False, False, 0)
    box.set_size_request(300, 400)
    ui.slim(box)
    window = Gtk.OffscreenWindow()
    window.add(box)
    window.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()

    def shows(w, x=5, y=5):
        return w.emit("query-tooltip", x, y, False, TipOf())

    def line(n, col=0):
        area = table.view.get_cell_area(Gtk.TreePath(n), table.view.get_column(col))
        return table.view.convert_bin_window_to_widget_coords(area.x + 5, area.y + area.height // 2)
    from gi.repository import GObject
    TipOf = lambda: GObject.new(Gtk.Tooltip)        # noqa: E731
    assert shows(table.view, *line(0)) and not shows(table.view, *line(1)) and not shows(table.view, *line(0, 1))
    assert shows(field) and not shows(secret) and shows(cut) and not shows(whole)
    window.destroy()


@pytest.mark.parametrize("colours", (DARK, LIGHT))
def test_the_cutouts_are_as_dark_as_the_person_wants(colours, monkeypatch):
    """0 % takes the shadow away, and more than usual makes it darker, but never more than solid, which GTK would not understand."""
    def shadow():
        return [float(x) for x in re.findall(r"alpha\(#\w+, ([\d.]+)\)", re.search(r"\.floor\.shadow \{([^}]*)\}", look.frames(*colours[:3])).group(1))]
    usual = shadow()
    monkeypatch.setattr(look, "DARKNESS", 0.0)
    assert not any(shadow())
    monkeypatch.setattr(look, "DARKNESS", 2.5)
    assert all(a < b <= 1 for a, b in zip(usual, shadow(), strict=True))


@needs_screen
def test_what_lays_itself_out_draws_without_warnings():
    """GTK wrote "Drawing a gadget with negative dimensions" at every drawing of the page, which filled the log. It has to be a process of its own, because GTK writes that itself."""
    code = """
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
from virtmenu import screens, ui
page = screens.PageBox(Gtk.Label(label="A page"), (Gtk.Label(label="A text"),), lambda _width: None)
page.pack_start(ui.row(*(Gtk.Button(label=f"Button {n}") for n in range(20))), False, False, 0)
for inside in (page, ui.row(*(Gtk.Button(label=f"Button {n}") for n in range(20)))):
    w = Gtk.OffscreenWindow()
    w.add(inside)
    inside.set_size_request(300, 300)
    w.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    assert w.get_pixbuf()
print("drawn")
"""
    import subprocess
    import sys
    got = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(HERE), capture_output=True, text=True, timeout=60)
    assert got.stdout.strip() == "drawn" and "gadget" not in got.stderr, got.stderr[-1500:]
