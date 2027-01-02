"""What a VM's monitor shows of a window that is dragged, see virtmenu/drag.py. Whatever is held back, the VM has to have exactly the right picture once the window was let go."""
import ctypes
import random
import struct
import time
from types import SimpleNamespace

import numpy as np
import pytest

from virtmenu import blit, drag, lend, pieces

W, H = 400, 300


class Vm:
    """What the helper does with the messages, and a source that plays GNOME: a desktop with a window on it."""
    can = lend.CAN_MOVE | lend.CAN_PIECES | lend.CAN_CUT

    def __init__(self, way, around, tells=True):
        self.lender = SimpleNamespace(drag=lambda: way, by_card=lambda: False, way=lambda: "vnc", goes_round=lambda _l: False)
        self.picture, self.loans, self.address, self.sent, self.moves, self.parts = np.zeros((H, W), np.uint32), {}, "x", 0, 0, None
        self.loan = lend.Loan.__new__(lend.Loan)
        self.before = None
        self.around, self.tells, self.n = around, tells, 0
        self.back = np.random.default_rng(3).integers(0, 1 << 24, (H, W), np.uint32)
        self.other = (30, 40, 150, 120)         # a window that lies still
        loan = self.loan
        loan.guest, loan.monitor, loan.exact_times = self, 0, []
        loan.source = SimpleNamespace(parts=self.now_parts, dragged=() if tells else None, made_at=0.0, played=None)
        loan.packing = SimpleNamespace(on=False)
        loan.times = SimpleNamespace(bytes=[0, 0])
        loan.drag, loan.packed, loan.was = drag.Drag(W, H), b"", []
        self.have = (ctypes.c_char * (W * H * 4))()
        loan.have = np.frombuffer(self.have, np.uint32).reshape(H, W)
        loan.have[:] = pieces.NEVER
        loan.pieces = pieces.Pieces(W, H, lambda k, a, b, d: self.say(k, 0, a, b, d), lambda *_a: None, lambda: False)

    def say(self, kind, _monitor, a=0, b=0, data=b""):
        if kind == pieces.RECT:
            x, y, w, h = a & 0xffff, a >> 16, b & 0xffff, b >> 16
            self.picture[y:y + h, x:x + w] = np.frombuffer(bytes(data), np.uint32).reshape(h, w)
            self.sent += w * h
        elif kind == lend.MOVE:
            self.moves += 1
            blit.apply(blit.Move(*struct.unpack("<6i2I", data)), self.picture.ctypes.data, W * 4)
        else:
            raise AssertionError(kind)

    def now_parts(self):
        seen = [drag.shown(r, W, H) for r in (self.other, self.window) if r]
        return [(*r, 1) for r in seen if r] if self.around else None

    def scene(self, window, colour, drags, now):
        """One picture of GNOME with the window there, and what the loan makes of it."""
        loan, self.window = self.loan, window
        self.new = np.zeros((H, W), np.uint32) if self.around else self.back.copy()
        for r, seed in ((self.other, 1), (window, colour)):
            if r and (s := drag.shown(r, W, H)):
                whole = np.random.default_rng(seed).integers(0, 1 << 24, (r[3], r[2]), np.uint32)
                self.new[s[1]:s[1] + s[3], s[0]:s[0] + s[2]] = whole[s[1] - r[1]:s[1] - r[1] + s[3], s[0] - r[0]:s[0] - r[0] + s[2]]
        if self.tells:
            loan.source.dragged = (window, now - 0.005 if window != self.before else self.at, loan.source.dragged[2] if loan.source.dragged else (self.before or window, now)) if drags else ()
        self.before, self.at = window, loan.source.dragged[1] if loan.source.dragged else now
        loan.source.made_at, self.n, self.sent, self.moves = now, self.n + 1, 0, 0
        loan._follow(now)
        parts = loan._parts()
        if not parts:
            parts = (0, 1, b"")
        self.parts = parts
        state = self.n, W, H, self.new.ctypes.data
        moved = loan._keep(state, self.have) if loan.dragging == drag.STILL else False if loan.dragging else loan._move(state, self.have, parts)
        loan._pieces(state, parts, None, now)
        assert (self.picture == loan.have)[loan.have != pieces.NEVER].all()     # both sides always agree
        return moved

    def right(self):
        """Whether everything that is to be seen there is as on this computer."""
        areas = [q[:4] for q in struct.iter_unpack("<4iI", self.parts[2])] if self.parts[0] else [(0, 0, W, H)]
        return all((self.picture[y:y + h, x:x + w] == self.new[y:y + h, x:x + w]).all() for x, y, w, h in areas)


@pytest.mark.parametrize("around", [True, False])
@pytest.mark.parametrize("way", [drag.LIVE, drag.STILL, drag.FRAME])
@pytest.mark.parametrize("tells", [True, False])
def test_after_the_drag_the_picture_is_exact(way, around, tells):
    """At random, also over the edges, from another monitor and with contents that change."""
    chance = random.Random(5)
    for turn in range(6):
        vm, now = Vm(way, around, tells), time.monotonic()
        at = [chance.randint(-150, 380), chance.randint(-80, 280)]
        size = chance.randint(70, 180), chance.randint(70, 150)
        vm.scene((*at, *size), 10, False, now)
        assert vm.right()
        for step in range(25):
            at = [at[0] + chance.randint(-30, 30), at[1] + chance.randint(-30, 30)]
            now += 0.016
            vm.scene((*at, *size), 11 + step, True, now)
        for _ in range(2):                      # let go. Without word from GNOME, it is over when the window has rested for a while
            now += drag.RESTS + 0.1
            vm.scene((*at, *size), 99, False, now)
        assert not vm.loan.dragging and vm.right(), (way, around, tells, turn)


