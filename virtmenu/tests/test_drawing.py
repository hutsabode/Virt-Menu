"""The helper draws only the part of a monitor that changed (show_mix() in helper/show.c). Whatever changes in whatever order, the result has to be the same as when all of it is drawn anew."""
import ctypes
import math
import os
import random
import re
import shutil
import subprocess

import pytest

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helper")
W, H = 60, 40


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    if not shutil.which("cc") or subprocess.run(["cc", "-E", "-include", "stdlib.h", "-x", "c", os.devnull], capture_output=True).returncode:
        pytest.skip("there is no C compiler here, or not the headers of the C library")
    text = open(os.path.join(HELPER, "show.c"), encoding="utf-8").read()
    room = tmp_path_factory.mktemp("drawing")
    (room / "d.c").write_text("""#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <emmintrin.h>
#include "show.h"
static long long clock_now, turn_at;    /* the last two are at the top of show.c, outside of the part that is taken from there */
static int32_t turn;
long long show_clock(void) { return clock_now; }
void show_lock(void) {}
void show_unlock(void) {}
""" + re.search(r"/\* Makes a larger.*?(?=/\* A window's corner)", text, re.S)[0] + """
struct show *make(const uint32_t *front, int w, int h, int ow, int oh)
{
    struct show *s = calloc(1, sizeof *s);
    s->w = (uint32_t)w; s->h = (uint32_t)h;
    s->front = malloc((size_t)w * h * 4); s->mixed = calloc((size_t)w * h, 4);
    memcpy(s->front, front, (size_t)w * h * 4);
    show_fit(s, malloc((size_t)ow * oh * 4), ow, oh);
    return s;
}
void fill(struct show *s, int x, int y, int xx, int yy, uint32_t colour)
{
    for (int r = y; r < yy; r++) for (int c = x; c < xx; c++) s->front[r * (int)s->w + c] = colour + (uint32_t)(r * 7 + c * 1001);
    join(&s->due, (struct box){x, y, xx, yy});
}
void pointer(struct show *s, int visible, int inside, int x, int y, int size, uint32_t colour, uint32_t count)
{
    s->visible = visible; s->inside = inside; s->px = x; s->py = y; s->hot_x = s->hot_y = 2; s->pw = s->ph = (uint32_t)size; s->shape_count = count;
    for (int i = 0; i < size * size; i++) s->shape[i] = colour + (uint32_t)i * 0x3000000;
}
/* A picture that was made at this time arrives at that one. Returns when it is to be drawn */
long long arrive(struct show *s, uint32_t made, long long now) { clock_now = now; hold(s, made); s->finished++; return now + show_wait(s, now); }
void seen(struct show *s) { s->finished = 0; s->show_at = 0; }
int mix(struct show *s, int *b) { struct box n = {0, 0, 0, 0}; int r = show_mix(s, &n); b[0] = n.x; b[1] = n.y; b[2] = n.xx; b[3] = n.yy; return r; }
uint32_t *front(struct show *s) { return s->front; }
uint32_t *out(struct show *s) { return s->out; }
void drop(struct show *s) { free(s->front); free(s->mixed); free(s->out); free(s); }
""")
    subprocess.run(["cc", "-O1", "-I", HELPER, "-shared", "-fPIC", "-o", str(room / "d.so"), str(room / "d.c")], check=True, capture_output=True)
    lib = ctypes.CDLL(str(room / "d.so"))
    for name in ("make", "front", "out"):
        getattr(lib, name).restype = ctypes.c_void_p
    for name in ("fill", "pointer", "mix", "front", "out", "drop"):
        getattr(lib, name).argtypes = [ctypes.c_void_p] + {"fill": [ctypes.c_int] * 4 + [ctypes.c_uint32], "pointer": [ctypes.c_int] * 5 + [ctypes.c_uint32] * 2, "mix": [ctypes.c_void_p]}.get(name, [])
    lib.arrive.restype, lib.arrive.argtypes, lib.seen.argtypes = ctypes.c_longlong, [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_longlong], [ctypes.c_void_p]
    lib.show_turns.argtypes = [ctypes.c_longlong, ctypes.c_int32]
    return lib


