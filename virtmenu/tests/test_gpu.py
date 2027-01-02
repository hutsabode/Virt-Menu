"""Passthrough engine tests against a simulated PCI tree and kernel."""
import json
import os
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from virtmenu import gpu  # noqa: E402

UUID = "11111111-2222-3333-4444-555555555555"
UUID2 = "11111111-2222-3333-4444-666666666666"
DOM = f"""<domain type='kvm'><name>win11</name><uuid>{UUID}</uuid>
<os firmware='efi'><type arch='x86_64' machine='pc-q35-10.2'>hvm</type></os>
<features><acpi/></features>
<devices><video><model type='qxl' ram='65536'/><address type='pci' bus='0x00' slot='0x01'/></video><graphics type='spice'/></devices></domain>"""


class Kernel:
    """A little PCI tree on disk, plus enough kernel behaviour to bind drivers."""

    def __init__(self, tmp):
        self.root, self.calls, self.fail_on, self.units = str(tmp), [], None, {
            "display-manager.service", "nvidia-persistenced.service"}
        self.native = {}
        for d in ("sys/bus/pci/drivers", "sys/bus/pci/devices", "etc", "run", "usr/bin", "proc/self",
                  "sys/kernel/iommu_groups"):
            os.makedirs(f"{self.root}/{d}", exist_ok=True)
        self.put("proc/cpuinfo", "GenuineIntel vmx")
        self.put("usr/bin/dracut", "")

    def put(self, path, text):
        full = f"{self.root}/{path}"
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def add(self, addr, ids, cls, group, driver="", boot_vga=None, label="", display=None):
        b = f"sys/bus/pci/devices/{addr}"
        v, d = ids.split(":")
        self.put(b + "/vendor", "0x" + v)
        self.put(b + "/device", "0x" + d)
        self.put(b + "/class", f"0x{cls:04x}00")
        self.put(b + "/label", label or addr)
        self.put(b + "/driver_override", "(null)")
        if boot_vga is not None:
            self.put(b + "/boot_vga", str(int(boot_vga)))
        if group is not None:
            g = f"{self.root}/sys/kernel/iommu_groups/{group}"
            os.makedirs(g, exist_ok=True)
            os.symlink(g, f"{self.root}/{b}/iommu_group")
        if display:
            self.put(f"{b}/drm/card0/card0-{display}/status", "connected\n")
        self.native[addr] = driver
        if driver:
            self.bind(addr, driver)

    def bind(self, addr, drv):
        d = f"{self.root}/sys/bus/pci/drivers/{drv}"
        os.makedirs(d, exist_ok=True)
        os.symlink(d, f"{self.root}/sys/bus/pci/devices/{addr}/driver")
        if drv == "nvidia":
            for m in gpu.NVIDIA_MODULES:
                os.makedirs(f"{self.root}/sys/module/{m}", exist_ok=True)

    def probe(self, addr):
        ov = gpu.read(f"/sys/bus/pci/devices/{addr}/driver_override")
        want = self.native[addr] if ov in ("", "(null)") else ov
        if want == "nvidia" and not os.path.isdir(f"{self.root}/sys/module/nvidia"):
            return
        if want and not gpu.current_driver(addr):
            self.bind(addr, want)

    def sysfs(self, path, value, timeout=30):
        self.calls.append((path, value))
        if self.fail_on and self.fail_on(path, value):
            self.fail_on = None
            raise gpu.GpuError("simulated failure")
        if path.endswith("/drivers_probe"):
            self.probe(value)
        elif path.endswith("/driver/unbind"):
            os.unlink(f"{self.root}/sys/bus/pci/devices/{value}/driver")
        else:
            self.put(path.lstrip("/"), value)

    def run(self, *cmd, timeout=60):
        self.calls.append(cmd)
        if cmd[:2] == ("systemctl", "is-active"):
            return 0, "active" if cmd[2] in self.units else "inactive"
        if cmd[:2] == ("systemctl", "stop"):
            self.units.discard(cmd[2])
        if cmd[:2] == ("systemctl", "start"):
            self.units.add(cmd[-1])
        if cmd[:2] == ("modprobe", "-r"):
            os.rmdir(f"{self.root}/sys/module/{cmd[2]}")
        elif cmd[0] == "modprobe" and cmd[1] == "nvidia":
            os.makedirs(f"{self.root}/sys/module/nvidia", exist_ok=True)
            for a in self.native:
                self.probe(a)
        if self.fail_on and self.fail_on(*cmd[:2]):
            self.fail_on = None
            return 1, "simulated failure"
        return 0, ""

    def drivers(self):
        return {a: gpu.current_driver(a) for a in self.native}


@pytest.fixture
def k(tmp_path, monkeypatch):
    kern = Kernel(tmp_path)
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(gpu, "run", kern.run)
    monkeypatch.setattr(gpu, "sysfs", kern.sysfs)
    monkeypatch.setattr(gpu.time, "sleep", lambda s: None)
    monkeypatch.setattr(gpu, "holders", lambda nodes: {})
    kern.links = []                              # the plans that the private network was last fitted to
    monkeypatch.setattr(gpu, "link_network", lambda conn, plans: kern.links.append(dict(plans)))
    return kern


def nvidia(k, bus="01", group=1, ids="10de:2684", boot=False, **kw):
    k.add(f"0000:{bus}:00.0", ids, 0x0300, group, "nvidia", boot, "RTX 4090", **kw)
    k.add(f"0000:{bus}:00.1", "10de:22ba", 0x0403, group, "snd_hda_intel")


def intel(k, boot=True, **kw):
    k.add("0000:00:02.0", "8086:a780", 0x0300, 0, "i915", boot, "UHD 770", **kw)


class Dom:
    def __init__(self, xml=DOM, name="win11"):
        self.xml, self.n, self.on = xml, name, False

    def isActive(self):
        return self.on

    def name(self):
        return self.n

    def UUIDString(self):
        return UUID

    def XMLDesc(self, flags=0):
        return self.xml


