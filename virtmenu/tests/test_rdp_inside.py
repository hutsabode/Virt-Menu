"""Remote Desktop in a VM: which address to use, and why it does not work."""
import shutil
import subprocess

import pytest

from virtmenu import rdp_inside
from virtmenu.gpu import GpuError


def test_addresses_inside_the_vm_are_not_tried_first(monkeypatch):
    way = {"172.17.0.1": "self", "10.8.0.2": "far", "192.168.1.7": "near"}
    monkeypatch.setattr(rdp_inside, "way_to", way.get)
    assert rdp_inside.reachable(list(way)) == ["192.168.1.7", "10.8.0.2"]


@pytest.mark.skipif(not shutil.which("ip"), reason="needs iproute2")
def test_this_computer_is_not_the_vm():
    assert rdp_inside.way_to("127.0.0.1") == "self" and rdp_inside.way_to("nonsense") == "far"


@pytest.mark.parametrize("said, word", [("NOBODY", "signed in"), ("OTHER", "not GNOME"), ("NOCERT", "could not be changed"), ("boom secret", "boom …")])
def test_why_remote_desktop_did_not_start(monkeypatch, said, word):
    class Agent:
        def __init__(self, _dom): pass
        def system(self): return "linux", "Ubuntu"
        def run(self, *_a, **_k): return 0, said
    monkeypatch.setattr(rdp_inside, "Agent", Agent)
    monkeypatch.setattr(rdp_inside, "reachable", lambda a: list(a))
    with pytest.raises(GpuError, match=word):
        rdp_inside.turn(None, True, ["127.0.0.1"], "u", "secret")


def test_the_port_comes_from_the_vm(monkeypatch):
    class Agent:
        def __init__(self, _dom): pass
        def system(self): return "linux", "Ubuntu"
        def run(self, *_a, **_k): return 0, "some words\nREADY 3390"
    monkeypatch.setattr(rdp_inside, "Agent", Agent)
    monkeypatch.setattr(rdp_inside, "reachable", lambda a: list(a))
    assert rdp_inside.turn(None, True, ["127.0.0.1"], "u", "secret") == ("127.0.0.1", 3390)


@pytest.mark.parametrize("script", [rdp_inside.GNOME, rdp_inside.GNOME_OFF, rdp_inside.GNOME_STATE])
def test_the_scripts_are_correct_shell(script):
    assert subprocess.run(["sh", "-n", "-c", script], capture_output=True).returncode == 0


@pytest.mark.parametrize("system, said, word", [("linux", "LOCKED\n", "locked"), ("linux", "NOBODY\n", "signed in"), ("linux", "OPEN\n", ""), ("windows", "", "")])
def test_why_remote_desktop_closed(monkeypatch, system, said, word):
    class Agent:
        def __init__(self, _dom): pass
        def system(self): return system, "a system"
        def run(self, *_a, **_k): return 0, said
    monkeypatch.setattr(rdp_inside, "Agent", Agent)
    why = rdp_inside.why_closed(None)
    assert word in why and bool(word) == bool(why)
