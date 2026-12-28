"""A VM that runs VMs, seen from outside and from inside."""
import copy
import os
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_options import pc  # noqa: E402, F401

from virtmenu import assistant, gpu, nested, watch  # noqa: E402

HOST = '<hostdev mode="subsystem" type="pci" managed="yes"><source><address domain="0x0000" bus="0x04" slot="0x00" function="0x{}" /></source></hostdev>'
VM = ('<domain type="kvm"><name>u</name><uuid>1</uuid><os><type machine="pc-q35-10.0">hvm</type></os>{}<devices>' + HOST.format(0) + HOST.format(1) + "</devices></domain>")


def groups(pc, a, b):  # noqa: F811
    for addr, g in (("0000:04:00.0", a), ("0000:04:00.1", b)):
        link = gpu.P(f"/sys/bus/pci/devices/{addr}/iommu_group")
        if os.path.lexists(link):
            os.unlink(link)
        os.makedirs(gpu.P(f"/sys/kernel/iommu_groups/{g}"), exist_ok=True)
        os.symlink(gpu.P(f"/sys/kernel/iommu_groups/{g}"), link)


def same(a, b):
    return ET.canonicalize(ET.tostring(a, encoding="unicode"), strip_text=True) == ET.canonicalize(ET.tostring(b, encoding="unicode"), strip_text=True)


def test_there_and_back(pc):  # noqa: F811
    groups(pc, 15, 15)
    for extra in ("", "<features><acpi/></features>", '<features><ioapic driver="kvm"/></features><cpu mode="custom"><model>EPYC</model><topology sockets="1" cores="4" threads="2"/></cpu>'):
        root = ET.fromstring(VM.format(extra))
        before = copy.deepcopy(root)
        assert nested.look(root)[1] and not nested.iommu(root)
        nested.turn_on(root, gpu.scan())
        assert nested.iommu(root) and root.find("features/ioapic").get("driver") == "qemu" and root.find("cpu").get("mode") == "host-passthrough"
        assert [gpu._hostdev_addr(h) for h in root.findall("devices/hostdev")] == ["0000:04:00.0"]         # the card stays, its sound goes
        nested.turn_on(root, gpu.scan())                                                                # twice does no harm
        nested.turn_off(root)
        assert same(root, before)


def test_groups_of_their_own_all_stay(pc):  # noqa: F811
    groups(pc, 15, 16)
    root = nested.turn_on(ET.fromstring(VM.format("")), gpu.scan())
    assert len(root.findall("devices/hostdev")) == 2


def test_a_setup_after_it_respects_the_groups(pc):  # noqa: F811
    groups(pc, 15, 15)
    root = nested.turn_on(ET.fromstring(VM.format("")), gpu.scan())
    xml, _saved = gpu.change_domain(ET.tostring(root, encoding="unicode"), dict(devices=["0000:04:00.0", "0000:04:00.1"]))
    assert len(ET.fromstring(xml).findall("devices/hostdev")) == 1


def test_the_old_chipset_cannot(pc):  # noqa: F811
    said, can = nested.look(ET.fromstring(VM.format("").replace("pc-q35-10.0", "pc-i440fx-10.0")))
    assert not can and any("Q35" in t for _l, t in said)


def inside(pc, flags="hypervisor svm"):  # noqa: F811
    import shutil
    shutil.rmtree(gpu.P("/sys/kernel/iommu_groups"), ignore_errors=True)
    pc.put("proc/cpuinfo", f"vendor_id : AuthenticAMD\nflags : {flags}\n")


def test_nobody_is_sent_to_the_bios_of_a_vm(pc):  # noqa: F811
    """The person ran Virt Menu in a VM and was told to turn on SVM in the BIOS."""
    inside(pc)
    for flags in ("hypervisor svm", "hypervisor"):
        inside(pc, flags)
        said = " ".join(d for _l, t, d in gpu.checks() if t in ("Processor virtualization", "IOMMU"))
        assert "BIOS setup" not in said and "VMs inside this VM" in said and "nothing to change in a BIOS" in said
    (p,) = watch.match("error: unsupported configuration: host doesn't support passthrough of host PCI devices")
    assert "nothing to change in a BIOS" in p["why"] and p["fixes"][0]["go"] == "gpu-status"
    inside(pc, "svm")
    assert "BIOS setup" in gpu.iommu_state()[1] and "BIOS" in watch.match("host doesn't support passthrough")[0]["why"]


