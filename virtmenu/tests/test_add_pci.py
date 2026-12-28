"""Add hardware, Host PCI device: a VM that exists already gets the whole IOMMU group, too."""
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("gi")
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("GtkSource", "4")
from gi.repository import Gtk  # noqa: E402

if not Gtk.init_check()[0]:
    pytest.skip("needs a display", allow_module_level=True)
pytest.importorskip("libvirt")
from test_pick_hardware import CARD, NIC, NVME, WIFI, devs  # noqa: E402,F401
from virtmenu import add_pci, core, gpu  # noqa: E402
from virtmenu.pick_hardware import HardwarePicker  # noqa: E402

VM = ET.fromstring("<domain><devices><video><model type='virtio'/></video></devices></domain>")


def test_a_pick_takes_the_group_and_keeps_the_old_setup(devs):  # noqa: F811
    old = dict(uuid="u", vm="games", mode="switch", devices=[WIFI], hide_kvm=True, window=dict(mib=64, size="1920x1080", link="x"), rom={WIFI: "/r", CARD: "/gone"})
    d = add_pci.with_more(old, VM, [NIC], devs, "u", "games")
    assert d["devices"] == [NVME, NIC, WIFI]                    # the group of the network card, and what the VM had
    assert d["hide_kvm"] and d["window"] == dict(mib=64, size="1920x1080", private=True) and d["rom"] == {WIFI: "/r"}
    assert not gpu.review(d, devs, plans={})[1]


def test_a_setup_that_only_shows_the_picture_gives_no_devices(devs):  # noqa: F811
    old = dict(uuid="u", vm="games", mode="keep", devices=[CARD], window=dict(mib=64, size="1920x1080"))
    assert add_pci.with_more(old, VM, [WIFI], devs, "u", "games")["devices"] == [WIFI]


def test_only_a_single_harmless_device_goes_in_at_once(devs):  # noqa: F811
    assert add_pci.can_go_in_now(devs, [WIFI])
    assert not add_pci.can_go_in_now(devs, [NVME, NIC]) and not add_pci.can_go_in_now(devs, [CARD])


def test_what_the_vm_has_is_marked_and_not_ticked(devs):  # noqa: F811
    p = HardwarePicker(devs, every=True, has={NVME})
    assert NVME not in p.ticks and p.chosen() == []
    p.ticks[NIC].clicked()                                      # half of its group is in the VM already
    assert p.chosen() == [NIC]


class Conn:
    """libvirt's list of a computer with a bridge in the same group."""
    CLASSES = {"pci_0000_00_01_0": "0x060400", "pci_0000_01_00_0": "0x030000", "pci_0000_01_00_1": "0x040300"}

    def nodeDeviceLookupByName(self, name):
        self.name = name
        return self

    def XMLDesc(self, _flags):
        group = "".join(f"<address domain='0x0000' bus='0x{n[9:11]}' slot='0x{n[12:14]}' function='0x{n[15]}'/>" for n in self.CLASSES)
        return f"<device><name>{self.name}</name><capability type='pci'><class>{self.CLASSES[self.name]}</class><iommuGroup number='1'>{group}</iommuGroup></capability></device>"


def test_the_group_on_another_computer(monkeypatch):
    h = core.Host.__new__(core.Host)
    monkeypatch.setattr(core.Host, "open", lambda self: Conn())
    assert h.node_group("pci_0000_01_00_0") == ["pci_0000_01_00_0", "pci_0000_01_00_1"]
    assert core.pci_of_node("pci_0000_01_00_1") == "0000:01:00.1"


def test_half_a_group_is_taken_back(monkeypatch):
    h, kept = core.Host.__new__(core.Host), []

    def add(self, uuid, flag, value, live):
        if value == "b":
            raise core.HostError("no")
    monkeypatch.setattr(core.Host, "xml", lambda self, uuid: VM)
    monkeypatch.setattr(core.Host, "define", lambda self, x: kept.append(x))
    monkeypatch.setattr(core.Host, "add_device", add)
    with pytest.raises(core.HostError):
        h.add_devices("u", "hostdev", ["a", "b"])
    assert kept == [VM]
