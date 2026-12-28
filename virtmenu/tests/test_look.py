import re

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


def test_text_grows_only_on_monitors_with_small_dots():
    assert look.monitor_factor((1920, 1080), (527, 296), 96) == 1          # 24 inch
    assert look.monitor_factor((1920, 1080), (1100, 620), 96) == 1         # a television
    assert 1.6 < look.monitor_factor((3840, 2160), (597, 336), 96) < 1.8   # 27 inch 4K that Ubuntu does not enlarge
    assert look.monitor_factor((3840, 2160), (597, 336), 192) == 1         # and one that it does
    assert look.monitor_factor((3840, 2160), (160, 90), 96) == look.monitor_factor((1920, 1080), (0, 0), 96) == 1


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
