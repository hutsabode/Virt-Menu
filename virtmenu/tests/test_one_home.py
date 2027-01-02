"""Every setup has one home: what a passthrough setup takes over from other pages, and that no page and no text leads to one that is gone."""
import glob
import os
import re
import types
import xml.etree.ElementTree as ET

import pytest

from virtmenu import details, gpu_pages, jobs, menu, virtual_screen, vm_hardware

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARD, SECOND = "0000:01:00.0", "0000:02:00.0"
KEYS = dict(vendor="046d", product="c52b", name="Receiver", what="keyboard and mouse", used="")
CAMERA = dict(vendor="1111", product="2222", name="Camera", what="", used="")


def vm(video="virtio", usb=()):
    """A VM's definition with this emulated chip and these USB devices."""
    own = "".join(f"<hostdev type='usb'><source><vendor id='0x{v}'/><product id='0x{p}'/></source></hostdev>" for v, p in usb)
    return ET.fromstring(f"<domain><devices><video><model type='{video}'/></video>{own}</devices></domain>")


@pytest.fixture
def cards(monkeypatch):
    """Two graphics cards and two USB devices in this computer."""
    devs = {a: types.SimpleNamespace(addr=a, is_gpu=True) for a in (CARD, SECOND)}
    monkeypatch.setattr(gpu_pages.gpu, "gpus", lambda d: list(d.values()))
    monkeypatch.setattr(gpu_pages, "usb_devices", lambda: [KEYS, CAMERA])
    return devs


@pytest.mark.parametrize("old, video, turns, style, gone", [
    ({}, "virtio", True, "auto", True), ({}, "virtio", True, "single", True), ({}, "virtio", False, "auto", False), ({}, "virtio", True, "custom", False),
    ({"no_video": True}, "none", True, "custom", True),         # it stays away
    ({"no_video": True}, "virtio", True, "custom", False),      # the person turned it on again since then
    ({"no_video": False}, "virtio", True, "single", False)])
def test_the_virtual_screen_stays_as_it_was_chosen(old, video, turns, style, gone):
    assert gpu_pages.without_screen(old, vm(video), turns, style) is gone


def got(*args):
    return {(u["vendor"], u["product"]) for u in gpu_pages.usb_along(*args)}


def test_a_vm_that_takes_the_last_card_gets_the_keyboard(cards):
    keys = {("046d", "c52b")}
    assert got({}, vm(), True, "custom", [CARD, SECOND], cards) == keys
    assert got({}, vm(), True, "single", [CARD], cards) == keys
    assert got({}, vm(), True, "custom", [CARD], cards) == set()            # Ubuntu keeps a card, and with it the keyboard
    assert got({}, vm(), False, "multi", [CARD], cards) == set()


def test_a_setup_made_again_keeps_the_usb_devices_that_the_vm_has(cards):
    """Also one that is not plugged in now. A keyboard that the person took out does not come back."""
    assert got({"mode": "switch"}, vm(usb=[("1111", "2222"), ("3333", "4444")]), True, "single", [CARD], cards) == {("1111", "2222"), ("3333", "4444")}


def test_no_text_or_page_leads_to_one_that_is_gone():
    for path in glob.glob(os.path.join(HERE, "virtmenu", "*.py")):
        text = open(path, encoding="utf-8").read()
        assert not re.search(r'f"(media|devxml|hw|more|add|performance)\|', text), path
        assert "Discs, floppies, sticks" not in text, path


def test_what_leads_elsewhere_leads_to_a_page():
    """The pages that the AI's jobs name exist."""
    known = set(menu.VM_NODES)
    for node in [j[1] for j in jobs.JOBS.values()]:
        kind, _at, *rest = node.split("|")
        assert kind in known, node
        assert kind != "hardware" or rest[0] in (*(k for k, _t, _i in vm_hardware.TOP), *vm_hardware.WITHOUT, "firmware"), node


@pytest.mark.parametrize("flag, group", [("disk", "disks"), ("interface", "network"), ("hostdev", "cards"), ("sound", "look"), ("filesystem", "other"), ("tpm", "other"), ("watchdog", "")])
def test_a_new_device_is_shown_with_its_kind(flag, group):
    assert details.kind_of(flag) == group


def test_the_words_for_the_virtual_screen_cover_every_state():
    assert set(virtual_screen.WHAT) == {virtual_screen.ON, virtual_screen.SOUND, virtual_screen.OFF}
