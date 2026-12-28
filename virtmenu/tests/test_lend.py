"""A VM lends a monitor: virtmenu/lend.py with a stand-in for the helper, and a small VNC server as the picture."""
import socket
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from virtmenu import lend  # noqa: E402
from virtmenu.picture_memory import ADAPTER, BUTTON, KEY, MOVE_TO, WHEEL  # noqa: E402

A = 30                                          # Linux's number and the PC's scan code of the key A are the same


def until(what, seconds=4):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if got := what():
            return got
        time.sleep(0.01)
    raise AssertionError("it did not happen in time")


class Helper:
    """The part of a VM's helper that shows pictures. It keeps every message, and the picture as the monitor would have it."""

    def __init__(self, port, names=("DP-1", "HDMI-1"), answers=True, hello=lend.HELLO):
        self.s = socket.create_connection(("127.0.0.1", port))
        self.s.sendall(hello)
        self.got, self.size, self.picture, self.answers, self.ended = [], None, b"", answers, False
        self.monitors(*names)
        threading.Thread(target=self.listen, daemon=True).start()

    def monitors(self, *names, width=1920):
        body = b"".join(lend.PLACE.pack(i * width, 0, width, 1080, i == 0, n.encode()) for i, n in enumerate(names))
        self.say(lend.MONITORS, 0, len(names), 0, body)

    def say(self, kind, monitor, a=0, b=0, data=b""):
        self.s.sendall(struct.pack("<4I", kind | monitor << 8, a, b, len(data)) + data)

    def read(self, n):
        data = b""
        while len(data) < n:
            more = self.s.recv(n - len(data))
            if not more:
                raise OSError
            data += more
        return data

    def listen(self):
        try:
            while True:
                kind, a, b, size = struct.unpack("<4I", self.read(16))
                data, monitor, kind = self.read(size), kind >> 8, kind & 255
                self.got.append((kind, monitor, a, b, data))
                if kind == lend.TAKE:
                    self.size, self.picture = (a, b), bytearray(a * b * 4)
                elif kind == lend.ROWS_ARE:
                    line = self.size[0] * 4
                    self.picture[a * line:(a + b) * line] = data
                elif kind == lend.NOW and self.answers:
                    self.say(lend.SHOWN, monitor, 1, 1500)
        except OSError:
            self.ended = True

    def kinds(self):
        return [m[0] for m in self.got]


class Vnc:
    """A VNC server with one picture of 8 x 40 pixels."""

    def __init__(self, extended=True):
        self.mine, self.its = socket.socketpair()
        self.said, self.size, self.extended, self.closed = b"", (8, 40), extended, []
        threading.Thread(target=self.serve, daemon=True).start()

    def connect(self):
        return self.its

    def rect(self, x, y, w, h, kind, data):
        return struct.pack(">4Hi", x, y, w, h, kind) + data

    def update(self, *rects):
        self.mine.sendall(struct.pack(">BxH", 0, len(rects)) + b"".join(rects))

    def serve(self):
        s = self.mine
        s.sendall(b"RFB 003.008\n")
        s.recv(12)
        s.sendall(b"\1\1")
        s.recv(1)
        s.sendall(bytes(4))
        s.recv(1)
        s.sendall(struct.pack(">HH16sI", *self.size, bytes(16), 4) + b"test")
        self.update(*[self.rect(0, 0, 0, 0, -258, b"")] * self.extended, self.rect(0, 0, 8, 40, 0, b"\x01\x02\x03\xff" * 320))
        try:
            while data := s.recv(4096):
                self.said += data
        except OSError:
            pass
        self.closed.append(True)


@pytest.fixture
def room():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    lender, made = lend.Lender("127.0.0.1", port=port), []

    def helper(**kw):
        until(lambda: lender.door and lender.door.fileno() >= 0)
        made.append(Helper(port, **kw))
        return made[-1]
    lender.helper = helper
    lender.guest = lambda: until(lambda: (g := lender.guests.get("127.0.0.1")) and g.monitors and g)
    yield lender
    lender.close()
    for h in made:
        h.s.close()


def test_a_picture_arrives_whole_and_the_monitor_comes_back(room):
    vm, vnc, why = room.helper(), Vnc(), []
    guest = room.guest()
    assert [(m.name, m.x, m.main) for m in guest.monitors] == [("DP-1", 0, True), ("HDMI-1", 1920, False)]
    loan = guest.lend(1, lambda: lend.FromVnc(vnc.connect), why.append)
    until(lambda: loan.pictures)
    assert vm.size == (8, 40) and bytes(vm.picture) == b"\x01\x02\x03\xff" * 320
    assert {m[1] for m in vm.got if m[0] != lend.BEAT} == {1}
    loan.stop()
    until(lambda: why)
    assert why == [""] and vm.kinds()[-1] in (lend.GIVE, lend.BEAT) and lend.GIVE in vm.kinds() and not guest.loans
    until(lambda: vnc.closed)


