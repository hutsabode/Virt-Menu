"""One more screen for a VM, added by hand. See virtmenu/more_screens.py."""
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("gi")
more = pytest.importorskip("virtmenu.more_screens")
from virtmenu import virtual_screen  # noqa: E402


def vm(devices):
    return ET.fromstring(f"<domain><os><type machine='q35'>hvm</type></os><devices>{devices}</devices></domain>")


def test_each_time_one_more():
    root = vm("<graphics type='spice'/><video><model type='virtio' heads='1' primary='yes'/></video>")
    for n in (2, 3):
        more.add(root)
        assert more.virtual(root) == n
    first, *others = root.findall("devices/video/model")
    assert first.get("primary") == "yes" and all(m.get("type") == "virtio" and m.get("primary") is None for m in others)


def test_one_that_was_turned_off_comes_back_first():
    root = vm("<graphics type='spice'/><video><model type='virtio' heads='1' primary='yes'/></video>")
    virtual_screen.change(root, virtual_screen.OFF)
    assert more.virtual(root) == 0
    more.add(root)
    assert more.virtual(root) == 1 and root.find("devices/video/model").get("primary") == "yes"


def test_a_request_waits_until_the_list_of_vms_is_here():
    """Right after the start no VM is known yet, and that is no reason to forget what the person chose."""
    from types import SimpleNamespace as Some
    app = Some(cfg={"joins": ["a", "gone"]}, data={}, closed=False, save=lambda: None, join=lambda _u: False)
    app.vm = lambda _uri, uuid: {"uuid": "a"} if app.data and uuid == "a" else None
    assert more.MoreScreens.join_later(app) and app.cfg["joins"] == ["a", "gone"]
    app.data[more.gpu.URI] = {"vms": []}
    assert more.MoreScreens.join_later(app) and app.cfg["joins"] == ["a"]
