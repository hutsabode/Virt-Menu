"""Whole IOMMU groups for new VMs, and the warnings about hardware that Ubuntu needs itself. On the simulated PCI tree of test_gpu.py."""
import os

import pytest

pytest.importorskip("libvirt")
from test_gpu import DOM, UUID, Kernel, intel, nvidia, plan  # noqa: E402
from virtmenu import builder, gpu, usb, vital  # noqa: E402

NVME, NIC, HUB, SMBUS = "0000:02:00.0", "0000:05:00.0", "0000:00:14.0", "0000:00:1f.4"


class Conn:
    """A libvirt with one VM that is off."""
    xml = DOM

    def lookupByUUIDString(self, _u):
        return self

    def name(self):
        return "win11"

    def isActive(self):
        return False

    def listAllDomains(self):
        return []

    def XMLDesc(self, _f=0):
        return self.xml

    def defineXML(self, xml):
        self.xml = xml


@pytest.fixture
def k(tmp_path, monkeypatch):
    kern = Kernel(tmp_path)
    for name, by in (("ROOT", str(tmp_path)), ("run", kern.run), ("sysfs", kern.sysfs), ("holders", lambda nodes: {}), ("link_network", lambda conn, plans: None)):
        monkeypatch.setattr(gpu, name, by)
    monkeypatch.setattr(gpu.time, "sleep", lambda s: None)
    kern.usb = []
    monkeypatch.setattr(usb, "plugged", lambda: kern.usb)
    return kern


def disk(k, addr, name, folder, dev="259:1"):
    """A drive behind this device, in use at this folder."""
    at = f"{k.root}/sys/bus/pci/devices/{addr}/nvme/{name}"
    os.makedirs(at, exist_ok=True)
    for kind in ("block", "class/block"):
        os.makedirs(f"{k.root}/sys/{kind}", exist_ok=True)
        os.symlink(at, f"{k.root}/sys/{kind}/{name}")
    k.put(f"sys/bus/pci/devices/{addr}/nvme/{name}/dev", dev)
    old = gpu.read("/proc/self/mountinfo")
    k.put("proc/self/mountinfo", f"{old}\n22 1 {dev} / {folder} rw - ext4 /dev/{name} rw")


def net(k, name, addr=None, lower=()):
    """A network connection: a card, or a bridge on others."""
    os.makedirs(f"{k.root}/sys/class/net/{name}", exist_ok=True)
    if addr:
        os.symlink(f"{k.root}/sys/bus/pci/devices/{addr}", f"{k.root}/sys/class/net/{name}/device")
    for x in lower:
        os.makedirs(f"{k.root}/sys/class/net/{name}/lower_{x}")


def routes(k, *names):
    k.put("proc/net/route", "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU\n" + "".join(f"{n} 00000000 0100A8C0 0003 0 0 100 00000000 0 0 0\n{n} 0000A8C0 00000000 0001 0 0 100 00FFFFFF 0 0 0\n" for n in names))


def stick(k, port, addr, *kinds, vendor="046d", product="c52b", mounted=(), deep=False):
    """A USB device on the USB controller at this address."""
    os.makedirs(f"{k.root}/sys/bus/usb/devices", exist_ok=True)
    os.makedirs(f"{k.root}/sys/bus/pci/devices/{addr}/usb1/{port}", exist_ok=True)
    os.symlink(f"{k.root}/sys/bus/pci/devices/{addr}/usb1/{port}", f"{k.root}/sys/bus/usb/devices/{port}")
    k.usb.append(dict(vendor=vendor, product=product, name=f"Device {port}", port=port, kinds=list(kinds), online=False,
                      drives=dict(names=[], mounted=list(mounted), deep=deep) if mounted or deep else None))


def two_cards(k):
    intel(k)
    nvidia(k)


def find(addrs, usb=()):
    devs = gpu.scan()
    return {x.key: x for x in vital.losses(devs, gpu.expand(devs, addrs)[0], usb)}


