import os
import re
import subprocess
import sys

import pytest

pytest.importorskip("gi")
from virtmenu import look  # noqa: E402

THEMES = {"dark, brown": ("#eeeeec", "#353535", "#2d2d2d", "#b39169"), "light": ("#2e3436", "#f6f5f4", "#ffffff", "#e95420"),
          "gray": ("#ffffff", "#5a5a5a", "#505050", "#808080")}


@pytest.mark.parametrize("name", THEMES)
def test_every_text_stands_out(name):
    fg, bg, base, mark = map(look.rgb, THEMES[name])
    css = look.sheet(fg, bg, base, mark, (1, 1, 1))
    for cls in ("good", "bad", "caution"):
        c = look.rgb(re.search(rf"\.{cls} {{ color: (#\w+)", css)[1])
        assert min(look.contrast(c, bg), look.contrast(c, base)) >= 6.8
    gray = look.rgb(re.search(r"label.dim-label {.*?color: (#\w+)", css)[1])
    assert min(look.contrast(gray, bg), look.contrast(gray, base)) >= 6.8
    # what is chosen has the desktop's own colours, unchanged
    assert set(re.findall(r"background-color: (#\w+); color: (#\w+)", css)) == {(THEMES[name][3], "#ffffff")}


@pytest.mark.parametrize("kind", ("dark", "light"))
def test_the_xml_colours_stand_out(kind):
    import os
    import xml.etree.ElementTree as ET
    root = ET.parse(os.path.join(os.path.dirname(look.__file__), "styles", f"virtmenu-{kind}.xml")).getroot()
    styles = {s.get("name"): s for s in root.iter("style")}
    for s in styles.values():
        if s.get("foreground") and s.get("name") != "cursor":
            for back in [s.get("background")] if s.get("background") else [styles["text"].get("background"), styles["current-line"].get("background")]:
                assert look.contrast(look.rgb(s.get("foreground")), look.rgb(back)) >= 7, s.get("name")


def test_text_grows_only_on_monitors_with_small_dots(monkeypatch):
    assert look.monitor_factor((3840, 2160), (597, 336), 96) == 1, "as large as in other programs, until the person wants otherwise"
    monkeypatch.setattr(look, "DOTS", 2.0)
    assert look.monitor_factor((1920, 1080), (527, 296), 96) == 1          # 24 inch
    assert look.monitor_factor((1920, 1080), (1100, 620), 96) == 1         # a television
    assert 1.6 < look.monitor_factor((3840, 2160), (597, 336), 96) < 1.8   # 27 inch 4K that Ubuntu does not enlarge
    assert look.monitor_factor((3840, 2160), (597, 336), 192) == 1         # and one that it does
    assert look.monitor_factor((3840, 2160), (160, 90), 96) == look.monitor_factor((1920, 1080), (0, 0), 96) == 1


def test_text_follows_the_window():
    f = look.window_factor
    assert f(None) == f((0, 0)) == 1, "no window yet"
    assert f(look.USUAL_WINDOW) == 1
    assert f((1200, 800)) == f((1500, 640)) == f((1671, 593)) == f((400, 300)) == 1, "a small window gives up columns and buttons, and not the size of the letters"
    assert f((9000, 9000)) == look.LARGEST and 1 < f((1920, 1050)) < look.LARGEST
    assert f((1595, 805)) == 1, "the window on GNOME whose text the person finds right"
    assert f((1676, 2080), 2) == f((400, 300), 2) == 1, "also where the monitor's small dots double the text"


def test_text_shrinks_with_the_window_for_who_wants_that(monkeypatch):
    monkeypatch.setattr(look, "SMALLEST", 0.7)      # Settings, Colours and sizes
    assert look.window_factor((1200, 800)) == look.window_factor((1500, 640)) == 0.8, "what there is less of counts"
    assert look.window_factor((400, 300)) == 0.7


