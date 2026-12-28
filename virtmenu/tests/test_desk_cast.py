"""The lines of this computer's picture, with stand-ins for GStreamer's."""
import os
import threading
import time

import pytest

from virtmenu import desk_cast

if desk_cast.Gst is None:
    pytest.skip("no GStreamer here", allow_module_level=True)
NULL, PLAYING = desk_cast.Gst.State.NULL, desk_cast.Gst.State.PLAYING


class Line:
    """A line and its source in one. gate: its start waits for this, as it does when PipeWire doesn't answer."""

    def __init__(self, gate):
        self.gate, self.fd, self.state = gate, -1, NULL

    def get_by_name(self, _name):
        return self

    def get_bus(self):
        return self

    def remove_signal_watch(self):
        pass

    def get_property(self, _name):
        return self.fd

    def set_property(self, _name, value):
        self.fd = value

    def get_state(self, _wait):
        return None, self.state

    def set_state(self, state):
        if state == PLAYING:
            self.gate.wait(10)
        self.state = state


def test_a_start_without_an_answer_holds_nothing_up_and_every_file_is_closed(monkeypatch):
    gate, opened = threading.Event(), []
    cast = desk_cast.Cast.__new__(desk_cast.Cast)
    lines = [Line(gate), Line(gate)]
    cast.closed, cast.session, cast.watches, cast.lines, cast.jobs = False, None, [], lines, desk_cast.queue.SimpleQueue()
    monkeypatch.setattr(cast, "_remote", lambda: opened.append(os.open("/dev/null", os.O_RDONLY)) or opened[-1])
    work = threading.Thread(target=cast._work, args=(cast.jobs,), daemon=True)
    work.start()
    began = time.monotonic()
    cast.show([0])
    cast.show([1])
    cast.close()                                # while the first start still waits
    assert time.monotonic() - began < 1
    gate.set()
    work.join(10)
    assert not work.is_alive() and [x.state for x in lines] == [NULL, NULL] and len(opened) <= 1
    for fd in opened:
        with pytest.raises(OSError):
            os.fstat(fd)
