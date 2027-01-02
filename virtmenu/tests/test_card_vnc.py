"""VNC from the pictures that the helper sends: a small helper calls the real connection, and a small VNC viewer looks at the result."""
import os
import socket
import struct
import threading
import time
import zlib

import pytest

from virtmenu import card_vnc, link
from virtmenu.gpu import GpuError
from virtmenu.picture_memory import BUTTON, FRAMES, KEY, MONITOR, MOVE_TO, WHEEL

W, H = 96, 64
DOORS = []


class Helper:
    """What the helper in a VM does: a connection for each monitor, a beat, one picture, and it notes what the window sends."""

    def __init__(self, port, names, main):
        self.got, self.ended, self.colour = [], False, {}
        self.main, self.names, self.port = main, names, port
        for i in range(len(names)):
            self.colour[i] = 10 * (i + 1)
            threading.Thread(target=self.serve, args=(i,), daemon=True).start()

    def serve(self, i):
        while not self.ended:
            try:
                with socket.create_connection(("127.0.0.1", self.port), 2) as s:
                    s.sendall(b"VMLINK1\0" if not i else b"VMHEAD%d\0" % i)
                    threading.Thread(target=self.hear, args=(s,), daemon=True).start()
                    self.talk(s, i)
            except OSError:
                time.sleep(0.05)

    def talk(self, s, i):
        beat, sent = 0, None
        while not self.ended:
            beat += 1
            state = struct.pack("<10I", beat, 7, W + i * 32, H, 3, beat, 0, 1, 0, 9) + struct.pack("<2I4H2I", len(self.names), i, 0, 0, 0, 0, 3, self.main)
            s.sendall(struct.pack("<4I", link.STATE, 0, 0, 192) + state + self.names[i].encode().ljust(128, b"\0"))
            if sent != self.colour[i]:
                sent = self.colour[i]
                px = bytes([sent, 0, 0, 0]) * ((W + i * 32) * H)
                s.sendall(struct.pack("<4I", link.ROWS, 0, H, len(px)) + px + struct.pack("<4I", link.SHOW, 0, 0, 0))
            time.sleep(0.03)

    def hear(self, s):
        try:
            while head := s.recv(16, socket.MSG_WAITALL):
                kind, _a, _b, size = struct.unpack("<4I", head)
                data = s.recv(size, socket.MSG_WAITALL) if size else b""
                if kind == link.INPUT:
                    self.got.append(struct.unpack("<Iiii", data))
        except (OSError, struct.error):
            pass


class Viewer:
    """As much of a VNC viewer as is needed."""

    def __init__(self, s):
        self.s = s
        s.settimeout(5)
        assert self.read(12) == b"RFB 003.008\n"
        s.sendall(b"RFB 003.008\n")
        assert self.read(2) == b"\1\1"
        s.sendall(b"\1")
        assert self.read(4) == bytes(4)
        s.sendall(b"\1")
        self.size = struct.unpack(">HH", self.read(4))
        self.read(16)
        assert self.read(struct.unpack(">I", self.read(4))[0]) == b"Main screen"
        s.sendall(struct.pack(">BxH4i", 2, 4, 0, -223, -258, -314))
        self.keys = False

    def read(self, n):
        out = b""
        while len(out) < n:
            part = self.s.recv(n - len(out))
            if not part:
                raise EOFError
            out += part
        return out

    def picture(self, all_=False):
        """The first pixel of the next picture."""
        while True:
            self.s.sendall(struct.pack(">BB4H", 3, int(not all_), 0, 0, *self.size))
            pixel = None
            for _ in range(struct.unpack(">2xH", self.read(4))[0]):
                _x, y, w, h, kind = struct.unpack(">4Hi", self.read(12))
                if kind == 0:
                    data = self.read(w * h * 4)
                    pixel = data[0] if y == 0 else pixel
                elif kind == -223:
                    self.size = w, h
                elif kind == -258:
                    self.keys = True
                else:
                    self.read(4 + w * h * 4)
            if pixel is not None:
                return pixel


