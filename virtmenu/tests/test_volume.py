"""The volume of VMs and other computers, see virtmenu/volume.py, and what its slider does, see volume_pages.py. The real thing needs a PipeWire; here its objects are made up."""
import json
import os
import subprocess
from types import SimpleNamespace

import pytest

from virtmenu import patch_layout, session, volume
from virtmenu.core import HostError
from virtmenu.sound_graph import objects_in


def client(n, **more):
    return {"id": n, "type": "PipeWire:Interface:Client", "info": {"props": more}}


def node(n, name, owner, level=1.0, muted=False, serial=None, kind="Stream/Output/Audio"):
    """As pw-dump gives it. PipeWire keeps the cube of what people see as the volume."""
    return {"id": n, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": name, "application.name": name, "media.class": kind, "client.id": owner, "object.serial": serial or n},
                                                               "params": {"Props": [{"channelVolumes": [level ** 3] * 2, "mute": muted}]}}}


def nobody(_client):
    return ""


def test_a_computer_that_shares_its_sound_is_found_by_name_and_no_other():
    world = [client(1), node(5, "Patchwire: Office", 1, .5), node(6, "Patchwire: kitchen", 1), node(7, "office", 1)]
    got = volume.playing_here(world, names=("office",), vm_of=nobody)
    assert list(got) == [5] and got[5].volume == pytest.approx(.5) and not got[5].muted
    assert volume.playing_here(world, names=("cellar",), vm_of=nobody) == {}


def test_a_vm_is_found_by_its_qemu():
    world = [client(1), client(2), node(5, "qemu", 1), node(6, "qemu", 2, muted=True)]
    got = volume.playing_here(world, vm="win", vm_of=lambda c: {1: "other", 2: "win"}[c["id"]])
    assert list(got) == [6] and got[6].muted


def test_spice_connections_are_told_apart_by_the_order_in_which_they_began_to_play():
    me = {"application.process.id": os.getpid()}
    world = [client(1, **me), node(9, "vv", 1, serial=100), node(5, "vv", 1, serial=200)]
    which = lambda *spice: list(volume.playing_here(world, spice=spice, vm_of=nobody))
    assert which(0, 2) == [9] and which(1, 2) == [5]
    assert which(0, 1) == [], "one stream more than connections: nobody knows which is which, so none is touched"


def test_the_list_of_spice_connections_follows_playing_and_stopping():
    displays = pytest.importorskip("virtmenu.displays")
    a, b = object(), object()
    displays.SOUNDING.clear()
    displays.sounds(a, True)
    displays.sounds(b, True)
    displays.sounds(a, True)                    # it stopped and began anew, so its stream is the newest now
    assert displays.SOUNDING == [b, a]
    displays.sounds(b, False)
    displays.sounds(b, False)
    assert displays.SOUNDING == [a]
    displays.SOUNDING.clear()


def test_two_lists_from_pw_dump_are_read_as_one():
    first = [client(1), node(5, "music", 1), client(47)]
    text = json.dumps(first, indent=2) + "\n" + json.dumps([{"id": 47, "info": None}], indent=2) + "\n"
    with pytest.raises(ValueError):
        json.loads(text)                        # what was done before, and then nothing seemed to play
    assert list(objects_in(text)) == [1, 5]
    assert objects_in("") == {}


def test_the_scripts_are_whole_and_say_only_what_was_asked():
    for how in ({}, dict(volume=.5), dict(muted=True), dict(volume=9, muted=False)):
        text = volume.script(False, **how)
        assert subprocess.run(["sh", "-n"], input=text, text=True).returncode == 0
        assert "{volume}" not in text + volume.script(True, **how) and "{mute}" not in text + volume.script(True, **how)
    assert "\nv=; m=;" in volume.script(False), "only looking changes nothing"
    assert "v=1.500; m=0;" in volume.script(False, 9, False), "never louder than the mixer allows"


def test_the_answer_or_the_reason():
    assert volume.read([["volume", "0.35", "1"]]) == volume.Level(.35, True)
    with pytest.raises(HostError, match="signed in"):
        volume.read([["no", "nobody"]])
    with pytest.raises(HostError, match="how loud"):
        volume.read([])


def test_over_ssh_uses_the_address_of_the_target(monkeypatch):
    from virtmenu import connect
    seen = []
    monkeypatch.setattr(connect, "ssh_run", lambda address, manager, *_a, **_k: seen.append((address, manager)) or SimpleNamespace(stdout="", stderr="no", returncode=255))
    monkeypatch.setattr(connect, "in_words", lambda *_a: HostError("not reached"))
    with pytest.raises(HostError, match="not reached"):
        volume.over_ssh(SimpleNamespace(address="den", manager="system", port=22))
    assert seen == [("den", "system")]


def test_windows_is_asked_as_the_person_who_is_signed_in(monkeypatch):
    how = []
    monkeypatch.setattr(session, "run", lambda *_a, as_person=False: how.append(as_person) or [["volume", "1", "0"]])
    for system in (True, False):
        monkeypatch.setattr(session.far_mesh, "windows", lambda _c, system=system: system)
        volume.in_mesh(None, None)
    assert how == [True, False]


