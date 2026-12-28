"""The VM in full screen as if it ran right on this computer: which screen goes where, and how the VM's desktop is arranged. See virtmenu/like_here.py and
helper/desk.c."""
import os
import shutil
import subprocess
import types

import pytest

from virtmenu import like_here
from virtmenu.picture_memory import PLACE, Memory

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helper")
FHD = (1920, 1080)
STACKED = {"DP-1": (0, 0, *FHD), "HDMI-1": (0, 1080, *FHD)}                     # a real desk: the main monitor is the lower one
ROW = {i: (1920 * i, 0, *FHD) for i in range(4)}


def test_main_on_main_and_the_rest_where_it_stands():
    assert like_here.matched(STACKED, "HDMI-1", {0: (0, 1080, *FHD), 1: (0, 0, *FHD)}, [0, 1]) == {"HDMI-1": 0, "DP-1": 1}
    three = {"A": (0, 0, *FHD), "B": (1920, 0, *FHD), "C": (3840, 0, *FHD)}
    assert like_here.matched(three, "B", {0: ROW[2], 1: ROW[1], 2: ROW[0]}, [1, 0, 2]) == {"B": 1, "A": 2, "C": 0}


def test_more_screens_than_monitors_and_the_other_way():
    assert like_here.matched(STACKED, "HDMI-1", ROW, [0, 1, 2, 3]) == {"HDMI-1": 0, "DP-1": 1}         # the nearest one
    assert like_here.matched({**STACKED, "DP-2": (1920, 1080, *FHD)}, "HDMI-1", {0: ROW[0], 1: ROW[1]}, [0, 1]) == {"HDMI-1": 0, "DP-2": 1}


def test_places_that_are_not_known_go_by_the_numbers():
    assert like_here.matched(STACKED, "HDMI-1", {}, [2, 0, 1]) == {"HDMI-1": 2, "DP-1": 0}
    assert like_here.matched(STACKED, None, {}, [0]) == {"DP-1": 0}
    assert like_here.matched({}, None, {}, [0]) == {} == like_here.matched(STACKED, "DP-1", {}, [])


def test_which_card_a_monitor_is_on(tmp_path):
    """HDMI-A-1 is HDMI-1 for the desktop. A simulated monitor is on no card, and one that the kernel doesn't know may still be real."""
    for card, plug, bus, state in (("0000:0f:00.0", "card1-HDMI-A-1", "pci", "connected"), ("0000:0f:00.0", "card1-DP-1", "pci", "disconnected"),
                                   ("0000:03:00.0", "card2-DP-1", "pci", "connected"), ("vkms", "card3-Virtual-1", "faux", "connected")):
        (tmp_path / "bus" / bus).mkdir(parents=True, exist_ok=True)
        (tmp_path / card).mkdir(exist_ok=True)
        if not (tmp_path / card / "subsystem").exists():
            (tmp_path / card / "subsystem").symlink_to(tmp_path / "bus" / bus)
        at = tmp_path / "drm" / plug
        at.mkdir(parents=True)
        (at / "status").write_text(state + "\n")
        middle = tmp_path / f"of-{plug}"
        middle.mkdir()
        (middle / "device").symlink_to(tmp_path / card)
        (at / "device").symlink_to(middle)
    cards = like_here.cards_of(["HDMI-1", "DP-1", "Virtual-1", "DP-9"], str(tmp_path / "drm"))
    assert cards == {"HDMI-1": "0000:0f:00.0", "DP-1": "0000:03:00.0", "Virtual-1": ""}
    assert list(like_here.real(dict.fromkeys(["HDMI-1", "DP-1", "Virtual-1", "DP-9"]), cards)) == ["HDMI-1", "DP-1", "DP-9"]
    assert like_here.real({"Virtual-1": 1}, cards) == {"Virtual-1": 1}          # better than nothing


def test_what_the_helper_is_told():
    sent = []
    memory = types.SimpleNamespace(send=lambda *a: sent.append(a))
    Memory.place_like(memory, like_here.wanted({"HDMI-1": 0, "gone": 1}, {"HDMI-1": (-1920, 1080, *FHD)}, 3))
    assert sent[1:] == [(PLACE, 1, 0, 0), (PLACE, 2, 0, 0), (PLACE, -1)]
    _kind, screen, at, size = sent[0]
    assert (screen, (at & 0xffff) - 65536, at >> 16, size & 0xffff, size >> 16) == (0, -1920, 1080, 1920, 1080)


