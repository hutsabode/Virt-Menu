"""A card that counts as taken although no VM runs with it, and a start without the card."""
import json
import os
import subprocess
import sys
import time
import types
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gpu import DOM, UUID, UUID2, Conn, fire, k  # noqa: E402, F401

from virtmenu import core, gpu  # noqa: E402

CARD, SOUND, OTHER = "0000:04:00.0", "0000:04:00.1", "0000:01:00.0"
TAKEN = f"Requested operation is not valid: PCI device {CARD} is in use by driver QEMU, domain %s"
PAUSE = time.sleep                              # the simulated kernel turns the real one off
BUSY = "internal error: qemu unexpectedly closed the monitor: vfio 0000:04:00.0: failed to open /dev/vfio/15: Device or resource busy"


@pytest.fixture
def pc(k):  # noqa: F811
    """Built-in graphics for Ubuntu, and a card for VMs that nothing reserved, so that Ubuntu's driver has it."""
    k.add("0000:14:00.0", "1002:164e", 0x0300, 22, "amdgpu", True, "Raphael", display="DP-1")
    k.add(CARD, "1002:73bf", 0x0300, 15, "amdgpu", False, "Radeon")
    k.add(SOUND, "1002:ab28", 0x0403, 16, "snd_hda_intel")
    k.put("sys/class/iommu/dmar0/x", "")
    return k


def vm_xml(*addrs, more=""):
    own = "".join(f"<hostdev type='pci'><source>{ET.tostring(ET.Element('address', gpu._addr_attrs(a)), encoding='unicode')}</source></hostdev>" for a in addrs)
    return f"<domain><name>new</name><uuid>{UUID}</uuid><memory>1</memory><devices>{own}{more}</devices></domain>"


def host(running, xml=None, uri="qemu:///system"):
    """A Host with these running VMs {uuid: name}. made: what createXML() got."""
    h = core.Host(uri)
    h.made = []
    vms = [types.SimpleNamespace(UUIDString=lambda u=u: u, name=lambda n=n: n) for u, n in running.items()]
    h.open = lambda: types.SimpleNamespace(listAllDomains=lambda *_: vms, createXML=lambda x, _f: h.made.append(ET.fromstring(x)))
    h.xml = lambda _u: ET.fromstring(xml or vm_xml(CARD, SOUND))
    return h


@pytest.fixture
def processes(monkeypatch):
    """The QEMU processes, a list that a test fills."""
    out = []
    monkeypatch.setattr(gpu, "qemu_processes", lambda: out)
    return out


def test_a_vm_that_really_runs_is_not_called_a_leftover(pc, processes):
    assert host({UUID2: "old"}).held(TAKEN % "old", UUID) is None
    assert host({}).held("some other error", UUID) is None
    assert host({}, uri="qemu+ssh://x/system").held(TAKEN % "old", UUID) is None        # nothing is known about the cards over there


@pytest.mark.parametrize("named, running", [("old", {}), ("new", {}), ("old", {"9": "third"})])
def test_a_note_of_libvirt_about_a_vm_that_is_off(pc, processes, named, running):
    e = host(running).held(TAKEN % named, UUID)
    assert isinstance(e, core.CardHeld) and e.addrs == [CARD, SOUND] and e.pids == [] and f"a note that {named} is using it" in str(e) and "Radeon" in str(e)


def test_a_lost_process_is_named(pc, processes):
    processes += [(41, UUID2, "old", {CARD}), (42, "9", "runs", {CARD}), (43, "8", "elsewhere", {OTHER})]
    e = host({"9": "runs"}).held(BUSY, UUID)
    assert e.pids == [41] and "old (process 41)" in str(e) and "Unsaved work in it is lost" in str(e)
    processes.clear()
    assert "could not find" in str(host({}).held(BUSY, UUID))


def test_begin_passes_it_on(pc, processes):
    def start():
        raise core.libvirt.libvirtError("x")
    h = host({})
    h.refuse_shared = lambda *_: None          # tested in test_disk_use.py
    h.held = lambda e, uuid: core.CardHeld("words", [CARD]) if uuid else None
    with pytest.raises(core.CardHeld, match="words"):
        h.begin(start, UUID)
    with pytest.raises(core.libvirt.libvirtError):
        h.begin(start)


@pytest.fixture
def stray(tmp_path):
    """A process that looks like QEMU with the card."""
    p = subprocess.Popen(["qemu-system-x86_64", "-c", "sleep 60; :", "-name", "guest=old,debug-threads=on", "-uuid", UUID2, "-device",
                          '{"driver":"vfio-pci","host":"0000:04:00.0","id":"hostdev0"}', "-device", "vfio-pci,host=01:00.0"], executable="/bin/sh")
    PAUSE(0.2)
    yield p
    p.kill()
    p.wait()


