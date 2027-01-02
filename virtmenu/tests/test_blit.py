"""A dragged window is moved in the VM instead of being sent again, see virtmenu/blit.py. Both ends have to come to the same picture, or the VM would show something wrong for good."""
import ctypes
import os
import random
import shutil
import subprocess

import pytest

from virtmenu import blit

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helper")
W, H = 90, 70


def test_only_one_window_that_kept_its_size_counts():
    a, b = (0, 0, 80, 70), (100, 0, 90, 70)
    assert blit.dragged([a, b], [(5, 6, 80, 70), b]) == blit.Move(0, 0, 80, 70, 5, 6)
    assert blit.dragged([a, b], [a, b]) is None
    assert blit.dragged([a], [(0, 0, 81, 70)]) is None              # it was made larger
    assert blit.dragged([a, b], [(5, 0, 80, 70), (105, 0, 90, 70)]) is None
    assert blit.dragged([(0, 0, 20, 20)], [(5, 0, 20, 20)]) is None
    assert blit.dragged([], [a]) is None


def test_a_window_that_has_changed_or_leaves_the_monitor_is_sent():
    have, new = bytearray(os.urandom(W * H * 4)), bytearray(W * H * 4)
    m = blit.Move(2, 1, 64, 64, 9, 5)
    for r in range(64):
        new[((5 + r) * W + 9) * 4:((5 + r) * W + 73) * 4] = have[((1 + r) * W + 2) * 4:((1 + r) * W + 66) * 4]
    assert blit.fits(m, memoryview(have), memoryview(new), W, H)
    assert not blit.fits(m, memoryview(have), memoryview(os.urandom(W * H * 4)), W, H)
    assert not blit.fits(m._replace(to_x=40), memoryview(have), memoryview(new), W, H)


@pytest.fixture(scope="module")
def helper(tmp_path_factory):
    """move_part() as the helper has it, in a library of its own."""
    if not shutil.which("cc"):
        pytest.skip("there is no C compiler here")
    if subprocess.run(["cc", "-E", "-include", "stdlib.h", "-x", "c", os.devnull], capture_output=True).returncode:
        pytest.skip("the C library's headers are not here")
    text = open(os.path.join(HELPER, "show.c"), encoding="utf-8").read()

    def function(start):
        return text[(at := text.index(start)):text.index("\n}\n", at) + 3]
    room = tmp_path_factory.mktemp("move")
    (room / "m.c").write_text("""#include <stdint.h>
#include <string.h>
struct move { int32_t x, y, w, h, to_x, to_y; uint32_t fill, leave; };
struct box { int x, y, xx, yy; };
struct show { uint32_t *back, w, h; struct box fresh; };
""" + "".join(function(f) for f in ("static void join(", "static void changed(", "static int move_part(")) + """
int go(uint32_t *back, uint32_t w, uint32_t h, const struct move *m, uint32_t *from, uint32_t *to)
{ struct show s = {back, w, h, {0, 0, 0, 0}}; int ok = move_part(&s, m); *from = (uint32_t)s.fresh.y; *to = (uint32_t)s.fresh.yy; return ok; }
""")
    subprocess.run(["cc", "-shared", "-fPIC", "-o", str(room / "m.so"), str(room / "m.c")], check=True, capture_output=True)
    lib = ctypes.CDLL(str(room / "m.so"))

    def go(picture, m):
        a, b = ctypes.c_uint32(), ctypes.c_uint32()
        return lib.go(picture, W, H, blit.packed(m), ctypes.byref(a), ctypes.byref(b)), a.value, b.value
    return go


def test_both_ends_come_to_the_same_picture(helper):
    chance = random.Random(5)
    for _ in range(300):
        w, h = chance.randint(1, W), chance.randint(1, H)
        m = blit.Move(chance.randint(0, W - w), chance.randint(0, H - h), w, h, chance.randint(0, W - w), chance.randint(0, H - h), 0xff000000, chance.randint(0, 1))
        before = os.urandom(W * H * 4)
        here, there = ctypes.create_string_buffer(before, len(before)), ctypes.create_string_buffer(before, len(before))
        blit.apply(m, ctypes.addressof(here), W * 4)
        ok, first, last = helper(there, m)
        assert ok and here.raw == there.raw, m
        # what it says has changed is all that has changed
        assert here.raw[:first * W * 4] == before[:first * W * 4] and here.raw[last * W * 4:] == before[last * W * 4:]
        # and it is right: the window is at its new place
        assert all(here.raw[((m.to_y + r) * W + m.to_x) * 4:((m.to_y + r) * W + m.to_x + w) * 4] == before[((m.y + r) * W + m.x) * 4:((m.y + r) * W + m.x + w) * 4] for r in range(h))


def test_the_helper_refuses_what_lies_outside(helper):
    picture = ctypes.create_string_buffer(W * H * 4)
    for m in (blit.Move(0, 0, W + 1, 1, 0, 0), blit.Move(-1, 0, 5, 5, 0, 0), blit.Move(0, 0, 5, 5, W - 4, 0), blit.Move(0, H - 4, 5, 5, 0, 0), blit.Move(0, 0, 0, 5, 1, 1),
              blit.Move(0, 0, 2 ** 31 - 1, 5, 2 ** 31 - 1, 0)):
        assert helper(picture, m)[0] == 0