class Conn:
    def __init__(self, dom=None):
        self.dom = dom or Dom()

    def lookupByUUIDString(self, u):
        if u != UUID:
            raise LookupError(u)
        return self.dom

    def defineXML(self, xml):
        self.dom.xml = xml

    def listAllDomains(self):
        return [self.dom, *getattr(self, "more", [])]


def plan(devs, mode="switch", **kw):
    return dict(uuid=UUID, vm="win11", mode=mode, devices=devs, **kw)


def hostdevs(xml):
    return [gpu._hostdev_addr(h) for h in ET.fromstring(xml).findall("devices/hostdev")]


def test_one_gpu_is_shared_with_the_desktop(k):
    nvidia(k, boot=True)
    addrs, host, _ = gpu.recommend(gpu.scan())
    assert (addrs, host) == (["0000:01:00.0"], None)


def test_host_keeps_integrated_gpu_even_if_card_is_primary(k):
    nvidia(k, boot=True)
    intel(k, boot=False)
    nvidia(k, bus="02", group=2)
    addrs, host, _ = gpu.recommend(gpu.scan())
    assert host.addr == "0000:00:02.0"
    assert addrs == ["0000:01:00.0", "0000:02:00.0"]


def test_amd_apu_is_integrated_and_its_cpu_functions_stay(k):
    k.add("0000:0b:00.0", "1002:164e", 0x0300, 9, "amdgpu", True)
    k.add("0000:0b:00.1", "1002:1640", 0x0403, 10, "snd_hda_intel")
    k.add("0000:0b:00.2", "1022:1649", 0x1080, 11, "ccp")
    k.add("0000:03:00.0", "1002:744c", 0x0300, 3, "amdgpu", False)
    devs = gpu.scan()
    assert devs["0000:0b:00.0"].integrated and not devs["0000:03:00.0"].integrated
    assert gpu.expand(devs, ["0000:0b:00.0"])[0] == ["0000:0b:00.0", "0000:0b:00.1"]


def test_card_brings_audio_and_ignores_bridge(k):
    intel(k)
    k.add("0000:00:01.0", "8086:a70d", 0x0604, 1, "pcieport")
    nvidia(k)
    addrs, errors = gpu.expand(gpu.scan(), ["0000:01:00.0"])
    assert addrs == ["0000:01:00.0", "0000:01:00.1"] and not errors


def test_group_shared_with_system_disk_is_warned_about(k):
    nvidia(k, boot=True)
    k.add("0000:02:00.0", "144d:a80a", 0x0108, 1, "nvme")
    dev = f"{k.root}/sys/bus/pci/devices/0000:02:00.0/nvme/nvme0/nvme0n1"
    k.put(f"{dev[len(k.root)+1:]}/nvme0n1p2/partition", "2")
    os.makedirs(f"{k.root}/sys/block")
    os.symlink(dev, f"{k.root}/sys/block/nvme0n1")
    os.makedirs(f"{k.root}/sys/class/block/nvme0n1p2/holders/dm-0")
    os.makedirs(f"{k.root}/sys/class/block/dm-0")
    os.symlink(dev, f"{k.root}/sys/class/block/nvme0n1")
    k.put("sys/class/block/dm-0/dev", "252:0")
    k.put("proc/self/mountinfo", "22 1 252:0 / / rw - ext4 /dev/mapper/root rw")
    whole, errors, warnings = gpu.review(plan(["0000:01:00.0"]))
    assert "0000:02:00.0" in whole and not errors               # it is the person's decision, after a plain warning
    assert any("nvme0n1" in w and "freeze" in w and isinstance(w, gpu.Risk) for w in warnings) and any("ACS" in w for w in warnings)


@pytest.mark.parametrize("cpu,table,fixable", [
    ("GenuineIntel", "DMAR", True), ("GenuineIntel", None, False),
    ("AuthenticAMD", "IVRS", False), ("AuthenticAMD", None, False)])
def test_iommu_diagnosis(k, cpu, table, fixable):
    k.put("proc/cpuinfo", cpu)
    if table:
        k.put("sys/firmware/acpi/tables/" + table, "")
    ok, why, fix = gpu.iommu_state()
    assert not ok and fix is fixable and ("BIOS" in why)


def test_boot_plan_round_trip(k):
    intel(k)
    nvidia(k)
    conn = Conn()
    assert gpu.apply(plan(["0000:01:00.0"], "boot", no_video=True, hide_kvm=True), conn) is False     # a VM can take it without a restart
    rule = gpu.read(gpu.UDEV_RULE)
    assert 'KERNEL=="0000:01:00.1"' in rule and 'ATTR{device}=="0x2684"' in rule and "00:02.0" not in rule
    assert os.path.exists(gpu.P(gpu.DRACUT_CONF)) and not os.path.exists(gpu.P(gpu.INITRAMFS_HOOK))
    assert hostdevs(conn.dom.xml) == ["0000:01:00.0", "0000:01:00.1"]
    assert "'none'" in conn.dom.xml.replace('"', "'") and "vendor_id" in conn.dom.xml
    # applying again replaces instead of piling up
    gpu.apply(plan(["0000:01:00.0"], "boot"), conn)
    assert len(hostdevs(conn.dom.xml)) == 2 and "qxl" in conn.dom.xml and "vendor_id" not in conn.dom.xml
    assert gpu.undo(UUID, conn) is True
    assert not hostdevs(conn.dom.xml) and "qxl" in conn.dom.xml
    assert ET.fromstring(conn.dom.xml).find("devices/video/address") is None   # its slot may be taken
    assert not os.path.exists(gpu.P(gpu.UDEV_RULE)) and gpu.load_plans() == {}


