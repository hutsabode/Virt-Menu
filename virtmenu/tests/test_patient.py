import threading
import time

import libvirt
import pytest

from virtmenu import patient


class Dom(libvirt.virDomain):
    def __init__(self):
        pass

    def __del__(self):
        pass

    def XMLDesc(self, flags=0):
        time.sleep(flags)
        return "<domain/>"

    def create(self):
        time.sleep(0.3)
        return self


@pytest.fixture
def dom(monkeypatch):
    monkeypatch.setattr(patient, "LIMIT", 0.1)
    monkeypatch.setattr(patient.for_window, "on", True)
    return patient.for_window(Dom())


def test_the_window_does_not_wait_for_a_busy_libvirt(dom):
    assert dom.XMLDesc() == "<domain/>"
    with pytest.raises(patient.Busy) as e:
        dom.XMLDesc(0.4)
    assert e.value.later.result(2) == "<domain/>"


def test_changes_are_waited_for_and_other_threads_have_time(dom):
    assert isinstance(patient.plain(dom.create()), Dom)
    out = []
    t = threading.Thread(target=lambda: out.append(dom.XMLDesc(0.3)))
    t.start()
    t.join()
    assert out == ["<domain/>"]


def test_a_busy_moment_does_not_end_what_a_timer_repeats():
    answers = iter([patient.Busy(None), True, False])

    def look():
        x = next(answers)
        if isinstance(x, Exception):
            raise x
        return x
    turn = patient.keep_on(look)
    assert [turn(), turn(), turn()] == [True, True, False]