def test_a_drive_brings_its_whole_group(k):
    two_cards(k)
    k.add(NVME, "144d:a80a", 0x0108, 9, "nvme", label="Samsung")
    k.add(NIC, "8086:15f3", 0x0200, 9, "igc", label="I225")
    k.add("0000:00:1c.0", "8086:7ab8", 0x0604, 9, "pcieport")
    devs = gpu.scan()
    assert gpu.expand(devs, [NVME]) == ([NVME, NIC], [])        # not the bridge
    said = gpu.together(devs, [NVME])
    assert len(said) == 1 and "Group 9" in said[0] and "Samsung" in said[0] and "I225" in said[0]
    assert {d.addr for d in gpu.others(devs)} == {NVME, NIC}
    spec = dict(uuid=UUID, settings=dict(name="w"), devices=[NVME])
    p = builder.card_plan(spec, devs)
    assert p["devices"] == [NVME, NIC] and not p["no_video"] and p["vital"] == []
    assert ("card", "Pass the other hardware through") in builder.steps(dict(spec, system="ubuntu26.04"))


def test_a_card_with_parts_in_other_groups(k):
    intel(k)
    k.add("0000:01:00.0", "10de:2684", 0x0300, 1, "nvidia", label="RTX")
    k.add("0000:01:00.1", "10de:22ba", 0x0403, 2, "snd_hda_intel", label="RTX sound")
    assert gpu.together(gpu.scan(), ["0000:01:00.0"]) == ["Goes along as a part of the same card: RTX sound (0000:01:00.1)."]


def test_no_groups_while_the_iommu_is_off(k):
    k.add(NVME, "144d:a80a", 0x0108, None, "nvme")
    assert "IOMMU is off" in gpu.together(gpu.scan(), [NVME])[0]
    assert gpu.together(gpu.scan(), []) == []


def test_ubuntus_own_disk(k):
    two_cards(k)
    k.add(NVME, "144d:a80a", 0x0108, 9, "nvme")
    disk(k, NVME, "nvme0n1", "/")
    x = find([NVME])["disk"]
    assert x.grave and "never starts" in x.text and "nvme0n1" in x.text
    assert "Careful" in vital.words([x]) and "a disk" in vital.headline([x]) and vital.words([]) == vital.headline([]) == ""


def test_a_disk_with_files_is_unmounted_and_comes_back(k):
    two_cards(k)
    k.add(NVME, "144d:a80a", 0x0108, 9, "nvme")
    disk(k, NVME, "nvme1n1", "/my\\040films")
    x = find([NVME])["disk"]
    assert not x.grave and "/my films" in x.text
    p = dict(uuid=UUID, vm="w", devices=[NVME], vital=[NVME])
    gpu.detach(p)
    assert ("umount", "/my films") in k.calls and gpu.current_driver(NVME) == "vfio-pci"
    assert k.calls.index(("umount", "/my films")) < k.calls.index((f"/sys/bus/pci/devices/{NVME}/driver_override", "vfio-pci"))
    gpu.attach(UUID)
    assert ("mount", "/my films") in k.calls and gpu.current_driver(NVME) == "nvme"


def test_open_files_stop_the_start_and_nothing_is_forced(k):
    two_cards(k)
    k.add(NVME, "144d:a80a", 0x0108, 9, "nvme")
    disk(k, NVME, "nvme1n1", "/films")
    k.fail_on = lambda *c: c == ("umount", "/films")
    with pytest.raises(gpu.GpuError, match="/films is on nvme1n1"):
        gpu.detach(dict(uuid=UUID, vm="w", devices=[NVME], vital=[NVME]))
    assert gpu.current_driver(NVME) == "nvme"