def test_only_what_changed_is_sent(room):
    vm, vnc = room.helper(), Vnc()
    loan = room.guest().lend(0, lambda: lend.FromVnc(vnc.connect), lambda _why: None)
    until(lambda: loan.pictures)
    del vm.got[:]
    vnc.update(vnc.rect(2, 35, 3, 1, 0, b"\x09\x09\x09\xff" * 3))
    until(lambda: loan.pictures == 2)
    assert [m[2:4] for m in vm.got if m[0] == lend.ROWS_ARE] == [(32, 8)]
    assert vm.picture[35 * 32 + 8:35 * 32 + 20] == b"\x09\x09\x09\xff" * 3


def test_mouse_and_keys_go_to_the_vm_that_is_shown(room):
    vm, vnc = room.helper(), Vnc()
    loan = room.guest().lend(0, lambda: lend.FromVnc(vnc.connect), lambda _why: None)
    until(lambda: loan.pictures)
    vnc.said = b""
    for event in ((MOVE_TO, 5, 6, 0), (BUTTON, 1, 1, 0), (BUTTON, 1, 0, 0), (WHEEL, -120, 0, 0), (KEY, 0x1d, 1, 1), (KEY | A << 16, 0, 1, 0)):
        vm.say(lend.INPUT, 0, 0, 0, struct.pack("<Iiii", *event))
    mouse = lambda buttons: struct.pack(">BBHH", 5, buttons, 5, 6)
    key = lambda code: struct.pack(">BBHII", 255, 0, 1, 0, code)
    want = mouse(0) + mouse(1) + mouse(0) + mouse(16) + mouse(0) + key(0x9d) + key(A)      # the right Ctrl from Windows, and an A from Linux
    until(lambda: want in vnc.said)


def test_keys_get_the_numbers_of_both_systems():
    sent = []
    loan = lend.Loan.__new__(lend.Loan)
    loan.source, loan.on = type("S", (), {"send": lambda _s, *a: sent.append(a)})(), True
    loan.input(KEY, 0x53, 1, 1)                 # Delete as Windows names it
    loan.input(KEY | 111 << 16, 0, 1, 0)        # and as Linux does
    assert sent == [(KEY | 111 << 16, 0x53, 1, 1)] * 2


def test_scroll_lock_in_the_vm_ends_it_without_a_complaint(room):
    vm, vnc, why = room.helper(), Vnc(), []
    loan = room.guest().lend(0, lambda: lend.FromVnc(vnc.connect), why.append)
    until(lambda: loan.pictures)
    vm.say(lend.LEFT, 0)
    until(lambda: why)
    assert why == [""] and not loan.on


def test_a_vm_that_hangs_loses_the_loan(room, monkeypatch):
    monkeypatch.setattr(lend, "SILENT", 1)
    room.helper(answers=False)
    vnc, why = Vnc(), []
    room.guest().lend(0, lambda: lend.FromVnc(vnc.connect), why.append)
    until(lambda: why)
    assert "hang" in why[0]


def test_other_monitors_end_the_loan_but_another_resolution_does_not(room):
    vm, vnc, why = room.helper(), Vnc(), []
    loan = room.guest().lend(1, lambda: lend.FromVnc(vnc.connect), why.append)
    until(lambda: loan.pictures)
    vm.monitors("DP-1", "HDMI-1", width=1280)
    until(lambda: room.guest().monitors[0].width == 1280)
    assert loan.on and not why
    vm.monitors("HDMI-1")
    until(lambda: why)
    assert "other monitors" in why[0]


def test_a_picture_that_cannot_be_opened_gives_the_reason(room):
    vm, why = room.helper(), []

    def broken():
        raise OSError("no such screen")
    room.guest().lend(0, broken, why.append)
    until(lambda: why)
    assert why == ["no such screen"]
    until(lambda: lend.GIVE in vm.kinds())


def test_nonsense_and_strangers_are_sent_away(room):
    stranger = room.helper(hello=b"GET / HT")
    until(lambda: stranger.ended)
    vm = room.helper()
    room.guest()
    vm.say(lend.MONITORS, 0, 200, 0, b"")
    until(lambda: vm.ended and not room.guests)


def test_the_icon_is_asked_for_and_answered(room):
    vm = room.helper()
    guest, answers = room.guest(), []
    t = threading.Thread(target=lambda: answers.append(guest.icon("http://10.213.77.1:47801/#abc", True)))
    t.start()
    until(lambda: (lend.ICON, 0, 1, 0, b"http://10.213.77.1:47801/#abc") in vm.got)
    vm.say(lend.ICON_IS, 0, 1)
    t.join(3)
    assert answers == [True] and guest.can == 0             # this stand-in says nothing about what it can do


