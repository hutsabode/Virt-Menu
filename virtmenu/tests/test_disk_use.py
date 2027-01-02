"""Who has a VM's disks before it starts. The two Ubuntu Studio VMs of the first test are the ones that this was written for: one installation, two cards."""
import os
import subprocess
import sys
import types
import xml.etree.ElementTree as ET

import pytest

from virtmenu import core, disk_use, gpu

QEMU = ('internal error: process exited while connecting to monitor: 2026-12-27T23:26:20.610142Z qemu-system-x86_64: -blockdev {"node-name":"libvirt-2-format","read-only":false,'
        '"driver":"qcow2","file":"libvirt-2-storage","backing":null}: Failed to get "write" lock\nIs another process using the image [%s]?')


def disk(path, more="", device="disk", bus="scsi", kind="file"):
    return f"<disk type='{kind}' device='{device}'><source {'dev' if kind == 'block' else 'file'}='{path}'/><target dev='sda' bus='{bus}'/>{more}</disk>"


def under(path):
    return f"<backingStore type='file'><source file='{path}'/><backingStore/></backingStore>"


class Dom:
    def __init__(self, name, *disks, state="off", nics=""):
        """nics: any other hardware, too."""
        self.name, self.UUIDString, self.isActive = lambda: name, lambda: "id-" + name, lambda: state == "runs"
        self.hasManagedSaveImage, self.snapshotNum = lambda _f: state == "saved", lambda _f: 0
        self.managedSaveGetXMLDesc = lambda _f: self.XMLDesc(0)
        self.metadata = lambda *_: ""
        self.XMLDesc = lambda _f: f"<domain><name>{name}</name><devices>{''.join(disks)}{nics}</devices></domain>"


def host(*doms, volumes=None):
    """A Host with these VMs, the first of which is to start. volumes: {image: the one it builds on}."""
    def volume(path):
        if path not in (volumes or {}):
            raise core.libvirt.libvirtError("no such volume")
        return types.SimpleNamespace(XMLDesc=lambda: f"<volume><backingStore><path>{volumes[path]}</path></backingStore></volume>")
    h = core.Host("qemu:///system")
    h.open = lambda: types.SimpleNamespace(listAllDomains=lambda *_: list(doms), storageVolLookupByPath=volume)
    h.dom = lambda uuid: next(d for d in doms if d.UUIDString() == uuid)
    h.xml = lambda uuid: ET.fromstring(h.dom(uuid).XMLDesc(0))
    return h


def look(*doms, **kw):
    return [(u.how, u.name, u.what) for u in disk_use.look(host(*doms, **kw), doms[0].UUIDString())]


@pytest.fixture
def img(tmp_path):
    (tmp_path / "studio.qcow2").touch()
    return str(tmp_path / "studio.qcow2")


def test_the_same_hard_disk_in_a_vm_that_runs(img):
    assert look(Dom("amdgpu", disk(img)), Dom("nvidia", disk(img), state="runs"), Dom("other", disk(img + "2"), state="runs")) == [("runs", "nvidia", "hard disk")]
    # off, they take turns, and nobody is asked anything
    assert look(Dom("amdgpu", disk(img)), Dom("nvidia", disk(img))) == []


def test_another_name_of_the_file_is_still_the_same_file(img, tmp_path):
    os.symlink(img, tmp_path / "link")
    os.link(img, tmp_path / "hard")
    for other in ("link", "hard"):
        assert look(Dom("a", disk(img)), Dom("b", disk(str(tmp_path / other)), state="runs"))[0][:2] == ("runs", "b")


def test_a_cd_in_two_vms_is_fine_and_a_floppy_is_not(img):
    ro = "<readonly/>"
    assert look(Dom("a", disk(img, ro, "cdrom")), Dom("b", disk(img, ro, "cdrom"), state="runs")) == []
    assert look(Dom("a", disk(img, "", "floppy")), Dom("b", disk(img, "", "floppy"), state="runs")) == [("runs", "b", "floppy disk")]