def test_root_takes_vital_hardware_only_when_it_was_agreed(k):
    two_cards(k)
    k.add(NVME, "144d:a80a", 0x0108, 9, "nvme")
    disk(k, NVME, "nvme0n1", "/")
    with pytest.raises(gpu.GpuError, match="nobody has agreed"):
        gpu.prepare(plan([NVME]), Conn())
    agreed = gpu.prepare(dict(plan([NVME]), vital=[NVME]), Conn())[0]
    assert agreed["devices"] == [NVME] and agreed["vital"] == [NVME]
    with pytest.raises(gpu.GpuError, match="needs it now"):     # it became vital after the setup
        gpu.detach(dict(uuid=UUID, vm="w", devices=[NVME]))
    with pytest.raises(gpu.GpuError, match="not valid"):
        gpu.check_plan_input(dict(plan([NVME]), vital=["; rm"]))


def test_the_only_network_card(k):
    two_cards(k)
    k.add(NIC, "8086:15f3", 0x0200, 9, "igc", label="I225")
    k.add("0000:06:00.0", "14c3:0608", 0x0280, 10, "mt7921e", label="Wi-Fi")
    net(k, "eno1", NIC)
    net(k, "br0", lower=["eno1"])
    routes(k, "br0")
    x = find([NIC])["network"]                  # through the bridge that VMs use
    assert x.grave and "I225" in x.text and "no internet" in x.text
    assert "network" not in find(["0000:06:00.0"])
    net(k, "wlan0", "0000:06:00.0")
    routes(k, "br0", "wlan0")
    x = find([NIC])["network"]
    assert not x.grave and "still has wlan0" in x.text


def test_every_keyboard_behind_a_usb_controller(k):
    two_cards(k)
    k.add(HUB, "8086:7ae0", 0x0c03, 9, "xhci_hcd")
    k.add("0000:07:00.0", "1b21:3242", 0x0c03, 10, "xhci_hcd")
    stick(k, "1-1", HUB, "keyboard", "mouse")
    assert find([HUB])["control"].grave
    assert "control" not in find(["0000:07:00.0"]) and "control" in find([], [dict(vendor="046d", product="c52b")])
    assert "control" not in find([HUB, "0000:01:00.0", "0000:00:02.0"])         # every card goes, so the keyboard belongs with them
    stick(k, "2-1", "0000:07:00.0", "keyboard", "mouse", product="ffff")
    assert "control" not in find([HUB])         # another one stays


def test_chipset_and_screen_and_order(k):
    nvidia(k, boot=True)
    k.add("0000:00:1f.3", "8086:7ad0", 0x0403, 11, "snd_hda_intel", label="Sound")
    k.add(SMBUS, "8086:7aa3", 0x0c05, 11, "i801_smbus", label="SMBus")
    found = find(["0000:00:1f.3"])
    assert list(found) == ["chipset"] and "SMBus" in found["chipset"].text
    _all, errors, warnings = gpu.review(plan(["0000:00:1f.3"]))
    assert not errors and any("chipset" in w and isinstance(w, gpu.Risk) for w in warnings) and any("ACS" in w for w in warnings)
    assert list(find(["0000:00:1f.3", "0000:01:00.0"])) == ["chipset", "screen"]        # the gravest first
    assert not any(isinstance(w, gpu.Risk) and "screen" in w for w in gpu.review(plan(["0000:01:00.0"]))[2])


def test_a_usb_drive_that_ubuntu_runs_from(k):
    two_cards(k)
    k.add(HUB, "8086:7ae0", 0x0c03, 9, "xhci_hcd")
    stick(k, "1-2", HUB, "storage", vendor="0781", product="5581", mounted=[("sda1", "/home")])
    assert "/home" in find([], [dict(vendor="0781", product="5581")])["disk"].text
    k.usb[0]["drives"]["mounted"] = [("sda1", "/media/me/STICK")]
    assert find([], [dict(vendor="0781", product="5581")]) == {}


def test_nothing_vital_is_no_warning(k):
    two_cards(k)
    assert find(["0000:01:00.0"]) == {}