def test_the_vm_s_own_monitors_keep_their_place_on_the_desk():
    """The real case: this computer has the middle one and the one above it. The VM's card has those two and also the left and the right one."""
    here = {"HDMI-1": (0, 1080, *FHD), "DP-1": (0, 0, *FHD)}
    vm = {0: (0, 1080, *FHD), 1: (1920, 1080, *FHD), 2: (3840, 1080, *FHD), 3: (1920, 0, *FHD)}
    at = like_here.matched(here, "HDMI-1", vm, [1, 0, 2, 3])
    assert at == {"HDMI-1": 1, "DP-1": 3}
    assert like_here.wanted(at, here, 4, vm) == [(0, (-1920, 1080, *FHD)), (1, (0, 1080, *FHD)), (2, (1920, 1080, *FHD)), (3, (0, 0, *FHD))]


def test_a_screen_in_the_way_moves_aside():
    """Four in a row, and this computer's second monitor is above the first one. Nothing is in the way of the last two."""
    at = {"HDMI-1": 0, "DP-1": 1}
    assert like_here.wanted(at, STACKED, 3, ROW)[2] == (2, (3840, 1080, *FHD))
    assert like_here.wanted({"A": 0, "B": 2}, {"A": ROW[0], "B": ROW[1]}, 3, ROW)[1] == (1, None)


PROGRAM = """#include <stdio.h>
#include "desk.h"
int main(void)
{
    struct desk_part p[16];
    int n = 0;
    while (n < 16 && scanf("%lf %lf %lf %lf %lf %lf", &p[n].x, &p[n].y, &p[n].w, &p[n].h, &p[n].wide, &p[n].high) == 6) n++;
    desk_lay_out(p, n);
    for (int i = 0; i < n; i++) printf("%.0f %.0f\\n", p[i].at_x, p[i].at_y);
}
"""


@pytest.fixture(scope="module")
def lay_out(tmp_path_factory):
    if not shutil.which("cc"):
        pytest.skip("no compiler")
    d = tmp_path_factory.mktemp("desk")
    (d / "t.c").write_text(PROGRAM)
    subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-I", HELPER, str(d / "t.c"), f"{HELPER}/desk.c", "-o", str(d / "t"), "-lm"], check=True)

    def run(*parts):
        out = subprocess.run([str(d / "t")], input="\n".join(" ".join(map(str, (*here, *own))) for here, own in parts), capture_output=True, text=True, check=True)
        return [tuple(map(int, line.split())) for line in out.stdout.splitlines()]
    return run


NOWHERE = (0, 0, 0, 0)


def test_same_sizes_give_the_same_arrangement(lay_out):
    parts = [(0, 1080, *FHD), (0, 0, *FHD), (-1920, 700, *FHD)]
    assert lay_out(*((p, FHD) for p in parts)) == [(0, 0), (0, -1080), (-1920, -380)]


def test_other_sizes_still_touch(lay_out):
    """A large screen of the VM above a small one, on two equal monitors: no gap and no overlap."""
    assert lay_out(((0, 1080, *FHD), (1280, 800)), ((0, 0, *FHD), (3840, 2160))) == [(0, 0), (0, -2160)]
    assert lay_out(((0, 0, *FHD), (1280, 800)), ((1920, 540, *FHD), (3840, 2160))) == [(0, 0), (1280, 400)]


def test_no_two_overlap_and_the_rest_goes_to_the_right(lay_out):
    sizes = [(1280, 800), (3840, 2160), (1024, 768), FHD, (800, 600)]
    here = [(1920, 1080, *FHD), (0, 1080, *FHD), (1920, 0, *FHD), (3840, 1500, *FHD), NOWHERE]
    got = [(x, y, *size) for (x, y), size in zip(lay_out(*zip(here, sizes)), sizes)]
    for i, (x, y, w, h) in enumerate(got):
        for a, b, c, d in got[:i]:
            assert x >= a + c or a >= x + w or y >= b + d or b >= y + h
    assert got[4][0] == max(x + w for x, _y, w, _h in got[:4])


def test_monitors_that_touch_at_a_corner_share_a_pixel(lay_out):
    assert lay_out(((0, 0, *FHD), FHD), ((1920, 1080, *FHD), FHD)) == [(0, 0), (1920, 1079)]


def test_nothing_shows_anywhere(lay_out):
    assert lay_out((NOWHERE, FHD), (NOWHERE, FHD)) == [(0, 0), (1920, 0)]


def test_the_place_that_the_person_gave_a_monitor_counts_first():
    here = {"A": (0, 1080, *FHD)}
    vm = {0: (0, 0, *FHD), 1: (1920, 0, *FHD), 2: (3840, 0, *FHD)}
    got = like_here.wanted({"A": 0}, here, 3, vm, {1: (-1920, 1080, *FHD), 2: (0, 1080, *FHD), 7: (0, 0, *FHD)})
    assert got[:2] == [(0, (0, 1080, *FHD)), (1, (-1920, 1080, *FHD))]
    assert got[2] == (2, (3840, 1080, *FHD))        # its place is taken by this computer's own monitor, so it keeps the one beside the others
