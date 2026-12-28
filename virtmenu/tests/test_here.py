"""This computer as a stop on the way of Next VM, and the desktop's shortcuts for the way back."""
import os
import types

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
here = pytest.importorskip("virtmenu.here")


def window(on=True, extra=()):
    """Just enough of the main window: two VMs of one connection, of which the second is off, and one connection that does not answer."""
    vms = [{"uuid": "a", "name": "A", "state": "running"}, {"uuid": "b", "name": "B", "state": "shut off"}]
    w = types.SimpleNamespace(hosts={"x": 1, "y": 1}, data={"x": {"vms": vms}, "y": "no answer"}, cfg={"next_here": on}, mesh_servers={}, dos=(), group_stops=lambda place: list(extra))
    w.vm = lambda uri, uuid: uri == "x" and next((v for v in vms if v["uuid"] == uuid), None)
    return w


def test_this_computer_comes_after_the_vms_and_meshcentral_is_apart():
    other = ("mesh|0|n", "Office", True)
    w = window(extra=[other])
    w.stops = lambda: here.Here.stops(w)
    w.mesh_servers = {"0": types.SimpleNamespace(computer=lambda _n: types.SimpleNamespace(group="G"))}
    assert [page for page, _name, _on in w.stops()] == ["screen|x|a", "screen|x|b", "here"]
    assert here.Here.stops_from(w, "mesh|0|n") == [other] and here.Here.stops_from(w, "screen|x|a") == w.stops() == here.Here.stops_from(w, "here")
    assert "here" not in [page for page, _name, _on in here.Here.stops(window(on=False))]


def test_every_page_of_a_vm_belongs_to_its_screen():
    w = window()
    for node in ("screen|x|a", "gpuview|x|a", "hw|x|a|cpu", "own|x|a"):
        assert here.Here.stop_of(w, node) == "screen|x|a"
    for node in ("vms|x", "here", "mesh|0|n", "remote|1"):
        assert here.Here.stop_of(w, node) == node


def test_two_ways_of_writing_a_shortcut():
    if not here.Gtk.init_check([])[0]:
        pytest.skip("needs a display, whose keyboard says what <Primary> is")
    assert here.same("<Primary>F11", "<Control>F11") and not here.same("<Primary>F11", "F11") and not here.same("", "")


def test_the_persons_own_shortcuts_stay(monkeypatch):
    if os.environ.get("GSETTINGS_BACKEND") != "memory":
        pytest.skip("only with settings that are not the person's real ones: GSETTINGS_BACKEND=memory")
    if not here.Gtk.init_check([])[0]:
        pytest.skip("needs a display")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:GNOME")
    media = here.settings(here.MEDIA)
    if not media:
        pytest.skip("needs GNOME's settings")
    mine = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"
    media.set_strv("custom-keybindings", [mine, here.OWN.format(0)])            # the second one is left from a crash
    own = here.settings(here.MEDIA + ".custom-keybinding", mine)
    own.set_string("name", "Mine")
    own.set_string("binding", "<Control>F11")
    s = here.Shortcuts()
    assert media.get_strv("custom-keybindings") == [mine]
    assert s.taken_by("<Primary>F11") == "Mine" and s.taken_by("Pause") == ""
    s.put(["Pause", "F10"])
    assert media.get_strv("custom-keybindings") == [mine, here.OWN.format(0), here.OWN.format(1)]
    assert s.taken_by("Pause") == ""                                            # our own do not count
    s.put([])
    assert media.get_strv("custom-keybindings") == [mine] and own.get_string("binding") == "<Control>F11"
