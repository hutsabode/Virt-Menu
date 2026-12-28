"""Runs against a real libvirt. Creates and deletes its own VMs named vmtest-*.

Set VIRTMENU_TEST_URI (for example qemu:///system) and VIRTMENU_TEST_ISO to run.
"""
import copy
import os
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
URI, ISO = os.environ.get("VIRTMENU_TEST_URI"), os.environ.get("VIRTMENU_TEST_ISO")
if not URI:
    pytest.skip("VIRTMENU_TEST_URI is not set", allow_module_level=True)
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from virtmenu import core, devices, firmware, vm_pages  # noqa: E402

BASE = dict(memory=256, vcpus=1, virt="auto", cpu="host-model", method="iso", source=ISO or "", os="", firmware="uefi",
            machine="q35", tpm=False, network="network=default", graphics="spice", disk="new", size=1, format="qcow2",
            customize=True, disk_path="", kernel_args="")


@pytest.fixture(scope="module")
def host():
    h = core.Host(URI)
    yield h
    h.close()


@pytest.fixture
def vm(host, request):
    name = "vmtest-" + str(abs(hash(request.node.name)) % 10 ** 6)
    made = []

    def make(**kw):
        uuid = host.create_vm({**BASE, "name": name, **kw})
        made.append(uuid)
        return uuid
    yield make
    there = {d.UUIDString() for d in host.open().listAllDomains()}
    for u in (u for u in made if u in there):           # a test can delete its VM itself
        assert host.delete(u, [p for p, _, _ in host.disks(u)]) == []


@pytest.mark.parametrize("fw,secure", [("uefi", "no"), ("secure", "yes"), ("bios", None)])
def test_create_boots_with_the_chosen_firmware(host, vm, fw, secure):
    u = vm(firmware=fw, customize=False)
    assert host.dom(u).isActive()
    x = host.xml(u)
    if fw == "bios":
        assert x.find("os/loader") is None
        return
    assert x.find("os").get("firmware") == "efi"
    live = ET.fromstring(host.dom(u).XMLDesc(0))
    assert live.find("os/nvram") is not None, ET.tostring(live.find("os"))
    assert "amdsev" not in live.findtext("os/loader") and "tdx" not in live.findtext("os/loader")
    feats = {f.get("name"): f.get("enabled") for f in live.findall("os/firmware/feature")}
    assert feats.get("secure-boot") == secure


@pytest.mark.parametrize("first, way", [("uefi", ("secure", "uefi")), ("bios", ("secure", "uefi", "bios")), ("secure", ("bios", "secure"))])
def test_firmware_of_a_vm_that_exists(host, vm, first, way):
    """libvirt takes the change, starts the VM with it, and forgets nothing when the VM is deleted."""
    u = vm(firmware=first)
    seen = {}
    for want in (first, *way):
        x = host.xml(u)
        firmware.change(x, want, "2.0" if want == "secure" else "none")
        host.define(x)
        host.dom(u).create()
        live = ET.fromstring(host.dom(u).XMLDesc(0))
        assert firmware.kind(live) == want and (firmware.tpm(live) == "2.0") == (want == "secure")
        path = live.findtext("os/nvram")
        assert path is None if want == "bios" else seen.setdefault(want, path) == path        # what it had before comes back
        assert len(set(seen.values())) == len(seen)
        host.dom(u).destroy()
    old = firmware.files(host.xml(u))
    assert len(old) == (first != "secure") + (len(way) == 3) and all(host._is_there(p) for p in old)     # it went back to where it began
    assert host.look_at_disks(u)["empty"]
    assert host.delete(u, [p for p, _, _ in host.disks(u)]) == []
    assert not any(host._is_there(p) for p in [*old, *filter(None, seen.values())])


def test_windows_11_shape(host, vm):
    x = host.xml(vm(os="win11", firmware="secure", tpm=True, extra_iso=[ISO]))
    assert x.find("devices/tpm/backend").get("version") == "2.0"
    assert len([d for d in x.findall("devices/disk") if d.get("device") == "cdrom"]) == 2


def test_failed_creation_leaves_nothing(host, vm):
    with pytest.raises((core.HostError, core.libvirt.libvirtError)):
        vm(network="network=does-not-exist", customize=False)
    name = "vmtest-" + str(abs(hash("test_failed_creation_leaves_nothing")) % 10 ** 6)
    vols = [v.name() for v in host.pool_for_new_disks().listAllVolumes()]
    assert not any(v.startswith(name) for v in vols), vols


def first(kind):
    spec = devices.ADD[kind][1]
    out = {}
    for key, _text, val in spec:
        v = val[0] if isinstance(val, list) else val
        out[key] = v[0] if isinstance(v, tuple) else v
    return out


SIMPLE = [k for k, (_f, s, _h) in devices.ADD.items() if isinstance(s, list) and k not in
          ("Smartcard", "Shared folder")]


@pytest.mark.parametrize("batch", range(4))
def test_every_kind_of_hardware_can_be_added(host, vm, batch):
    u = vm()
    for kind in SIMPLE[batch::4]:
        flag = devices.ADD[kind][0]
        a = first(kind)
        value = core.opts(a) + (",target.type=virtio" if flag == "channel" else "")
        tag = {"network": "interface"}.get(flag, flag)
        before = len(host.xml(u).findall("devices/" + tag))
        host.add_device(u, flag, value, False)
        assert len(host.xml(u).findall("devices/" + tag)) > 0 and (
            flag in ("watchdog", "rng", "console", "tpm", "vsock", "input", "controller") or
            len(host.xml(u).findall("devices/" + tag)) == before + 1), kind