def test_an_intel_iommu_on_an_amd_processor(pc):  # noqa: F811
    inside(pc)
    pc.put("sys/firmware/acpi/tables/DMAR", "x")
    assert gpu.iommu_state()[::2] == (False, True)
    assert gpu.wanted_options(["0000:04:00.0"]) == ["intel_iommu=on", "iommu=pt"]
    assert gpu.explain_options("intel_iommu=on")[0][0] == "ok"


def test_the_limit_file(pc, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(gpu, "rebuild_boot", seen.append)
    pc.put(nested.LIMIT[1:], "65535")
    nested.limit(True)
    assert gpu.read(nested.LIMIT) == "4000000" and "dma_entry_limit=4000000" in gpu.read(nested.CONF) and seen
    nested.limit(False)
    assert gpu.read(nested.LIMIT) == "65535" and not os.path.exists(gpu.P(nested.CONF))


def test_the_assistant_knows_the_question():
    for q in ("can I run a vm inside a vm?", "how do I pass the card to a VM within a virtual machine", "is nested virtualization possible"):
        assert nested.ASK.search(q) and assistant.about_board(q), q
    for q in ("make me a windows vm with 8 GB", "which card is in the VM?"):
        assert not nested.ASK.search(q), q


SATA = ('<disk type="file" device="cdrom"><target dev="sda" bus="sata"/><address type="drive" controller="0" bus="0" target="0" unit="0"/></disk>'
        '<disk type="file" device="disk"><source file="/a.qcow2"/><target dev="sdb" bus="sata"/><boot order="1"/><address type="drive" controller="0" bus="0" target="0" unit="1"/></disk>')
CONTROLLER = '<controller type="scsi" index="0" model="virtio-scsi"/>'


def test_sata_moves_to_virtio_and_back(pc):  # noqa: F811
    """QEMU 10.2.1 crashed both of the person's Ubuntu VMs: a SATA disk and a virtual IOMMU."""
    groups(pc, 15, 15)
    for more in (SATA, SATA + CONTROLLER, SATA + CONTROLLER.replace("virtio-scsi", "lsilogic"),
                 SATA + CONTROLLER + '<disk type="file" device="disk"><target dev="sdc" bus="scsi"/><address type="drive" controller="0" bus="0" target="0" unit="0"/></disk>'):
        root = ET.fromstring(VM.format("").replace("<devices>", "<devices>" + more))
        before = copy.deepcopy(root)
        nested.turn_on(root, gpu.scan())
        assert not nested.sata(root) and root.find("devices/disk[2]/target").get("dev") == "sdb" and root.find("devices/disk[2]/boot") is not None
        places = [tuple(sorted(d.find("address").items())) for d in root.findall("devices/disk")]
        assert len(set(places)) == len(places)
        used = root.find("devices/disk/address").get("controller")
        assert [c.get("model") for c in root.findall("devices/controller") if c.get("index") == used] == ["virtio-scsi"]
        assert same(nested.turn_off(root), before)


def test_a_vm_that_already_has_the_iommu_is_told(pc):  # noqa: F811
    iommu = '<iommu model="intel"><driver intremap="on" caching_mode="on"/></iommu>'
    root = ET.fromstring(VM.format("").replace("<devices>", "<devices>" + SATA + CONTROLLER + iommu))
    ((level, text, page, _do),) = nested.advice(root, "x", [])
    assert level == "bad" and "SATA" in text and page == "inside|x"
    nested.to_virtio(root)
    assert nested.advice(root, "x", []) == [] and nested.iommu(root) and nested.kept(root) is None


def test_windows_keeps_its_disk(pc):  # noqa: F811
    root = ET.fromstring(VM.format("<features><hyperv/></features>").replace("<devices>", "<devices>" + SATA))
    assert not nested.look(root)[1]


def test_the_crash_in_the_log_is_known():
    for line in ("qemu-system-x86_64: ahci: PRDT length for NCQ command (0x0) is smaller than the requested size (0x102000)",
                 "qemu-system-x86_64: hw/ide/core.c:934: ide_dma_cb: Assertion `prep_size >= 0 && prep_size <= n * 512' failed."):
        assert watch.match(line)[0]["id"] == "sata-iommu"


def test_a_linux_vm_that_hides_kvm_is_not_windows():
    named = '<metadata><l:libosinfo xmlns:l="http://libosinfo.org/xmlns/libvirt/domain/1.0"><l:os id="%s"/></l:libosinfo></metadata><features><hyperv/></features>'
    assert not nested.is_windows(ET.fromstring(VM.format(named % "http://libosinfo.org/linux/2024")))
    assert nested.is_windows(ET.fromstring(VM.format(named % "http://microsoft.com/win/11")))


def test_private_network_inside_a_vm(tmp_path, monkeypatch):
    """The computer outside has the same network. libvirt refuses to start it a second time with the same address."""
    import types
    from virtmenu import guest
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    d = tmp_path / "sys/class/net/enp9s0"
    d.mkdir(parents=True)
    (d / "address").write_text("52:54:00:12:34:56\n")
    assert gpu.link_way() == "6d"
    (d / "address").write_text("52:54:00:76:6d:03\n")
    assert gpu.link_way() == "6e"
    linux, win = "<domain><os/></domain>", "<domain><features><hyperv/></features></domain>"
    assert not gpu.no_link(linux) and gpu.no_link(win)
    dom = types.SimpleNamespace(XMLDesc=lambda f: linux, UUIDString=lambda: "x")
    window = {}
    gpu.take_link(window, {}, None, types.SimpleNamespace(listAllDomains=lambda: []), dom)
    assert gpu.link_end(window) == (2, "10.213.79.1") and gpu.link_mac(2, window["way"]) == "52:54:00:76:6e:02"
    assert gpu.link_end({"link": 3}) == (3, "10.213.77.1") and gpu.link_end({}) is None
    assert {w: n + "." for w, n in ((k[3:], v) for k, v in guest.NETS.items() if k.startswith("76"))} == gpu.LINK_WAYS


def test_the_assistant_knows_sound():
    from virtmenu import sound
    for q in ("Which sound setting is best for a Windows VM?", "Why does the sound crackle in my VM?", "How do I use jack with a vm?", "Do I need a low latency kernel for sound?"):
        assert sound.ASK.search(q) and assistant.about_board(q), q
    for q in ("Create a Windows 11 VM with sound", "Make an Ubuntu VM for music with pipewire", "What is a VM?"):
        assert not assistant.about_board(q), q


def test_the_desktops_own_card_is_not_handed_on(pc):
    """A VM with a virtual screen, a Radeon for its own desktop and an RTX for the VM inside it."""
    from virtmenu import intent
    pc.put("proc/cpuinfo", "vendor_id : AuthenticAMD\nflags : svm hypervisor")

    def cards(radeon, rtx, driver="nvidia"):
        def dev(addr, vendor, name, boot, displays, drv):
            return type("D", (), dict(addr=addr, slot=addr[:-2], vendor=vendor, name=name, boot_vga=boot, displays=displays, driver=drv, integrated=False, is_gpu=True, device="0001", group=None))()
        return {d.addr: d for d in (dev("0000:00:01.0", "1af4", "virtio", True, ["Virtual-1"], "virtio-pci"), dev("0000:05:00.0", "1002", "Radeon", False, radeon, "amdgpu"),
                                    dev("0000:07:00.0", "10de", "RTX 3050", False, rtx, driver))}
    one = cards(["DP-1"], [])
    assert gpu.recommend(one)[0] == ["0000:07:00.0"] and gpu.recommend(one)[1].name == "Radeon"
    host, free = intent.spare(one)
    assert host.name == "Radeon" and [d.name for d in free] == ["RTX 3050"]
    both = cards(["DP-1"], ["HDMI-A-1"])
    assert gpu.recommend(both)[0] == [] and "Tick only" in gpu.recommend(both)[2] and intent.spare(both)[1] == []
    assert gpu.recommend(cards(["DP-1"], [], "vfio-pci"))[0] == ["0000:07:00.0"]
    single = {a: d for a, d in cards(["DP-1"], []).items() if d.name != "RTX 3050"}
    assert gpu.recommend(single)[0] == ["0000:05:00.0"]      # the virtual screen carries the desktop then, as before
    pc.put("proc/cpuinfo", "vendor_id : AuthenticAMD\nflags : svm")
    assert gpu.desktop_cards(both) == []
