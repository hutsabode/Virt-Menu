"""All monitors of a VM's card at once: where they go in the window, how the memory is shared out, and which connection is which."""
import os
import shutil
import socket
import struct
import subprocess
import time

import pytest

from virtmenu import link
from virtmenu.arrange import MAIN_SCREEN, arrange, fit, nearest, numbered, picked
from virtmenu.look import lists_width
from virtmenu.picture_memory import FRAMES, GUEST, MAGIC, SPLIT, Memory

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_one_monitor_fills_the_window():
    assert arrange([(1920, 1080, None)]) == ([(0, 0, 1920, 1080)], (1920, 1080))
    assert arrange([(1920, 1080, (500, 500, 5000, 5000))]) == ([(0, 0, 1920, 1080)], (1920, 1080))
    assert arrange([]) == ([], (0, 0))


def test_side_by_side_until_their_places_are_known():
    places, whole = arrange([(1920, 1080, None), (2560, 1440, (0, 0, 4480, 1440))])
    assert places == [(0, 0, 1920, 1080), (1920, 0, 2560, 1440)] and whole == (4480, 1440)


def test_as_they_stand_on_the_desktop():
    # the second one is on the left, the third one below
    places, whole = arrange([(1920, 1080, (1280, 0, 3200, 2160)), (1280, 1024, (0, 0, 3200, 2160)), (1920, 1080, (1280, 1080, 3200, 2160))])
    assert [tuple(map(round, p)) for p in places] == [(1280, 0, 1920, 1080), (0, 0, 1280, 1024), (1280, 1080, 1920, 1080)]
    assert tuple(map(round, whole)) == (3200, 2160)


def test_a_monitor_with_larger_text_takes_the_room_that_it_has_on_the_desktop():
    # 3840 x 2160 at twice the size, beside 1920 x 1080: each measures the desktop in its own pixels
    places, whole = arrange([(1920, 1080, (0, 0, 3840, 1080)), (3840, 2160, (3840, 0, 7680, 2160))])
    assert places == [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)] and whole == (3840, 1080)


def test_the_same_picture_twice_is_shown_side_by_side():
    places, _whole = arrange([(1920, 1080, (0, 0, 1920, 1080))] * 2)
    assert places == [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]


def test_the_pointer_goes_to_the_monitor_under_it_or_the_closest():
    places = [(0, 0, 100, 100), (100, 0, 200, 150)]
    assert [nearest(places, *p) for p in ((50, 50), (150, 50), (20, 140), (90, 149), (400, 20))] == [0, 1, 0, 1, 1]


def memory(tmp_path, size=64 << 20):
    path = tmp_path / "memory"
    with open(path, "wb") as f:
        f.truncate(size)
    return str(path), Memory(str(path))


@pytest.mark.skipif(not shutil.which("cc"), reason="no compiler")
@pytest.mark.parametrize("mib, sizes, pictures", [
    (128, [(1920, 1080)] * 3, [3, 3, 3]),
    (128, [(2560, 1440)] * 3, [3, 3, 3]),
    (64, [(1920, 1080)] * 3, [2, 2, 2]),
    (64, [(1920, 1080), (3840, 2160)], [2, 0]),             # the first one always has its picture, the other one says what is missing
    (64, [(1920, 1080), (3840, 2160), (1280, 1024)], [2, 0, 2]),
    (256, [(3840, 2160)] * 3, [2, 2, 2]),
    (32, [], [])])
