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
        assert not nested.iommu(root)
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


OLD = """<domain type="kvm"><name>u</name><uuid>1</uuid>%s<os><type arch="x86_64" machine="pc-i440fx-10.0">hvm</type></os><features><acpi/></features><devices>
<disk type="file" device="disk"><source file="/a.qcow2"/><target dev="hda" bus="ide"/><boot order="1"/><address type="drive" controller="0" bus="0" target="0" unit="0"/></disk>
<disk type="file" device="cdrom"><target dev="hdb" bus="ide"/><address type="drive" controller="0" bus="0" target="0" unit="1"/></disk>
<disk type="file" device="disk"><source file="/b.qcow2"/><target dev="vda" bus="virtio"/><address type="pci" domain="0x0000" bus="0x00" slot="0x07" function="0x0"/></disk>
<controller type="usb" index="0" model="piix3-uhci"><address type="pci" domain="0x0000" bus="0x00" slot="0x01" function="0x2"/></controller>
<controller type="pci" index="0" model="pci-root"/><controller type="ide" index="0"><address type="pci" domain="0x0000" bus="0x00" slot="0x01" function="0x1"/></controller>%s
<interface type="network"><source network="default"/><address type="pci" domain="0x0000" bus="0x00" slot="0x03" function="0x0"/></interface>
<interface type="network"><source network="default"/><address type="pci" domain="0x0000" bus="0x00" slot="0x04" function="0x0"/></interface>""" + HOST.format(0).replace(
    "</hostdev>", '<address type="pci" domain="0x0000" bus="0x00" slot="0x05" function="0x0"/></hostdev>') + "</devices></domain>"
WINDOWS = '<metadata><l:libosinfo xmlns:l="http://libosinfo.org/xmlns/libvirt/domain/1.0"><l:os id="http://microsoft.com/win/10"/></l:libosinfo></metadata>'


def devices_of(root):
    """The devices without their order, which means nothing to libvirt."""
    return sorted(ET.canonicalize(ET.tostring(d, encoding="unicode"), strip_text=True) for d in root.find("devices"))


def test_the_old_chipset_changes_and_comes_back(pc):  # noqa: F811
    """A VM with i440FX had no button at all on the page."""
    groups(pc, 15, 16)
    sata = '<controller type="sata" index="0"><address type="pci" domain="0x0000" bus="0x00" slot="0x08" function="0x0"/></controller>'
    for own, move in (("", True), ("", False), (sata, True)):
        root = ET.fromstring(OLD % ("", own))
        before = copy.deepcopy(root)
        nested.change(root, gpu.scan(), True, move)
        assert root.find("os/type").get("machine") == "q35" and nested.iommu(root)
        assert root.find("devices/controller[@type='pci']") is None and root.find("devices/controller[@type='ide']") is None
        assert [d.find("target").get("bus") for d in root.findall("devices/disk")] == (["scsi", "scsi", "virtio"] if move else ["sata", "sata", "virtio"])
        assert root.find("devices/disk/boot") is not None
        assert all(d.find("address") is None or d.find("address").get("type") != "pci" for d in root.find("devices"))
        assert root.find("devices/hostdev/source/address").get("bus") == "0x04"         # the real card's address stays
        # what libvirt adds when it saves the definition
        for kind in ("pci", "sata") if not own else ("pci",):
            ET.SubElement(root.find("devices"), "controller", type=kind, index="0")
        ET.SubElement(root.find("devices"), "watchdog", model="itco", action="reset")
        for d, slot in zip(root.findall("devices/interface"), ("0x01", "0x02")):
            ET.SubElement(d, "address", type="pci", domain="0x0000", bus=slot, slot="0x00", function="0x0")
        nested.change(root, gpu.scan(), False)
        assert root.find("os/type").get("machine") == "pc-i440fx-10.0" and devices_of(root) == devices_of(before)
        assert nested.kept(root) is None and not nested.iommu(root)


