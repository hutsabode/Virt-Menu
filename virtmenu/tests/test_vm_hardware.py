"""The hardware screen's changes to a VM's definition. What is expected here was compared with the output of virt-manager 5.1's own code for the same change."""
import xml.etree.ElementTree as ET

import pytest

from virtmenu import core
from virtmenu import vm_hardware as hw

VM = """<domain type="kvm"><name>v</name><uuid>u</uuid><memory unit="KiB">2097152</memory><currentMemory unit="KiB">1048576</currentMemory><vcpu>4</vcpu>
<os><type arch="x86_64" machine="pc-q35-8.2">hvm</type><boot dev="hd"/></os><cpu mode="host-model"/>
<devices>
<disk type="file" device="disk"><driver name="qemu" type="qcow2"/><source file="/a.qcow2"/><target dev="vda" bus="virtio"/><address type="pci" slot="0x05"/></disk>
<disk type="file" device="cdrom"><target dev="sda" bus="sata"/><readonly/></disk>
<interface type="network"><mac address="52:54:00:00:00:01"/><source network="default"/><model type="virtio"/></interface>
<sound model="ich9"/><graphics type="vnc" port="-1" autoport="yes"/><video><model type="virtio" heads="1" primary="yes"/></video>
</devices></domain>"""


@pytest.fixture
def root():
    return ET.fromstring(VM)


def test_the_list_has_the_parts_in_the_order_of_virt_manager(root):
    keys = [k for k, _t, _i in hw.rows(root)]
    assert keys[:4] == ["overview", "os", "performance", "cpu"]
    assert keys.index("disk-vda") < keys.index("interface-52:54:00:00:00:01") < keys.index("graphics-1") < keys.index("sound-1") < keys.index("video-1")


def test_every_row_of_a_device_leads_back_to_it(root):
    devices = [k for k, _t, _i in hw.rows(root) if k not in hw_top()]
    assert len(devices) == 6 and all(hw.find(root, k) is not None for k in devices)


def hw_top():
    return ("overview", "os", "performance", "cpu", "memory", "boot")


def test_only_the_field_that_was_touched_changes(root):
    was = hw.find(root, "disk-vda")
    hw.change(root, "disk-vda", hw.copy.deepcopy(was), [(hw.set_at("driver/@cache"), "none")])
    want = VM.replace('type="qcow2"/>', 'type="qcow2" cache="none"/>')
    assert hw.same(root, ET.fromstring(want))
    hw.change(root, "disk-vda", hw.copy.deepcopy(hw.find(root, "disk-vda")), [(hw.set_at("driver/@cache"), "")])
    assert hw.same(root, ET.fromstring(VM)), "back to the default leaves nothing behind"


def test_a_part_that_someone_else_changed_is_not_overwritten(root):
    seen = hw.copy.deepcopy(hw.find(root, "sound-1"))
    hw.find(root, "sound-1").set("model", "ac97")
    with pytest.raises(core.HostError):
        hw.change(root, "sound-1", seen, [(hw.set_at("@model"), "ich6")])


def test_another_bus_gives_a_disk_a_free_name_and_no_old_address(root):
    disk = hw.find(root, "disk-vda")
    hw.set_bus(root, disk, "sata")
    target = disk.find("target")
    assert target.get("bus") == "sata" and target.get("dev").startswith("sd") and target.get("dev") != "sda"
    assert disk.find("address") is None


def test_processors_with_and_without_a_topology(root):
    hw.set_topology(root, None, (2, 3, 1))
    assert root.findtext("vcpu") == "4", "the number has its own field"
    assert {k: root.find("cpu/topology").get(k) for k in ("sockets", "cores", "threads")} == dict(sockets="2", cores="3", threads="1")


def test_shared_memory_keeps_huge_pages(root):
    hw.set_shared(root, None, True)
    assert hw.shares_memory(root) and root.find("memoryBacking/source").get("type") == "memfd"
    other = ET.fromstring(VM.replace("<os>", "<memoryBacking><hugepages/></memoryBacking><os>"))
    hw.set_shared(other, None, True)
    assert hw.shares_memory(other) and other.find("memoryBacking/source") is None


def test_another_video_model_stays_the_first_screen(root):
    video = hw.find(root, "video-1")
    hw.set_video(root, video, "qxl")
    model = video.find("model")
    assert model.get("type") == "qxl" and model.get("primary") == "yes" and model.get("heads") is None


class Dom:
    def __init__(self, host, on):
        self.host, self.on, self.calls = host, on, []

    def isActive(self):
        return self.on

    def XMLDesc(self, _flags):
        return self.host.text

    def updateDeviceFlags(self, text, flags):
        self.calls.append(("update", text, flags))

    def attachDeviceFlags(self, text, flags):
        if self.host.refuses:
            raise core.libvirt.libvirtError("no hotplug")
        self.calls.append(("attach", text, flags))


class Host:
    """As much of core.Host as saving needs."""
    def __init__(self, on=False, refuses=False):
        self.text, self.refuses, self.d = VM, refuses, Dom(self, on)

    def xml(self, _uuid):
        return ET.fromstring(self.text)

    def dom(self, _uuid):
        return self.d

    def define(self, root):
        self.text = ET.tostring(root, encoding="unicode")

    def refuse_plugging(self, _uuid, text):
        if "<source file=" in text:            # as for a disk that the running VM holds itself
            raise core.HostError("in use")


FOLDER = '<filesystem type="mount"><driver type="virtiofs"/><source dir="/s"/><target dir="shared"/></filesystem>'


