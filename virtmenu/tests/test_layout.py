"""The Layout page: the drawings must show what the window does."""
import pytest

from virtmenu.layout_page import PLACES, parts


@pytest.mark.parametrize("at", PLACES)
def test_a_drawing_is_filled_from_edge_to_edge(at):
    seen = sorted(parts(at), key=lambda p: p[1])
    assert seen[0][1] == pytest.approx(0) and seen[-1][1] + seen[-1][2] == pytest.approx(1)
    assert all(a[1] + a[2] == pytest.approx(b[1]) for a, b in zip(seen, seen[1:], strict=False))


def test_the_second_is_the_mirror_of_the_first():
    order = [[p[0] for p in sorted(parts(at), key=lambda p: p[1])] for at in PLACES]
    assert order == [["VM's screen", "Hardware", "VMs"], ["VMs", "Hardware", "VM's screen"]]
