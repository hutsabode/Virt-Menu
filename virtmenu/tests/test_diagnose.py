"""Finding out what is wrong with a VM: the comparison, the way back, and what the AI may say. The sound lines are those of a Windows VM that crackled."""
import copy
import xml.etree.ElementTree as ET

import pytest

from virtmenu import diagnose

HEAD = "<domain type='kvm' xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'><name>%s</name><uuid>%s</uuid>"
BAD = HEAD % ("bad", "1") + """<vcpu>8</vcpu><clock offset='localtime'><timer name='rtc' tickpolicy='catchup'/><timer name='hpet' present='yes'/></clock><devices>
<interface type='bridge'><mac address='52:54:00:00:00:01'/></interface>
<audio id='1' type='pipewire' runtimeDir='/run/user/1000'><input mixingEngine='no' latency='20000'/><output mixingEngine='no' latency='20000'/></audio></devices></domain>"""
GOOD = HEAD % ("good", "2") + """<vcpu>12</vcpu><clock offset='localtime'><timer name='hpet' present='no'/><timer name='rtc' tickpolicy='catchup'/></clock><devices>
<interface type='bridge'><mac address='52:54:00:00:00:02'/></interface><audio id='1' type='pipewire' runtimeDir='/run/user/1000'/></devices>
<qemu:commandline><qemu:env name='PIPEWIRE_LATENCY' value='256/48000'/></qemu:commandline></domain>"""


@pytest.fixture
def pair():
    return ET.fromstring(BAD), ET.fromstring(GOOD)


def test_it_finds_the_settings_that_made_the_sound_crackle(pair):
    found = diagnose.differences(*pair, "sound")
    assert {"mixingEngine", "latency"} <= {d.key for d in found if d.near and d.copies}
    # playing and recording are one line, and the order of the timers, the MAC address and the UUID are no difference
    assert len([d for d in found if d.key == "latency"]) == 1 and not [d for d in found if "mac" in d.name() or "rtc" in d.name()]
    assert "bad has 20000, good doesn't set it, so QEMU's own 46440 counts" in next(d for d in found if d.key == "latency").text("bad", "good")


def test_a_default_that_is_written_out_is_no_difference(pair):
    _bad, good = pair
    same = copy.deepcopy(good)
    ET.SubElement(same.find("devices/audio"), "output", latency="46440", mixingEngine="yes")
    assert not diagnose.differences(same, good, "sound")


def test_copying_changes_only_what_was_chosen_and_can_be_undone(pair):
    bad, good = pair
    was = {k: v for a in diagnose.AREAS.values() for k, v in diagnose.settings(bad, a[2] + a[3]).items()}
    before = diagnose.copy_from(bad, diagnose.differences(bad, good, "sound"))
    left = diagnose.differences(bad, good, "sound")
    assert [d.name() for d in left] == ["vcpu"] and bad.findtext("vcpu") == "8"         # the size of a VM is not copied
    assert diagnose.undo(bad, before) == len(before)
    assert {k: v for a in diagnose.AREAS.values() for k, v in diagnose.settings(bad, a[2] + a[3]).items()} == was


def test_undo_leaves_what_the_person_changed_since(pair):
    bad, good = pair
    before = diagnose.copy_from(bad, [d for d in diagnose.differences(bad, good, "sound") if d.key == "latency"])
    ET.SubElement(bad.find("devices/audio"), "output", latency="80000") if bad.find("devices/audio/output") is None else bad.find("devices/audio/output").set("latency", "80000")
    diagnose.undo(bad, before)
    assert bad.find("devices/audio/output").get("latency") == "80000" and bad.find("devices/audio/input").get("latency") == "20000"


def test_the_ai_can_only_point_at_real_differences(pair):
    found = diagnose.differences(*pair, "sound")
    assert diagnose.schema(found)["properties"]["likely"]["items"]["enum"] == list(range(1, len(found) + 1))
    assert diagnose.picked({"likely": [2, 2, 99]}, found) == [found[1]] and diagnose.picked({"likely": []}, found) == []


def test_the_most_similar_vm_comes_first(pair):
    bad, good = pair
    spice = ET.fromstring(GOOD.replace("type='pipewire'", "type='spice'"))
    assert diagnose.closest(bad, [spice, good], "sound") == [good, spice]
