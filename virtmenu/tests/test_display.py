"""New VMs get the virtio display, except for systems that have no driver for it."""
import os
import uuid
import xml.etree.ElementTree as ET

import pytest

from virtmenu import core, display, virtual_screen


@pytest.mark.parametrize("name", [
    "", None, "win11", "win10", "win8.1", "win2k12r2", "win2k25", "Microsoft Windows 11", "Microsoft Windows Server 2022", "http://microsoft.com/win/11",
    "ubuntu26.04", "ubuntu16.04", "Ubuntu 24.04 LTS", "http://ubuntu.com/ubuntu/24.04", "debian13", "debiantesting", "fedora42", "fedora-rawhide", "archlinux",
    "linuxmint", "centos-stream9", "Red Hat Enterprise Linux 9.4", "opensuse15.6", "opensuse42.3", "opensusetumbleweed", "sles12sp5", "sle15sp6",
    "freebsd14.2", "openbsd7.6", "something new"])
def test_systems_with_a_driver_and_unknown_ones_get_virtio(name):
    assert display.supports_virtio(name)


@pytest.mark.parametrize("name", [
    "win7", "winxp", "winvista", "win2k8r2", "win2k3", "win98", "winnt4.0", "Microsoft Windows 7", "Microsoft Windows Server 2008 R2", "http://microsoft.com/win/7",
    "msdos6.22", "freedos1.3", "macosx10.7", "ubuntu14.04", "http://ubuntu.com/ubuntu/14.04", "debian8", "fedora20", "Fedora Core 6", "centos7.0", "rhel6.10",
    "Red Hat Enterprise Linux 6.5", "opensuse13.2", "opensuse42.1", "sles11sp4", "sles12sp1", "freebsd13.4", "openbsd7.3", "netbsd10.0", "netbsd11.0", "netbsd11.1", "NetBSD 11.1", "solaris11", "haikur1beta4"])
def test_systems_without_a_driver(name):
    assert not display.supports_virtio(name)


def test_what_qemu_can_make():
    caps = "<domainCapabilities><devices><video supported='yes'><enum name='modelType'>{}</enum></video></devices></domainCapabilities>"
    assert display.for_text_only(caps.format("<value>vga</value><value>vmvga</value>")) == "vmvga"
    assert display.for_text_only(caps.format("<value>vga</value>")) == display.for_text_only(None) == "vga"
    assert display.offered(caps.format("<value>vga</value><value>virtio</value>")) and not display.offered(caps.format("<value>vga</value>"))
    assert display.offered("<domainCapabilities/>")                 # an old libvirt says nothing about it


def vm(os_id="", machine="pc-q35-10.2", inside=""):
    meta = f'<metadata><l:libosinfo xmlns:l="http://libosinfo.org/xmlns/libvirt/domain/1.0"><l:os id="{os_id}"/></l:libosinfo></metadata>' if os_id else ""
    return ET.fromstring(f"<domain>{meta}<os><type machine='{machine}'>hvm</type></os><devices>{inside}</devices></domain>")


@pytest.mark.parametrize("root,want", [
    (vm("http://microsoft.com/win/11"), "virtio"), (vm("http://microsoft.com/win/7"), "vga"), (vm(), "virtio"),
    (vm(machine="pc-i440fx-10.2"), "vga"), (vm("http://debian.org/debian/12", "pc-i440fx-10.2"), "virtio")])
def test_a_virtual_screen_that_is_turned_on_follows_the_same_rule(root, want):
    ET.SubElement(ET.SubElement(root.find("devices"), "video"), "model", type="none")
    assert virtual_screen.change(root, "on").find("devices/video/model").get("type") == want


def test_the_vms_own_chip_comes_back_and_not_the_default():
    root = vm("http://microsoft.com/win/11", inside="<graphics type='spice'/><video><model type='qxl' heads='1'/></video>")
    assert virtual_screen.change(virtual_screen.change(root, "off"), "on").find("devices/video/model").get("type") == "qxl"


# ------------------------------------------------ with a real libvirt and virt-install

FORM = dict(memory=1024, vcpus=1, virt="auto", cpu="host-model", firmware="uefi", machine="q35", tpm=False, network="none", graphics="both", method="manual",
            source="", disk="none", size=1, format="qcow2", customize=True, hardware="current", os="")


@pytest.mark.skipif("VIRTMENU_TEST_URI" not in os.environ, reason="needs VIRTMENU_TEST_URI")
@pytest.mark.parametrize("change,want", [
    (dict(os="win11"), "virtio"), (dict(os="win10"), "virtio"), (dict(os="ubuntu24.04"), "virtio"), (dict(os="ubuntu22.04"), "virtio"), (dict(), "virtio"),
    (dict(os="win11", graphics="vnc"), "virtio"), (dict(os="netbsd10.0"), "vmvga vga"), (dict(os="win11", graphics="spice", firmware="bios"), "virtio"),
    (dict(os="win7", firmware="bios"), "qxl vga"), (dict(os="win7", firmware="bios", graphics="vnc"), "vga"),
    (dict(hardware="older", firmware="bios", machine="pc"), "vga"), (dict(hardware="dos", os="msdos6.22", firmware="bios", machine="pc"), "cirrus"),
    (dict(os="win11", graphics="none"), "")])
def test_the_xml_of_a_new_vm(change, want):
    """Both ways that a VM is made: preview() is what the form shows and creates, draft_vm() is what the automatic builder and the AI use."""
    host = core.Host(os.environ["VIRTMENU_TEST_URI"])
    a = {**FORM, "name": "display-" + uuid.uuid4().hex[:8], "uuid": str(uuid.uuid4()), **change}
    for root in (host.preview(a), ET.fromstring(host.draft_vm(a, a["uuid"], [])[0])):
        chips = [m.get("type") for m in root.findall("devices/video/model")]
        assert len(chips) == (1 if want else 0) and all(c in want.split() for c in chips), ET.tostring(root.find("devices"), encoding="unicode")