def test_failed_boot_image_rolls_everything_back(k):
    intel(k)
    nvidia(k)
    conn = Conn()
    k.fail_on = lambda a, b=None: a == "update-initramfs"
    with pytest.raises(gpu.GpuError, match="boot image"):
        gpu.apply(plan(["0000:01:00.0"], "boot"), conn)
    assert conn.dom.xml == DOM and gpu.load_plans() == {}
    assert not os.path.exists(gpu.P(gpu.UDEV_RULE)) and not os.path.exists(gpu.P(gpu.DRACUT_CONF))


def test_undo_still_works_when_vm_was_deleted_or_libvirt_is_down(k):
    intel(k)
    nvidia(k)
    gpu.apply(plan(["0000:01:00.0"], "boot"), Conn())
    gpu.undo("all", None)
    assert gpu.load_plans() == {} and not os.path.exists(gpu.P(gpu.UDEV_RULE))


def fire(op, sub, xml=DOM):
    """What libvirt does when a VM starts or ends. The definition has the hardware of the setup in it, as after apply()."""
    own = gpu.load_plans().get(ET.fromstring(xml).findtext("uuid"))
    if own and "<hostdev" not in xml:
        xml = gpu.change_domain(xml, own)[0]
    gpu.hook(["win11", op, sub, "-"], xml)


def test_single_gpu_hand_over_and_back(k):
    nvidia(k, boot=True)
    before = k.drivers()
    gpu.apply(plan(["0000:01:00.0"]), Conn())
    fire("prepare", "begin")
    assert set(k.drivers().values()) == {"vfio-pci"}
    assert "display-manager.service" not in k.units
    assert not os.path.isdir(gpu.P("/sys/module/nvidia"))
    fire("release", "end")
    assert k.drivers() == before
    assert k.units == {"display-manager.service", "nvidia-persistenced.service"}
    assert not os.listdir(gpu.P(gpu.RUN_DIR))
    fire("release", "end")                       # a second release changes nothing


@pytest.mark.parametrize("step", range(12))
def test_any_failure_during_hand_over_restores_the_desktop(k, step):
    nvidia(k, boot=True)
    before = k.drivers()
    gpu.apply(plan(["0000:01:00.0"]), Conn())
    n = iter(range(step + 1))
    k.fail_on = lambda a, b=None: (a.startswith("/sys") or (a, b) == ("modprobe", "vfio-pci")) \
        and next(n) == step
    try:
        fire("prepare", "begin")
    except gpu.GpuError:
        k.fail_on = None
        assert k.drivers() == before
        assert "display-manager.service" in k.units
        assert not os.listdir(gpu.P(gpu.RUN_DIR))
    else:
        k.fail_on = None
        assert set(k.drivers().values()) == {"vfio-pci"}


def test_desktop_reopens_when_another_gpu_remains(k):
    intel(k)
    nvidia(k)
    gpu.apply(plan(["0000:01:00.0"]), Conn())
    fire("prepare", "begin")
    assert k.drivers()["0000:00:02.0"] == "i915" and "display-manager.service" in k.units


def test_two_gpus_both_handed_over(k):
    nvidia(k, boot=True)
    nvidia(k, bus="02", group=2)
    gpu.apply(plan(["0000:01:00.0", "0000:02:00.0"]), Conn())
    fire("prepare", "begin")
    assert set(k.drivers().values()) == {"vfio-pci"}
    fire("release", "end")
    # Ubuntu gets back the card that its screen needs. The other one waits for the next VM.
    assert k.drivers() == {"0000:01:00.0": "nvidia", "0000:01:00.1": "snd_hda_intel", "0000:02:00.0": "vfio-pci", "0000:02:00.1": "vfio-pci"}


def test_plain_device_leaves_the_desktop_alone(k):
    intel(k)
    k.add("0000:05:00.0", "8086:15f3", 0x0200, 5, "igc")
    gpu.apply(plan(["0000:05:00.0"]), Conn())
    fire("prepare", "begin")
    assert k.drivers()["0000:05:00.0"] == "vfio-pci" and ("systemctl", "stop", "display-manager.service") not in k.calls


def test_vm_without_a_plan_is_ignored(k):
    nvidia(k)
    fire("prepare", "begin")
    assert k.drivers()["0000:01:00.0"] == "nvidia"


def test_same_gpu_cannot_be_taken_twice(k, monkeypatch):
    nvidia(k, boot=True)
    gpu.apply(plan(["0000:01:00.0"]), Conn())
    fire("prepare", "begin")
    plans = gpu.load_plans()
    plans[UUID2] = {**plans[UUID], "uuid": UUID2}
    k.put(gpu.PLANS[1:], json.dumps(plans))
    monkeypatch.setattr(gpu, "qemu_processes", lambda: [(7, UUID, "win11", set())])
    with pytest.raises(gpu.GpuError, match="win11 is running and has .*RTX 4090"):
        fire("prepare", "begin", DOM.replace(UUID, UUID2))
    # The same note without its VM is left over from a crash. The card goes back to Ubuntu and then to the VM that starts.
    monkeypatch.setattr(gpu, "qemu_processes", lambda: [])
    os.unlink(gpu.P(f"/run/virtmenu-starts/{UUID}.json"))      # counts as starting for as long as its hook, this process, works
    fire("prepare", "begin", DOM.replace(UUID, UUID2))
    assert not os.path.exists(gpu.state_path(UUID)) and os.path.exists(gpu.state_path(UUID2)) and k.drivers()["0000:01:00.0"] == "vfio-pci"


@pytest.mark.parametrize("bad", [
    {"mode": "other"}, {"devices": ["../../etc"]}, {"uuid": "x"},
    {"usb": [{"vendor": "046d\n", "product": "c52b"}]},
    {"rom": {"0000:01:00.0": "/usr/share/vgabios/../../etc/shadow"}}, {"rom": {"0000:01:00.0": "/etc/x"}}])
def test_bad_input_is_refused(k, bad):
    with pytest.raises(gpu.GpuError, match="not valid"):
        gpu.check_plan_input({**plan(["0000:01:00.0"]), **bad})