def test_a_running_vm_gets_a_change_to_its_own_disk():
    h = Host(on=True)
    why = hw.save(h, "u", "disk-vda", hw.find(h.xml("u"), "disk-vda"), [(hw.set_at("driver/@cache"), "none")])
    assert why == "" and h.d.calls[0][0] == "update" and 'cache="none"' in h.d.calls[0][1]


def test_a_shared_folder_brings_shared_memory():
    h = Host()
    hw.add(h, "u", [ET.fromstring(FOLDER)])
    assert hw.shares_memory(h.xml("u"))


def test_what_a_running_vm_refuses_is_not_saved_unasked():
    h = Host(on=True, refuses=True)
    new = ET.fromstring('<rng model="virtio"/>')
    with pytest.raises(hw.NotNow):
        hw.add(h, "u", [new])
    assert h.xml("u").find("devices/rng") is None
    hw.add(h, "u", [new], later=True)
    assert h.xml("u").find("devices/rng") is not None


def test_the_number_of_cpus_and_how_far_it_can_grow(root):
    hw.set_vcpus(root, None, (2, 8))
    assert (root.findtext("vcpu"), root.find("vcpu").get("current")) == ("8", "2")
    hw.set_vcpus(root, None, (6, 6))
    assert (root.findtext("vcpu"), root.find("vcpu").get("current")) == ("6", None)


def test_a_link_to_a_kind_finds_a_part(root):
    assert [hw.place(root, k) for k in ("disks", "disc", "network", "look", "sound", "firmware", "memory", "disk-sda")] == \
        ["disk-vda", "disk-sda", "interface-52:54:00:00:00:01", "graphics-1", "sound-1", "overview", "memory", "disk-sda"]
    assert hw.place(root, "cards") == hw.place(root, "disk-gone") == "" and set(hw.WITHOUT) >= {"cards", "disks", "sound"}


def test_nothing_in_the_vm_is_left_out_of_the_list(root):
    for text in ("<shmem name='x'/>", "<iommu model='intel'/>", "<audio type='none'/>", "<memballoon model='virtio'/>"):
        root.find("devices").append(ET.fromstring(text))
    assert [k for k, _t, _i in hw.rows(root)][-2:] == ["shmem-1", "iommu-1"]
    hw.set_balloon(root, None, "none")
    assert [b.get("model") for b in root.findall("devices/memballoon")] == ["none"]


def test_a_display_that_listens_gets_a_port():
    """libvirt turned a SPICE display without a port back to "none", without a word."""
    d = ET.fromstring("<graphics type='spice'><listen type='none'/></graphics>")
    hw.set_listen(None, d, "0.0.0.0")
    assert (d.get("listen"), d.get("port"), d.get("autoport")) == ("0.0.0.0", "-1", "yes") and d.find("listen") is None
    hw.set_port(None, d, 5999)
    hw.set_listen(None, d, "")
    assert (d.get("listen"), d.get("port")) == (None, "5999"), "a port that was chosen stays"
    hw.set_listen(None, d, "none")
    assert d.get("port") is None and d.find("listen").get("type") == "none"


def test_a_serial_port_over_the_network():
    d = hw.new_char("serial", "tcp", tcp=("127.0.0.1", 4555, True))
    assert dict(d.find("source").attrib) == dict(mode="bind", host="127.0.0.1", service="4555") and d.find("protocol").get("type") == "raw"
    assert hw.new_char("serial", "tcp", tcp=("10.0.0.2", 23, False)).find("source").get("mode") == "connect"
    assert [hw.new_char("console", "pty", target=t).find("target").get("type") for t in ("virtio", "serial")] == ["virtio", "serial"]


def test_every_model_of_the_older_pages_can_be_chosen(root):
    """The older hardware pages offered these. virt-manager doesn't have all of them, and none may get lost."""
    from virtmenu import vm_hardware_add as add
    from virtmenu import vm_hardware_pages as pages

    def keys(choices):
        return {c if isinstance(c, str) else c[0] for c in choices}
    assert keys(pages.SOUNDS) >= {"ich9", "ich6", "ac97", "usb", "virtio", "es1370"}
    assert keys(pages.VIDEOS) >= {"virtio", "qxl", "vga", "bochs", "ramfb", "cirrus", "none"}
    assert keys(pages.WATCHDOGS) >= {"itco", "i6300esb", "ib700"}
    assert keys(pages.ACTIONS) >= {"reset", "poweroff", "shutdown", "pause", "none", "dump", "inject-nmi"}
    assert keys(pages.USB) >= {"usb3", "nec-xhci", "ich9-ehci1", "piix3-uhci"} and keys(pages.SCSI) >= {"virtio-scsi", "lsilogic", "lsisas1068", "megasas"}
    assert keys(pages.CACHE) >= {"", "none", "writeback", "writethrough", "directsync", "unsafe"}
    for machine in ("pc-q35-9.0", "pc-i440fx-9.0"):
        root.find("os/type").set("machine", machine)
        assert keys(pages.nic_models(root)) >= {"virtio", "e1000e", "e1000", "rtl8139"}
    assert keys(add.CONTROLLERS) >= {"scsi", "usb", "virtio-serial", "sata"} and set(add.CHARS["serial"]) >= {"pty", "file", "tcp", "unix"}


def test_every_choice_of_usb_is_found_again():
    """The page showed another choice than the one that was saved."""
    from virtmenu import vm_hardware_pages as pages
    for key in (c[0] for c in pages.USB):
        assert hw.controller_model(hw.usb_controllers(key)[0]) == key
