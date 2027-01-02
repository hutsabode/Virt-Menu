"""How often another computer is asked when it does not let us in."""
import types

import pytest

from virtmenu import core

FAR = "qemu+ssh://virtmenu@vm/system"


@pytest.fixture
def world(monkeypatch):
    """A clock that is turned by hand, and a computer that can be up or not."""
    w = types.SimpleNamespace(now=1000.0, up=False, tries=[])

    def knock(uri):
        w.tries.append(w.now)
        if not w.up:
            raise core.libvirt.libvirtError("Access denied")
        return types.SimpleNamespace(isAlive=lambda: w.up)
    monkeypatch.setattr(core.libvirt, "open", knock)
    monkeypatch.setattr(core.time, "monotonic", lambda: w.now)
    return w


def ask(host, world, seconds):
    """The window and its other parts ask every second."""
    for _ in range(seconds):
        try:
            host.open()
        except core.libvirt.libvirtError as e:
            assert "Access denied" in str(e)    # the reason is there also when nobody was asked
        world.now += 1


def test_one_that_refuses_is_asked_less_and_less(world):
    ask(core.Host(FAR), world, 100)
    assert [b - a for a, b in zip(world.tries, world.tries[1:])] == [4, 8, 16, 30, 30]


def test_it_is_there_soon_after_it_came_up_and_a_later_loss_begins_anew(world):
    host = core.Host(FAR)
    ask(host, world, 20)
    world.up = True
    ask(host, world, 31)
    count = len(world.tries)
    ask(host, world, 50)
    assert len(world.tries) == count            # connected: no more logins
    world.up = False
    ask(host, world, 5)
    assert world.tries[-1] - world.tries[-2] == 4


def test_the_person_does_not_wait(world):
    host = core.Host(FAR)
    ask(host, world, 20)
    world.up = True
    host.try_now()
    assert host.open().isAlive()


def test_this_computer_is_always_asked(world):
    ask(core.Host("qemu:///system"), world, 10)
    assert len(world.tries) == 10