def test_rom_validation(k):
    k.add("0000:01:00.0", "10de:1b80", 0x0300, 1)
    good = b"\x55\xaa" + b"\0" * 100 + b"PCIR" + b"\0" * 400
    assert gpu.save_rom(good, "0000:01:00.0").startswith(gpu.ROM_DIR)
    with pytest.raises(gpu.GpuError):
        gpu.save_rom(b"NVGI" + good, "0000:01:00.0")


def windowed(k, **kw):
    return plan(["0000:01:00.0"], "boot", window=dict(mib=64, size="2560x1440"), **kw)


def test_memory_size_matches_the_manual():
    assert [gpu.frame_mib(*r) for r in ((1920, 1080), (1920, 1200), (2560, 1440), (3840, 2160))] == [64, 64, 128, 256]


def test_picture_needs_a_second_gpu(k):
    nvidia(k, boot=True)
    p = {**windowed(k), "mode": "switch"}
    assert any("no graphics card is left for Ubuntu" in w and isinstance(w, gpu.Risk) for w in gpu.review(p)[2])


def test_picture_round_trip(k, monkeypatch):
    intel(k)
    nvidia(k)
    monkeypatch.setenv("PKEXEC_UID", str(os.getuid()))
    conn = Conn(Dom(DOM.replace("</devices>", "<input type='tablet' bus='usb'/><memballoon model='virtio'/></devices>")))
    before = canon(conn.dom.xml)
    gpu.apply(windowed(k), conn)
    x = conn.dom.xml
    assert "<shmem" in x and "52:54:00:76:6d:02" in x and 'type="e1000e"' in x and "tablet" in x
    gpu.ready_window(gpu.load_plans()[UUID])
    st = os.stat(gpu.P(gpu.frame_path(gpu.load_plans()[UUID])))
    assert st.st_size == 64 << 20 and st.st_mode & 0o777 == 0o660
    gpu.apply(windowed(k), conn)                 # twice must not pile up
    assert conn.dom.xml.count("ivshmem-plain") == 1 and conn.dom.xml.count("52:54:00:76:6d") == 1
    gpu.undo(UUID, conn)
    assert canon(conn.dom.xml) == before and k.links[-1] == {}


OLD_WINDOW = """<q:commandline xmlns:q='http://libvirt.org/schemas/domain/qemu/1.0'><q:arg value='-device'/><q:arg
 value="{'id':'virtmenu-lg'}"/><q:arg value='-object'/><q:arg value="{'id':'virtmenu-lgmem','mem-path':'/dev/kvmfr0'}"/></q:commandline>"""


def test_update_from_1_1_0_leaves_no_looking_glass(k):
    intel(k)
    nvidia(k)
    k.put("etc/libvirt/qemu.conf", f"user = \"x\"\n{gpu.MARK[0]}\ncgroup_device_acl = []\n{gpu.MARK[1]}\n")
    k.put("etc/modprobe.d/virtmenu-kvmfr.conf", "options kvmfr static_size_mb=64")
    conn = Conn(Dom(DOM.replace("</devices>", "<memballoon model='none'/></devices>" + OLD_WINDOW)))
    p = {**plan(["0000:01:00.0"], "boot"), "vm": "win11", "window": dict(mib=64, size="2560x1440", fast=True, uid=0),
         "saved": {"memballoon": ["<memballoon model='virtio'/>"], "tablet": ["<input type='tablet' bus='usb'/>"]}}
    k.put("etc/virtmenu/plans.json", json.dumps({UUID: p}))
    gpu.migrate(conn)
    x = conn.dom.xml
    assert "kvmfr" not in x and "<shmem" in x and "tablet" in x and "virtio" in x
    assert "acl" not in gpu.read(gpu.QEMU_CONF) and gpu.read(gpu.KVMFR_CONF) == ""
    assert gpu.load_plans()[UUID]["window"]["link"] == 2
    gpu.migrate(conn)                            # nothing left to do
    assert conn.dom.xml == x


def moved(k, old, new):
    """Unplug a card's functions and plug them in at another bus."""
    base = f"{k.root}/sys/bus/pci/devices"
    for fn in ("0", "1"):
        os.rename(f"{base}/0000:{old}:00.{fn}", f"{base}/0000:{new}:00.{fn}")


def set_up(k, mode="boot"):
    intel(k)
    nvidia(k)
    c = Conn()
    gpu.apply(dict(uuid=UUID, mode=mode, devices=["0000:01:00.0"]), c)
    return c, gpu.load_plans()[UUID]


def test_unchanged_hardware_has_no_notes(k):
    _c, plan = set_up(k)
    assert gpu.follow(plan, gpu.scan())[1] == []


def test_moved_card_is_followed(k):
    c, plan = set_up(k)
    moved(k, "01", "03")
    new, notes = gpu.follow(plan, gpu.scan())
    assert new["devices"] == ["0000:03:00.0", "0000:03:00.1"] and len(notes) == 2
    gpu.apply(new, c)
    assert "bus='0x01'" not in c.dom.xml.replace('"', "'") and gpu.follow(gpu.load_plans()[UUID], gpu.scan())[1] == []


@pytest.mark.parametrize("mode", ["boot", "switch"])
def test_other_device_in_the_slot_is_never_handed_over(k, mode):
    c, plan = set_up(k, mode)
    moved(k, "01", "03")
    k.add("0000:01:00.0", "144d:a80a", 0x0108, 9, "nvme", label="Samsung 980 PRO")
    before = k.drivers()
    with pytest.raises(gpu.GpuError, match="hardware in this computer changed"):
        gpu.hook(["win11", "prepare", "begin", "-"], c.dom.xml)
    assert k.drivers() == before and "0000:01:00.0" not in gpu.follow(plan, gpu.scan())[0]["devices"]