def test_nobody_is_kept_from_it_but_warned(pc):  # noqa: F811
    """What can keep the VM from starting is said as "bad", which the page asks about. The rest only informs."""
    def bad(root, on, move=True):
        return " ".join(t for level, t in nested.warnings(ET.fromstring(root), on, move) if level == "bad")
    assert not bad(VM.format(""), True) and not bad(VM.format(""), False)
    linux = VM.format("").replace("<devices>", "<devices>" + SATA)
    assert not bad(linux, True) and "crashes" in bad(linux, True, False)
    windows = VM.format(WINDOWS).replace("<devices>", "<devices>" + SATA)
    assert "INACCESSIBLE BOOT DEVICE" in bad(windows, True) and "crashes" in bad(windows, True, False)
    assert "motherboard" in bad(OLD % ("", ""), True) and "blue screen" in bad(OLD % (WINDOWS, ""), True)
    assert not bad(windows, False)


def test_disks_can_stay_and_move_later(pc):  # noqa: F811
    groups(pc, 15, 15)
    root = ET.fromstring(VM.format("").replace("<devices>", "<devices>" + SATA))
    before = copy.deepcopy(root)
    nested.change(root, gpu.scan(), True, move=False)
    assert nested.iommu(root) and len(nested.sata(root)) == 2
    nested.change(root, gpu.scan(), True)
    assert not nested.sata(root)
    assert same(nested.change(root, gpu.scan(), False), before)


def test_an_iommu_of_somebody_else_can_go(pc):  # noqa: F811
    for kind in ('<iommu model="intel"><driver intremap="on" caching_mode="on"/></iommu>', '<iommu model="virtio"/>'):
        root = ET.fromstring(VM.format("").replace("<devices>", "<devices>" + kind))
        assert same(nested.change(root, gpu.scan(), False), ET.fromstring(VM.format("")))


def inside(pc, flags="hypervisor svm"):  # noqa: F811
    import shutil
    shutil.rmtree(gpu.P("/sys/kernel/iommu_groups"), ignore_errors=True)
    pc.put("proc/cpuinfo", f"vendor_id : AuthenticAMD\nflags : {flags}\n")


def test_nobody_is_sent_to_the_bios_of_a_vm(pc):  # noqa: F811
    """The person ran virtual-virtman in a VM and was told to turn on SVM in the BIOS."""
    inside(pc)
    for flags in ("hypervisor svm", "hypervisor"):
        inside(pc, flags)
        said = " ".join(d for _l, t, d in gpu.checks() if t in ("Processor virtualization", "IOMMU"))
        assert "BIOS setup" not in said and "Nested Virtualization" in said and "nothing to change in a BIOS" in said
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


