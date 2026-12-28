"""Counting breaks in sound. A real recording needs PipeWire and a running VM, so these samples are made up."""
import math
from array import array

from virtmenu import listen


def tone(seconds=1, cut=()):
    """A tone in stereo. cut: (first frame, length) of holes in it."""
    a = array("h", (int(9000 * math.sin(i / 20)) or 1 for i in range(int(48000 * seconds)) for _side in "lr"))
    for at, n in cut:
        a[at * 2:(at + n) * 2] = array("h", [0] * (n * 2))
    return a


def test_holes_in_the_sound_are_counted():
    rate, seconds = listen.breaks(tone(cut=[(5000 * i, 100) for i in range(1, 9)]))
    assert rate == 8 and seconds == 1 and listen.told((rate, seconds))[1]


def test_whole_sound_a_pause_and_silence_are_no_fault():
    assert listen.breaks(tone())[0] == 0
    assert listen.breaks(tone(2, [(20000, 30000)]))[0] == 0                # a pause between two songs
    assert listen.breaks(tone(2, [(0, 48000)]))[0] == 0                    # the music began late
    quiet = listen.breaks(array("h", [0] * 96000))
    assert quiet == (0.0, 0) and not listen.told(quiet)[1] and "almost nothing" in listen.told(quiet)[0]


def test_only_the_vm_that_was_named_is_heard(monkeypatch):
    node = {"id": 7, "type": "PipeWire:Interface:Node", "info": {"props": {"media.class": "Stream/Output/Audio", "client.id": 3}}}
    client = {"id": 3, "type": "PipeWire:Interface:Client", "info": {"props": {}}}
    monkeypatch.setattr(listen, "owner", lambda _c: "win11-2")
    assert listen.stream([node, client], "win11-2") == 7 and listen.stream([node, client], "win11") is None
