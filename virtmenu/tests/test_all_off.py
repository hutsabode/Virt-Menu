"""Kill All: which VMs are forced off, and which are not. See virtmenu/all_off.py."""
from types import SimpleNamespace as NS

import pytest

pytest.importorskip("gi")
libvirt = pytest.importorskip("libvirt")
all_off = pytest.importorskip("virtmenu.all_off")


class Dom:
    """A VM that writes down what is done to it."""

    def __init__(self, run=7, on=True, deaf=False):
        self.run, self.on, self.deaf, self.did = run, on, deaf, []

    def isActive(self):
        return self.on

    def ID(self):
        return self.run

    def shutdown(self):
        self.did.append("asked")
        if self.deaf:
            raise libvirt.libvirtError("no")

    def destroy(self):
        self.did.append("forced")


def host(d):
    return NS(dom=lambda _u: d)


def test_only_the_run_that_was_asked_is_forced_off():
    d = Dom()
    assert all_off.ask_to_leave(host(d), "u") == (7, "")
    d.run = 8                                   # it went off, and somebody started it again
    assert not all_off.force_off(host(d), "u", 7) and d.did == ["asked"]
    d.on = False
    assert not all_off.force_off(host(d), "u", 8) and d.did == ["asked"]
    d.on = True
    assert all_off.force_off(host(d), "u", 8) and d.did == ["asked", "forced"]


def test_a_vm_that_is_off_is_not_asked_and_one_that_cannot_be_asked_is_known():
    off = Dom(on=False)
    assert all_off.ask_to_leave(host(off), "u") is None and off.did == []
    run, why = all_off.ask_to_leave(host(Dom(deaf=True)), "u")
    assert run == 7 and why


def test_a_vm_that_was_off_once_is_forgotten():
    c = all_off.Countdown({("q", "a"): "A", ("q", "b"): "B", ("far", "c"): "C"})
    state = {"a": "running", "b": "shut off", "c": None}
    assert c.look(lambda _q, u: state[u]) and set(c.names.values()) == {"A", "C"}      # a connection that doesn't answer says nothing
    state.update(a="", b="running", c="crashed")
    assert not c.look(lambda _q, u: state[u])
    assert 290 < c.left() <= 300


def test_the_time_that_is_left():
    assert [all_off.clock(s) for s in (300, 299.2, 60, 59.5, 1, 0.1, 0, -3)] == ["5:00", "5:00", "1:00", "1:00", "0:01", "0:01", "0:00", "0:00"]
    assert all_off.named(["a"]) == "a" and all_off.named(["a", "b", "c"]) == "a, b and c"


def test_a_vm_that_sleeps_is_left_alone_like_a_suspended_one():
    """It can't hear the question, so it would always be forced off and lose what it had open."""
    from virtmenu import core
    assert {core.STATES[3], core.STATES[7]} == set(all_off.FROZEN)