def test_which_windows_can_have_vms(pc):  # noqa: F811
    """The person asked for two messages: not supported now, and a Windows release that can't do it at all."""
    linux = ET.fromstring(VM.format(""))

    def says(name, version, variant="client", machine="x86_64"):
        return {"id": "mswindows", "pretty-name": name, "version-id": version, "variant-id": variant, "machine": machine}
    for answer, has in ((says("Windows 10 Home", "11"), False), (says("Windows 10 Home Single Language", "10"), False), (says("Windows 10 Pro", "11"), True),
                        (says("Windows 10 Pro N", "10"), True), (says("Windows 10 Education", "10"), True), (says("Windows 10 IoT Enterprise LTSC", "10"), True),
                        (says("Windows 10 Pro", "10", machine="x86"), False), (says("Windows 8.1", "8.1"), False), (says("Windows 8.1 Pro", "8.1"), True),
                        (says("Windows 7 Professional", "7"), False), (says("Windows 10 S", "10"), None), (says("Windows Server 2025 Standard", "2025", "server"), True),
                        (says("Windows Server 2003", "2003", "server"), False)):
        assert nested.release(linux, answer)[1] is has, answer
    assert nested.release(linux, says("Windows 10 Home", "11"))[0] == "Windows 11 Home"

    def by_id(short, arch="x86_64"):
        root = ET.fromstring(VM.format(WINDOWS.replace("win/10", "win/" + short)))
        root.find("os/type").set("arch", arch)
        return nested.release(root)
    assert by_id("11") == ("Windows 11", None) and by_id("7") == ("Windows 7", False) and by_id("xp") == ("Windows XP", False) and by_id("2k") == ("Windows 2000", False)
    assert by_id("2k3r2") == ("Windows Server 2003 R2", False) and by_id("2k22") == ("Windows Server 2022", True) and by_id("10", "i686")[1] is False
    assert nested.release(linux) is None and "QEMU/KVM" in nested.windows_note(None)[0][1]
    # what the VM itself says counts more than its definition
    assert nested.release(ET.fromstring(VM.format(WINDOWS)), {"id": "ubuntu"}) is None
    ((level, text),) = nested.windows_note(("Windows 11 Home", False))
    assert level == "bad" and "Windows 11 Home does not support Hyper-V" in text and "VirtualBox may work" in text
    assert "VirtualBox" not in nested.windows_note(("Windows 7", False))[0][1]      # today's VirtualBox does not run there
    ((level, text),) = nested.windows_note(("Windows 11 Pro", True))
    assert level == "caution" and "Hyper-V in Windows" in text and "Home" not in text and "only in Windows Server" in text
    assert "Home edition" in nested.windows_note(("Windows 11", None))[0][1] and "only in Windows Server" not in nested.windows_note(("Windows Server 2025", True))[0][1]
    # the last look into the disk knows the edition while the VM is off, but calls Windows 11 "Windows 10"
    eleven = ET.fromstring(VM.format(WINDOWS.replace("win/10", "win/11")))
    assert nested.release(eleven, nested.from_disk(eleven, {"system": "windows", "name": "Windows 10 Home"})) == ("Windows 11 Home", False)
    assert nested.release(linux, nested.from_disk(linux, {"system": "windows", "name": "Windows Server 2022 Standard"}))[1] is True
    assert nested.release(eleven, nested.from_disk(eleven, {"system": "linux", "name": "Ubuntu 26.04"})) is None and nested.from_disk(eleven, {}) is None


WIN_FEATURES = ('<features><acpi/><hyperv mode="custom"><relaxed state="on"/><vapic state="on"/><spinlocks state="on" retries="8191"/><vpindex state="on"/><synic state="on"/>'
                '<stimer state="on"><direct state="on"/></stimer><tlbflush state="on"><direct state="on"/></tlbflush><ipi state="on"/><evmcs state="on"/></hyperv>%s</features>')


def test_hyperv_in_windows_there_and_back(pc):  # noqa: F811
    for kvm in ("", '<kvm><hidden state="off"/><poll-control state="on"/></kvm>'):
        for cpu in ("", '<cpu mode="host-passthrough" check="none"/>', '<cpu mode="host-passthrough"><feature policy="disable" name="svm"/></cpu>',
                    '<cpu mode="custom"><model>EPYC</model><topology sockets="1" cores="4" threads="2"/></cpu>'):
            root = ET.fromstring(VM.format(WIN_FEATURES % kvm + cpu).replace("<devices>", "<devices>" + SATA))
            before = copy.deepcopy(root)
            assert not nested.hyperv(root)
            nested.hyperv_on(nested.hyperv_on(root))                        # twice does no harm
            assert nested.hyperv(root) and root.find("features/kvm/hidden").get("state") == "on"
            assert [e.tag for e in root.find("features/hyperv") if e.get("state") == "off"] == ["relaxed", "vapic", "tlbflush", "ipi", "evmcs"]
            assert not any(f.get("name") == "svm" and f.get("policy") == "disable" for f in root.findall("cpu/feature"))
            assert root.find("devices/iommu") is None and len(nested.sata(root)) == 2           # Windows keeps its disk where it is
            assert same(nested.hyperv_off(root), before)


