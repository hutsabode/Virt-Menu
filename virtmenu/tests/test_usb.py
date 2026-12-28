"""The USB devices below a VM's screen: reading them, who has them, and what is said before Ubuntu loses one."""
import os
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("libvirt")
from virtmenu import gpu, usb  # noqa: E402


@pytest.fixture
def computer(tmp_path):
    """A made-up /sys with a hub, a receiver for keyboard and mouse, and a stick whose partition is mounted."""
    root, blocks = tmp_path / "devices", tmp_path / "block"
    blocks.mkdir()

    def device(port, parts=(), **files):
        base = root / port
        base.mkdir(parents=True)
        for k, v in files.items():
            (base / k).write_text(v + "\n")
        for i, (cls, protocol) in enumerate(parts):
            part = base / f"{port}:1.{i}"
            part.mkdir()
            (part / "bInterfaceClass").write_text(cls)
            (part / "bInterfaceProtocol").write_text(protocol)
        return base
    device("usb1", idVendor="1d6b", idProduct="0002")
    device("1-1", idVendor="05e3", idProduct="0610", bDeviceClass="09")
    device("1-2", [("03", "01"), ("03", "02")], idVendor="046d", idProduct="c52b", manufacturer="Logitech", product="USB Receiver", busnum="1", devnum="7")
    stick = device("1-3", [("08", "50")], idVendor="0781", idProduct="5583", manufacturer="SanDisk", product="SanDisk Ultra", busnum="2", devnum="3")
    for name in ("sdb/sdb1",):
        (stick / "block" / name).mkdir(parents=True)
    (blocks / "sdb").symlink_to(stick / "block/sdb")
    (blocks / "sdb1").symlink_to(stick / "block/sdb/sdb1")
    (tmp_path / "mounts").write_text("/dev/sda1 / ext4 rw 0 0\n/dev/sdb1 /media/me/MY\\040PHOTOS vfat rw 0 0\n")
    (tmp_path / "swaps").write_text("Filename Type\n")
    return lambda: usb.plugged(str(root), str(blocks), str(tmp_path / "mounts"), str(tmp_path / "swaps")), stick


def test_what_is_plugged_in(computer):
    (receiver, stick) = computer[0]()
    assert (receiver["name"], receiver["kinds"], receiver["bus"], receiver["dev"]) == ("Logitech USB Receiver", ["keyboard", "mouse"], 1, 7)
    assert stick["name"] == "SanDisk Ultra" and stick["drives"] == dict(names=["sdb", "sdb1"], mounted=[("sdb1", "/media/me/MY PHOTOS")], deep=False, swap=False)


def test_an_open_encrypted_drive_is_not_ejected(computer):
    read, stick = computer
    os.makedirs(stick / "block/sdb/sdb1/holders/dm-0")
    assert read()[1]["drives"]["deep"]


D = dict(vendor="84ef", product="0011", name="Pedal", port="1-1", bus=1, dev=5, kinds=["sound"], online=False, drives=None)
SAVED, LIVE = ("84ef", "0011", 0, 0, None), ("84ef", "0011", 1, 5, None)


def vms(**me):
    return dict(me=dict(dict(name="me", on=True, now=[], then=[], disks=set()), **me), other=dict(name="win11", on=True, now=[], then=[], disks=set()))


def one(all_, **d):
    return usb.table([dict(D, **d)], "me", all_)[0]


@pytest.mark.parametrize("me, words, add, remove", [
    (dict(), "free", True, False),
    (dict(now=[LIVE], then=[SAVED]), "in this VM", False, True),
    (dict(now=[LIVE]), "in this VM until it is off", False, True),
    (dict(then=[SAVED]), "not in this VM right now", True, True),
    (dict(now=[(*LIVE[:3], 4, None)], then=[SAVED]), "not in this VM right now", True, True),          # pulled out and put back in: a new address
    (dict(on=False, then=[SAVED]), "goes in when this VM starts", False, True)])
def test_who_has_it(me, words, add, remove):
    r = one(vms(**me))
    assert (usb.state(r), usb.can_add(r), usb.can_remove(r)) == (words, add, remove)


def test_what_is_free_comes_first():
    all_ = vms(now=[LIVE], then=[SAVED, ("aaaa", "0001", 0, 0, None)])
    all_["other"]["now"] = [("bbbb", "0001", 1, 9, None)]
    there = [D, dict(D, vendor="bbbb", product="0001", name="A pad", dev=9), dict(D, vendor="cccc", name="A mouse", dev=2, kinds=["mouse"]),
             dict(D, vendor="dddd", name="webcam", dev=3), dict(D, vendor="eeee", name="Printer", dev=4)]
    rows = usb.order(usb.table(there, "me", all_))
    assert [usb.state(r) for r in rows] == ["free", "free", "in this VM", "Ubuntu uses it", "win11 has it", "not plugged in"]
    assert [r["name"] for r in rows[:2]] == ["Printer", "webcam"]
    assert usb.counted(rows) == "5 plugged in, 2 free, 2 for this VM" and usb.can_add(rows[3])


