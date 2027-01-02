"""Windows go back to where they were, and arrangements with a name find their programs again, see virtmenu/window_places.py."""
from virtmenu.programs import Window
from virtmenu.window_places import Before, Was, covered, found, over, saved

SCREENS = {"DP-1": (0, 0, 1920, 1080), "Meta-1": (1920, 0, 1920, 1080)}


def test_each_window_goes_back_to_its_own_place():
    before = Before()
    a, b, c, d = (Window(n, "A", "", (100 * n, 50, 800, 600), n == 4, False) for n in (1, 2, 3, 4))
    before.note([a, b, c, d], SCREENS, {"Meta-1"})
    assert set(before.was) == {1, 2, 3}         # a minimized one has no place
    # the extra monitor came to the left, so every number changed. 1 and 2 are at the VM, 3 stayed, and 5 was opened at the VM
    moved = {"DP-1": (1920, 0, 1920, 1080), "Meta-1": (0, 0, 1920, 1080)}
    there = [b._replace(at=(5, 5, 400, 300)), c._replace(at=(2220, 50, 800, 600)), a._replace(at=(9, 9, 800, 600)), Window(5, "B", "", (50, 50, 90, 90), False, False)]
    before.note(there, moved, {"Meta-1"})
    ids = before.after(there, moved, "Meta-1")
    assert list(ids) == [2, 1, 5, 3]            # from the lowest to the topmost: 3 stayed, so what comes from the VM lies beneath it
    heap = [w._replace(at=(0, 0, 400, 300)) for w in there]
    assert before.back(ids, heap, {"DP-1": SCREENS["DP-1"]}) == [
        (2, (200, 50, 800, 600)), (1, (100, 50, 800, 600)), (5, (0, 0, 400, 300)), (3, (300, 50, 800, 600))]      # 5 has no earlier place, and stays where GNOME put it
    assert before.back(ids, heap, {"HDMI-1": SCREENS["DP-1"]}) == []       # its monitor was pulled out meanwhile
    assert before.back(ids, [], {"DP-1": SCREENS["DP-1"]}) == []           # closed
    right = [b, a, c]
    assert before.back(ids, right, {"DP-1": SCREENS["DP-1"]}) == []        # nothing moves without need
    assert [i for i, _at in before.back(ids, [b, c, a], {"DP-1": SCREENS["DP-1"]})] == [3], "at its place, but buried"
    stayed = before.after([b, c, a], SCREENS)  # a monitor comes and none goes: the order stays
    assert list(stayed) == [2, 3, 1] and [i for i, _at in before.back(stayed, [b, c._replace(at=(0, 0, 9, 9)), a], SCREENS)] == [3, 1]
    before.note([], SCREENS, {"Meta-1"})
    assert before.was == {}


def test_only_the_windows_that_are_about_to_move_are_noted():
    before = Before()
    before.note([Window(n, "A", "", (0, 0, 9, 9), False, False) for n in (1, 2)], SCREENS, {"Meta-1"}, {2})
    assert set(before.was) == {2}


def test_a_saved_arrangement_finds_its_programs():
    part = (0.1, 0.1, 0.5, 0.5)
    song, mixer = Window(1, "Hydrogen", "My song - Hydrogen", (), False, False), Window(2, "Hydrogen", "Mixer", (), False, False)
    kept = saved([(song, "tv", part), (mixer, "desk", (0.25, 0, 0.5, 1)), (Window(3, "Krusader", "", (), False, False), "tv", part), (Window(4, "X", "", (), True, False), "tv", part)])
    assert [k["app"] for k in kept] == ["Hydrogen", "Hydrogen", "Krusader"]
    # a new start: other numbers, another order, another song. The mixer is at its place already
    goals, closed = found(kept, [(mixer._replace(id=8), "desk", (0.25, 0.001, 0.5, 1)), (song._replace(id=9, title="Other song - Hydrogen"), "desk", part)])
    assert closed == ["Krusader"] and list(goals) == [9]
    assert goals[9].key == "tv" and goals[9].part == (0.1, 0.1) and goals[9].size == (0.5, 0.5)
    assert found(None, []) == ({}, []) and found([{"app": "x"}, 3], []) == ({}, [])     # a damaged file