def test_a_second_virt_menu_gets_the_monitors_size():
    vnc = Vnc()
    ended = []
    source = lend.FromVnc(vnc.connect, (1920, 1080), lambda: ended.append(1))
    vnc.update(vnc.rect(0, 0, 8, 40, -308, b"\1\0\0\0" + bytes(16)))
    until(lambda: struct.pack(">BxHHBxI4HI", 251, 1920, 1080, 1, 0, 0, 0, 1920, 1080, 0) in vnc.said)
    before = source.state(0)
    vnc.update(vnc.rect(1, 0, 16, 9, -308, b"\1\0\0\0" + bytes(16)))
    until(lambda: source.size == (16, 9))
    assert before[1:3] == (8, 40)
    source.close()
    source.close()
    assert ended == [1]


def test_the_clock_is_in_the_report(room):
    vm, vnc = room.helper(), Vnc()
    loan = room.guest().lend(0, lambda: lend.FromVnc(vnc.connect), lambda _why: None, "Monitor 1 of a shows b")
    until(lambda: loan.pictures)
    vm.say(lend.CLOCK, 0, 25000)
    until(lambda: loan.times.steps["press"][0])
    text = lend.Times.report()
    assert "Monitor 1 of a shows b" in text and "8 x 40" in text
    assert "Drawing alone, in the VM that has the monitor (VM's clock): middle 1.5 ms" in text and "picture changed there (VM's clock): middle 25.0 ms" in text


def test_the_helpers_own_time_is_read_behind_the_names():
    class M:
        map = bytearray(ADAPTER + 128)

        @staticmethod
        def copy_us():
            return 2000
    source = lend.FromHelper.__new__(lend.FromHelper)
    source.memory = M
    M.map[ADAPTER:ADAPTER + 20] = b"Card\0M=Dell\0T=4100\0\0"
    assert source.times() == {"copy": 0.002, "fetch": 0.0041}
    M.map[ADAPTER:ADAPTER + 20] = b"Card".ljust(20, b"\0")
    assert source.times() == {"copy": 0.002}


def test_pictures_go_packed_to_a_helper_that_can_unpack_them():
    """A plain picture becomes small. An older helper, which would hang up at a message that it does not know, gets it as it is."""
    said = []
    loan = lend.Loan.__new__(lend.Loan)
    loan.monitor, loan.packed, loan.times = 1, b"", lend.Times("a trial")
    data = (lend.ctypes.c_char * (1920 * 4 * 32))()
    pixels, at = memoryview(data).cast("B"), lend.ctypes.addressof(data)
    for can in (lend.CAN_ICON | lend.CAN_UNPACK, lend.CAN_ICON):
        loan.guest = type("Guest", (), dict(can=can, say=lambda _self, *a: said.append(a)))()
        loan._pixels(64, 32, pixels, at)
    (kind, monitor, first, rows, small), plain = said
    assert (kind, monitor, first, rows) == (lend.PACKED, 1, 64, 32) and len(small) < len(pixels) / 50
    assert plain[0] == lend.ROWS_ARE and len(plain[4]) == len(pixels)
    assert "MB of pictures" in loan.times.text()


# ---- two VMs that show each other ----

def two(can=(0, 0), loans=((0, 1), (1, 0))):
    """A Lender without its door, with VMs a and b of one monitor each, and these loans: (the VM that has the monitor, the VM that is shown)."""
    room = lend.Lender.__new__(lend.Lender)
    room.fed, room.guests, made = {}, {}, []
    for name, c in zip("ab", can):
        g = room.guests[name] = lend.Guest(None, name, None)
        g.can, g.lender, g.monitors = c, room, [lend.Monitor(0, 0, 1920, 1080, True, "one", "", "")]
    for owner, shown in loans:
        loan = lend.Loan.__new__(lend.Loan)
        loan.guest, loan.monitor, loan.into, loan.on, loan.sent = room.guests["ab"[owner]], 0, "ab"[shown], True, []
        loan.source = lend.FromHelper.__new__(lend.FromHelper)
        loan.source.memory = type("M", (), {"place": lambda _s: (0, 0, 1920, 1080)})()
        loan.source.send = lambda *a, to=loan.sent: to.append(a)
        loan.times = type("T", (), {"title": "a loan"})()
        loan.guest.loans[0] = loan
        made.append(loan)
    return room, made


def test_a_swap_goes_round_and_one_new_helper_ends_that():
    room, (one, other) = two()
    assert room.goes_round(one) and room.goes_round(other)
    for can in ((lend.CAN_HIDE, 0), (0, lend.CAN_HIDE), (lend.CAN_HIDE, lend.CAN_HIDE)):
        room, made = two(can=can)
        assert not any(room.goes_round(loan) for loan in made), can