def boxes(n, channels=2):
    """A graph of n boxes, each with a cable from every channel to two others."""
    at = lambda y: SimpleNamespace(x=lambda: 0, y=lambda: y)
    items = {i: SimpleNamespace(height=46 + 19 * channels, node=SimpleNamespace(is_stream=i % 2 == 0, is_sink=i % 2 == 1, is_source=False, label=f"box {i}"), pos=lambda i=i: at(i * 50),
                                ports={(i, side, c): SimpleNamespace(pos=lambda c=c: at(46 + 19 * c)) for side in ("in", "out") for c in range(channels)}) for i in range(n)}
    links = [SimpleNamespace(out_node=a, in_node=b, out_port=(a, "out", c), in_port=(b, "in", c)) for a in range(n) for b in {(a * 7 + 3) % n, (a * 5 + 1) % n} if a < b for c in range(channels)]
    return items, SimpleNamespace(links=dict(enumerate(links)))


def test_arranging_stops_when_its_time_is_over_and_nothing_overlaps(monkeypatch):
    clock = iter(range(10 ** 6))                # each look at the clock is a second later, so the test doesn't depend on how fast this computer is
    monkeypatch.setattr(patch_layout.time, "monotonic", lambda: next(clock))
    items, graph = boxes(20)
    got, _before, _after = patch_layout.arrange(items, graph, seconds=5)
    assert next(clock) < 20 and set(got) == set(items)
    places = [(x, y, items[k].height) for k, (x, y) in got.items()]
    for i, (x, y, h) in enumerate(places):
        assert not any(abs(x - x2) < 230 and y < y2 + h2 and y2 < y + h for x2, y2, h2 in places[i + 1:])


class App:
    """What the slider needs of the window."""

    def __init__(self, answer=True):
        self.cfg, self.volume_there, self.volume_why, self.volume_seen = dict(volume_places={}, volume_yes=[]), {}, {}, set()
        self.asked, self.said, self.answer = [], [], answer

    def ask(self, text, *_more):
        self.asked.append(text)
        return self.answer

    def bg(self, fn, done=None, _doing="", failed=None):
        try:
            got = fn()
        except Exception as e:                  # as the window does it
            failed(e)
        else:
            done(got)

    def say(self, text):
        self.said.append(text)

    def save(self):
        pass

    def volume_rest(self):
        pass


@pytest.fixture
def slider(monkeypatch):
    """A function that makes a slider. playing: the nodes that play here, which a test can change."""
    Gtk = pytest.importorskip("gi.repository.Gtk")
    if not Gtk.init_check()[0]:
        pytest.skip("no display")
    from virtmenu import volume_pages

    def make(answer=True, **about):
        told, playing, app = [], {}, App(answer)
        level = [volume.Level(.5)]

        def there(volume=None, muted=None):
            told.append((volume, muted))
            level[0] = type(level[0])(level[0].volume if volume is None else volume, level[0].muted if muted is None else muted)
            return level[0]
        app.volume_watch = SimpleNamespace(now=dict)
        monkeypatch.setattr(volume, "playing_here", lambda *_a, **_k: dict(playing))
        monkeypatch.setattr(volume, "set_here", lambda nodes, volume=None, muted=None: [playing.update({n: type(playing[n])(playing[n].volume if volume is None else volume, playing[n].muted if muted is None else bool(muted))}) for n in nodes])
        t = volume_pages.Target(**{**dict(key="mesh:1", name="office", there=there), **about})
        c = volume_pages.VolumeControl(app, lambda: t)
        c.look()
        return c, app, told, playing
    return make


def rest(c):
    """The slider rests, without waiting for it."""
    from gi.repository import GLib
    if c.rest:
        GLib.source_remove(c.rest)
        c.rested()


def test_another_computer_is_asked_about_once_and_then_told(slider):
    c, app, told, _playing = slider()
    assert c.place == volume.THERE and c.number.get_text() == "50 %" and told == [(None, None)] and not app.asked, "looking changes nothing, so it needs no question"
    c.scale.set_value(80)
    rest(c)
    c.scale.set_value(70)
    rest(c)
    assert told[1:] == [(.8, None), (.7, None)] and len(app.asked) == 1 and app.cfg["volume_yes"] == ["mesh:1"]


def test_no_leaves_the_other_computer_alone_and_the_slider_goes_back(slider):
    c, app, told, _playing = slider(answer=False)
    c.scale.set_value(80)
    rest(c)
    assert told == [(None, None)] and round(c.scale.get_value()) == 50 and not app.cfg["volume_yes"]


def test_what_plays_here_is_set_here_without_a_question(slider):
    c, app, told, playing = slider()
    playing[5] = volume.Level(1.0)
    c.look()
    assert c.place == volume.HERE
    c.scale.set_value(40)
    assert playing[5].volume == pytest.approx(.4) and not app.asked and len(told) == 1
    c.mute.set_active(True)
    assert playing[5].muted
    c.scale.set_value(45)
    assert not playing[5].muted, "whoever turns it up wants to hear it"


def test_a_pause_does_not_move_the_slider_to_the_other_speakers(slider):
    c, _app, told, playing = slider()
    playing[5] = volume.Level(.6)
    c.look()
    playing.clear()
    c.look()
    assert c.place == volume.HERE
    told.clear()
    c.scale.set_value(30)                       # kept until something plays again
    playing[6] = volume.Level(1.0)
    c.look()
    assert playing[6].volume == pytest.approx(.3) and not told


def test_the_mixer_moves_the_slider(slider):
    c, _app, _told, playing = slider()
    playing[5] = volume.Level(1.0)
    c.look()
    playing[5] = volume.Level(.25, True)
    c.look()
    assert c.number.get_text() == "25 %" and c.mute.get_active()