def test_the_helper_shares_the_memory_out_and_the_window_reads_it(tmp_path, mib, sizes, pictures):
    path, m = memory(tmp_path, mib << 20)
    src = tmp_path / "t.c"
    numbers = ",".join(f"{{{w},{h}}}" for w, h in sizes) or "{0,0}"
    src.write_text(f'#include "helper.h"\n#include <fcntl.h>\n#include <sys/mman.h>\nint main(int n, char **v) {{ (void)n; int f = open(v[1], O_RDWR);'
                   f'void *m = mmap(0, {mib}ul << 20, 3, MAP_SHARED, f, 0); static const uint32_t s[][2] = {{{numbers}}};'
                   f'split_memory(m, {mib}ul << 20, s, {len(sizes)}); return 0; }}')
    subprocess.run(["cc", "-I", f"{HERE}/helper", str(src), f"{HERE}/helper/split.c", "-o", str(tmp_path / "t")], check=True)
    subprocess.run([str(tmp_path / "t"), path], check=True)
    seq, parts = m.split()
    assert seq == 2 and len(parts) == len(sizes)
    assert [min((long - FRAMES) // Memory.slot(w, h), 3) for (_at, long), (w, h) in zip(parts, sizes)] == pictures
    assert all(Memory(path, part=p).size == p[1] for p in parts)


def test_a_vm_cannot_send_the_window_outside_the_memory(tmp_path):
    _path, m = memory(tmp_path)
    pages = m.size // 4096

    def told(seq, *parts):
        struct.pack_into(f"<{2 + 2 * len(parts)}I", m.map, SPLIT, seq, len(parts), *(n for p in parts for n in p))
        return m.split()
    assert told(2, (0, 1000), (1000, 1000)) == (2, [(0, 4096000), (4096000, 4096000)])
    assert told(3, (0, 1000), (1000, 1000)) is None                     # being written
    for bad in (((0, pages + 1),), ((0, 1000), (999, 1000)), ((0, 1000), (1000, pages)), ((0, 1000), (1000, 4)), ((0, 1000), (4000000000, 1000))):
        assert told(4, *bad) == (4, [])


def test_a_place_that_makes_no_sense_is_not_used(tmp_path):
    _path, m = memory(tmp_path)
    m.map[:8] = MAGIC
    struct.pack_into("<2I", m.map, GUEST + 8, 1920, 1080)
    for told, want in (((0, 0, 0, 0), None), ((1920, 0, 3840, 1080), (1920, 0, 3840, 1080)), ((1930, 0, 3840, 1080), None)):
        struct.pack_into("<4H", m.map, GUEST + 48, *told)
        assert m.place() == want


def wait(what, seconds=5):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.01)
    return what()


def test_each_monitor_has_its_own_connection(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        monkeypatch.setattr(link, "PORT", s.getsockname()[1])
    m = link.LinkMemory(0, "127.0.0.1")

    def dial(hello, w):
        s = wait(lambda: _try(lambda: socket.create_connection(("127.0.0.1", link.PORT))))
        s.sendall(hello)
        state = struct.pack("<10I", 1, 7, w, 100, 0, 0, 0, 1, 0, 9) + struct.pack("<2I4H2I", 2, 1, 5, 0, w + 5, 100, 1, 0) + bytes(4 + 128)
        try:
            s.sendall(struct.pack("<4I", link.STATE, 0, 0, 192) + state)
        except OSError:
            pass
        return s
    lines = [dial(b"VMLINK1\0", 300)]
    assert wait(lambda: m.state() and m.state()[1] == 300)
    unasked = dial(b"VMHEAD1\0", 400)
    assert wait(lambda: _closed(unasked)) and not m.heads
    m.want_all(True)
    lines.append(dial(b"VMHEAD1\0", 400))
    assert wait(lambda: 1 in m.heads and m.heads[1].state() and m.heads[1].state()[1] == 400)
    assert m.heads[1].place() == (5, 0, 405, 100) and m.heads[1].can_all() and m.state()[1] == 300
    lines.append(dial(b"VMHEAD1\0", 500))                               # the helper started again
    assert wait(lambda: m.heads[1].state()[1] == 500)
    head = m.heads[1]
    m.want_all(False)
    assert wait(lambda: head.sock is None) and not m.heads and m.sock
    m.close()
    for s in [*lines, unasked]:
        s.close()


def _try(fn):
    try:
        return fn()
    except OSError:
        return None


def _closed(s):
    s.settimeout(0.05)
    try:
        return s.recv(1) == b""
    except TimeoutError:
        return False
    except OSError:
        return True


def test_which_monitor_is_the_main_one(tmp_path):
    path = tmp_path / "memory"
    path.write_bytes(bytes(1 << 20))
    m = Memory(str(path))
    assert m.main() == 0 and not m.can_main()
    struct.pack_into("<2I", m.map, GUEST + 40, 2, 0)
    struct.pack_into("<2I", m.map, GUEST + 56, 3, 2)
    assert m.main() == 2 and m.can_main() and m.can_all()
    struct.pack_into("<I", m.map, GUEST + 60, 9)     # a VM can write anything
    assert m.main() == 0


def test_the_main_monitor_is_screen_1():
    assert numbered(3, 3) == [2, 0, 1] and numbered(3, 1) == [0, 1, 2]
    assert numbered(2, 0) == [0, 1] and numbered(1, 5) == [0]       # not known, or gone


def test_a_vm_opens_on_its_main_screen_and_all_must_be_picked():
    assert picked(MAIN_SCREEN, 3, 3) == 2 and picked(MAIN_SCREEN, 3, 1) == 0
    assert picked(MAIN_SCREEN, 0, 0) == 0 and picked(MAIN_SCREEN, 2, 0) == 0        # nothing known yet, or an older helper
    assert picked(None, 3, 3) is None and picked(1, 3, 3) == 1
    assert picked(2, 2, 2) == 1                                                     # that monitor is gone: the main one, not all


def test_the_picture_always_keeps_its_proportions():
    two, whole = [(0, 0, 100, 100), (100, 0, 100, 50)], (200, 100)
    assert fit(two, whole, (400, 400)) == [(0, 100, 200, 200), (200, 100, 200, 100)]     # in the middle, in proportion
    assert fit(two, whole, (400, 400), middle=False)[0] == (0, 0, 200, 200)                     # in the window: right below the buttons
    assert fit(two, whole, (900, 100)) == [(350, 0, 100, 100), (450, 0, 100, 50)]               # limited by the height


def test_only_the_vms_screen_grows_with_the_window():
    assert [lists_width(630, 300, total, 480) for total in (1250, 1500, 2500, 3800)] == [630] * 4
    assert lists_width(630, 300, 1000, 480) == 520                      # a small window: the page has its least width, the lists the rest
    assert lists_width(1100, 500, 1500, 480) == 900                     # very large text: the page keeps two fifths
    assert lists_width(630, 300, 700, 480) == 300                       # below that nothing gets narrower


def test_a_screen_on_the_card_comes_before_the_simulated_one():
    # Windows calls the simulated screen, the last one here, its main one
    assert numbered(3, 3, {2}) == [0, 1, 2] and picked(MAIN_SCREEN, 3, 3, {2}) == 0
    assert numbered(3, 2, {2}) == [1, 0, 2]                                         # of the real ones, the main one is first
    assert numbered(2, 2, {0, 1}) == [1, 0] and numbered(1, 1, {0}) == [0]          # a VM without a card has only simulated ones
    assert picked(2, 3, 3, {2}) == 2                                                # who picks it gets it


@pytest.mark.parametrize("both, can, sent", [(False, True, [(6, 0, 1), (9, 1)]), (True, True, [(6, 0, 1), (9, 0)]), (False, False, [(6, 0, 1)])])
def test_the_helper_is_told_which_screens_the_desktop_shall_use(both, can, sent):
    """An old helper is not sent what it does not know, and a VM that keeps both screens is left as it is."""
    pytest.importorskip("gi")
    from types import SimpleNamespace

    from virtmenu.picture import PicturePane
    got = []
    memory = SimpleNamespace(send=lambda *a: got.append(a), can_only=lambda: can)
    pane = SimpleNamespace(memory=memory, alone=0, both=lambda: both, covered=lambda copied=True: False, repeat=lambda: False, simulated=frozenset({1}), fake_since=10.0)
    PicturePane.ask(pane, 5.0)
    assert got == sent
    assert PicturePane.tidying(pane, 20.0) == (can and not both) and not PicturePane.tidying(pane, 60.0)       # it gets some time, then a line says so
    PicturePane.use_virtual(pane, True)
    PicturePane.use_virtual(pane, False)
    assert got[-2:] == [(9, 2), (9, 3)] and pane.fake_since is None
    if can and not both:
        pane.repeat = lambda: True                                              # SPICE is open
        PicturePane.ask(pane, 5.0)
        assert got[-1] == (9, 4)


@pytest.mark.parametrize("log, answer", [
    ("5.0 Helper started", None),
    ("6.0 The virtual screen repeats the card's picture.", True),
    ("6.0 The virtual screen could not repeat the card's picture (no reason given).", False),
    ("6.0 The virtual screen repeats the card's picture.\n9.0 The desktop uses only the graphics card's screens.", None)])
def test_whether_spice_shows_what_the_card_shows(log, answer):
    """The newest line counts: after Direct Access was open again, SPICE has to wait for the helper once more."""
    pytest.importorskip("gi")
    from types import SimpleNamespace

    from virtmenu.picture import PicturePane
    assert PicturePane.repeated(SimpleNamespace(memory=SimpleNamespace(log=lambda: log))) is answer


@pytest.mark.parametrize("names, places, said", [
    (["LG", "HP"], [(0, 0, 3840, 1080), (1920, 0, 3840, 1080)], {}),
    (["LG + QEMU Monitor"], [(0, 0, 1920, 1080)], {0: "the same on 2 monitors"}),       # Windows counts them as one
    (["LG", "HP"], [(0, 0, 1920, 1080), (0, 0, 1920, 1080)], {1: "the same as Screen 1"}),      # Linux goes on listing both
    ([None, None], [None, None], {})])
def test_screens_with_the_same_picture_say_so(names, places, said):
    """win-amd showed one screen, and nobody could tell that Windows had duplicated two."""
    pytest.importorskip("gi")
    from types import SimpleNamespace

    from virtmenu.picture import PicturePane
    heads = [SimpleNamespace(index=i, memory=SimpleNamespace(monitor_name=lambda n=n: n, place=lambda p=p: p)) for i, (n, p) in enumerate(zip(names, places))]
    assert PicturePane.doubled(SimpleNamespace(heads=heads, order=lambda: list(range(len(heads))))) == said
