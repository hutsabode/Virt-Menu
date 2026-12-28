"""One graphics card for several VMs: every VM may keep it, and only the start sorts out whose turn it is."""
import json
import os
import sys
import types
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gpu import UUID, UUID2, Conn, fire, k  # noqa: E402, F401

from virtmenu import core, gpu  # noqa: E402

UUID3 = "11111111-2222-3333-4444-777777777777"
CARD, SOUND, SMALL = "0000:04:00.0", "0000:04:00.1", "0000:01:00.0"


@pytest.fixture
def pc(k):  # noqa: F811
    """Built-in graphics with the monitor, and two cards that wait for VMs."""
    k.add("0000:14:00.0", "1002:164e", 0x0300, 22, "amdgpu", True, "Raphael", display="DP-1")
    k.add(CARD, "1002:73bf", 0x0300, 15, "vfio-pci", False, "Radeon")
    k.add(SOUND, "1002:ab28", 0x0403, 16, "vfio-pci")
    k.add(SMALL, "10de:2507", 0x0300, 12, "vfio-pci", False, "RTX 3050")
    k.put("sys/class/iommu/dmar0/x", "")
    return k


def given(uuid, name, mode, *addrs):
    return dict(uuid=uuid, vm=name, mode=mode, devices=list(addrs))


def store(pc, *plans):
    pc.put(gpu.PLANS[1:], json.dumps({p["uuid"]: p for p in plans}))


@pytest.mark.parametrize("old", ["boot", "switch"])
@pytest.mark.parametrize("new", ["boot", "switch"])
def test_a_card_of_another_vm_is_never_refused(pc, old, new):
    store(pc, given(UUID2, "old", old, CARD, SOUND))
    _all, errors, warnings = gpu.review(given(UUID, "win11", new, CARD))
    assert not errors
    assert any(w.startswith("old has the same hardware and keeps it") for w in warnings)


def test_a_vm_that_was_set_up_elsewhere_is_named_too(pc):
    store(pc, given(UUID2, "real-name", "keep"))
    users = {CARD: {UUID2: "Its title", UUID: "itself"}}
    warnings = gpu.review(given(UUID, "win11", "boot", CARD), users=users)[2]
    assert any("Its title has the same hardware" in w for w in warnings) and not any("itself" in w for w in warnings)
    assert not any("same hardware" in w for w in gpu.review(given(UUID, "win11", "boot", SMALL), users=users)[2])


@pytest.mark.parametrize("old, new", [("switch", "boot"), ("boot", "switch"), ("boot", "boot")])
def test_the_setup_is_made_and_both_vms_keep_the_card(pc, old, new):
    store(pc, given(UUID2, "old", old, CARD, SOUND))
    conn = Conn()
    gpu.apply(given(UUID, "win11", new, CARD), conn)
    plans = gpu.load_plans()
    assert {p["mode"] for p in plans.values()} == {"switch"} and plans[UUID2]["devices"] == plans[UUID]["devices"] == [CARD, SOUND]
    assert conn.dom.xml.count("<hostdev") == 2
    assert CARD in gpu.current_text(gpu.UDEV_RULE)


def test_undo_for_one_leaves_the_card_to_the_other(pc):
    store(pc, given(UUID2, "old", "boot", CARD, SOUND))
    conn = Conn()
    gpu.apply(given(UUID, "win11", "boot", CARD), conn)
    gpu.undo(UUID, conn)
    assert list(gpu.load_plans()) == [UUID2] and CARD in gpu.current_text(gpu.UDEV_RULE) and "<hostdev" not in conn.dom.xml


class Vm:
    """A VM of libvirt, as far as hardware_users() asks."""

    def __init__(self, uuid, name, on, *addrs):
        self.uuid, self.n, self.on = uuid, name, on
        self.xml = "<domain><devices>" + "".join(f"<hostdev type='pci'><source>{ET.tostring(ET.Element('address', gpu._addr_attrs(a)), encoding='unicode')}</source></hostdev>"
                                                  for a in addrs) + "<hostdev type='usb'><source/></hostdev></devices></domain>"

    def UUIDString(self):
        return self.uuid

    def name(self):
        return self.n

    def isActive(self):
        return self.on

    def XMLDesc(self, _flags=0):
        return self.xml