@pytest.mark.parametrize("ow, oh", ((W, H), (W + 10, H + 6), (90, 60), (45, 45)))       # the monitor's size: the same as the picture's, another shape, larger, smaller
def test_a_part_drawn_later_looks_as_if_all_was_drawn(lib, ow, oh):
    chance, box = random.Random(ow), (ctypes.c_int * 4)()
    s = lib.make(os.urandom(W * H * 4), W, H, ow, oh)
    on_glass, at, shape = bytearray(ow * oh * 4), [1, 0, 10, 10, 8, 0x05123456, 1], 1
    lib.pointer(s, *at)
    for step in range(400):
        what = chance.random()
        if what < 0.5:
            x, y = chance.randrange(W), chance.randrange(H)
            lib.fill(s, x, y, chance.randint(x + 1, W), chance.randint(y + 1, H), chance.getrandbits(32))
        if what > 0.3:
            shape += chance.random() < 0.2
            at = [int(chance.random() < 0.8), int(chance.random() < 0.1), chance.randint(-9, W + 9), chance.randint(-9, H + 9), 8, 0x05123456 * shape & 0xffffffff, shape]
            lib.pointer(s, *at)
        if chance.random() < 0.3:
            continue                            # two changes before the next drawing
        if lib.mix(s, box):
            x, y, xx, yy = box
            assert 0 <= x < xx <= ow and 0 <= y < yy <= oh
            now = ctypes.string_at(lib.out(s), ow * oh * 4)
            for r in range(y, yy):              # the window gets only this part
                on_glass[(r * ow + x) * 4:(r * ow + xx) * 4] = now[(r * ow + x) * 4:(r * ow + xx) * 4]
        fresh = lib.make(ctypes.string_at(lib.front(s), W * H * 4), W, H, ow, oh)
        lib.pointer(fresh, *at)
        lib.mix(fresh, box)
        assert ctypes.string_at(lib.out(fresh), ow * oh * 4) == bytes(on_glass), step
        lib.drop(fresh)
    lib.drop(s)


def test_nothing_new_means_nothing_to_draw(lib):
    s, box = lib.make(bytes(W * H * 4), W, H, W, H), (ctypes.c_int * 4)()
    lib.pointer(s, 1, 0, 10, 10, 8, 0x80ffffff, 1)
    assert lib.mix(s, box) and list(box) == [0, 0, W, H] and not lib.mix(s, box)
    lib.fill(s, 40, 30, 45, 35, 7)
    assert lib.mix(s, box) and list(box) == [40, 30, 45, 35], "the pointer is elsewhere, so it stays as it is"


def mixed(a, b, part):
    """between() in helper/show.c"""
    return sum(((a >> k & 255) * (256 - part) + (b >> k & 255) * part >> 8) << k for k in (0, 8, 16))