def test_a_device_of_a_running_vm_is_asked_about():
    all_ = vms()
    all_["other"]["now"] = [LIVE]
    r = one(all_)
    assert usb.state(r) == "win11 has it" and usb.can_add(r) and not usb.stays(r) and "currently in use by win11" in usb.question([r])[0]
    all_["me"]["on"] = False                    # nothing is taken now, so there is nothing to ask
    assert usb.question([one(all_)]) is None
    all_["me"]["on"] = True
    all_["other"].update(now=[], disks={"sdb"})
    stick = one(all_, kinds=["storage"], drives=dict(names=["sdb"], mounted=[], deep=False))
    assert usb.state(stick) == "win11 has it" and "crashes" in usb.question([stick])[0]
    all_["me"]["disks"], all_["other"]["disks"] = {"sdb"}, set()
    assert usb.stays(one(all_, drives=stick["drives"])) and usb.question([one(all_, drives=stick["drives"])]) is None


def test_a_vm_that_is_off_does_not_hold_a_device():
    all_ = vms()
    all_["other"].update(on=False, then=[SAVED])
    assert usb.state(one(all_)) == "free" and usb.question([one(all_)]) is None


def test_a_saved_device_that_is_not_plugged_in_can_be_removed():
    r = usb.table([], "me", vms(then=[SAVED]))[0]
    assert usb.state(r) == "not plugged in" and usb.can_remove(r) and usb.stays(r)


def test_two_of_a_model_are_told_apart():
    a, b = usb.table([D, dict(D, port="1-2", dev=6)], "me", vms(now=[LIVE]))
    assert (a["has"], b["has"]) == (True, False) and a["twin"] and b["twin"]
    assert usb.stays(usb.table([D, dict(D, port="1-2", dev=6)], "me", vms(on=False))[0])


@pytest.mark.parametrize("folder, may", [("/media/me/STICK", True), ("/run/media/me/x", True), ("/srv/data", True), ("/home", True), ("/", False), ("/var", False)])
def test_a_drive_that_ubuntu_needs_stays(folder, may):
    r = one(vms(), kinds=["storage"], drives=dict(names=["sdb1"], mounted=[("sdb1", folder)], deep=False))
    assert bool(usb.stays(r)) != may and folder in usb.note(r) and usb.question([r]) is None


def test_a_use_by_ubuntu_is_said_but_not_asked_about():
    mouse = one(vms(), kinds=["mouse"], name="Mouse")
    assert usb.question([one(vms()), mouse]) is None and "Ubuntu can't use this mouse" in usb.note(mouse)


def test_a_drive_with_open_files_can_be_taken_anyway():
    def fn(_host, _uuid, _r, force=False):
        if not force:
            raise usb.Held("vlc still uses it.")
    went, failed, held, _said = got = usb.each(fn, None, "me", [dict(name="Stick")])
    assert not went and not failed and usb.outcome("added", *got) == ""
    text, yes = usb.held_question(held)
    assert "vlc still uses it" in text and yes == "Take it anyway"
    assert usb.each(fn, None, "me", [held[0][0]], force=True)[0] == ["Stick"]


STICK = dict(D, name="Stick", kinds=["storage"])


@pytest.mark.parametrize("folder", ["/media/me/x", "/"])
def test_a_vm_does_not_start_with_a_drive_that_is_in_use(monkeypatch, folder):
    """It can only start without it, whatever is open on the drive. Nothing is torn out of the hands of a program."""
    class Host:
        local = True

        def open(self):
            return type("Conn", (), dict(listAllDomains=lambda _s, _f: []))()

        def dom(self, _uuid):
            return type("Dom", (), dict(XMLDesc=lambda _s, _f: VM % PEDAL))()
    tried = []
    monkeypatch.setattr(usb, "plugged", lambda: [dict(STICK, drives=dict(names=["sdb1"], mounted=[("sdb1", folder)], deep=False))])
    monkeypatch.setattr(usb, "eject", lambda _d, force=False: tried.append(force))
    held = usb.before_start(Host(), "me")
    _question, why, bare, other = usb.start_question("win11", held)
    assert held[0]["ids"] == ("84ef", "0011") and folder in why and (bare, other) == ("Start without it", "")
    assert True not in tried


def test_a_vm_with_its_disk_file_on_the_drive_is_named(tmp_path):
    disk = f"<domain><devices><disk><source file='{tmp_path}/a.qcow2'/></disk></devices></domain>"
    vm = type("Dom", (), dict(XMLDesc=lambda _s, _f: disk, name=lambda _s: "win11"))()
    host = type("Host", (), dict(open=lambda s: s, listAllDomains=lambda _s, _f: [vm]))()
    assert usb.vms_on(host, [str(tmp_path)]) == ["win11"] and usb.vms_on(host, [str(tmp_path)[:-1]]) == []


