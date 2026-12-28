"""Steps that several parts of the program share. Each has the differences between those parts as a parameter, and these tests hold on to them."""
import os
import sys
import urllib.error
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from virtmenu import bridge, details, drivers, gpu  # noqa: E402


def test_the_router_counts_only_behind_this_device_and_when_it_answers(monkeypatch):
    asked = []
    monkeypatch.setattr(bridge, "default_route", lambda: ("eno1", "192.168.1.1"))
    monkeypatch.setattr(gpu, "run", lambda *a, **_k: asked.append(a) or (0, ""))
    assert bridge.router_behind("eno1") == "192.168.1.1" and asked[0][-1] == "192.168.1.1"
    asked.clear()
    assert bridge.router_behind("wlan0") == "" and not asked, "another device is not even asked"
    monkeypatch.setattr(gpu, "run", lambda *_a, **_k: (1, ""))
    assert bridge.router_behind("eno1") == ""


def test_fedoras_page_fails_in_the_way_the_caller_wants(monkeypatch):
    def nobody(_url):
        raise urllib.error.URLError("no way there")
    monkeypatch.setattr(drivers, "_open", nobody)
    for fn in (drivers.latest, drivers.releases):
        with pytest.raises(gpu.GpuError, match="does not answer"):
            fn()
    with pytest.raises(OSError):                # fetch() says it in its own words
        drivers.address("0.1.302")


def test_a_size_of_the_memory_keeps_its_unit_when_it_is_the_same():
    root = ET.fromstring("<domain><memory unit='GiB'>4</memory></domain>")
    details.put_mib(root, "memory", 4096)
    assert root.find("memory").get("unit") == "GiB" and root.findtext("memory") == "4"
    details.put_mib(root, "memory", 2048)
    assert root.find("memory").get("unit") == "MiB" and root.findtext("memory") == "2048"
    details.put_mib(root, "currentMemory", 1024)
    assert root.findtext("currentMemory") == "1024", "also one that was not there"


def test_exchanged_elements_stand_where_the_old_ones_were():
    root = ET.fromstring("<d><a/><b n='1'/><c/><b n='2'/></d>")
    new = ET.fromstring("<x><b n='3'/><b n='4'/></x>")
    details.exchange(root, ("b",), new)
    assert [(e.tag, e.get("n")) for e in root] == [("a", None), ("b", "3"), ("b", "4"), ("c", None)]
    details.exchange(root, ("z",), ET.fromstring("<x><z/></x>"))
    assert root[-1].tag == "z" and len(new) == 2


def test_a_device_goes_back_without_its_old_place():
    d = gpu.without_place(ET.fromstring("<video><model type='vga'/><address type='pci'/></video>"))
    assert [e.tag for e in d] == ["model"]


def test_a_message_that_comes_in_pieces_is_read_whole():
    import socket
    import threading

    from virtmenu import wire
    a, b = socket.socketpair()
    threading.Thread(target=lambda: [a.sendall(x) for x in (b"ab", b"c", b"defgh")] and a.close(), daemon=True).start()
    assert wire.read(b, 4, OSError("gone")) == b"abcd"
    into = bytearray(4)
    wire.fill(b, memoryview(into), OSError("gone"))
    assert into == b"efgh"
    with pytest.raises(ConnectionError, match="ended by QEMU"):
        wire.read(b, 1, ConnectionError("ended by QEMU"))


def test_a_choice_for_one_vm_leaves_the_others():
    from virtmenu.spread import for_vm
    old = {"a": "x", "b": "y"}
    assert for_vm(old, "a", "z") == {"b": "y", "a": "z"} and old == {"a": "x", "b": "y"}
    assert for_vm(old, "a") == {"b": "y"} == for_vm(old, "a", "")
    assert for_vm(old, "a", "", empty_too=True) == {"b": "y", "a": ""}, "nothing was chosen on purpose, which is not the same as no choice"


def test_monitors_are_told_apart_in_other_units():
    from virtmenu.wall import middles, nearest_spot, paired
    here, there = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)], [(3840, 0, 3840, 2160), (0, 0, 3840, 2160)]
    assert middles(here) == [(0.25, 0.5), (0.75, 0.5)] and nearest_spot(middles(there), (0.25, 0.5)) == 1
    assert paired([(7, *there[0]), (8, *there[1])], dict(zip("LR", here))) == {7: "R", 8: "L"}