def test_a_vm_that_starts_without_its_card_does_not_need_it_in_the_computer(k):
    """Start without the card this time: the definition for that start names no hardware, so it does not matter what is in the slot by now."""
    set_up(k)
    moved(k, "01", "03")
    before = k.drivers()
    gpu.hook(["win11", "prepare", "begin", "-"], DOM)
    assert k.drivers() == before


def test_replaced_card_is_not_kept_for_the_old_plan(k):
    _c, plan = set_up(k)
    moved(k, "01", "03")
    k.add("0000:01:00.0", "1002:73ff", 0x0300, 9, "amdgpu", False, "RX 6600")
    text, _mode = gpu.system_files({UUID: plan}, gpu.scan())[gpu.UDEV_RULE]
    assert text is None


def test_two_equal_cards_are_not_guessed(k):
    _c, plan = set_up(k)
    moved(k, "01", "03")
    nvidia(k, "04", 4)
    new, notes = gpu.follow(plan, gpu.scan())
    assert new["devices"] == [] and all("no longer" in n for n in notes)


def test_undo_works_when_the_card_is_gone(k):
    c, _plan = set_up(k)
    moved(k, "01", "03")
    gpu.undo(UUID, c)
    assert "hostdev" not in c.dom.xml and gpu.load_plans() == {}


def test_only_gpus_ask_for_a_spare(k):
    set_up(k)
    rules = [x for x in gpu.read(gpu.UDEV_RULE).splitlines() if x.startswith("KERNEL")]
    assert "vfio-bind spare 0000:01:00.0\"" in rules[0] and "PROGRAM" not in rules[1]


HOSTDEV = """<hostdev mode='subsystem' type='pci' managed='yes'><source><address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/>
</source><rom file='/x.rom'/></hostdev>"""


def existing(extra="", tail=""):
    """A VM whose card was passed through with virt-manager."""
    return Conn(Dom(DOM.replace("</devices>", HOSTDEV + extra + "</devices>" + tail)))


def test_existing_vm_gets_its_picture_and_keeps_its_card(k):
    intel(k)
    nvidia(k)
    c = existing()
    before = canon(c.dom.xml)
    gpu.show_picture(UUID, "1920x1080", c)
    plan = gpu.load_plans()[UUID]
    assert "managed='yes'" in c.dom.xml.replace('"', "'") and "/x.rom" in c.dom.xml and "virtmenu-lg-" in c.dom.xml
    assert not os.path.exists(gpu.P(gpu.UDEV_RULE))
    gpu.hook(["win11", "prepare", "begin", "-"], c.dom.xml)
    assert os.path.getsize(gpu.P(gpu.frame_path(plan))) == 64 << 20
    gpu.show_picture(UUID, "3840x2160", c)                  # asking again only changes the size
    assert c.dom.xml.count("<shmem") == 1
    gpu.undo(UUID, c)
    assert canon(c.dom.xml) == before


def canon(xml):
    root = ET.fromstring(xml)
    for el in root.iter():
        el.text, el.tail = (el.text or "").strip(), ""
    kids = root.find("devices")
    kids[:] = sorted(kids, key=lambda e: ET.tostring(e))
    return ET.tostring(root)


@pytest.mark.parametrize("extra,tail,path", [
    ("<shmem name='looking-glass'><model type='ivshmem-plain'/><size unit='M'>64</size></shmem>", "", "/dev/shm/looking-glass"),
    ("", """<q:commandline xmlns:q='http://libvirt.org/schemas/domain/qemu/1.0'><q:arg value='-object'/><q:arg value="{'id':'l',
     'mem-path':'/dev/kvmfr0','size':67108864,'share':true}"/></q:commandline>""", "/dev/kvmfr0"),
    ("", """<q:commandline xmlns:q='http://libvirt.org/schemas/domain/qemu/1.0'><q:arg value='-object'/><q:arg
     value='memory-backend-file,id=l,share=on,mem-path=/dev/shm/looking-glass,size=64M'/></q:commandline>""", "/dev/shm/looking-glass")])
def test_earlier_looking_glass_setup_is_used_as_it_is(k, extra, tail, path):
    intel(k)
    nvidia(k)
    c = existing(extra, tail)
    before = canon(c.dom.xml)
    gpu.show_picture(UUID, "1920x1080", c)
    w = gpu.load_plans()[UUID]["window"]
    assert (w["path"], w["mib"]) == (path, 64) and c.dom.xml.count("virtmenu-lg-") == 0
    assert canon(gpu.strip_domain(c.dom.xml, gpu.load_plans()[UUID])) == before
    gpu.hook(["win11", "prepare", "begin", "-"], c.dom.xml)
    gpu.undo(UUID, c)
    assert canon(c.dom.xml) == before


def test_picture_can_be_added_to_a_vm_that_we_gave_its_card(k):
    """The person's Radeon VM was set up without the picture, and nothing on the picture's page could add it."""
    intel(k)
    nvidia(k)
    c = existing()
    before = canon(c.dom.xml)
    gpu.apply(dict(uuid=UUID, mode="boot", devices=["0000:01:00.0"]), c)
    rule = open(gpu.P(gpu.UDEV_RULE)).read()
    gpu.show_picture(UUID, "1920x1080", c)
    plan = gpu.load_plans()[UUID]
    assert plan["devices"] and plan["window"]["size"] == "1920x1080" and plan["window"]["link"]
    assert "virtmenu-lg-" in c.dom.xml and c.dom.xml.count("<hostdev") == len(plan["devices"]) and open(gpu.P(gpu.UDEV_RULE)).read() == rule
    gpu.undo(UUID, c)
    assert canon(c.dom.xml) == before


def test_picture_needs_a_card_in_the_vm_and_one_for_ubuntu(k):
    nvidia(k)
    with pytest.raises(gpu.GpuError, match="second GPU"):
        gpu.show_picture(UUID, "1920x1080", existing())
    with pytest.raises(gpu.GpuError, match="no graphics card"):
        gpu.show_picture(UUID, "1920x1080", Conn())