def test_the_program_that_holds_a_file_is_named(tmp_path):
    f = tmp_path / "x"
    with open(f, "w"):
        assert usb.programs([str(f)]) == [open("/proc/self/comm").read().strip()]
    assert usb.programs([str(f)]) == []


def test_one_that_fails_does_not_stop_the_others():
    def fn(_host, _uuid, r):
        if r["name"] == "b":
            raise usb.UsbError("Because.")
    got = usb.each(fn, None, "me", [dict(name=n) for n in "abc"])
    assert usb.outcome("added", *got) == "b was not added. Because.\na and c were added."


def test_the_settings_let_the_vm_start_without_the_device():
    h = ET.fromstring(usb.element(D, False))
    assert h.find("source").get("startupPolicy") == "optional" and h.find("source/address") is None
    assert ET.fromstring(usb.element(D, True)).find("source/address").attrib == dict(bus="1", device="5")


def test_more_ports_take_a_free_number():
    root = ET.fromstring("<domain><devices><controller type='usb' model='none'/><controller type='usb' index='0'/></devices></domain>")
    usb.more_ports(root)
    assert [(c.get("index"), c.get("ports")) for c in root.iter("controller")] == [("0", None), ("1", "15")]


VM = "<domain><devices>%s</devices></domain>"
PEDAL = "<hostdev mode='subsystem' type='usb'><source><vendor id='0x84ef'/><product id='0x0011'/></source></hostdev>"
PLAN = dict(devices=[], usb=[dict(vendor="84ef", product="0011")])


def models(xml):
    return [gpu.usb_model(h) for h in ET.fromstring(xml).iter("hostdev")]


def test_a_passthrough_setup_does_not_double_a_device_and_undo_leaves_it():
    xml, saved = gpu.change_domain(VM % PEDAL, PLAN)
    assert models(xml) == [("84ef", "0011")]
    assert models(gpu.strip_domain(xml, dict(PLAN, saved=saved))) == [("84ef", "0011")]


def test_a_device_that_was_removed_stays_out_of_a_later_setup():
    _xml, saved = gpu.change_domain(VM % PEDAL, PLAN)
    assert models(gpu.strip_domain(VM % "", dict(PLAN, saved=saved))) == []
    assert gpu.without_removed(PLAN, VM % "")["usb"] == [] and gpu.without_removed(PLAN, VM % PEDAL)["usb"] == PLAN["usb"]


@pytest.mark.parametrize("text, has", [("USB device 001:003 is in use by driver QEMU, domain win11", "win11 has one"),
                                       ("operation failed: Multiple USB devices for 627:1, use <address> to specify one", "same model"), ("no memory", "")])
def test_why_a_vm_did_not_start(text, has):
    assert has in usb.why_not_started(text) and bool(has) == bool(usb.why_not_started(text))


def test_the_list_of_this_computer(monkeypatch):
    """It says which VM has each device or gets it. Add is for what is or goes elsewhere, Remove for what no running VM has."""
    class Host:
        local = True
    there = [dict(D, product=str(n) * 4, port=f"1-{n}", dev=n) for n in range(1, 4)]
    both = dict(me=dict(name="me", on=True, now=[("84ef", "1111", 1, 1, None)], then=[], disks=set()), other=dict(name="win11", on=False, now=[], then=[("84ef", "2222", 0, 0, None)], disks=set()))
    monkeypatch.setattr(usb, "plugged", lambda: there)
    monkeypatch.setattr(usb, "all_vms", lambda _host: both)
    rows = usb.look_here(Host)[0]
    assert [(usb.state_here(r), usb.can_come(r), usb.can_go(r)) for r in rows] == [("me has it", True, False), ("goes to win11", True, True), ("free", False, True)]
    assert usb.counted_here(rows) == "3 plugged in, 1 in VMs"


def test_a_device_that_comes_back_leaves_every_vm(monkeypatch):
    """Or a VM would take it again at its next start. Nothing happens when another VM has begun to use it since the person looked."""
    gone, all_ = [], vms(now=[LIVE], then=[SAVED])
    all_["other"]["then"] = [SAVED]
    monkeypatch.setattr(usb, "plugged", lambda: [D])
    monkeypatch.setattr(usb, "all_vms", lambda _host: all_)
    monkeypatch.setattr(usb, "remove", lambda _host, uuid, _r: gone.append(uuid) or "")
    host = type("Host", (), dict(local=True))
    row = usb.look_here(host)[0][0]
    with pytest.raises(usb.UsbError, match="began to use it"):
        usb.bring_back(host, "", dict(row, other=""))
    assert not gone and usb.bring_back(host, "", row) == "" and gone == ["me", "other"]