def test_only_running_vms_with_the_same_hardware_are_in_the_way():
    vms = [Vm(UUID, "new", False, CARD, SOUND), Vm(UUID2, "old", True, CARD, SOUND), Vm(UUID3, "off", False, CARD), Vm("4", "other", True, SMALL)]
    host = core.Host.__new__(core.Host)
    host.open = lambda: types.SimpleNamespace(listAllDomains=lambda *_: vms)
    host.xml = lambda uuid: ET.fromstring(next(v.xml for v in vms if v.uuid == uuid))
    assert {u: (n, sorted(a)) for u, (n, a) in host.in_the_way(UUID).items()} == {UUID2: ("old", [CARD, SOUND])}
    assert host.hardware_users(UUID)[CARD] == {UUID2: ("old", True), UUID3: ("off", False)}


@pytest.mark.parametrize("mode", ["boot", "switch"])
def test_a_running_vm_can_be_set_up_for_its_next_start(pc, mode, capsys):
    """Hollis's case: Windows is being installed in one VM, and two others that are off had its card reserved by an older version."""
    store(pc, given(UUID2, "studio", "boot", CARD, SOUND), given(UUID3, "win11-2", "boot", SMALL, CARD, SOUND))
    conn = Conn()
    conn.dom.on = True
    before = pc.drivers()
    assert not gpu.apply(given(UUID, "win11", mode, CARD), conn)
    assert conn.dom.xml.count("<hostdev") == 2 and pc.drivers() == before and len(gpu.load_plans()) == 3
    assert gpu.NEXT_START in capsys.readouterr().out


def test_a_running_vm_that_gets_the_card_only_at_its_next_start_is_not_in_the_way():
    later, new = Vm(UUID2, "later", True, CARD), Vm(UUID, "new", False, CARD)
    later.XMLDesc = lambda flags=0: later.xml if flags else "<domain><devices/></domain>"
    host = core.Host.__new__(core.Host)
    host.open = lambda: types.SimpleNamespace(listAllDomains=lambda *_: [later, new])
    host.xml = lambda uuid: ET.fromstring(new.xml)
    assert host.in_the_way(UUID) == {} and host.hardware_users(UUID)[CARD] == {UUID2: ("later", True)}


def test_setups_of_an_older_version_change_over_by_themselves(pc):
    """Nothing is written and no restart is needed: the rule for udev is the same, letter for letter, and the VM takes its card at the start."""
    old = {p["uuid"]: p for p in (given(UUID, "studio", "boot", CARD, SOUND), given(UUID3, "win11-2", "boot", SMALL, CARD, SOUND))}
    store(pc, *old.values())
    assert {p["mode"] for p in gpu.load_plans().values()} == {"switch"}
    assert gpu.system_files(gpu.load_plans(), gpu.scan())[gpu.UDEV_RULE][0] == gpu.udev_rules([SMALL, CARD, SOUND], gpu.scan())
    before = pc.drivers()
    fire("prepare", "begin")
    assert pc.drivers() == before and "display-manager.service" in pc.units
    fire("release", "end")
    assert pc.drivers() == before


def test_other_hardware_is_never_kept_from_ubuntu(pc):
    """A network card goes to the VM when it starts and comes back afterwards."""
    pc.add("0000:05:00.0", "8086:15f3", 0x0200, 5, "igc")
    gpu.apply(given(UUID, "win11", "switch", CARD, "0000:05:00.0"), Conn())
    assert "05:00.0" not in gpu.current_text(gpu.UDEV_RULE)
    fire("prepare", "begin")
    assert pc.drivers()["0000:05:00.0"] == "vfio-pci"
    fire("release", "end")
    assert pc.drivers()["0000:05:00.0"] == "igc"