def test_one_builds_on_the_disk_of_the_other(img):
    top = img + ".top"
    # seen in the running VM's definition, and in both directions
    assert look(Dom("a", disk(img)), Dom("b", disk(top, under(img)), state="runs")) == [("runs", "b", "hard disk")]
    assert look(Dom("a", disk(top)), Dom("b", disk(img), state="runs"), volumes={top: img}) == [("runs", "b", "base image")]
    # both build on one image and only read it
    assert look(Dom("a", disk(top)), Dom("b", disk(img + ".2", under(img)), state="runs"), volumes={top: img}) == []
    # off: nothing but this question would protect b
    assert look(Dom("a", disk(img)), Dom("b", disk(top)), volumes={top: img}) == [("based", "b", "hard disk")]


def test_images_that_name_each_other_come_to_an_end():
    assert disk_use.below(host(volumes={"/a": "/b", "/b": "/a"}).open(), "/a") == ["/b", "/a"]


def test_a_saved_vm_would_go_on_with_another_disk(img):
    assert look(Dom("a", disk(img)), Dom("b", disk(img), state="saved")) == [("saved", "b", "hard disk")]


def test_no_mark_and_no_kind_of_disk_is_an_exception(img):
    """A boot drive was lost this way. There must be no way around the refusal, also not for disks that are marked as shareable."""
    drive, share = "/dev/null-drive", "<shareable/>"
    assert look(Dom("a", disk(drive, kind="block")), Dom("b", disk(drive, kind="block"), state="runs")) == [("runs", "b", "hard disk")]
    assert look(Dom("a", disk(img, share)), Dom("b", disk(img, share), state="runs")) == [("runs", "b", "hard disk")]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A computer in a folder: sda with two partitions, an LVM volume dm-0 on sda2, the USB drive sdb, a USB mouse twice, and two cards in one IOMMU group."""
    def put(path, text=""):
        f = tmp_path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def link(path, to):
        f = tmp_path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.symlink_to(tmp_path / to)
    ata, usb = "sys/devices/pci0000:00/0000:00:17.0/ata1/block/sda", "sys/devices/pci0000:00/0000:00:14.0/usb1"
    places = {"sda": (8, 0, ata), "sda1": (8, 1, ata + "/sda1"), "sda2": (8, 2, ata + "/sda2"), "sdb": (8, 16, usb + "/1-3/1-3:1.0/host6/block/sdb"), "dm-0": (252, 0, "sys/devices/virtual/block/dm-0")}
    for name, (major, minor, at) in places.items():
        put(f"{at}/dev", f"{major}:{minor}\n")
        link(f"{at}/subsystem", "sys/class/block-real/block")
        link(f"sys/dev/block/{major}:{minor}", at)
        link(f"sys/class/block/{name}", at)
    (tmp_path / "sys/class/block-real/block").mkdir(parents=True)
    for part in ("sda1", "sda2"):
        put(f"{ata}/{part}/partition", "1")
    for d in (ata, places["sdb"][2]):
        put(d + "/device/x")
    link("sys/devices/virtual/block/dm-0/slaves/sda2", ata + "/sda2")
    link(ata + "/sda2/holders/dm-0", "sys/devices/virtual/block/dm-0")
    for port, dev, model in (("1-3", 5, "0781"), ("1-4", 6, "046d"), ("1-5", 7, "046d")):
        for k, v in dict(busnum="1", devnum=str(dev), idVendor=model, idProduct="0001").items():
            put(f"{usb}/{port}/{k}", v)
        link(f"sys/bus/usb/devices/{port}", f"{usb}/{port}")
    (tmp_path / "sys/kernel/iommu_groups/12").mkdir(parents=True)
    for a in ("0000:01:00.0", "0000:01:00.1"):
        link(f"sys/bus/pci/devices/{a}/iommu_group", "sys/kernel/iommu_groups/12")
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    real, known = disk_use.key, {"/dev/" + n: ("drive", os.makedev(*x[:2])) for n, x in places.items()}
    monkeypatch.setattr(disk_use, "key", lambda p: known.get(p) or real(p))
    monkeypatch.setattr(disk_use, "ubuntus", lambda *_: [])
    return tmp_path


def drive(name):
    return disk("/dev/" + name, kind="block")


def pci(slot, function=0):
    return f"<hostdev type='pci'><source><address domain='0x0000' bus='0x{slot[:2]}' slot='0x{slot[3:]}' function='0x{function}'/></source></hostdev>"


def usb_dev(vendor, dev=0):
    at = f"<address bus='1' device='{dev}'/>" if dev else ""
    return f"<hostdev type='usb'><source><vendor id='0x{vendor}'/><product id='0x0001'/>{at}</source></hostdev>"


@pytest.mark.parametrize("mine, theirs, clash", [
    (drive("sda"), drive("sda"), True), (drive("sda1"), drive("sda"), True), (drive("sda"), drive("sda1"), True), (drive("sda1"), drive("sda2"), False),
    (drive("dm-0"), drive("sda"), True), (drive("sda2"), drive("dm-0"), True), (drive("dm-0"), drive("sda1"), False), (drive("sda"), drive("sdb"), False),
    # one VM has the drive, the other one what it hangs on
    (drive("sda1"), pci("00:17"), True), (pci("00:17"), drive("sda1"), True), (pci("00:17"), drive("sdb"), False),
    (drive("sdb"), usb_dev("0781", 5), True), (usb_dev("0781"), drive("sdb"), True), (usb_dev("0781"), pci("00:14"), True), (pci("00:14"), usb_dev("0781", 5), True),
    (pci("01:00"), pci("01:00"), True), (pci("01:00"), pci("01:00", 1), True), (pci("01:00"), pci("02:00"), False),       # the group goes to a VM together
    (usb_dev("0781"), usb_dev("0781", 5), True), (usb_dev("0781"), usb_dev("046d", 6), False),
    (usb_dev("046d"), usb_dev("046d", 6), False), (usb_dev("046d"), usb_dev("046d", 6) + usb_dev("046d", 7), True),     # two equal mice: one is left, or none
    (usb_dev("9999"), usb_dev("9999"), False)])                                                                         # it isn't plugged in
def test_what_two_running_vms_can_not_share(pc, mine, theirs, clash):
    assert bool(look(Dom("a", nics=mine), Dom("b", nics=theirs, state="runs"))) is clash
    assert not look(Dom("a", nics=mine), Dom("b", nics=theirs))         # off, both may have it in their settings


def test_a_drive_that_this_computer_uses(tmp_path, monkeypatch):
    from virtmenu import usb
    says = dict(names=["sda", "sda1"], mounted=[], deep=False, swap=False)
    monkeypatch.setattr(usb, "drives_in", lambda *_: says)
    run = lambda: [(u.how, disk_use.can_unmount(u)) for u in disk_use.look(host(Dom("a", drive("sda"))), "id-a")]
    assert run() == []
    says["mounted"] = [("sda1", "/media/me/Data")]
    assert run() == [("host", True)]
    says["mounted"] = [("sda1", "/")]
    assert run() == [("host", False)]
    says.update(mounted=[], swap=True, deep=True)
    assert run() == [("host", False)]
    title, text = disk_use.words("A", disk_use.look(host(Dom("a", drive("sda"))), "id-a"))
    assert "can't start while Ubuntu uses its drive" in title and "as swap" in text and "destroy" in text
    # A volume that is only open is no use of the drive. The hook closes it, and refuses when it can't be closed
    says.update(swap=False)
    assert run() == []
    held = [True]
    monkeypatch.setattr(disk_use, "claimed", lambda _p: held[0])
    monkeypatch.setattr(disk_use, "close_idle", lambda _n: None)
    assert [u.how for u in disk_use.ubuntus("/dev/sda", "hard disk", True)] == ["host"]
    monkeypatch.setattr(disk_use, "close_idle", lambda _n: held.__setitem__(0, False))
    assert disk_use.ubuntus("/dev/sda", "hard disk", True) == []


def test_idle_volumes_are_closed_from_the_top(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    block = tmp_path / "sys/class/block"
    for p in ("sda/sda1", "sda1/holders/dm-0", "dm-0/holders/dm-1", "dm-1/holders", "dm-0/dm", "dm-1/dm"):
        (block / p).mkdir(parents=True)
    (block / "sda/sda1/partition").touch()
    (block / "dm-0/dm/name").write_text("pve-pool\n")
    (block / "dm-1/dm/name").write_text("pve-root\n")
    ran = []
    monkeypatch.setattr(gpu, "run", lambda *c: ran.append(c) or (0, ""))
    monkeypatch.setattr(gpu, "log", lambda _t: None)
    disk_use.close_idle("sda")
    assert ran == [("dmsetup", "remove", "pve-root"), ("dmsetup", "remove", "pve-pool")]


def test_the_hook_refuses_what_has_something_in_common(tmp_path, monkeypatch, img):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(gpu, "load_plans", dict)
    alive = []
    monkeypatch.setattr(gpu, "qemu_processes", lambda: [(1, u, "", set()) for u in alive])
    dom = lambda name, path: ET.fromstring(f"<domain><name>{name}</name><uuid>id-{name}</uuid><devices>{disk(path)}<graphics type='vnc' passwd='secret'/></devices></domain>")
    disk_use.gate(dom("a", img))
    note = tmp_path / "run/virtmenu-starts/id-a.json"
    assert "secret" not in note.read_text() and note.stat().st_mode & 0o777 == 0o600
    # a is still on its way: no QEMU, no list, only its note
    with pytest.raises(gpu.GpuError, match="a is running and has b's hard disk, studio.qcow2"):
        disk_use.gate(dom("b", img))
    disk_use.gate(dom("c", img + "2"))
    disk_use.gate(dom("a", img))                # its own note does not keep it from starting
    # A note that a crash left counts for nothing
    note.write_text(note.read_text().replace(f'"pid": {os.getpid()}', '"pid": 999999999'))
    os.utime(note, (1, 1))
    disk_use.gate(dom("b", img))
    disk_use.passed("id-b", off=True)
    # what libvirt writes about a VM that runs counts more than the note: it got the disk while it ran
    alive.append("id-c")
    (tmp_path / "run/libvirt/qemu").mkdir(parents=True)
    (tmp_path / "run/libvirt/qemu/c.xml").write_text("<domstatus state='running'>" + ET.tostring(dom("c", img), encoding="unicode") + "</domstatus>")
    with pytest.raises(gpu.GpuError, match="c is running"):
        disk_use.gate(dom("b", img))
    alive.clear()
    disk_use.passed("id-c", off=True)
    disk_use.gate(dom("b", img))


def test_a_fault_of_the_check_stops_no_healthy_vm(tmp_path, monkeypatch, img):
    from virtmenu import usb
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(gpu, "load_plans", dict)
    monkeypatch.setattr(gpu, "qemu_processes", list)
    said = []
    monkeypatch.setattr(gpu, "log", said.append)
    dom = lambda *disks: ET.fromstring(f"<domain><name>a</name><uuid>id-a</uuid><devices>{''.join(disks)}</devices></domain>")
    # no folder can be made: a file is in its place. The lock and the note fail, and the VM starts
    (tmp_path / "run").touch()
    disk_use.gate(dom(disk(img)))
    assert len(said) == 2 and "without its lock" in said[0] and "No note" in said[1]
    # What is wrong with the VM itself still counts, and the error of the check is not swallowed by the lock
    monkeypatch.setattr(disk_use, "ubuntus", lambda path, what, hook=False: [disk_use.Use(path, what, "host", drives=dict(names=["sda"], mounted=[("sda1", "/")], deep=False, swap=False))])
    with pytest.raises(gpu.GpuError, match="destroy the files"):
        disk_use.gate(dom(drive("sda")))

    # A real drive whose use nobody can tell is refused, in words
    def denied(*_):
        raise PermissionError(13, "Permission denied", "/sys/x")
    monkeypatch.setattr(disk_use, "ubuntus", denied)
    with pytest.raises(gpu.GpuError, match="a has a real drive, and virtual-virtman could not find out .*Permission denied"):
        disk_use.gate(dom(drive("sda")))
    # A drive that is pulled out during the look has no holders any more
    blocks = tmp_path / "block"
    (blocks / "sda").mkdir(parents=True)
    assert usb.drives_in(str(blocks / "sda"), str(blocks), "/dev/null", "/dev/null")["names"] == ["sda"]


def test_the_hook_ends_before_anything_changes(monkeypatch):
    done = []

    def no(_root):
        raise gpu.GpuError("no")
    monkeypatch.setattr(disk_use, "gate", no)
    monkeypatch.setattr(gpu, "hand_over", lambda *_: done.append(1))
    with pytest.raises(gpu.GpuError):
        gpu.hook(["a", "prepare", "begin", "-"], "<domain><uuid>x</uuid></domain>")
    assert not done


def test_every_start_and_plug_in_asks(img):
    h = host(Dom("a", disk(img)), Dom("b", disk(img), state="runs"), Dom("c", state="runs"))
    started = []
    with pytest.raises(core.DiskHeld):
        h.begin(lambda: started.append(1), "id-a")
    assert not started
    h.begin(lambda: started.append(1), "id-a", ET.fromstring("<domain><devices/></domain>"))       # without what is in common
    assert started
    with pytest.raises(core.DiskHeld):
        h.refuse_plugging("id-c", disk(img))
    h.refuse_plugging("id-c", disk(img + "2"))
    h.refuse_plugging("id-a", disk(img))        # off: it only comes into the settings


def test_the_backup_helper_is_no_vm_of_the_person(img):
    assert look(Dom("a", disk(img)), Dom(core.OWN_HELPERS + "x", disk(img), state="runs")) == []


def test_on_another_computer_a_file_here_says_nothing(img, tmp_path):
    os.symlink(img, tmp_path / "link")
    h = host(Dom("a", disk(img)), Dom("b", disk(str(tmp_path / "link")), state="runs"), Dom("c", disk(img), state="runs"))
    h.uri = "qemu+ssh://x/system"
    assert [u.name for u in disk_use.look(h, "id-a")] == ["c"]


def test_the_list_of_locks(tmp_path, img):
    st = os.stat(img)
    at, f = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}", tmp_path / "locks"

    def locked(first, last, writes, kind="OFDLCK"):
        f.write_text(f"1: {kind} ADVISORY  READ -1 {at} {first} {last}\n2: POSIX  ADVISORY  WRITE 41 00:01:2 0 EOF\n")
        return disk_use.is_locked(img, writes, str(f))
    assert locked(201, 201, True) and locked(200, 203, True) and not locked(203, 203, True)
    assert locked(100, 101, False) and not locked(100, 100, False) and not locked(201, 201, False)
    assert not locked(0, "EOF", True, "POSIX") and not disk_use.is_locked(img, True, str(tmp_path / "none"))


def test_a_program_that_is_no_vm(img, tmp_path):
    p = subprocess.Popen([sys.executable, "-c", "import sys; f = open(sys.argv[1]); print(1, flush=True); input()", img], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        p.stdout.readline()
        assert [pid for pid, _n, _vm in disk_use.programs(img)] == [p.pid]
    finally:
        p.communicate(b"\n")
    # without the right to see open files, the command lines tell
    for pid, args in (("7", ["/usr/bin/qemu-system-x86_64", "-name", "guest=old,debug-threads=on", "-blockdev", f'{{"driver":"file","filename":"{img}","node-name":"x"}}']),
                      ("8", ["/usr/bin/qemu-img", "convert", img + ".bak", "x"]), ("9", ["vi", img])):
        (tmp_path / "proc" / pid).mkdir(parents=True)
        (tmp_path / "proc" / pid / "cmdline").write_text("\0".join(args))
    assert disk_use.programs(img, str(tmp_path / "proc")) == [(7, "the VM old (process 7)", True)]


def test_begin_names_the_vm_that_has_the_disk(img):
    h = host(Dom("amdgpu", disk(img)), Dom("nvidia", disk(img), state="runs"))
    e = h.disk_held(QEMU % img, "id-amdgpu")
    assert isinstance(e, core.DiskHeld) and "nvidia is running and has amdgpu's hard disk, studio.qcow2." in str(e) and e.uses[0].path == img
    assert h.disk_held("some other error", "id-amdgpu") is None
    # nobody to be seen: it still says which disk it is
    e = host(Dom("amdgpu", disk(img))).disk_held(QEMU % img, "id-amdgpu")
    assert e.uses[0].how == "program" and "not in the list of running VMs uses amdgpu's hard disk, studio.qcow2." in str(e)
    assert disk_use.refused(QEMU.replace("get", "get shared") % "/a b.img") == "/a b.img"


def test_the_words_say_what_happens():
    said = lambda how: disk_use.words("A", [disk_use.Use("/i/a.qcow2", "hard disk", how, "u", "B")])
    assert said("runs")[0] == "Shut down B and start A?" and disk_use.NEVER in said("runs")[1]
    assert "saved" in said("saved")[0] and "destroy" in said("saved")[1] and "builds on" in said("based")[0]


def test_many_vms_on_one_image_take_one_line():
    """And the one that runs comes first, because that is what has to go off."""
    use = lambda how, name: disk_use.Use("/i/a.qcow2", "hard disk", how, name, name)
    said = disk_use.plain([use("based", "B"), use("based", "C"), use("based", "D"), use("saved", "E"), use("runs", "F")], "A")
    assert said == ["F is running and has A's hard disk, a.qcow2.", "B, C and D are off, and their disks build on A's hard disk, a.qcow2.",
                    "E is saved, and will go on where it was. It uses A's hard disk, a.qcow2, too."]
    assert disk_use.words("A", [use("based", n) for n in "BCD"])[0] == "Start A although 3 VMs build on its disk?"


class Vol:
    """A volume and its pool in one, as far as copy() needs them."""
    def __init__(self, path):
        self.at, self.made, self.gone = path, [], []
        self.path = lambda: path

    def XMLDesc(self, _f=0):
        return "<volume><capacity>1000</capacity><target><format type='qcow2'/></target></volume>"

    def storagePoolLookupByVolume(self):
        return self

    def createXMLFrom(self, text, _vol, _f):
        name = ET.fromstring(text).findtext("name")
        self.made.append(ET.fromstring(text))
        return types.SimpleNamespace(path=lambda: os.path.join(os.path.dirname(self.at), name), delete=lambda _f: self.gone.append(name))


def test_a_copy_of_its_own(img):
    nic = "<interface type='network'><mac address='52:54:00:00:00:01'/></interface><interface type='network'><mac address='52:54:00:00:00:02'/></interface>"
    h = host(Dom("a", disk("/iso", "<readonly/>", "cdrom"), disk(img, under("/old")), nics=nic), Dom("b", disk(img), nics=nic.replace("00:02", "00:09")))
    vol, saved = Vol(img), []
    h.volume_for, h.define = lambda _p: vol, saved.append
    new = disk_use.copy(h, "id-a", img, "a.qcow2")
    assert new == os.path.join(os.path.dirname(img), "a.qcow2") and vol.made[0].find("target/format").get("type") == "qcow2" and vol.made[0].find("backingStore") is None
    assert [disk_use.source(d) for d in saved[0].findall("devices/disk")] == ["/iso", new] and saved[0].find("devices/disk[2]/backingStore") is None
    # Both were on one network address. Only the card that is there twice gets a new one, from libvirt
    assert [m is not None and m.get("address") for m in (i.find("mac") for i in saved[0].findall("devices/interface"))] == [False, "52:54:00:00:00:02"]

    def refuse(_x):
        raise core.HostError("no")
    h.define = refuse
    with pytest.raises(core.HostError):
        disk_use.copy(h, "id-a", img, "a.qcow2")
    assert vol.gone == ["a.qcow2"]              # nothing is left behind


def test_the_root_tool_only_takes_a_file_that_is_there(img):
    assert disk_use.list_users(img) == "Nothing has it open now."
    for bad in ("relative", "/not/there"):
        with pytest.raises(gpu.GpuError):
            disk_use.list_users(bad)
