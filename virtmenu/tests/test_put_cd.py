"""Put in a CD: which drive a disc goes into, and what happens to a VM without one."""
import types
import xml.etree.ElementTree as ET

import pytest

from virtmenu import core, media_pages

OURS = core.HELPER_DISC


def cd(target, path):
    return dict(kind="cdrom", target=target, path=path)


@pytest.mark.parametrize("found, drive", [
    ([], ""), ([dict(kind="floppy", target="fda", path="")], ""),                     # no CD drive: it gets one
    ([cd("sda", "")], "sda"), ([cd("sda", "/a.iso"), cd("sdb", "")], "sdb"),          # an empty one comes first
    ([cd("sda", "/a.iso"), cd("sdb", "/b.iso")], "sdb"),                              # swapped
    ([cd("sda", OURS)], ""), ([cd("sda", "/a.iso"), cd("sdb", OURS)], "sda")])        # our own disc stays in
def test_which_drive_a_disc_goes_into(found, drive):
    done = []
    host = types.SimpleNamespace(media=lambda _u: found, change_media=lambda _u, t, p: done.append((t, p)), new_usb_drive=lambda _u, p: done.append(("", p)))
    core.Host.put_disc(host, "u", "/new.iso")
    assert done == [(drive, "/new.iso")]


def test_a_disc_that_is_in_already_stays():
    host = types.SimpleNamespace(media=lambda _u: [cd("sda", "/a.iso"), cd("sdb", "")])
    core.Host.put_disc(host, "u", "/a.iso")


@pytest.mark.parametrize("path, kind, key", [("/a.iso", "file", "file"), ("/dev/sr0", "block", "dev")])
def test_a_new_drive_for_an_image_and_for_a_real_cd(path, kind, key):
    given = []
    dom = types.SimpleNamespace(isActive=lambda: True, attachDeviceFlags=lambda xml, _f: given.append(ET.fromstring(xml)))
    host = types.SimpleNamespace(xml=lambda _u: ET.fromstring("<domain><devices/></domain>"), dom=lambda _u: dom, refuse_plugging=lambda *_: None)
    core.Host.new_usb_drive(host, "u", path)
    assert given[0].get("type") == kind and given[0].find("source").attrib == {key: path} and given[0].find("target").get("bus") == "usb"
    assert given[0].find("target").get("removable") == "on"       # or QEMU would not let the disc be changed


@pytest.mark.parametrize("removable, on, plugged", [("", True, True), ("removable='on'", True, False), ("", False, False)])
def test_a_usb_drive_that_cannot_let_go_of_its_disc_is_plugged_in_again(removable, on, plugged):
    """Those of older versions refused every change while the VM ran."""
    done = []
    dom = types.SimpleNamespace(isActive=lambda: on, attachDeviceFlags=lambda xml, _f: done.append(("attach", xml)), updateDeviceFlags=lambda xml, _f: done.append(("update", xml)))
    root = f"<domain><devices><disk type='file' device='cdrom'><source file='/a.iso'/><target dev='sdb' bus='usb' {removable}/></disk></devices></domain>"
    host = types.SimpleNamespace(xml=lambda _u: ET.fromstring(root), dom=lambda _u: dom, refuse_plugging=lambda *_: None, unplug_stick=lambda *_: done.append(("unplug", "")))
    core.Host.change_media(host, "u", "sdb", "/b.iso")
    assert [what for what, _xml in done] == (["unplug", "attach"] if plugged else ["update"]) and "/b.iso" in done[-1][1]
    assert not plugged or 'removable="on"' in done[-1][1]


def test_long_names_keep_their_end():
    assert media_pages.short("/x/a.iso") == "a.iso"
    a, b = (media_pages.short(f"/x/a-very-long-name-of-a-game-disc-{i}.iso") for i in (1, 2))
    assert len(a) <= 24 and a != b


@pytest.mark.parametrize("bus, unplugged", [("usb", True), ("sata", False)])
def test_a_usb_drive_goes_with_its_disc(bus, unplugged):
    """A VM with an empty CD drive on USB does not start. In 1.35.0 taking out a CD left one behind."""
    done = []
    dom = types.SimpleNamespace(isActive=lambda: False, updateDeviceFlags=lambda *_: done.append("update"))
    root = f"<domain><devices><disk type='file' device='cdrom'><source file='/a.iso'/><target dev='sdb' bus='{bus}' removable='on'/></disk></devices></domain>"
    host = types.SimpleNamespace(xml=lambda _u: ET.fromstring(root), dom=lambda _u: dom, refuse_plugging=lambda *_: None, unplug_stick=lambda *_: done.append("unplug"))
    core.Host.change_media(host, "u", "sdb", "")
    assert done == ["unplug" if unplugged else "update"]


def test_empty_usb_drives_go_before_the_start():
    out = []
    drives = "".join(f"<disk type='file' device='cdrom'>{source}<target dev='{dev}' bus='{bus}'/></disk>" for dev, bus, source in
                     (("sda", "sata", ""), ("sdb", "usb", ""), ("sdc", "usb", "<source file='/a.iso'/>")))
    dom = types.SimpleNamespace(name=lambda: "x", UUIDString=lambda: "u", detachDeviceFlags=lambda xml, _f: out.append(ET.fromstring(xml).find("target").get("dev")))
    core.Host.drop_empty_usb_drives(types.SimpleNamespace(xml=lambda _u: ET.fromstring(f"<domain><devices>{drives}</devices></domain>")), dom)
    assert out == ["sdb"]
