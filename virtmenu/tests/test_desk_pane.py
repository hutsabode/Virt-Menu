"""This computer's own screen as a picture in the window: which monitor it shows, and when the desktop's sharing rests."""
import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
pytest.importorskip("virtmenu.mesh_pane")
from gi.repository import GLib, Gtk  # noqa: E402

from virtmenu import desk_pane  # noqa: E402


class Fake:
    """Takes the place of desk_cast.Cast: no desktop is asked."""
    def __init__(self, on, word=""):
        self.on, self.word, self.shown, self.closed = on, word, [], False

    def start(self):
        return self

    def show(self, numbers):
        self.shown.append(list(numbers))

    def close(self):
        self.closed = True


def pane(places, kept=None):
    if not Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    p = desk_pane.DeskPane(lambda _why: None, "fit", "old", (kept if kept is not None else []).append, Fake)
    p.cast.on("word", "new")
    p.cast.on("ready", places)
    return p


TWO = {0: (0, 1080, 1920, 1080), 1: (0, 0, 2560, 1080)}


def test_the_word_is_kept_and_used_the_next_time():
    kept = []
    p = pane(TWO, kept)
    assert kept == ["new"] and p.cast.word == "old"
    first = p.cast
    p._sleep()
    assert first.closed and p.cast is None
    p._open()
    assert p.cast.word == "new"


def test_one_monitor_or_all_in_one_picture():
    p = pane(TWO)
    assert p.names() == [(None, "All screens"), (0, "Screen 1"), (1, "Screen 2")]
    assert p.source_size() == (1920, 1080)
    p.show_only(1)
    assert p.source_size() == (2560, 1080) and p.chosen
    p.show_only(None)
    assert p.source_size() == (2560, 2160)
    p.cast.on("ready", TWO)                         # after a rest it goes on as it was
    assert p.alone is None


def test_a_picture_has_its_own_size_on_an_enlarged_desktop():
    p = pane({0: (0, 0, 10, 5)})
    p.cast.on("picture", (0, 20, 10, 80, bytes(800)))
    assert p.source_size() == (20, 10) and p.names() == [(0, "Screen 1")]
    p.close()
    assert p.cast.closed