def test_undo_gives_back_hostdevs_the_vm_had_before(k):
    intel(k)
    nvidia(k)
    c = existing()
    before = canon(c.dom.xml)
    gpu.apply(dict(uuid=UUID, mode="boot", devices=["0000:01:00.0"]), c)
    assert "managed='yes'" not in c.dom.xml.replace('"', "'")
    gpu.undo(UUID, c)
    assert canon(c.dom.xml) == before


def test_undo_when_another_device_has_the_old_place(k):
    """libvirt refuses a definition in which two devices have one place. That kept the whole package from being removed."""
    c = existing()
    vm = ET.fromstring(c.dom.xml)
    own = vm.find("devices/hostdev")
    for a in own.findall("address"):
        own.remove(a)
    ET.SubElement(own, "address", type="pci", domain="0x0000", bus="0x06", slot="0x00", function="0x0")
    device = gpu._hostdev_addr(own)
    changed, saved = gpu.change_domain(ET.tostring(vm, encoding="unicode"), dict(uuid=UUID, devices=[device]))
    old = dict(uuid=UUID, devices=[device], saved=saved)
    place = lambda xml: [h.find("address") is not None for h in ET.fromstring(xml).findall("devices/hostdev") if gpu._hostdev_addr(h) == device]
    assert place(gpu.strip_domain(changed, old)) == [True]                  # its place is free, so it gets it back
    assert place(gpu.strip_domain(changed, old, places=False)) == [False]
    vm = ET.fromstring(changed)
    disk = ET.SubElement(vm.find("devices"), "controller", type="usb")
    ET.SubElement(disk, "address", type="pci", domain="0x0000", bus="0x06", slot="0x00", function="0x0")
    once = gpu.strip_domain(ET.tostring(vm, encoding="unicode"), old)
    assert place(once) == [False]
    assert place(gpu.strip_domain(once, old)) == [False]                    # a second time, after an undo that was cut short: still one of it
    assert place(gpu.strip_domain(once, dict(old, devices=[]))) == [False]  # also when the setup does not name it any more


def test_one_vm_does_not_keep_the_others_from_being_undone(k, capsys):
    """'undo all' is what removing the package does."""
    ids = [UUID[:-1] + x for x in "123"]

    class Dom:
        def __init__(self, uid, on):
            self.uid, self.on, self.xml = uid, on, DOM.replace(UUID, uid)

        def isActive(self):
            return self.on

        def XMLDesc(self, _flags):
            return self.xml

    doms = {u: Dom(u, u == ids[2]) for u in ids}

    class Libvirt:
        def lookupByUUIDString(self, u):
            return doms[u]

        def defineXML(self, xml):
            if ids[0] in xml:
                raise RuntimeError("no")

    os.makedirs(gpu.P("/etc/virtmenu"), exist_ok=True)
    gpu.write(gpu.PLANS, json.dumps({u: dict(uuid=u, vm=f"vm{i}", mode="switch", devices=[]) for i, u in enumerate(ids)}))
    with pytest.raises(gpu.GpuError, match="Shut down vm2 first. All others are done"):
        gpu.undo("all", Libvirt())
    assert list(gpu.load_plans()) == [ids[2]] and "vm0 keeps its definition" in capsys.readouterr().out
    doms[ids[2]].on = False
    gpu.undo("all", Libvirt())
    assert gpu.load_plans() == {}


# ------------------------------------------------ Fedora's virtio drivers

def test_driver_release_from_inf():
    from virtmenu import drivers
    text = "[Version]\r\nCatalogFile = netkvm.cat\r\nDriverVer = 07/22/2026,100.103.104.30200\r\n"
    assert drivers.about_inf(text.encode()) == ("NetKVM", "0.1.302")
    assert drivers.about_inf(text.encode("utf-16")) == ("NetKVM", "0.1.302")
    assert drivers.about_inf(text.replace("netkvm", "somebody").encode()) is None
    assert drivers.newest_of([("NetKVM", "0.1.96"), ("NetKVM", "0.1.302"), ("Balloon", "0.1.285")]) == \
        {"NetKVM": "0.1.302", "Balloon": "0.1.285"}


@pytest.mark.parametrize("wanted, replaced, skipped", [("0.1.285", True, True), ("0.1.302", False, False)])
def test_going_back_keeps_disk_drivers(monkeypatch, wanted, replaced, skipped):
    from virtmenu import drivers, guest
    put, skips = [], []

    class Dom:
        isActive = staticmethod(lambda: False)
        name = staticmethod(lambda: "win")
        UUIDString = staticmethod(lambda: "u")

    class Disk:
        def __init__(self, _dom, write=False):
            pass
        has_helper = close = lambda self: False
        put_windows = lambda self, files, notes: put.append(notes)     # noqa: E731
    monkeypatch.setattr(guest, "Disk", Disk)
    monkeypatch.setattr(guest, "look", lambda dom: ("windows", "Windows 11 Pro", {"viostor": "0.1.302", "NetKVM": "0.1.302"}))
    monkeypatch.setattr(guest, "driver_files", lambda s, n, v, skip: skips.append(skip) or {})
    monkeypatch.setattr(drivers, "seen", dict)
    monkeypatch.setattr(drivers, "remember", lambda *a, **k: None)
    guest.put_drivers(Dom(), wanted)
    assert ("drivers/replace" in put[0]) == replaced and "once" in put[0]
    assert ("viostor" in skips[0]) == skipped