def test_shared_folder(host, vm, tmp_path):
    u = vm()
    x = host.xml(u)
    vm_pages.set_shared_memory(x, True)
    host.define(x)
    host.add_device(u, "filesystem", core.opts({"source.dir": str(tmp_path), "target.dir": "shared"}) +
                    ",driver.type=virtiofs", False)
    assert host.xml(u).find("devices/filesystem/driver").get("type") == "virtiofs"


@pytest.mark.parametrize("tag,path,value", [
    ("disk", "target/@bus", "virtio"), ("disk", "driver/@cache", "none"), ("disk", "serial/#", "ABC123"),
    ("interface", "model/@type", "e1000e"), ("interface", "link/@state", "down"),
    ("graphics", "@type", "vnc"), ("graphics", "@port", "5999"), ("graphics", "@listen", "0.0.0.0"),
    ("graphics", "@passwd", "secret"), ("video", "model/@type", "virtio"), ("sound", "@model", "ac97")])
def test_edit_hardware(host, vm, tag, path, value):
    u = vm(graphics="spice")
    if tag == "sound" and host.xml(u).find("devices/sound") is None:
        host.add_device(u, "sound", "ich9", False)
    devs = host.xml(u).find("devices")
    i = next(i for i, d in enumerate(devs) if d.tag == tag)
    d = devices.edit(copy.deepcopy(devs[i]), {path: value}, [x for j, x in enumerate(devs) if j != i])
    host.update_device(u, i, d)
    found = [x for x in host.xml(u).find("devices") if x.tag == tag]
    assert any(devices.get(x, path) == value for x in found)


def test_cpu_memory_and_boot(host, vm):
    u = vm()
    x = host.xml(u)
    vm_pages.set_cpu(x, dict(model="host-model", topology=True, sockets=1, cores=2, threads=2), "other")
    x.find("vcpu").text = "4"
    vm_pages.set_boot(x, [vm_pages.boot_items(x)[-1][0], vm_pages.boot_items(x)[0][0]],
                      dict(menu=True, kernel="", initrd="", cmdline=""))
    host.define(x)
    y = host.xml(u)
    assert y.find("cpu/topology").get("cores") == "2" and y.find("os/bootmenu").get("enable") == "yes"
    assert [on for _, on in vm_pages.boot_items(y)][:3] == [True, True, False]


def test_live_hardware_media_and_power(host, vm):
    u = vm(customize=False)
    host.add_device(u, "disk", core.opts(dict(size=1, bus="virtio")), True)
    live = lambda: ET.fromstring(host.dom(u).XMLDesc(0))
    assert live().find("devices/disk/target[@dev='vda']") is not None
    cd = next(d.find("target").get("dev") for d in host.xml(u).findall("devices/disk") if d.get("device") == "cdrom")
    host.change_media(u, cd, "")
    host.change_media(u, cd, ISO)
    assert ISO in ET.tostring(live(), encoding="unicode")
    host.power(u, "pause")
    host.power(u, "start")
    host.power(u, "save")
    assert host.dom(u).hasManagedSaveImage(0)
    host.power(u, "start")
    host.power(u, "off")
    assert not host.dom(u).isActive()


def test_snapshots_clone_rename(host, vm):
    u = vm()
    d = host.dom(u)
    d.snapshotCreateXML("<domainsnapshot><name>one</name></domainsnapshot>", 0)
    d.revertToSnapshot(d.snapshotLookupByName("one"), 0)
    host.virt("virt-clone", "--original", d.name(), "--name", d.name() + "-c", "--auto-clone")
    c = host.open().lookupByName(d.name() + "-c")
    assert core.disk_paths(host.xml(c.UUIDString())) != core.disk_paths(host.xml(u))
    host.delete(c.UUIDString(), [p for p, _, _ in host.disks(c.UUIDString())])
    d.snapshotLookupByName("one").delete(0)
    host.rename(u, d.name() + "-new")
    assert host.dom(u).name().endswith("-new")


def test_networks_and_pools(host, tmp_path):
    host.create_network(dict(name="vmtest-net", mode="isolated", ipv4="10.77.0.0/24", ipv4_dhcp=True, ipv6="", domain="lab"))
    n = host.open().networkLookupByName("vmtest-net")
    assert "10.77.0.1" in n.XMLDesc(0) and n.isActive()
    n.destroy()
    n.undefine()
    host.create_pool(dict(name="vmtest-pool", type="dir", target=str(tmp_path / "p"), build=True))
    host.create_volume("vmtest-pool", "a.qcow2", 1)
    host.create_volume("vmtest-pool", "b.qcow2", 1, backing=str(tmp_path / "p" / "a.qcow2"))
    p = host.open().storagePoolLookupByName("vmtest-pool")
    assert len(p.listAllVolumes()) == 2
    p.destroy()
    p.undefine()


def test_bad_network_is_explained():
    with pytest.raises(core.HostError, match="not a valid network"):
        core.ip_block("300.1.1.0/24", "ipv4")