def test_processes_are_read_and_only_the_right_ones_are_ended(pc, stray, monkeypatch):
    assert (stray.pid, UUID2, "old", {CARD, OTHER}) in gpu.qemu_processes()
    bystander = subprocess.Popen(["sleep", "60"])
    pc.units.add("libvirtd.service")
    monkeypatch.setattr(gpu.time, "sleep", lambda _s: (PAUSE(0.02), stray.poll()))      # the parent has to notice the end
    gpu.let_go([CARD], [stray.pid, bystander.pid])
    assert stray.poll() is not None and bystander.poll() is None
    bystander.kill()
    bystander.wait()
    assert ("systemctl", "restart", "libvirtd.service") in pc.calls and ("systemctl", "restart", "virtqemud.service") not in pc.calls
    with pytest.raises(gpu.GpuError):
        gpu.let_go(["../x"])


def test_starting_once_without_the_card(monkeypatch):
    monkeypatch.setattr(core.Host, "refuse_shared", lambda *_: None)          # tested in test_disk_use.py
    h = host({}, vm_xml(CARD, SOUND, OTHER, more="<video><model type='none'/></video>"))
    h.start_once(UUID, 0, [CARD])
    d = h.made[0].find("devices")
    assert [gpu._hostdev_addr(x) for x in d.findall("hostdev")] == [OTHER]        # the sound goes with its card, another card stays
    assert [v.find("model").get("type") for v in d.findall("video")] == ["vga"] and d.find("graphics").get("listen") == "127.0.0.1"
    assert h.made[0].findtext("memory") == "1"
    h = host({}, vm_xml(CARD, more="<video><model type='virtio'/></video><graphics type='spice'/>"))
    h.start_once(UUID, 2048, [CARD])
    d = h.made[0].find("devices")
    assert d.find("video/model").get("type") == "virtio" and len(d.findall("graphics")) == 1 and h.made[0].findtext("memory") == "2048"


@pytest.mark.parametrize("mode", ["boot", "switch"])
def test_a_start_without_the_card_leaves_it_alone(pc, mode):
    """Also when another VM is using it: this start has nothing to do with the card."""
    gpu.apply(dict(uuid=UUID, vm="win11", mode=mode, devices=[CARD]), Conn())
    before = pc.drivers()
    gpu.hook(["win11", "prepare", "begin", "-"], DOM)
    assert pc.drivers() == before and not os.path.exists(gpu.state_path(UUID))


def test_a_card_that_fell_back_to_ubuntu_is_taken_and_stays_with_the_vms(pc, monkeypatch):
    """Ubuntu leaves the card alone from the next start of the computer, so it does not get it back in between. The desktop would open it again."""
    gpu.apply(dict(uuid=UUID, mode="switch", devices=[CARD]), Conn())
    fire("prepare", "begin")
    assert pc.drivers()[CARD] == pc.drivers()[SOUND] == "vfio-pci" and "display-manager.service" in pc.units
    fire("release", "end")
    assert pc.drivers()[CARD] == pc.drivers()[SOUND] == "vfio-pci"


def test_without_the_rule_ubuntu_gets_the_card_back(pc):
    """The person skipped the file for udev, or started once with virtmenu_off. Then Ubuntu uses the card between the VMs."""
    gpu.apply(dict(uuid=UUID, mode="switch", devices=[CARD]), Conn())
    before = pc.drivers()
    pc.put("proc/cmdline", "quiet virtmenu_off")
    fire("prepare", "begin")
    fire("release", "end")
    assert pc.drivers() == before


def test_a_card_that_a_vm_has_borrowed_is_not_judged_by_its_missing_monitor(pc):
    """All monitors are on the only card for VMs. While a VM has it, it shows none, and then a setup for a second VM must not take it from Ubuntu for good."""
    pc.put("sys/bus/pci/devices/0000:14:00.0/drm/card0/card0-DP-1/status", "disconnected\n")
    plan = {UUID: dict(uuid=UUID, vm="win11", mode="switch", devices=[CARD])}
    assert gpu.idle_cards(plan, gpu.scan()) == [CARD]
    gpu.save_state(UUID, dict(uuid=UUID, vm="win11", drivers={CARD: "amdgpu"}, modules=[], services=[]))
    assert gpu.idle_cards(plan, gpu.scan()) == []