def test_frozen_contents_only_move():
    vm, now = Vm(drag.STILL, True), time.monotonic()
    vm.scene((200, 100, 100, 90), 10, False, now)
    old = vm.picture[100:190, 200:300].copy()
    vm.scene((200, 100, 100, 90), 11, True, now + .01)
    for k in range(1, 6):
        assert vm.scene((200 + 9 * k, 100 + 7 * k, 100, 90), 11 + k, True, now + .02 * k)
        assert (vm.picture[100 + 7 * k:190 + 7 * k, 200 + 9 * k:300 + 9 * k] == old).all()
        assert vm.moves == 1 and not vm.sent       # the contents changed each time, and nothing was sent
    vm.scene((245, 135, 100, 90), 20, False, now + 1)
    assert vm.right() and vm.sent >= 100 * 90


def test_a_window_from_another_monitor_is_kept_once_it_is_there():
    vm, now = Vm(drag.STILL, True), time.monotonic()
    vm.scene((-200, 100, 100, 90), 10, False, now)
    vm.scene((-60, 100, 100, 90), 11, True, now + .02)
    vm.scene((-40, 100, 100, 90), 12, True, now + .04)
    assert vm.moves == 1 and 0 < vm.sent <= 20 * 90 * 4 // 3        # only the strip that came into sight
    vm.scene((50, 180, 100, 90), 13, True, now + .06)
    vm.scene((60, 180, 100, 90), 14, True, now + .08)
    assert vm.moves == 1 and not vm.sent
    # The parts of it came from different pictures. When the hand pauses, one whole picture goes, and only one
    vm.scene((60, 180, 100, 90), 15, True, now + .16)
    assert vm.sent == 100 * 90 and vm.right()
    vm.scene((60, 180, 100, 90), 16, True, now + .24)
    assert not vm.sent and not vm.moves


def test_only_a_frame_moves():
    vm, now = Vm(drag.FRAME, True), time.monotonic()
    vm.scene((200, 100, 100, 90), 10, False, now)
    old = vm.picture[100:190, 200:300].copy()
    for k in range(1, 6):
        vm.scene((200 + 25 * k, 100 + 20 * k, 100, 90), 11 + k, True, now + .02 * k)
        assert vm.sent <= 2 * 2 * drag.EDGE * 190
    assert (vm.picture[100:190, 200:300] == old)[:80, :80].all()        # it is still seen where it was
    parts = [q[:4] for q in struct.iter_unpack("<4iI", vm.parts[2])]
    assert (200, 100, 100, 90) in parts and (325, 200, 75, drag.EDGE) in parts and not any(p[2:] == (75, 90) for p in parts)
    assert vm.picture[200, 330] == drag.DARK and vm.picture[200 + drag.LINE, 340] == drag.BRIGHT
    vm.scene((325, 200, 100, 90), 20, False, now + 1)
    assert vm.right()


def test_a_second_drag_that_began_meanwhile_is_a_new_one():
    d = drag.Drag(W, H)
    assert not d.follow(((10, 10, 80, 80), 1, ((0, 0, 80, 80), 1)), [], 1) and d.first == (0, 0, 80, 80)
    assert d.follow(((90, 90, 70, 70), 2, ((50, 50, 70, 70), 2)), [], 2) and not d.on
    assert not d.follow(((90, 90, 70, 70), 2, ((50, 50, 70, 70), 2)), [], 2) and d.first == (50, 50, 70, 70)


def test_the_window_does_not_flash_up_when_the_list_of_windows_comes_late():
    d, other = drag.Drag(W, H), (0, 0, 50, 50, 1)
    began = (100, 100, 90, 80), 1
    d.follow((began[0], 1, began), [], 1)
    d.follow(((130, 110, 90, 80), 1.01, began), [], 1.01)
    late, right = (d.outline([other, (*at, 90, 80, 1)]) for at in ((100, 100), (130, 110)))
    assert late == right and late[:2] == [other, (100, 100, 90, 80, 1)] and all(p[2] == drag.EDGE or p[3] == drag.EDGE for p in late[2:])
    d.follow(((130, 110, 90, 80), 1.01, began), [], 1.2)
    d.cover()
    assert d.held == [(100, 100, 90, 80), (130, 110, 90, 80)]


def test_what_is_held_back_is_cut_out_of_a_wide_piece():
    assert pieces.without((0, 0, 100, 50), [(20, 10, 30, 20)]) == [(0, 0, 100, 10), (0, 30, 100, 50), (0, 10, 20, 30), (50, 10, 100, 30)]
    assert pieces.without((0, 0, 10, 10), [(20, 10, 30, 20)]) == [(0, 0, 10, 10)] and pieces.without((0, 0, 10, 10), [(0, 0, 10, 10)]) == []