def dial(where, **more):
    door = card_vnc.Door(*where, **more)
    DOORS.append(door)
    return socket.create_connection(("127.0.0.1", door.port), 5)


def wait(what, seconds=5):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.01)
    return what()


@pytest.fixture
def vm(monkeypatch, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        monkeypatch.setattr(link, "PORT", s.getsockname()[1])
    path = tmp_path / "memory"
    path.write_bytes(bytes(FRAMES + 4096))
    made = []

    def make(names, main):
        made.append(Helper(link.PORT, names, main))
        return made[-1]
    yield (str(path), FRAMES + 4096, (0, "127.0.0.1")), make
    for h in made:
        h.ended = True
    while DOORS:
        DOORS.pop().close()
    assert wait(lambda: not link._open)         # whoever used the connection let go of it


def test_the_cards_screen_wins_over_the_simulated_one(vm):
    where, make = vm
    helper = make(["Microsoft Basic Display Adapter", "AMD Radeon RX"], 1)      # Windows calls the simulated one its main one
    v = Viewer(dial(where))
    assert v.size == (W + 32, H) and v.picture(True) == 20 and v.keys
    helper.colour[1] = 99
    assert v.picture() == 99
    v.s.close()


def test_a_second_virt_menu_gets_it_from_the_first_one(vm):
    """in_vm.FarDoor asks over a real line, and looks at a real server."""
    import types

    from virtmenu import in_vm
    where, make = vm
    make(["AMD Radeon RX"], 1)
    door = card_vnc.Door(*where)
    DOORS.append(door)
    mine, its = socket.socketpair()
    first = types.SimpleNamespace(door=lambda uuid: {"a": door.port}.get(uuid))
    threading.Thread(target=in_vm.Session._listen, args=(first, mine), daemon=True).start()
    gone = threading.Event()
    line = in_vm.Line(its.detach(), gone.set)
    far = in_vm.FarDoor(line, "a")
    seen = far.look()
    assert far.port == door.port
    v = Viewer(socket.create_connection(("127.0.0.1", far.port), 5))
    assert v.picture(True) == 10
    v.s.close()
    seen.close()
    with pytest.raises(GpuError):
        in_vm.FarDoor(line, "b").look()
    assert not gone.is_set()
    mine.shutdown(socket.SHUT_RDWR)
    assert gone.wait(5)                         # the first one ended, so the second one closes


def test_mouse_and_keys_go_to_that_screen(vm):
    where, make = vm
    helper = make(["AMD", "AMD"], 2)
    v = Viewer(dial(where))
    v.s.sendall(struct.pack(">BBHH", 5, 1, 7, 9) + struct.pack(">BBHH", 5, 8, 7, 9) + struct.pack(">BBHII", 255, 0, 1, 0, 0xcb))
    assert wait(lambda: any(k & 0xffff == KEY for k, *_ in helper.got))
    got = [g for g in helper.got if g[0] != MONITOR]
    assert got == [(MOVE_TO, 7, 9, 2), (BUTTON, 1, 1, 0), (MOVE_TO, 7, 9, 2), (BUTTON, 1, 0, 0), (WHEEL, 120, 0, 0), (KEY | 105 << 16, 0x4b, 1, 1)]
    v.s.close()


def test_it_follows_another_main_screen(vm):
    where, make = vm
    helper = make(["AMD", "AMD"], 1)
    v = Viewer(dial(where))
    assert v.size == (W, H) and v.picture(True) == 10
    helper.main = 2
    assert v.picture() == 20 and v.size == (W + 32, H)
    v.s.close()


def test_direct_access_keeps_its_connection_when_vnc_ends(vm):
    where, make = vm
    make(["AMD", "AMD"], 1)
    mine = link.shared(*where[2])
    mine.want_all(True, "me")
    v = Viewer(dial(where))
    assert v.picture(True) == 10
    v.s.close()
    assert wait(lambda: mine.users == 1)
    assert mine.sock and mine.heads and not mine.closed
    mine.close("me")
    assert mine.closed


def test_it_ends_when_the_helper_stops(vm):
    where, make = vm
    helper = make(["AMD"], 1)
    v = Viewer(dial(where))
    v.picture(True)
    helper.ended = True
    v.s.settimeout(9)
    with pytest.raises(EOFError):
        v.picture()


def test_the_reason_without_a_helper(vm, monkeypatch):
    door = card_vnc.Door(*vm[0])
    with pytest.raises(GpuError, match="helper"):
        door.look(0.3)
    first = card_vnc.first_picture
    monkeypatch.setattr(card_vnc, "first_picture", lambda s, _w: first(s, 0.3))
    s = socket.create_connection(("127.0.0.1", door.port), 5)       # any viewer gets the reason, in the place that the standard has for it
    s.settimeout(None)                          # with one, the reads below would return early
    s.sendall(b"RFB 003.008\n")
    got = s.recv(17, socket.MSG_WAITALL)
    assert got[12] == 0 and b"helper" in s.recv(struct.unpack(">I", got[13:])[0], socket.MSG_WAITALL)
    door.close()


@pytest.mark.parametrize("version", [b"003", b"005", b"007", b"008", b"889"])
def test_every_version_of_the_standard(vm, version):
    where, make = vm
    make(["AMD"], 1)
    s = dial(where)
    s.settimeout(None)
    s.sendall(b"RFB 003." + version + b"\n")
    read = lambda n: s.recv(n, socket.MSG_WAITALL)
    assert read(12) == b"RFB 003.008\n"
    if version in (b"003", b"005"):
        assert read(4) == b"\0\0\0\1"
    else:
        assert read(2) == b"\1\1"
        s.sendall(b"\1")
        if version != b"007":
            assert read(4) == bytes(4)
    s.sendall(b"\1")
    assert struct.unpack(">HH", read(4)) == (W, H)
    s.close()


@pytest.mark.parametrize("asked, pixel, want", [
    ((16, 16, 0, 1, 31, 63, 31, 11, 5, 0), b"\x10\x80\xff", struct.pack("<H", 31 << 11 | 32 << 5 | 2)),
    ((16, 16, 1, 1, 31, 63, 31, 11, 5, 0), b"\x10\x80\xff", struct.pack(">H", 31 << 11 | 32 << 5 | 2)),
    ((8, 8, 0, 1, 7, 7, 3, 0, 3, 6), b"\xff\0\xff", bytes([3 << 6 | 7])),
    ((32, 24, 1, 1, 255, 255, 255, 16, 8, 0), b"\x10\x80\xff", b"\0\xff\x80\x10"),
    ((32, 24, 0, 1, 255, 255, 255, 0, 8, 16), b"\x10\x80\xff", b"\xff\x80\x10\0")])
def test_colours_as_the_viewer_wants_them(asked, pixel, want):
    bits, _depth, *rest = asked
    assert bytes(card_vnc.Colours(bits, *rest).turn((pixel + b"\0") * 3)) == want * 3


def test_a_viewer_that_knows_nothing_extra(vm):
    """It sends keys as letters, wants 8 bits with a palette, asks for a part, and cannot follow another size."""
    where, make = vm
    helper = make(["AMD", "AMD"], 1)
    v = Viewer(dial(where, keys={0x61: 30}))
    v.s.sendall(struct.pack(">BxH", 2, 0) + struct.pack(">B3x4B3H3B3x", 0, 8, 8, 0, 0, 0, 0, 0, 0, 0, 0) + struct.pack(">BB2xI", 4, 1, 0x61))
    v.s.sendall(struct.pack(">BB4H", 3, 0, 8, 4, 16, 10))
    assert struct.unpack(">BxHH", v.read(6)) == (1, 0, 256) and v.read(6 * 256)
    n = struct.unpack(">2xH", v.read(4))[0]
    total = 0
    for _ in range(n):
        x, y, w, h, kind = struct.unpack(">4Hi", v.read(12))
        assert (x, w, kind) == (8, 16, 0) and 4 <= y and y + h <= 14
        total += len(v.read(w * h))
    assert total == 160
    assert wait(lambda: (KEY | 30 << 16, 30, 1, 0) in helper.got)
    helper.main = 2                             # a wider one: the size stays, and what is outside is cut off
    time.sleep(0.3)
    v.s.sendall(struct.pack(">BB4H", 3, 0, 0, 0, W, H))
    n = struct.unpack(">2xH", v.read(4))[0]
    for _ in range(n):
        x, y, w, h, kind = struct.unpack(">4Hi", v.read(12))
        assert (x, w, kind) == (0, W, 0) and v.read(w * h)
    v.s.close()


def test_every_key_has_its_own_number():
    assert card_vnc.LINUX[0x45] == 69 and card_vnc.LINUX[0xc6] == 119 and card_vnc.LINUX[0x1e] == 30 and card_vnc.LINUX[0xdb] == 125
    assert len(set(card_vnc.LINUX.values())) >= len(card_vnc.LINUX) - 1


# ---------------------------------------------------------------- smaller pictures

def test_a_packed_picture_is_the_same_after_unpacking():
    p, stream = card_vnc.Packer(), zlib.decompressobj()
    for px in (bytes(range(256)) * 64, bytes(4 * 3), os.urandom(4 * 40000), bytes([7, 8, 9, 0]) * 90000):
        out = p.pack(px)
        want = b"".join(px[i + 2:i + 3] + px[i + 1:i + 2] + px[i:i + 1] for i in range(0, len(px), 4))
        assert out[0] == 0
        if len(want) < 12:
            assert out[1:] == want
            continue
        size, at = 0, 1
        for up in (0, 7, 14):
            size |= (out[at] & (127 if up < 14 else 255)) << up
            at += 1
            if up == 14 or not out[at - 1] & 128:
                break
        assert len(out) == at + size and stream.decompress(out[at:]) == want


def test_the_quicker_way_is_taken():
    p = card_vnc.Packer()
    p.tried = 100
    p.cost, p.ratio, p.wire = 30e-9, 0.05, 110e6                # a slow computer in a fast network
    assert not p.worth(100)
    p.sent(8 << 20, 0.8)                                        # and in a slow one
    p.sent(8 << 20, 0.8)
    p.sent(8 << 20, 0.8)
    assert p.worth(100)
    p.ratio, p.wire = 0.9, 110e6                                # a film
    assert not p.worth(100) and p.worth(100 + p.AGAIN + 1)      # but it looks again now and then


def test_only_viewers_on_the_network_get_packed_pictures(vm):
    where, make = vm
    make(["QXL"], 1)
    viewer = Viewer(dial(where))
    viewer.s.sendall(struct.pack(">BxH5i", 2, 5, 0, 7, -223, -258, -314))
    assert viewer.picture(True) == 10                           # it would fail on any kind that it does not know


def test_a_lost_memory_does_not_keep_back_what_comes_over_the_network(vm, tmp_path):
    (_path, size, end), make = vm
    make(["Real card"], 1)
    DOORS.append(card_vnc.Door(str(tmp_path / "gone"), size, end))
    source = DOORS[-1].look()
    try:
        assert source.shared.gone and source.picture()[1] is source.link
    finally:
        source.close()


def test_a_lost_memory_is_named_when_nothing_comes(vm, tmp_path):
    (_path, size, end), _make = vm
    for way in (end, None):                     # with the private network and without
        door = card_vnc.Door(str(tmp_path / "gone"), size, way)
        DOORS.append(door)
        with pytest.raises(GpuError, match="memory for its picture is gone.*Shut the VM down fully"):
            door.look(wait=0.2)
