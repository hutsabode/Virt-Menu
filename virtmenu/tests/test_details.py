"""The hardware list of a VM, the XML of its parts, and the parts of a new VM."""
import json
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("gi")
from virtmenu import ai_pages, core, details  # noqa: E402

VM = """<domain type='kvm'><name>a</name><uuid>1</uuid><memory>5</memory><vcpu>2</vcpu><os><type>hvm</type></os><devices>
<emulator>/x</emulator><controller type='usb' index='0'/><disk device='disk'><target dev='vda'/></disk><disk device='cdrom'><target dev='sda'/></disk>
<interface type='network'><mac address='52:54:00:00:00:01'/><source network='default'/></interface><input type='mouse'/><input type='tablet'/>
<hostdev type='pci'><source><address domain='0x0000' bus='0x0a' slot='0x00' function='0x1'/></source></hostdev></devices></domain>"""


def test_the_list_has_every_device_in_order():
    keys = [k for k, _t, _i in details.hardware(ET.fromstring(VM), False)]
    assert keys == ["overview", "cpu", "memory", "firmware", "boot", "disk-vda", "disk-sda", "interface-52:54:00:00:00:01", "hostdev-0000:0a:00.1", "input-1", "input-2", "controller-1"]


def test_names_of_devices_stay_when_another_one_goes():
    devs = ET.fromstring(VM).find("devices")
    before = details.device_keys(list(devs))
    devs.remove(devs.findall("disk")[0])
    assert details.device_keys(list(devs)) == [k for k in before if k != "disk-vda"]


@pytest.mark.parametrize("tags,kinds", [(("vcpu", "memory"), ()), ((), ("disk",)), (("os",), ("interface",))])
def test_a_part_put_back_unchanged_changes_nothing(tags, kinds):
    root = ET.fromstring(VM)
    part = details.take_part(root, tags, kinds)
    assert sorted(ET.tostring(e).strip() for e in details.put_part(ET.fromstring(VM), tags, part, kinds).iter() if not len(e)) == \
        sorted(ET.tostring(e).strip() for e in root.iter() if not len(e))


def test_a_part_takes_only_what_belongs_to_it():
    root = ET.fromstring(VM)
    new = details.put_part(root, (), ET.fromstring("<domain><devices><disk device='disk'><target dev='vdb'/></disk></devices></domain>"), ("disk",))
    assert [t.get("dev") for t in new.findall("devices/disk/target")] == ["vdb"] and new.find("devices/interface") is not None
    for bad in ("<domain><devices><interface/></devices></domain>", "<domain><os/></domain>", "<disk/>"):
        with pytest.raises(core.HostError):
            details.put_part(ET.fromstring(VM), (), ET.fromstring(bad), ("disk",))


def test_the_ai_hears_what_is_chosen_now():
    now = dict(name="n", system="windows11", memory=24, vcpus=6, size=300, desktop="", network="none", cards=["b"])
    cards = [dict(addr="a"), dict(addr="b")]
    for talk in ((), (("you", "x", "x"), ("assistant", "y", json.dumps(dict(reply="y", vm=dict(name="old", memory_gib=8)))))):
        vm = json.loads(ai_pages.with_present(talk, now, cards)[-1][2])["vm"]
        assert (vm["name"], vm["memory_gib"], vm["graphics_card"], vm["internet"]) == ("n", 24, "card2", False)


def test_a_passed_through_card_is_listed_by_maker_and_what_it_does(monkeypatch):
    from types import SimpleNamespace as Dev
    pci = "<hostdev type='pci'><source><address domain='0x0000' bus='0x{}' slot='0x00' function='0x{}'/></source></hostdev>"

    def dev(addr, vendor, cls):
        return addr, Dev(addr=addr, vendor=vendor, cls=cls, is_gpu=cls == 0x0300, name="long name")
    there = dict([dev("0000:01:00.0", "10de", 0x0300), dev("0000:01:00.1", "10de", 0x0403), dev("0000:04:00.0", "1002", 0x0300), dev("0000:07:00.0", "144d", 0x0108),
                  dev("0000:09:00.0", "10de", 0x0300)])
    monkeypatch.setattr(details.gpu, "scan", lambda: there)

    def names(*at):
        root = details.core.ET.fromstring("<domain><devices><sound model='ich9'/>" + "".join(pci.format(*a) for a in at) + "</devices></domain>")
        return [t for k, t, _i in details.hardware(root, True) if k.startswith("hostdev")]
    assert names(("01", 0), ("01", 1), ("04", 0)) == ["Graphics Card: NVIDIA", "Sound Card: NVIDIA", "Graphics Card: AMD"]
    assert names(("01", 0), ("09", 0)) == ["Graphics Card: NVIDIA (01:00.0)", "Graphics Card: NVIDIA (09:00.0)"]
    assert names(("07", 0)) == ["long name (07:00.0)"]