@pytest.mark.parametrize("w, h, ow, oh", ((61, 40, 151, 99), (60, 40, 91, 61), (64, 48, 37, 28), (1, 1, 30, 30), (2, 3, 41, 61), (33, 2, 34, 3), (50, 30, 7, 5)))
def test_another_size_has_the_right_pixels(lib, w, h, ow, oh):
    """Several pixels are calculated at once, and rows are used again. Here each one is calculated by itself, in the plainest way."""
    raw, box = os.urandom(w * h * 4), (ctypes.c_int * 4)()
    pixels = [int.from_bytes(raw[i:i + 4], "little") for i in range(0, len(raw), 4)]
    s = lib.make(raw, w, h, ow, oh)
    lib.pointer(s, 0, 0, 0, 0, 8, 0, 1)
    assert lib.mix(s, box)
    out = ctypes.string_at(lib.out(s), ow * oh * 4)
    vw, vh = (ow, ow * h // w) if ow * h // w <= oh else (oh * w // h, oh)
    vw, vh = max(vw, 1), max(vh, 1)
    left, top, sx, sy = (ow - vw) // 2, (oh - vh) // 2, (w << 16) // vw, (h << 16) // vh
    for y in range(vh):
        fy = max(y * sy + sy // 2 - 32768, 0)
        r, below = fy >> 16, min((fy >> 16) + 1, h - 1)
        for x in range(vw):
            fx = max(x * sx + sx // 2 - 32768, 0)
            c, beside, part = fx >> 16, min((fx >> 16) + 1, w - 1), fx >> 8 & 255
            want = mixed(mixed(pixels[r * w + c], pixels[r * w + beside], part), mixed(pixels[below * w + c], pixels[below * w + beside], part), fy >> 8 & 255)
            at = ((top + y) * ow + left + x) * 4
            assert int.from_bytes(out[at:at + 4], "little") == want, (x, y)
    lib.drop(s)


def times(lib, gap, ways, start=5_000_000_000, clock=0):
    """When the pictures of a film are drawn that are made every gap microseconds and take so long to get here."""
    s, out = lib.make((ctypes.c_uint32 * (W * H))(), W, H, W, H), []
    for k, way in enumerate(ways):
        made = start + k * gap
        out.append((lib.arrive(s, (made + clock) & 0xffffffff or 1, made + way), made))
        lib.seen(s)
    lib.drop(s)
    return out


@pytest.mark.parametrize("clock", (0, 123_456_789, -4_999_000_000))      # the other side's clock. With the last one it goes round during the film
def test_a_film_is_drawn_as_evenly_as_it_was_made(lib, clock):
    rng = random.Random(3)
    ways = [rng.randrange(4000, 19000) for _ in range(300)]
    late = [at - made for at, made in times(lib, 41667, ways, clock=clock)][60:]
    assert max(late) - min(late) < 2500 and max(late) < 21000      # and no later than the slowest one arrives, or little more
    alone = ways[60:]
    assert max(alone) - min(alone) > 14000


def test_a_picture_is_never_held_back_for_long(lib):
    rng = random.Random(4)
    for gap, most in ((41667, 25000), (16667, 10500)):       # a fast film leaves less time, or the next picture would take the place of this one
        ways = [rng.randrange(1000, 90000) for _ in range(300)]
        assert all(0 <= at - made - way <= most for (at, made), way in zip(times(lib, gap, ways), ways))


def test_a_newer_picture_takes_the_time_of_the_one_that_waits(lib):
    s = lib.make((ctypes.c_uint32 * (W * H))(), W, H, W, H)
    for k in range(20):
        lib.arrive(s, 1 + k * 41667, 10_000_000 + k * 41667 + (15000 if k % 2 else 0))
        lib.seen(s)
    first = lib.arrive(s, 1 + 20 * 41667, 10_000_000 + 20 * 41667)
    assert first > 10_000_000 + 20 * 41667 + 10000
    assert lib.arrive(s, 1 + 20 * 41667 + 5000, first - 3000) == first
    assert lib.arrive(s, 0, first - 1000) == first - 1000      # one without a time is drawn at once, and so is what waited
    lib.drop(s)


def test_a_film_in_bursts_loses_hardly_a_picture_to_waiting(lib):
    """GNOME gave seven pictures in a row and then nothing for 150 ms, four times a second. Each one that waited lost its place to the next one."""
    s, lost, now = lib.make((ctypes.c_uint32 * (W * H))(), W, H, W, H), 0, 10_000_000
    lib.show_turns(now, 16667)
    waits = None
    for burst in range(60):
        for k in range(6):
            now = 10_000_000 + burst * 250_000 + k * 16667
            if waits is not None:
                if waits > now:
                    lost += burst > 10
                else:
                    lib.seen(s)
            waits = lib.arrive(s, now & 0xffffffff, now + 3000 + (k * 5000) % 9000)
    lib.show_turns(0, 0)
    lib.drop(s)
    assert lost < 60, lost                      # of 294


def turns_of(lib, here, there, second, seconds=90, jitter=9000, seed=5):
    """A film with this many pictures a second, on a desktop with `there` turns a second. For how many turns of a monitor with `here` turns each picture stays, after the first ten seconds."""
    rng, s = random.Random(seed), lib.make((ctypes.c_uint32 * (W * H))(), W, H, W, H)
    turn, lib_turn, on, start = 1e6 / here, int(1e6 / here), [], 7_000_000
    for k in range(second * seconds):
        made = start + int(math.ceil(k * there / second - 1e-6) / there * 1e6)          # the desktop draws only at its own turns
        come = made + 4000 + rng.randrange(jitter)
        lib.show_turns(3_000 + int(((come - 3_000) // turn) * turn), lib_turn)
        at = lib.arrive(s, made & 0xffffffff, come) + rng.randrange(300)            # a timer is never exact
        lib.seen(s)
        on.append(int((at - 3_000) // turn))
    lib.show_turns(0, 0)
    lib.drop(s)
    return [b - a for a, b in zip(on, on[1:])][10 * second:]


@pytest.mark.parametrize("here, there", ((60, 60), (59.94, 60), (60, 119.88), (59.94, 144)))
def test_each_picture_of_a_film_stays_for_two_or_three_turns_in_a_row(lib, here, there):
    stays = turns_of(lib, here, there, 24)
    wrong = sum(1 for a, b in zip(stays, stays[1:]) if {a, b} != {2, 3})
    assert wrong / (len(stays) / 24) < 0.5, wrong          # in each second. The two clocks can't be equally fast, so some are left


def test_a_fast_film_is_not_shifted(lib):
    lib.show_turns(0, 16667)
    late = [at - made for at, made in times(lib, 16667, [5000] * 100)]
    lib.show_turns(0, 0)
    assert max(late) <= 5100
