"""Starting a VM when its memory does not fit."""
import os
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
core = pytest.importorskip("virtmenu.core")
pytest.importorskip("gi")
from virtmenu import room  # noqa: E402

WIN = '<metadata><x:libosinfo xmlns:x="http://libosinfo.org/xmlns/libvirt/domain/1.0"><x:os id="http://microsoft.com/win/11"/></x:libosinfo></metadata>'


def vm(gib, more="", win=True):
    return ET.fromstring(f"<domain><name>w</name>{WIN if win else ''}<memory unit='GiB'>{gib}</memory>{more}</domain>")


def now(spare, vms=(), memory=0):
    return dict(spare=spare, vms=list(vms), memory=memory)


def test_what_is_left_for_one_more_vm():
    kib = {"MemTotal": 60 << 20, "MemAvailable": 50 << 20}
    assert core.spare_memory(kib, 0) == 49 * 1024
    assert core.spare_memory(kib, 32) == 26 * 1024, "the running VM may still take what it has not used yet"
    assert core.spare_memory(dict(kib, MemAvailable=1 << 19), 0) == 0


def test_a_vm_that_fits_just_starts():
    assert room.shortage(vm(16), now(16384)) is None and room.shortage(vm(16), now(None)) is None


def test_less_is_offered_when_it_does_not_fit():
    s = room.shortage(vm(32), now(26 * 1024 + 700, ["ubuntu"], 32))
    assert s["need"] == 32768 and s["fits"] == 26 * 1024
    question, why, less, whole = room.words("win11", s)
    assert "win11" in question and less == "Start with 26 GiB" and whole == "Start with all 32 GiB"
    assert "ubuntu holds 32 GiB" in why and "setting stays 32 GiB" in why and "should have" not in why


def test_a_warning_when_it_is_little_for_the_system():
    s = room.shortage(vm(8), now(3100))
    assert s["fits"] == 3072 and "Windows 11 should have 4 GiB or more" in room.words("w", s)[1]


@pytest.mark.parametrize("spare, more, win", [(1500, "", True), (300, "", False), (9000, "<maxMemory slots='4' unit='GiB'>64</maxMemory>", True),
                                               (9000, "<cpu><numa><cell id='0' memory='1'/></numa></cpu>", True)])
def test_no_offer_that_makes_no_sense(spare, more, win):
    s = room.shortage(vm(16, more, win), now(spare))
    assert s["fits"] == 0 and room.words("w", s)[2] == ""


def test_large_pages_are_set_aside_already():
    assert room.shortage(vm(16, "<memoryBacking><hugepages/></memoryBacking>"), now(2000)) is None


def test_the_saved_definition_is_not_touched():
    h, made = core.Host("qemu:///system"), []
    h.dom = h.keep_boot = lambda _x: None
    h.refuse_shared = lambda *_: None          # tested in test_disk_use.py
    h.xml = lambda _u: ET.fromstring("<domain><name>w</name><memory unit='GiB'>32</memory><currentMemory unit='KiB'>99</currentMemory></domain>")
    h.open = lambda: type("C", (), {"createXML": staticmethod(lambda x, _f: made.append(ET.fromstring(x)))})
    h.start_smaller("u", 4096)
    assert [(made[0].find(t).text, made[0].find(t).get("unit")) for t in ("memory", "currentMemory")] == [("4096", "MiB")] * 2