def test_the_window_comes_back_where_it_was():
    two = [(0, 27, 1920, 1053), (1920, 0, 1920, 1080)]
    assert look.place(two, [2000, 50, 1200, 800]) == (2000, 50, 1200, 800)
    x, y, w, h = look.place(two[:1], [2000, 50, 1200, 800])                # that monitor is gone
    assert 0 <= x and x + w <= 1920 and y >= 27 and y + h <= 1080
    assert look.place([(0, 0, 1024, 700)], None)[2:] == (942, 644)
    big = look.place([(0, 32, 1920, 1048), (1920, 32, 1920, 1048)], [1920, 32, 1920, 1027])
    assert big[2:] == (1500, 950) and big[0] > 1920, "as large as the monitor without being maximized: the usual size, on that monitor"


def test_full_screen_that_nobody_asked_for_is_undone_only_while_the_program_starts(monkeypatch):
    from types import SimpleNamespace as Thing
    S, calls = look.Gdk.WindowState, []
    monkeypatch.setattr(look.GLib, "timeout_add", lambda ms, f: calls.append(f))
    window = Thing(settled=False, undone=0, waiting=False, wanted_large=False, to_first_place="back")
    filled = Thing(new_window_state=S.FULLSCREEN | S.MAXIMIZED, changed_mask=S.FULLSCREEN)
    look.Look.unasked(window, None, filled)
    look.Look.unasked(window, None, filled)
    assert calls == ["back"], "the next one waits for the first"
    for _ in range(5):
        window.waiting = False
        look.Look.unasked(window, None, filled)
    assert calls == ["back"] * 3, "not for ever, if something in the desktop insists"
    window.undone, window.settled, window.waiting = 0, True, False
    look.Look.unasked(window, None, filled)
    assert len(calls) == 3, "later it is what the person wants"
    window.settled, window.wanted_large = False, True
    look.Look.unasked(window, None, Thing(new_window_state=S.MAXIMIZED, changed_mask=S.MAXIMIZED))
    assert len(calls) == 3, "it was left maximized, so it comes back like that"


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a screen")
def test_lines_are_equally_far_apart_in_every_font():
    """In a program of its own, because the settings of the window count for all of GTK."""
    code = """
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango
from virtmenu import ui
w = Gtk.Label()
ui.line_height(w, "Sans")
size = Pango.FontDescription("Sans")
size.set_absolute_size(100 * Pango.SCALE)
layout = w.create_pango_layout("Ag\\nAg\\nAg")
layout.set_font_description(size)
layout.set_attributes(ui.tight.lines)
print(round(layout.get_pixel_size()[1] / 300, 2) == ui.LINES)
"""
    got = subprocess.run([sys.executable, "-c", code], cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), capture_output=True, text=True, timeout=60)
    assert got.stdout.strip() == "True", got.stderr


def test_a_page_never_makes_the_window_larger():
    """A page that needs 2000 dots scrolls. It used to push the window past the edge of the monitor, where nobody could make it smaller again."""
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    from virtmenu.ui import Room
    page = Gtk.Box(width_request=2000, height_request=1500)
    room = Room(page, 240, 120)
    window = Gtk.OffscreenWindow(default_width=800, default_height=500)
    window.add(room)
    window.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    assert room.get_preferred_width()[0] <= 260 and room.get_preferred_height()[0] <= 140 and room.needs() == 2000 and room.get_allocated_width() == 800
    window.destroy()


def test_a_squeezed_window():
    """On 2027-01-01 the window became 1 x 1 dot, was saved like that, and opened like that again."""
    from types import SimpleNamespace
    area = [(0, 1112, 1920, 1020)]
    assert look.place(area, [0, 1112, 1, 1], 1.0) == look.place(area, None, 1.0) and look.place(area, [10, 1200, 800, 500], 1.0) == (10, 1200, 800, 500)
    asked = []
    w = SimpleNamespace(room=(1500, 800), resize=lambda *size: asked.append(size))
    assert look.Look.squeezed(w, (1, 1)) is False and asked == [(1500, 800)] and look.too_small((1, 1)) and look.too_small((900, 1)) and not look.too_small(look.LEAST_WINDOW)
