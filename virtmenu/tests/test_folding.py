"""What folds away in a small window, see virtmenu/folding.py."""
from types import SimpleNamespace

from virtmenu import folding


def test_columns_go_one_by_one_as_the_window_gets_narrower():
    f = folding.columns_for
    assert [f(width, 600, 300) for width in (1500, 1200, 1199, 900, 899, 300)] == [2, 2, 1, 1, 0, 0]


class Window(folding.Folding):
    """A window of this size, with what measure_folds() asks for."""
    dots, cfg, current = 1, dict(list_chars=40), "vms|u"

    def __init__(self, width, height, points=13):
        self.paned = SimpleNamespace(get_allocated_width=lambda: self.size[0], get_allocated_height=lambda: self.size[1])
        self.size, self.points = (width, height), lambda: points

    def has_page_menu(self):
        return False

    def list_width(self, chars):
        return round(chars * 9 * self.points() / 13)

    def measure(self, *size):
        self.size = size or self.size
        self.measure_folds()
        return self.columns, self.low


def test_width_and_height_fold_by_themselves():
    assert Window(1671, 568).measure() == (2, True)
    assert Window(1000, 900).measure() == (1, False)
    assert Window(1566, 914).measure() == (2, False)
    assert Window(1566, 914, points=20).measure() == (1, True), "larger text needs more room"


def test_zero_in_the_settings_never_folds(monkeypatch):
    monkeypatch.setattr(folding, "ROOM", 0)
    monkeypatch.setattr(folding, "LOW", 0)
    assert Window(600, 300).measure() == (2, False)


def test_what_was_brought_back_folds_again_only_after_there_was_room_for_everything():
    w = Window(1000, 500)
    w.measure()
    w.picked, w.tools_open, w.strip_open = "parts", True, True
    w.measure(900, 480)
    assert (w.picked, w.tools_open, w.strip_open) == ("parts", True, True)
    w.measure(1700, 900)
    assert (w.picked, w.tools_open, w.strip_open) == (None, False, False)


def test_a_button_gets_the_same_text_only_once():
    """GTK lays the window out again for each text, and each layout comes back to fit_folds(). A window of 900 x 560 was drawn anew a hundred times a second for that reason."""
    from types import SimpleNamespace

    from virtmenu import folding
    given = []
    b = SimpleNamespace(get_label=lambda: given[-1] if given else None, set_label=given.append)
    for text in ("VMs", "VMs", "Computers", "Computers"):
        folding.name_it(b, text)
    assert given == ["VMs", "Computers"]