def test_the_card_with_all_monitors_stays(tmp_path, monkeypatch):
    """As on a Ryzen with its monitors on the built-in graphics and two free cards."""
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    k = Kernel(str(tmp_path))
    k.add("0000:01:00.0", "10de:2507", 0x0300, 12, "vfio-pci", False, "RTX 3050")
    k.add("0000:04:00.0", "1002:73bf", 0x0300, 15, "amdgpu", False, "RX 6800 XT")
    k.add("0000:14:00.0", "1002:164e", 0x0300, 22, "amdgpu", True, "Raphael", display="DP-4")
    plan = dict(uuid="u", vm="v", mode="boot", usb=[])
    screen, free = dict(plan, devices=["0000:14:00.0"]), dict(plan, devices=["0000:01:00.0", "0000:04:00.0"])
    assert any("Plug a monitor" in w for w in gpu.review(screen, plans={})[2]) and gpu.idle_cards({"u": screen}, gpu.scan()) == []
    assert gpu.idle_cards({"u": free}, gpu.scan()) == free["devices"] and not any("Plug a monitor" in w for w in gpu.review(free, plans={})[2])
    everything = dict(plan, devices=[*free["devices"], "0000:14:00.0"])        # Ubuntu's own card changes hands, the others wait
    assert gpu.idle_cards({"u": everything}, gpu.scan()) == free["devices"] and any("closes your desktop" in w for w in gpu.review(everything, plans={})[2])


def test_a_device_tied_to_fixed_memory_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    k = Kernel(str(tmp_path))
    k.add("0000:01:00.0", "10de:2507", 0x0300, 12, "vfio-pci", False, "RTX 3050")
    k.add("0000:14:00.0", "1002:164e", 0x0300, 22, "amdgpu", True, "Raphael", display="DP-4")
    plan = dict(uuid="u", vm="v", mode="boot", usb=[], devices=["0000:01:00.0"])
    assert not any(isinstance(w, gpu.Risk) for w in gpu.review(plan, plans={})[2])
    (tmp_path / "sys/kernel/iommu_groups/12/devices/0000:01:00.0").mkdir(parents=True, exist_ok=True)
    (tmp_path / "sys/kernel/iommu_groups/12/reserved_regions").write_text("0x0 0xffff direct\n")
    assert any("fixed memory" in w and isinstance(w, gpu.Risk) for w in gpu.review(plan, plans={})[2])


class Other(Dom):
    def UUIDString(self):
        return "99999999-2222-3333-4444-555555555555"


def test_the_private_network_is_only_used_when_the_person_agreed(k, monkeypatch):
    intel(k)
    nvidia(k)
    monkeypatch.setenv("PKEXEC_UID", str(os.getuid()))
    conn, w = Conn(), windowed(k)
    w["window"]["private"] = False
    gpu.apply(w, conn)
    assert "<shmem" in conn.dom.xml and "52:54:00:76:6d" not in conn.dom.xml
    assert "link" not in gpu.load_plans()[UUID]["window"]
    gpu.apply(windowed(k), conn)
    assert conn.dom.xml.count("52:54:00:76:6d") == 1


def test_a_card_that_all_shot_gave_on_the_same_network_keeps_its_number(k, monkeypatch):
    intel(k)
    nvidia(k)
    monkeypatch.setenv("PKEXEC_UID", str(os.getuid()))
    conn = Conn()
    conn.more = [Other("<domain><devices><interface><mac address='52:54:00:76:6D:02'/></interface></devices></domain>")]
    gpu.apply(windowed(k), conn)
    assert gpu.load_plans()[UUID]["window"]["link"] == 3 and gpu.link_guests(conn, UUID) == {2}


def test_which_vms_need_the_private_network():
    assert "Windows" in gpu.needs_link("<libosinfo:os id='http://microsoft.com/win/11'/>")
    assert "Secure Boot" in gpu.needs_link("<os><loader readonly='yes' secure='yes' type='pflash'/></os>")
    assert "Secure Boot" in gpu.needs_link('<firmware><feature enabled="yes" name="secure-boot"/></firmware>')
    assert gpu.needs_link('<os><loader secure="no"/><feature enabled="no" name="secure-boot"/><feature enabled="yes" name="enrolled-keys"/></os>') == ""


# A Windows VM that does not exist yet, as the build page describes it
NEW = "11111111-2222-3333-4444-777777777777"
NEW_XML = DOM.replace(UUID, NEW).replace("<name>win11<", "<name>new<")


@pytest.mark.parametrize("private, link", [(True, 3), (False, None)])
def test_a_vm_that_does_not_exist_yet_can_be_planned_with_the_cards_picture(k, private, link):
    """Building a Windows VM with a graphics card failed here: the stand-in for the new VM did not know its own uuid."""
    from virtmenu import builder
    intel(k)
    nvidia(k)
    other = Conn(Dom(DOM.replace("<devices>", "<devices><interface type='network'><mac address='52:54:00:76:6d:02'/></interface>")))
    spec = dict(uuid=NEW, settings={"name": "new"}, card="0000:01:00.0", cards=["0000:01:00.0"], picture=True, size="1920x1080", private=private)
    plan, _plans, _before, after, _files, _devs = gpu.prepare(builder.card_plan(spec), builder.Draft(NEW_XML, "new", other))
    assert plan["window"].get("link") == link             # 2 belongs to the other VM
    assert ("52:54:00:76:6d:03" in after) == private and "hostdev" in after


def on_vfio(k, addr):
    """This device waits for VMs already."""
    os.unlink(f"{k.root}/sys/bus/pci/devices/{addr}/driver")
    k.bind(addr, "vfio-pci")


def test_sound_part_is_taken_without_a_restart(k):
    """The card waits for VMs, and libvirt gave its sound part back to Ubuntu when that VM was shut down."""
    intel(k)
    nvidia(k)
    on_vfio(k, "0000:01:00.0")
    assert gpu.apply(plan(["0000:01:00.0"], "boot"), Conn()) is False
    fire("prepare", "begin")
    assert k.drivers()["0000:01:00.1"] == "vfio-pci"


