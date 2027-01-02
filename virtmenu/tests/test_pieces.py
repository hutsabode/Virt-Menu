"""Films on a VM's monitor: only the part that changes is sent, in the colours of films, and exactly once it rests. See virtmenu/pieces.py. The helper's own code takes the pieces here, because
only then it is sure that both ends agree on what the VM has."""
import ctypes
import os
import re
import shutil
import subprocess
from types import SimpleNamespace

import numpy as np
import pytest

from virtmenu import flow, jpeg, pieces, rfx

HELPER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "helper")
W, H = 801, 603                                 # odd on purpose
LZ4 = ctypes.CDLL("liblz4.so.1")
WINDOW = (101, 51, 600, 500)


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    """piece() as the helper has it, with a pipe of plain memory in place of the network."""
    if not shutil.which("cc"):
        pytest.skip("there is no C compiler here")
    if subprocess.run(["cc", "-E", "-include", "stdlib.h", "-x", "c", os.devnull], capture_output=True).returncode:
        pytest.skip("the C library's headers are not here")
    text = open(os.path.join(HELPER, "show.c"), encoding="utf-8").read()
    kinds = re.search(r"enum \{ SHOW_TAKE.*?\};", open(os.path.join(HELPER, "show.h"), encoding="utf-8").read(), re.S)[0]

    def function(start):
        at = text.index(start)
        return text[at:text.index("\n}\n", at) + 3]
    room = tmp_path_factory.mktemp("pieces")
    (room / "p.c").write_text("""#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <emmintrin.h>
typedef int sock;
struct head { uint32_t kind, a, b, size; };
struct box { int x, y, xx, yy; };
struct show { uint32_t *back, w, h; struct box fresh; };
static const char *line; static size_t left;
static int get(sock s, void *to, size_t n) { (void)s; if (n > left) return 0; memcpy(to, line, n); line += n; left -= n; return 1; }
int jpeg_undo(const uint8_t *in, size_t size, uint32_t *to, size_t line, int w, int h);
int rfx_undo(const uint8_t *in, size_t size, uint32_t *to, size_t line, int w, int h);
void show_together(void (*job)(void *), void *each, size_t size, int n) { for (int i = 0; i < n; i++) job((char *)each + (size_t)i * size); }
""" + kinds + "\n" + re.search(r"#define STRIPES \d+", open(os.path.join(HELPER, "show.h"), encoding="utf-8").read())[0] + "\n" + "".join(function(f) for f in ("static int unpack(", "static void join(", "static void changed(", "static void film_row(")) + text[text.index("/* One strip of a JPEG"):text.index("/* RECT, RECT_PACKED, FILM")] + function("static int piece(") + """
int go(uint32_t *back, uint32_t w, uint32_t h, uint32_t kind, uint32_t a, uint32_t b, const char *data, uint32_t size)
{ struct show s = {back, w, h, {0, 0, 0, 0}}; struct head m = {kind, a, b, size}; line = data; left = size; return piece(0, &s, kind, &m) && !left; }
""")
    build = ["cc", "-O1", "-shared", "-fPIC", "-o", str(room / "p.so"), "-I", HELPER, str(room / "p.c"), os.path.join(HELPER, "jpeg.c"), os.path.join(HELPER, "rfx.c")]
    if subprocess.run([*build, "-fsanitize=undefined", "-fno-sanitize-recover"], capture_output=True).returncode:       # not every compiler comes with that
        subprocess.run(build, check=True, capture_output=True)
    return ctypes.CDLL(str(room / "p.so"))