def test_a_silent_windows_vm_says_which_card_it_needs():
    """1.105.0: after Add Drivers the private card became virtio, and a Windows without a working driver just had no picture any more."""
    from types import SimpleNamespace

    from virtmenu import core, gpu, picture
    xml = """<domain><features>{h}</features><devices><interface type='network'><mac address='52:54:00:76:6d:02'/><model type='{m}'/></interface></devices></domain>"""
    said = lambda model, windows=True: gpu.silent_card(core.ET.fromstring(xml.format(m=model, h="<hyperv/>" if windows else "")))
    assert "NetKVM" in said("virtio") and "e1000e" in said("virtio")
    assert said("e1000e") == said("virtio", False) == gpu.silent_card(core.ET.fromstring("<domain><devices/></domain>")) == ""
    pane = SimpleNamespace(area=SimpleNamespace(error=""), memory=SimpleNamespace(gone=False), link=None, boot=None, console=False, card="Look at the card.", silent_since=picture.time.monotonic())
    why = lambda alive: picture.PicturePane._why(pane, None, alive)
    assert "Look at the card." not in why(False)        # the VM may still be starting
    pane.silent_since -= picture.LONG + 1
    assert why(False).endswith("Look at the card.")
    pane.memory.gone = True                     # then the card isn't the reason: the memory is missing, and only a start from off brings it back
    assert "Shut the VM down fully" in why(False)


def test_a_second_window_says_that_the_first_one_has_the_picture(monkeypatch):
    """Two windows of virtual-virtman: the VM's helper calls one port, so only the first one got the picture, and the second one said that the helper isn't there."""
    import os
    import socket
    import time

    from virtmenu import link
    first = socket.create_server(("127.0.0.1", 0))
    port = first.getsockname()[1]
    pid, how = link.holder(port)
    assert pid == os.getpid() and "py" in how
    monkeypatch.setattr(link, "PORT", port - 7)
    m = link.LinkMemory(7, "127.0.0.1")

    def wait(there):
        end = time.monotonic() + 5
        while bool(m.taken) != there and time.monotonic() < end:
            time.sleep(0.02)
        return m.taken
    assert f"process {pid}" in wait(True)
    first.close()                               # the other one is closed: the place is free, and the VM can call here
    assert wait(False) == ""
    socket.create_connection(("127.0.0.1", port), 2).close()
    m.close()
    monkeypatch.setattr(link, "holder", lambda _port: (12, "/usr/bin/python3 /usr/bin/virtmenu"))
    assert "Another virtual-virtman" in m._who()
    monkeypatch.setattr(link, "holder", lambda _port: (12, "/usr/bin/python3 /usr/bin/virtual-virtman"))      # the new name of the command
    assert "Another virtual-virtman" in m._who()


def test_the_programs_own_window_stays_in_front():
    """Turning Move Programs on sent it behind the others: putting a window back also raises it."""
    a, mine = Window(1, "A", "", (100, 50, 800, 600), False, False), Window(2, "virtual-virtman", "", (300, 90, 700, 500), False, False, True)
    # our own window wasn't there yet when the places were written down
    assert Before.back({1: Was("DP-1", (0, 0, 800, 600))}, [a, mine], SCREENS) == [(1, (0, 0, 800, 600)), (2, (300, 90, 700, 500))]
    assert covered([a, mine]) is None
    assert covered([mine, a]) == (2, (300, 90, 700, 500))
    assert over([mine, a]) == (mine, [a]) and over([a, mine]) == (None, [])
    assert covered([mine, a._replace(hidden=True)]) is None
    assert covered([mine, a._replace(at=(1920, 0, 800, 600))]) is None         # beside it, on another monitor