def test_a_restart_is_only_offered_when_the_desktop_uses_the_card(k, monkeypatch):
    """Ubuntu leaves the card alone from the next start. Until then the desktop would have to close when the VM takes it."""
    intel(k)
    nvidia(k)
    monkeypatch.setattr(gpu, "holders", lambda nodes: {7: "gnome-shell"})
    assert gpu.apply(plan(["0000:01:00.0"]), Conn()) is True
    monkeypatch.setattr(gpu, "holders", lambda nodes: {})
    assert gpu.apply(plan(["0000:01:00.0"]), Conn()) is False


def test_a_tpm_install_leaves_no_card_alone(k):
    intel(k)
    nvidia(k)
    k.put("proc/cmdline", "snapd_recovery_mode=run")
    assert gpu.idle_cards({UUID: plan(["0000:01:00.0"])}, gpu.scan()) == []


@pytest.mark.parametrize("card, status, opens", [
    (True, "Status: active\n\nTo Action From\n47800:48055/tcp on virbr-vmpic ALLOW Anywhere\n67/udp on virbr-vmpic ALLOW Anywhere", False),
    (True, "Status: active\n\nTo Action From\n22/tcp ALLOW Anywhere\n67/udp on virbr0 ALLOW Anywhere", True),        # turned on after the network was made
    (True, "Status: inactive", False), (False, "Status: active", False)])
def test_the_firewall_is_looked_at_when_a_vm_with_our_card_starts(monkeypatch, card, status, opens):
    """Without the rule for port 67 the VM gets no address, and its start waits a minute for one."""
    ran = []
    monkeypatch.setattr(gpu.distro, "firewalld", lambda: False)
    monkeypatch.setattr(gpu, "log", lambda _t: None)
    monkeypatch.setattr(gpu, "run", lambda *a, **_k: ran.append(a) or (0, status))
    gpu.link_still_open(f"<mac address='52:54:00:{'76:6D' if card else '11:22'}:02'/>")
    assert any("allow" in a and "67" in a for a in ran) == opens
    assert card or not ran                      # a VM without the card costs nothing


@pytest.mark.parametrize("ask", [["undo", "all"], ["wheel", "off"], ["reach", "suspend"]])
def test_the_old_package_takes_nothing_away_when_the_new_name_replaces_it(ask, monkeypatch, capsys):
    """Its removal script would otherwise undo passthrough for all VMs in the middle of an update."""
    monkeypatch.setattr(gpu, "undo", lambda *a: pytest.fail("undone"))
    monkeypatch.setenv("DPKG_MAINTSCRIPT_PACKAGE", "virtmenu")
    assert gpu.main(ask) == 0 and "READY" in capsys.readouterr().out
    monkeypatch.setenv("DPKG_MAINTSCRIPT_PACKAGE", "virtual-virtman")
    assert not gpu.replaced()                   # removing this package itself still gives the hardware back


def test_a_slow_card_on_the_private_network_is_found():
    vm = lambda mac, model: ET.fromstring(f'<domain><devices><interface type="network"><mac address="52:54:00:11:22:33"/><model type="e1000e"/></interface>'
                                          f'<interface type="network"><mac address="{mac}"/>{model}</interface></devices></domain>')
    assert gpu.slow_link(vm("52:54:00:76:6d:02", '<model type="e1000e"/>')) == ("52:54:00:76:6d:02", "e1000e")
    assert gpu.slow_link(vm("52:54:00:76:6E:02", "")) == ("52:54:00:76:6E:02", "rtl8139")
    assert gpu.slow_link(vm("52:54:00:76:6d:02", '<model type="virtio"/>')) is None
    assert gpu.slow_link(vm("52:54:00:44:55:66", '<model type="e1000e"/>')) is None, "the VM's own cards are its own business"


def test_the_picture_memory_survives_when_the_person_signs_out(k, monkeypatch):
    """systemd deletes what belongs to a person from /dev/shm when they sign out, so the memory of a running VM must not be theirs."""
    owners, lists = [], []
    monkeypatch.setattr(gpu.os, "fchown", lambda fd, uid, gid: owners.append(uid))
    monkeypatch.setattr(gpu.os, "setxattr", lambda fd, name, value: lists.append((name, value)))
    path = os.path.join(k, "memory") if isinstance(k, (str, os.PathLike)) else gpu.P("/memory")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    gpu.share_memory(os.open(path, os.O_CREAT | os.O_RDWR), {"uid": 1000})
    assert owners == [0] and lists == [("system.posix_acl_access", gpu.access_for(1000))]

    def refuses(*_a):
        raise OSError(95, "Operation not supported")
    monkeypatch.setattr(gpu.os, "setxattr", refuses)
    gpu.share_memory(os.open(path, os.O_RDWR), {"uid": 1000})
    assert owners[-1] == 1000                   # better until they sign out than not at all
    assert os.stat(path).st_mode & 0o777 == 0o660


def test_after_an_update_the_memory_of_a_running_vm_is_shared_anew(k, monkeypatch):
    monkeypatch.setattr(gpu, "load_plans", lambda: {"a": {"uuid": "aaaaaaaa-1", "vm": "a", "window": {"uid": 1000, "mib": 1}}, "b": {"uuid": "bbbbbbbb-1", "vm": "b", "window": {"uid": 1000, "mib": 1}},
                                                    "c": {"uuid": "cccccccc-1", "vm": "c", "window": None}, "d": {"uuid": "dddddddd-1", "vm": "d", "window": {"uid": 1000, "path": "/dev/kvmfr0"}}})
    there = gpu.P(gpu.frame_path({"uuid": "aaaaaaaa-1", "window": {"uid": 1000}}))
    os.makedirs(os.path.dirname(there), exist_ok=True)
    open(there, "w").close()
    done = []
    monkeypatch.setattr(gpu, "share_memory", lambda fd, w: (os.close(fd), done.append(w["uid"])))
    gpu.keep_memory()                           # b is off, so its file isn't there, and d brings its own
    assert done == [1000]