class Vm:
    """What the VM has, and a Pieces that sends to it."""

    def __init__(self, lib, w=W, h=H, slow=True, small=""):
        self.lib, self.w, self.h, self.kinds = lib, w, h, []
        self.has, self.have = np.zeros((h, w), np.uint32), np.full((h, w), pieces.NEVER, np.uint32)
        self.pieces = pieces.Pieces(w, h, self.say, self.pack, lambda: slow, lambda: small)

    def say(self, kind, a, b, data):
        self.kinds.append(kind)
        raw = bytes(data)
        assert self.lib.go(self.has.ctypes.data_as(ctypes.c_void_p), self.w, self.h, kind, a, b, raw, len(raw)) == 1

    def pack(self, at, size, trial=False):
        room = (ctypes.c_char * (size * 3 // 4))()
        n = LZ4.LZ4_compress_default(ctypes.c_void_p(at), room, size, size * 3 // 4)
        return memoryview(room).cast("B")[:n] if n > 0 else None

    def show(self, picture, now, parts=(WINDOW,)):
        self.kinds = []
        return self.pieces.send(picture, self.have, parts, now)


def film(k, w=W, h=H, window=WINDOW):
    """A picture with something like a film in one window: soft colours that move, and a little noise that can't be packed."""
    x, y, pw, ph = window
    out, at = np.full((h, w), 0xff000000, np.uint32), np.arange(pw)[None, :] + np.arange(ph)[:, None] * 2 + k * 9
    noise = np.random.default_rng(k).integers(0, 4, (ph, pw, 3))
    rgb = [(120 + 90 * np.sin(at / d) + noise[:, :, i]).astype(np.uint32) for i, d in enumerate((97, 61, 151))]
    out[y:y + ph, x:x + pw] = 0xff000000 | rgb[0] << 16 | rgb[1] << 8 | rgb[2]
    return out


def apart(a, b):
    """The largest difference of a colour between two pictures."""
    return max(int(np.abs((a >> s & 255).astype(int) - (b >> s & 255).astype(int)).max()) for s in (0, 8, 16))


needs_yuv = pytest.mark.skipif(pieces.to_film is None, reason="libyuv isn't here")


@needs_yuv
@pytest.mark.parametrize("window", (WINDOW, (0, 0, W, H), (100, 50, 601, 553)))
def test_a_film_goes_in_its_own_colours_and_exactly_when_it_rests(lib, window):
    vm, now = Vm(lib), 100.0
    for k in range(8):
        now += 1 / 24
        picture = film(k, window=window)
        vm.show(picture, now, [window])
        x, y, w, h = window
        there, wanted = vm.has[y:y + h, x:x + w], picture[y:y + h, x:x + w]
        if k <= pieces.STEADY - 1:
            assert (there == wanted).all() and pieces.FILM not in vm.kinds
        else:
            assert vm.kinds == [pieces.FILM] and vm.pieces.as_film and apart(there, wanted) < 12
            assert vm.pieces.sent < 0.4 * vm.pieces.whole
    assert not vm.pieces.settle(vm.have, now + 0.1)
    assert vm.pieces.settle(vm.have, now + 0.3)
    vm.show(picture, now + 0.3, [window])
    assert pieces.FILM not in vm.kinds and (vm.has[y:y + h, x:x + w] == picture[y:y + h, x:x + w]).all()
    assert not vm.pieces.settle(vm.have, now + 9) and vm.show(picture, now + 9, [window]) == 0


def test_only_the_columns_of_the_window_go(lib):
    vm = Vm(lib, slow=False)
    vm.show(film(0), 1)
    vm.show(film(1), 9)
    assert vm.pieces.whole == WINDOW[2] * WINDOW[3] * 4


@needs_yuv
def test_what_rests_beside_a_film_becomes_sharp_while_it_goes_on(lib):
    vm, now, still = Vm(lib), 5.0, slice(400, 551)
    for k in range(24):
        now += 1 / 24
        picture = film(k)
        if k > 8:
            picture[still] = film(8)[still]
        if vm.pieces.settle(vm.have, now):
            settled = k
        vm.show(picture, now)
    x, _y, w, _h = WINDOW
    assert 8 < settled < 16 and pieces.FILM in vm.kinds
    assert (vm.has[still, x:x + w] == picture[still, x:x + w]).all()


def test_text_is_never_taken_for_a_film(lib):
    vm, now, line = Vm(lib), 5.0, np.where(np.arange(W) % 23 < 9, 0xff101010, 0xfff0f0f0).astype(np.uint32)
    for k in range(20):
        now += 1 / 60
        picture = np.tile(line, (H, 1))
        picture[(np.arange(H) + 3 * k) % 17 < 6] = 0xfff0f0f0
        vm.show(picture, now)
        assert pieces.FILM not in vm.kinds
    if vm.kinds:
        x, y, w, h = WINDOW
        assert (vm.has[y:y + h, x:x + w] == picture[y:y + h, x:x + w]).all()


def test_every_picture_arrives_whatever_the_windows_do(lib):
    chance, now = np.random.default_rng(3), 1.0
    vm = Vm(lib)
    for k in range(120):
        now += float(chance.choice([0.02, 0.05, 0.5]))
        parts = [(int(chance.integers(0, 500)), int(chance.integers(0, 400)), int(chance.integers(1, 301)), int(chance.integers(1, 203))) for _ in range(chance.integers(0, 4))]
        picture = np.full((H, W), 0xff000000, np.uint32)
        for n, (x, y, w, h) in enumerate(parts):
            picture[y:y + h, x:x + w] = film(k % 5 + n, window=(x, y, w, h))[y:y + h, x:x + w]
        vm.pieces.settle(vm.have, now)
        vm.show(picture, now, parts)
        now += 1                                # and then it rests
        vm.pieces.settle(vm.have, now)
        vm.show(picture, now, parts)
        for x, y, w, h in parts:
            assert (vm.has[y:y + h, x:x + w] == picture[y:y + h, x:x + w]).all()


def test_the_helper_refuses_what_makes_no_sense(lib):
    back, data = np.zeros((H, W), np.uint32), bytes(W * H * 4 + 16)

    def go(kind, x, y, w, h, size):
        return lib.go(back.ctypes.data_as(ctypes.c_void_p), W, H, kind, x | y << 16, w | h << 16, data, size)
    assert go(pieces.RECT, 0, 0, 10, 10, 400) == 1
    assert go(pieces.FILM, W - 3, H - 3, 3, 3, 9 + 8) == 1
    for bad in ((pieces.RECT, W - 9, 0, 10, 10, 400), (pieces.RECT, 0, H - 9, 10, 10, 400), (pieces.RECT, 0, 0, 0, 10, 0), (pieces.RECT, 0, 0, 10, 10, 396), (pieces.FILM, 0, 0, 10, 10, 151),
                (pieces.FILM, 0, 0, 65535, 65535, 10), (pieces.RECT_PACKED, 0, 0, 10, 10, 400), (pieces.RECT_PACKED, 0, 0, 10, 10, 0), (pieces.RECT_PACKED, 0, 0, 10, 10, 8)):
        assert go(*bad) == 0, bad


def test_the_graphics_card_draws_only_when_chosen_and_possible():
    from virtmenu import lend
    loan = lend.Loan.__new__(lend.Loan)
    loan.guest = SimpleNamespace(can=lend.CAN_CARD, lender=SimpleNamespace(by_card=lambda: True))
    assert loan._by_card() == 1 << 31
    loan.guest.can = 0                          # an older helper, or Linux
    assert loan._by_card() == 0
    loan.guest.can, loan.guest.lender.by_card = lend.CAN_CARD, lambda: False
    assert loan._by_card() == 0
    loan.times, loan.sent_at, loan.pictures = lend.Times("x"), [], 0
    loan.shown(lend.BY_CARD | 1, 500)           # the mark is no part of the number
    assert loan.times.by_card and "graphics card" in loan.times.text() and loan.flying == 0


def test_the_report_tells_what_was_lost(monkeypatch):
    f, now = flow.Flow(), [50.0]
    monkeypatch.setattr(flow.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(flow.Waits, "now", classmethod(lambda _c: "the VMs 3.0/1.50"))
    f._new()
    f.began = 50.0
    for k in range(121):
        now[0] = 50 + k / 24
        f.made(k)
        if k % 3 == 0 and k < 120:
            f.sent(1_000_000, True)
            f.shown(0.05)
    line = f.text().splitlines()[-1].split()
    assert [round(float(x)) for x in line[1:7]] == [24, 8, 8, 16, 8, 50] and line[8] == "film" and "the VMs 3.0/1.50" in f.text()


def test_the_report_is_made_beside_the_pictures(monkeypatch):
    seen = [{w: (1.0, 0.5, 3) for w in flow.WATCHED}, {w: (6.0, 3.0, 3) for w in flow.WATCHED}]
    monkeypatch.setattr(flow, "waited", lambda: seen.pop(0))
    monkeypatch.setattr(flow.Waits, "at", flow.time.monotonic() - 5)
    monkeypatch.setattr(flow.Waits, "last", {})
    flow.Waits.turn.acquire()
    flow.Waits._look()
    flow.Waits.at -= 5
    flow.Waits.turn.acquire()
    flow.Waits._look()
    assert flow.Waits.text == "virtual-virtman 1.0/0.50, the VMs 1.0/0.50, the desktop 1.0/0.50" and not flow.Waits.turn.locked()


def test_waiting_for_a_processor_can_be_read():
    found = flow.waited()
    assert not found or flow.WATCHED[0] in found and all(ran >= 0 and wait >= 0 and n for ran, wait, n in found.values())


needs_turbo = pytest.mark.skipif(jpeg.turbo is None, reason="libjpeg-turbo isn't here")


needs_freerdp = pytest.mark.skipif(not rfx.there, reason="FreeRDP's library isn't here")
FORMS = pytest.param("jpeg", pieces.JPEG, marks=needs_turbo), pytest.param("rfx", pieces.RFX, marks=needs_freerdp)


@pytest.mark.parametrize("form, kind", FORMS)
@pytest.mark.parametrize("window", (WINDOW, (0, 0, W, H), (100, 50, 601, 553), (7, 3, 700, 131)))
def test_a_film_goes_in_a_small_form_and_exactly_when_it_rests(lib, window, form, kind):
    vm, now = Vm(lib, small=form), 100.0
    x, y, w, h = window
    for k in range(8):
        now += 1 / 24
        picture = film(k, window=window)
        vm.show(picture, now, [window])
        there, wanted = vm.has[y:y + h, x:x + w], picture[y:y + h, x:x + w]
        if k > pieces.STEADY - 1:
            assert vm.kinds == [kind] and vm.pieces.as_film and apart(there, wanted) < 40
            assert np.mean([np.abs((there >> s & 255).astype(int) - (wanted >> s & 255).astype(int)).mean() for s in (0, 8, 16)]) < 4      # not another order of the colours, for example
            assert vm.pieces.sent < 0.2 * vm.pieces.whole
    outside = np.ones((H, W), bool)
    outside[y:y + h, x:x + w] = False
    assert not vm.has[outside].any()
    assert vm.pieces.settle(vm.have, now + 0.5)
    vm.show(picture, now + 0.5, [window])
    assert kind not in vm.kinds and (vm.has[~outside] == picture[~outside]).all()


@needs_turbo
def test_the_helper_refuses_broken_jpeg(lib):
    """The data comes from outside of the VM. Whatever is in it, nothing beside the part may be written, and the helper must not end."""
    picture, has = film(0, window=(0, 0, W, H)), np.zeros((H, W), np.uint32)
    good = jpeg.Maker().make(picture.ctypes.data, W * 4, 400, 300)

    def go(data, w=400, h=300):
        return lib.go(has.ctypes.data_as(ctypes.c_void_p), W, H, pieces.JPEG, 10 | 20 << 16, w | h << 16, data, len(data))
    assert go(good) == 1
    assert not go(good, 401) and not go(good, 400, 299) and not go(good[:-1]) and not go(good + b"x") and not go(good[:3]) and not go(b"\0" * 40) and not go(b"\xff" * 40)
    chance = np.random.default_rng(3)
    for _ in range(300):                        # some of these are still pictures, only wrong ones
        bad = bytearray(good)
        for at in chance.integers(0, len(bad), 5):
            bad[at] = int(chance.integers(0, 256))
        go(bytes(bad))
    has[20:320, 10:410] = 0
    assert not has.any()


@needs_freerdp
def test_the_helper_refuses_broken_remotefx(lib):
    picture, has = film(0, window=(0, 0, W, H)), np.zeros((H, W), np.uint32)
    good = rfx.Maker().make(picture.ctypes.data, W * 4, 400, 300)

    def go(data, w=400, h=300):
        return lib.go(has.ctypes.data_as(ctypes.c_void_p), W, H, pieces.RFX, 10 | 20 << 16, w | h << 16, data, len(data))
    assert go(good) == 1
    assert not go(good, 200, 300) and not go(good[:-1]) and not go(good + b"x") and not go(good[:3]) and not go(b"\0" * 40) and not go(b"\xff" * 40)
    chance = np.random.default_rng(5)
    for k in range(400):                        # half of them in the numbers at the front, which say where everything is
        bad = bytearray(good)
        for at in chance.integers(0, 200 if k % 2 else len(bad), 5):
            bad[at] = int(chance.integers(0, 256))
        go(bytes(bad))
    has[20:320, 10:410] = 0
    assert not has.any()


def test_the_ways():
    from virtmenu import lend
    way, loan = [""], lend.Loan.__new__(lend.Loan)
    loan.guest = SimpleNamespace(can=lend.CAN_JPEG | lend.CAN_RFX, lender=SimpleNamespace(way=lambda: way[0]))
    seen = {}
    for name in ("", "mesh", "rdp", "vnc"):
        for speed in (0.01, 0.05):
            way[0], loan.exact_times = name, [speed] * 5
            seen[name, speed] = loan._small(), loan._slow()
    assert seen == {("", 0.01): ("", False), ("", 0.05): ("jpeg", True), ("mesh", 0.01): ("jpeg", False), ("mesh", 0.05): ("jpeg", True),
                    ("rdp", 0.01): ("rfx", False), ("rdp", 0.05): ("rfx", True), ("vnc", 0.01): ("", False), ("vnc", 0.05): ("", False)}
    loan.guest.can = 0
    for way[0] in ("", "mesh", "rdp"):
        assert loan._small() == "", "an older helper would end the connection"


def test_what_is_said_below_the_list():
    def said(way, helpers=(), here=True, rdp=True):
        return jpeg.way_note(way, helpers, here, rdp)
    assert "older helper" in said("mesh", [1, 0]) and "older helper" not in said("mesh", [128]) and said("") == ""
    assert "libturbojpeg0" in said("", here=False) and "libturbojpeg0" not in said("rdp", here=False) and "libturbojpeg0" not in said("vnc", here=False)
    assert "FreeRDP" in said("rdp", rdp=False) and "without a sign-in" in said("rdp")


def test_only_a_film_gets_a_time_for_an_even_show():
    lend = pytest.importorskip("virtmenu.lend", exc_type=ImportError)
    loan = lend.Loan.__new__(lend.Loan)
    loan.guest, loan.source = SimpleNamespace(can=lend.CAN_HOLD), SimpleNamespace(made_at=2.5)
    loan.pieces = SimpleNamespace(steady=pieces.EVEN)
    assert loan._stamp(9.0, False) == 2_500_000 and loan.held_back
    assert loan._stamp(9.0, True) == 0 and not loan.held_back          # a window that is dragged must not come late
    loan.pieces.steady -= 1
    assert loan._stamp(9.0, False) == 0
    loan.pieces.steady, loan.guest.can = 99, 0                          # an older helper
    assert loan._stamp(9.0, False) == 0
    loan.guest.can, loan.source = lend.CAN_HOLD, SimpleNamespace(made_at=2 ** 32 / 1e6)
    assert loan._stamp(9.0, False) == 1                                 # 0 would mean "no time"


def test_the_report_tells_how_uneven_a_film_was():
    f = flow.Flow()
    for k in range(1, 41):
        f.appeared(k / 24)
    assert f.uneven() < 0.1
    f._new()
    for k in range(41, 81):
        f.appeared(k / 24 + (0.01 if k % 2 else 0))
    assert 15 < f.uneven() < 25


def test_the_report_tells_how_long_each_picture_was_seen(monkeypatch):
    f, now = flow.Flow(), [50.0]
    monkeypatch.setattr(flow.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(flow.Waits, "now", classmethod(lambda _c: ""))
    f.began, f.number = 50.0, 0
    for k in range(1, 122):
        now[0] = 50 + k / 24
        f.held(2 if k == 50 else 1, 9000 if k % 40 == 0 else 100, 3 if k % 2 else 2)
        f.made(k)
    assert "of 120 timed ones 3 late, 1 replaced by the next" in f.text() and "32323232" in f.text()