def test_the_vm_without_the_new_helper_sends_what_covers_it():
    room, (on_a, on_b) = two(can=(lend.CAN_HIDE, 0))        # on_a shows b, whose copy has a's picture in it
    assert room.covered(on_a) and not room.covered(on_b)
    room.guests["b"].loans.clear()
    assert not room.covered(on_a)


def test_only_one_of_the_two_does_not_go_round():
    room, (one,) = two(loans=((0, 1),))
    assert not room.goes_round(one)


def test_another_screen_of_the_shown_vm_does_not_go_round():
    room, (one, other) = two()
    room.guests["b"].monitors.append(lend.Monitor(1920, 0, 1920, 1080, False, "two", "", ""))
    one.source.memory = type("M", (), {"place": lambda _s: (1920, 0, 3840, 1080)})()       # its second one, which nothing covers
    other.source.memory = None                                                              # and this one has no picture yet
    assert not room.goes_round(one) and not room.goes_round(other)


def test_pictures_that_go_round_go_slowly():
    room, (one, _other) = two()
    assert [one._may_go(now) for now in (100, 100.1, 101, 102.9, 103.1, 103.2)] == [True, False, False, False, True, False]
    room.guests["b"].can = lend.CAN_HIDE                                                    # its helper is updated meanwhile
    assert [one._may_go(now) for now in (104, 104.1, 104.2)] == [True, True, True]


def test_a_click_does_not_come_back():
    _room, (one, other) = two()
    one.input(BUTTON, 1, 1, 0)                  # somebody at a's monitor clicks into b, whose own window catches it and wants to send it to a
    other.input(BUTTON, 1, 1, 0)
    assert len(one.sent) == 1 and not other.sent
    other.guest.lender.fed["b"] -= 1            # a second later somebody clicks at b's monitor
    other.input(BUTTON, 1, 1, 0)
    assert len(other.sent) == 1


def test_a_vm_is_asked_for_the_monitors_size():
    for does in (True, False):
        vnc = Vnc(extended=False)
        screens = lambda w, h, failed=0: vnc.rect(0, failed, w, h, -308, b"\1\0\0\0" + struct.pack(">I4HI", 0, 0, 0, w, h, 0))

        def answer():
            until(lambda: vnc.said)
            vnc.update(screens(8, 40))
            until(lambda: struct.pack(">BxHHB", 251, 16, 9, 1) in vnc.said)
            vnc.update(screens(16, 9) if does else screens(8, 40, 1))
        threading.Thread(target=answer, daemon=True).start()
        assert lend.resized(vnc.connect, (16, 9), 1) == ((16, 9) if does else (8, 40))


def test_f11_at_the_monitor_ends_full_screen():
    """The shown VM doesn't get the key then, neither down nor up, whether a Windows or a Linux VM has the monitor. Without full screen it does."""
    from types import SimpleNamespace as NS
    sent, ended = [], []
    loan = lend.Loan.__new__(lend.Loan)
    loan.on, loan.source, loan.guest = True, NS(send=lambda *a: sent.append(a)), NS(lender=None)
    loan.f11 = lambda: ended.append(1)
    for down in (1, 0):
        loan.input(lend.KEY, 0x57, down, 0)             # Windows: the PC scan code
        loan.input(lend.KEY | lend.F11 << 16, 0, down, 0)       # Linux: its own number
    assert len(ended) == 2 and not sent
    loan.input(lend.KEY, 0x58, 1, 0)
    loan.f11 = None
    loan.input(lend.KEY, 0x57, 1, 0)
    assert len(sent) == 2


def test_the_keys_for_the_next_vm_at_a_card():
    """Pause and Ctrl+F11 don't reach the shown VM. All else does, Num Lock too, which has the same number in Windows as Pause."""
    from types import SimpleNamespace as NS

    from virtmenu import flip
    ours = lambda code, held: flip.is_code({}, code, held) or code == flip.F11 and bool(held & {29, 97})        # noqa: E731
    loan = NS(held=set(), taken=set(), flips=ours)
    press = lambda scan, down, more=0: lend.Loan.flipped(loan, scan, down, more, 0)                           # noqa: E731
    assert press(0x45, 1) and press(0x45, 1) and press(0x45, 0)             # Pause, also while it stays down
    assert not press(0x45, 1, 1) and not press(0x45, 0, 1)                  # Num Lock
    assert not press(0x57, 1) and not press(0x57, 0)                        # F11 alone ends it elsewhere
    assert not press(0x1d, 1) and press(0x57, 1) and press(0x57, 0) and not press(0x1d, 0)
    assert not loan.held and not loan.taken
