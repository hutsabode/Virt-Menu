"""The way of the mouse from a VM in full screen onto the monitors at the VM's own card, and back."""
from types import SimpleNamespace

from virtmenu.beyond import INSIDE, Beyond


def head(index, w, h, *place):
    return SimpleNamespace(index=index, shape=lambda: (w, h, place or None))


def test_over_the_right_edge_and_back():
    way = Beyond(head(0, 1920, 1080, 0, 0, 3840, 1080), [head(1, 1920, 1080, 1920, 0, 3840, 1080)])
    assert not way.leave(0, .5, (-1, 0)) and not way.leave(.5, 1, (0, 1))       # nothing stands there
    assert way.leave(1, .5, (1, 0))
    monitor, x, y = way.place()
    assert (monitor.index, x, y) == (1, 2, 540)
    assert way.move(500, 100) is None and way.place()[1:] == (502, 640)
    assert way.move(9000, 9000) is None and way.place()[1:] == (1919, 1079)     # it stops at the far edges
    assert way.move(-1000, 0) is None
    across, down = way.move(-1000, 0)
    assert round(across * 1920) == 1839 and round(down * 1080) == 1079 - INSIDE and way.at is None


def test_slowly_back_does_not_lead_out_again():
    way = Beyond(head(0, 1920, 1080, 0, 0, 3840, 1080), [head(1, 1920, 1080, 1920, 0, 3840, 1080)])
    way.leave(1, .5, (1, 0))
    steps = [way.move(-1, 0) for _ in range(3)]
    assert steps[:2] == [None, None] and round(steps[2][0] * 1920) == 1919 - INSIDE


def test_other_sizes_and_scales():
    """A 4K monitor at 200 % stands below the shown one, further to the right. Each says its place in its own pixels."""
    way = Beyond(head(1, 1920, 1080, 0, 0, 2880, 2160), [head(0, 3840, 2160, 1920, 2160, 5760, 4320)])
    assert not way.leave(.2, 1, (0, 1))         # there is no monitor below this place
    assert way.leave(.75, 1, (0, 1))
    assert way.place()[1:] == (960, 4)
    way.move(-2000, 5)                          # nothing stands to the left of it
    assert way.place()[1:] == (0, 14)


def test_across_three_and_over_a_rounded_gap():
    way = Beyond(head(1, 1000, 1000, 1000, 0, 3001, 1000), [head(0, 1000, 1000, 0, 0, 3001, 1000), head(2, 1000, 1000, 2001, 0, 3001, 1000)])
    assert way.leave(1, .5, (1, 0)) and way.place()[0].index == 2
    for _ in range(20):                         # slowly, over the pixel that belongs to nobody
        back = way.move(-1, 0)
        if back:
            break
    assert back
    assert way.leave(0, .5, (-1, 0)) and way.place()[0].index == 0


def test_without_places_or_with_the_same_picture_there_is_no_way():
    shown = head(0, 1920, 1080, 0, 0, 1920, 1080)
    assert not Beyond(head(0, 1920, 1080), [head(1, 1920, 1080, 1920, 0, 3840, 1080)]).heads
    assert len(Beyond(shown, [head(1, 1920, 1080)]).heads) == 1
    assert len(Beyond(shown, [head(1, 1920, 1080, 0, 0, 1920, 1080)]).heads) == 1       # duplicated
    assert not Beyond(shown, [head(1, 1920, 1080, 100, 0, 2020, 1080)]).leave(1, .5, (1, 0))


def test_the_same_arrangement():
    a, b = head(0, 1920, 1080, 0, 0, 3840, 1080), head(1, 1920, 1080, 1920, 0, 3840, 1080)
    assert Beyond(a, [b]).same(Beyond(a, [b])) and not Beyond(a, [b]).same(None) and not Beyond(a, [b]).same(Beyond(a, []))


def test_where_the_pointer_appears_when_the_next_screen_shows_here():
    way = Beyond(head(0, 1920, 1080, 0, 0, 3840, 1080), [head(1, 1920, 1080, 1920, 0, 3840, 1080)])
    way.leave(1, .5, (1, 0))
    monitor, across, down = way.share()
    assert monitor.index == 1 and round(across * 1920) == INSIDE and down == .5
    assert way.crosses_back(-5, 0) and not way.crosses_back(5, 0) and way.at[0] == 1