def test_hyperv_and_the_iommu_do_not_disturb_each_other(pc):  # noqa: F811
    groups(pc, 15, 15)
    before = ET.fromstring(VM.format(WIN_FEATURES % "" + '<cpu mode="custom"><model>EPYC</model></cpu>'))
    iommu_on, iommu_off = (lambda r: nested.change(r, gpu.scan(), True)), (lambda r: nested.change(r, gpu.scan(), False))
    for steps in ((iommu_on, nested.hyperv_on, iommu_off, nested.hyperv_off), (nested.hyperv_on, iommu_on, nested.hyperv_off, iommu_off),
                  (iommu_on, nested.hyperv_on, nested.hyperv_off, iommu_off), (nested.hyperv_on, iommu_on, iommu_off, nested.hyperv_off)):
        root = copy.deepcopy(before)
        for i, step in enumerate(steps):
            step(root)
            if i == 2 and steps[3] is nested.hyperv_off:
                assert nested.hyperv(root)                                  # still there after the IOMMU went
        assert same(root, before), steps


def test_hyperv_warns_and_says_the_way_back(pc):  # noqa: F811
    root = ET.fromstring(VM.format(WIN_FEATURES % ""))
    said = " ".join(t for level, t in nested.hyperv_warnings(root, True, ("Windows 11 Pro", True)) if level == "bad")
    assert "backup" in said and "choose Off here" in said and "January 2026" in said and "bcdedit /set {default} hypervisorlaunchtype off" in said
    assert "has no Hyper-V" in nested.hyperv_warnings(root, True, ("Windows 11 Home", False))[0][1]
    assert nested.hyperv_warnings(root, False, None) == []
    nested.hyperv_on(root)
    assert "bcdedit" in nested.hyperv_warnings(root, False, None)[0][1]


def test_off_brings_disks_back_that_an_old_version_left_on_virtio(pc):  # noqa: F811
    """Up to 1.69.0 libvirt could drop the note about what the VM had. Off then left Windows on VirtIO, where it does not start."""
    groups(pc, 15, 15)
    windows = '<metadata><l:libosinfo xmlns:l="http://libosinfo.org/xmlns/libvirt/domain/1.0"><l:os id="http://microsoft.com/win/11"/></l:libosinfo></metadata>'
    disks = ('<disk type="file" device="disk"><target dev="sda" bus="sata"/><address type="drive" controller="0" bus="0" target="0" unit="0"/></disk>'
             '<disk type="file" device="cdrom"><target dev="sdb" bus="sata"/><address type="drive" controller="0" bus="0" target="0" unit="1"/></disk></devices>')

    def lost(system=windows):
        root = ET.fromstring(VM.format(system + "<features/>").replace("</devices>", disks))
        nested.turn_on(root, gpu.scan())
        meta = root.find("metadata")                                    # what libvirt did: the note goes, the rest stays
        for el in list(meta):
            if "virtmenu" in el.tag:
                meta.remove(el)
        return root

    def buses(root):
        return [d.find("target").get("bus") for d in root.findall("devices/disk")]
    root = lost()
    assert nested.kept(root) is None and buses(root) == ["scsi", "scsi"] and len(nested.left_behind(root)) == 2
    assert "back to SATA" in " ".join(t for _l, t in nested.warnings(root, False, True))
    nested.change(root, gpu.scan(), False)
    assert buses(root) == ["sata", "sata"] and root.find("devices/iommu") is None and not nested.left_behind(root)
    # Off was already pressed with the old version: the IOMMU is gone, the disks are still there
    root = lost()
    nested.remove(root)
    assert nested.advice(root, "x", [])[0][0] == "bad"
    nested.change(root, gpu.scan(), False)
    assert buses(root) == ["sata", "sata"] and nested.advice(root, "x", []) == []
    # The person decides that they stay, and is not asked again
    root = lost()
    nested.change(root, gpu.scan(), False, to_sata=False)
    assert buses(root) == ["scsi", "scsi"] and not nested.left_behind(root)
    # Linux starts from VirtIO, and a Windows VM with its own SCSI disk was never changed by us
    assert not nested.left_behind(lost("<metadata><a xmlns='urn:x'/></metadata>"))
    own = ET.fromstring(VM.format(windows).replace("</devices>", disks.replace('bus="sata"', 'bus="scsi"')))
    assert not nested.left_behind(own)
