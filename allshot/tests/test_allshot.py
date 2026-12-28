"""python3 -m pytest tests. Needs python3-pil, python3-gi and python3-libvirt, but no VMs and no desktop."""
import os
import socket
import struct
import sys
import threading
import time
import xml.etree.ElementTree as ET

import pytest
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from allshot import ShotError, capture, combine, helper, monitors, report, vms  # noqa: E402


def mode(w, h, current=True):
    return (f"{w}x{h}", w, h, 60.0, 1.0, [1.0], {"is-current": current})


def test_monitor_layout():
    state = (1, [(("HDMI-1", "", "", ""), [mode(640, 480, False), mode(1280, 1024)], {}), (("DP-1", "", "", ""), [mode(3840, 2160)], {"display-name": "Big"})],
             [(1920, 0, 1.0, 1, False, [("HDMI-1", "", "", "")], {}), (0, 0, 2.0, 0, True, [("DP-1", "", "", "")], {})], {"layout-mode": 1})
    big, turned = monitors.from_mutter(state)
    assert (big["id"], big["name"], big["w"], big["h"], big["pixels"]) == ("DP-1", "Big", 1920, 1080, (3840, 2160))
    assert (turned["x"], turned["w"], turned["h"], turned["pixels"]) == (1920, 1024, 1280, (1024, 1280))


def test_cut_with_mixed_scaling():
    found = [dict(id="a", x=0, y=0, w=100, h=50, pixels=(200, 100)), dict(id="b", x=100, y=10, w=60, h=80, pixels=(60, 80))]
    whole = Image.new("RGB", (320, 180), "black")
    draw = ImageDraw.Draw(whole)
    draw.rectangle((0, 0, 199, 99), fill="red")
    draw.rectangle((200, 20, 319, 179), fill="blue")
    a, b = (image for _m, image in monitors.cut(whole, found))
    assert a.size == (200, 100) and a.getcolors() == [(20000, (255, 0, 0))]
    assert b.size == (60, 80) and b.getcolors() == [(4800, (0, 0, 255))]


def test_cut_gives_everything_when_the_layout_is_wrong():
    found = [dict(id="a", x=0, y=0, w=100, h=50, pixels=(100, 50))]
    assert monitors.cut(Image.new("RGB", (100, 100)), found)[0][0]["id"] == "all"


XML = """<domain><name>w</name><uuid>1234</uuid><devices>{}</devices></domain>"""


def test_describe():
    vm = vms.describe(ET.fromstring(XML.format("<video><model type='virtio' heads='2'><acceleration accel3d='yes'/></model></video>")))
    assert vm["heads"] == 2 and vm["accelerated"] and vm["needs_helper"] and not vm["gpu"]
    vm = vms.describe(ET.fromstring(XML.format("<video><model type='none'/></video><interface><mac address='52:54:00:76:6D:0A'/></interface>")))
    assert vm["heads"] == 0 and vm["needs_helper"] and vm["link"] == ("10.213.77.1", 10)
    vm = vms.describe(ET.fromstring(XML.format("<video><model type='qxl'/></video><interface><mac address='52:54:00:61:73:ff'/></interface>")))
    assert not vm["needs_helper"] and vm["link"] == ("10.213.78.1", 255)
    both = "<interface><mac address='52:54:00:61:73:03'/></interface><interface><mac address='52:54:00:76:6d:04'/></interface>"
    assert vms.describe(ET.fromstring(XML.format(both)))["link"] == ("10.213.77.1", 4)


def test_describe_passed_through_card(monkeypatch):
    monkeypatch.setattr(vms, "pci_class", lambda a: "0x030000" if a == [0, 1, 0, 0] else "0x0c0330")
    dev = "<video><model type='qxl'/></video><hostdev type='pci'><source><address domain='0x0000' bus='{}' slot='0x00' function='0x0'/></source></hostdev>"
    assert vms.describe(ET.fromstring(XML.format(dev.format("0x01"))))["gpu"]
    assert not vms.describe(ET.fromstring(XML.format(dev.format("0x02"))))["gpu"]


def picture(w, h, pixel=b"\x01\x02\x03\x00", size=None):
    data = pixel * (w * h)
    return helper.HEAD.pack(1, 0, w, h, 0, 0, len(data) if size is None else size, 0, b"DP-1") + data


def talk(data, hello=helper.HELLO):
    ours, theirs = socket.socketpair()

    def vm():
        theirs.sendall(hello)
        theirs.recv(8)
        try:
            theirs.sendall(data)
        except OSError:
            pass
        theirs.close()
    threading.Thread(target=vm, daemon=True).start()
    with ours:
        return helper.receive(ours, time.monotonic() + 5)


END = helper.HEAD.pack(3, 0, 0, 0, 0, 0, 0, 0, b"")


def test_pictures_from_the_helper():
    text = b"HDMI-1: cannot\n be read"
    pictures, remarks = talk(picture(30, 20) + picture(5, 4) + helper.HEAD.pack(2, 0, 0, 0, 0, 0, len(text), 0, b"") + text + END)
    assert [p["image"].size for p in pictures] == [(30, 20), (5, 4)]
    assert pictures[0]["image"].getpixel((29, 19)) == (3, 2, 1)
    assert remarks == ["HDMI-1: cannot be read"]


@pytest.mark.parametrize("data", [
    picture(30, 20)[:-1], picture(30, 20), picture(1, 1, size=8), helper.HEAD.pack(1, 0, 60000, 60000, 0, 0, 1, 0, b""),
    helper.HEAD.pack(1, 0, 0, 0, 0, 0, 0, 0, b""), helper.HEAD.pack(2, 0, 0, 0, 0, 0, 1 << 30, 0, b""), helper.HEAD.pack(9, 0, 0, 0, 0, 0, 0, 0, b""),
    picture(1, 1) * 17 + END])
def test_nonsense_from_a_vm_is_refused(data):
    with pytest.raises((OSError, struct.error)):
        talk(data)


def test_something_else_is_calling():
    with pytest.raises(OSError):
        talk(END, hello=b"VMLINK1\0")


def test_nobody_calls():
    with pytest.raises(helper.NoAnswer):
        helper.shoot("127.0.0.1", 3, wait=0.2)


def vm_side(number, *replies):
    """A helper that calls once for each reply and returns what it was asked."""
    asked = []

    def run():
        for reply in replies:
            for _ in range(100):
                try:
                    s = socket.create_connection(("127.0.0.1", helper.PORT + number), source_address=(f"127.0.0.{number}", 0))
                    break
                except OSError:
                    time.sleep(0.02)
            with s:
                s.sendall(helper.HELLO)
                asked.append(s.recv(8))
                s.sendall(reply)
    threading.Thread(target=run, daemon=True).start()
    return asked


def test_the_shared_helper_is_recognized():
    text = b"VM-PICTURE-HELPER 2.0.0"
    asked = vm_side(5, helper.HEAD.pack(2, 0, 0, 0, 0, 0, len(text), 0, b"") + text + END)
    assert helper.version("127.0.0.1", 5) == "2.0.0" and asked == [b"ABOUT..1"]


def test_the_place_on_a_scaled_desktop_arrives():
    data = bytes(4 * 6)
    message = helper.HEAD.pack(1, 0, 3, 2, 0, -5, len(data), 3 | 9 << 16, b"DP-1") + data
    pictures, _ = talk(message + picture(5, 4) + END)
    assert [(p["x"], p["y"], p["desk"]) for p in pictures] == [(0, -5, (3, 9)), (0, 0, None)]


def test_the_old_helper_hangs_up():
    vm_side(6, b"")
    assert helper.version("127.0.0.1", 6) == ""


@pytest.mark.parametrize("found, plugged", [("2.0.0", 0), ("", 1), (None, 1)])
def test_nothing_to_install_when_the_helper_is_there(monkeypatch, found, plugged):
    class Dom:
        def XMLDesc(self, _flags):
            return "<domain><name>x</name><uuid>u</uuid><os><type>hvm</type></os><devices><interface><mac address='52:54:00:76:6d:0a'/></interface></devices></domain>"
    calls = []
    monkeypatch.setattr(vms, "add_card", lambda _d: True)
    monkeypatch.setattr(vms, "find_helper", lambda _d: found)
    monkeypatch.setattr(vms, "plug_stick", calls.append)
    assert vms.set_up(Dom()) == (True, found) and len(calls) == plugged


def test_two_at_the_same_time_take_turns():
    answers = []

    def one():
        try:
            helper.shoot("127.0.0.1", 4, wait=0.4)
        except ShotError as e:
            answers.append(type(e))
    threads = [threading.Thread(target=one) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert answers == [helper.NoAnswer] * 3


@pytest.mark.parametrize("name, wanted", [("win11", "win11"), ("../../etc", "-..-etc"), ("a/b:c", "a-b-c"), ("..", "VM"), ("x" * 300, "x" * 80)])
def test_file_names(name, wanted):
    assert capture.safe(name) == wanted


RED, BLUE, GREEN, WHITE = (255, 0, 0), (0, 0, 255), (0, 255, 0), (255, 255, 255)


def screen(size, colour, place=None, title="x", desk="monitors", group=None):
    return dict(title=title, image=Image.new("RGB", size, colour), place=place or (0, 0, *size), desk=desk, group=group)


def area(image, colour):
    return sum(n for n, c in image.getcolors(1 << 24) if c == colour)


def test_monitors_are_placed_as_on_the_desk():
    # a monitor at double scale, one to its right and lower, one above
    out = combine.desk([screen((200, 100), RED, (0, 0, 100, 50)), screen((50, 50), BLUE, (100, 20, 50, 50)), screen((40, 40), GREEN, (0, -40, 40, 40))])
    assert out.size == (300, 220)
    assert out.getpixel((0, 80)) == RED and out.getpixel((200, 120)) == BLUE and out.getpixel((0, 0)) == GREEN
    assert area(out, RED) == 200 * 100 and area(out, BLUE) == 100 * 100


def test_a_monitor_left_out_leaves_no_hole():
    assert combine.desk([screen((50, 30), RED, (0, 0, 50, 30)), screen((50, 30), BLUE, (950, 0, 50, 30))]).size == (100, 30)


def test_everything_is_in_the_combined_picture():
    vms_ = [screen((640, 480), (i, 200, 7), title=f"a very long name {i} " * 9, desk=i) for i in range(9)]
    out = combine.combine([screen((1920, 1080), RED, (0, 0, 1920, 1080)), screen((1280, 1024), BLUE, (1920, 0, 1280, 1024))] + vms_)
    assert area(out, RED) == 1920 * 1080 and area(out, BLUE) == 1280 * 1024
    assert all(area(out, (i, 200, 7)) == 640 * 480 for i in range(9))
    assert 1 < out.width / out.height < 3


def vm_picture(size, x, y, desk=None):
    return dict(name="", x=x, y=y, desk=desk, image=Image.new("RGB", size))


FULL = (1920, 1080)


@pytest.mark.parametrize("pictures, wanted", [
    # Windows: one above the other, and the main one not in the corner
    ([vm_picture(FULL, 0, 0), vm_picture(FULL, 0, -1080)], [(0, 1080, *FULL), (0, 0, *FULL)]),
    ([vm_picture(FULL, 0, 0), vm_picture((1280, 1024), -1280, 200)], [(1280, 0, *FULL), (0, 200, 1280, 1024)]),
    # Linux: above each other, the second one first
    ([vm_picture(FULL, 0, 1080, (1920, 2160)), vm_picture(FULL, 0, 0, (1920, 2160))], [(0, 1080, *FULL), (0, 0, *FULL)]),
    # Linux: a 4K monitor at 200 % (1920 x 1080 on the desktop) to the left of one at 100 %
    ([vm_picture((3840, 2160), 0, 0, (7680, 2160)), vm_picture(FULL, 1920, 0, (3840, 1080))], [(0, 0, 3840, 2160), (3840, 0, 3840, 2160)]),
    # one that the helper knows nothing about goes beside the others
    ([vm_picture((800, 600), 0, 0), vm_picture(FULL, 0, 0, (1920, 2160)), vm_picture(FULL, 0, 1080, (1920, 2160))],
     [(1920, 0, 800, 600), (0, 0, *FULL), (0, 1080, *FULL)]),
    # an older Linux helper, and two monitors with the same picture
    ([vm_picture(FULL, 0, 0), vm_picture(FULL, 0, 0)], None),
    ([vm_picture(FULL, 0, 0, FULL), vm_picture(FULL, 0, 0, FULL)], None),
    ([vm_picture(FULL, 5, 7)], [(0, 0, *FULL)]),
])
def test_monitors_stand_as_in_the_vm(pictures, wanted):
    assert vms.layout(pictures) == wanted


def test_unknown_places_are_side_by_side(monkeypatch):
    pictures = [vm_picture(FULL, 0, 0), vm_picture((800, 600), 0, 0)]
    monkeypatch.setattr(vms, "ensure_network", lambda *_: None)
    monkeypatch.setattr(helper, "shoot", lambda *_, **_k: (pictures, []))
    class Dom:
        def connect(self):
            return None
    found, _ = vms.shoot(dict(name="x", needs_helper=True, link=("h", 5)), Dom())
    assert [place for _n, _i, place, _c in found] == [(0, 0, *FULL), (1920, 0, 800, 600)]


def test_screens_of_a_vm_stay_together():
    ours = [screen(FULL, RED, (0, 0, *FULL))]
    its = [screen(FULL, BLUE, (0, 1080, *FULL), "vm - Monitor 1", "vm", "vm"), screen(FULL, GREEN, (0, 0, *FULL), "vm - Monitor 2", "vm", "vm")]
    out = combine.combine(ours + its)
    where = {c: next((x, y) for y in range(0, out.height, 4) for x in range(0, out.width, 4) if out.getpixel((x, y)) == c) for c in (BLUE, GREEN)}
    assert where[BLUE][0] == where[GREEN][0] and where[BLUE][1] - where[GREEN][1] == 1080
    assert area(out, RED) == area(out, BLUE) == area(out, GREEN) == 1920 * 1080


def test_one_screen_stays_as_it_is():
    one = screen((30, 20), RED)
    assert combine.combine([one]) is one["image"]


def shots(monkeypatch, tmp_path, vm_shoot=None, monitor_shoot=None, names=("one", "two"), **settings):
    colours = dict(zip(names, (GREEN, WHITE)))
    machines = [(dict(name=n, uuid=n.replace(":", ";")), None) for n in names]
    m = [dict(id="DP-1", x=0, y=0, w=40, h=30), dict(id="DP-2", x=40, y=0, w=40, h=30)]
    monkeypatch.setattr(vms, "connect", lambda: [])
    monkeypatch.setattr(vms, "running", lambda _c: machines)
    monkeypatch.setattr(vms, "shoot", vm_shoot or (lambda vm, _d: ([("Screen 1", Image.new("RGB", (40, 30), colours[vm["name"]]), (0, 0, 40, 30), "")], [])))
    monkeypatch.setattr(monitors, "shoot", monitor_shoot or (lambda: [(m[0], Image.new("RGB", (40, 30), RED)), (m[1], Image.new("RGB", (40, 30), BLUE))]))
    monkeypatch.setattr(capture, "SETTINGS", str(tmp_path / "settings.json"))
    everything = {**capture.load(), "folder": str(tmp_path / "out"), **settings}
    files, problems, everything["notes"] = capture.shoot(everything, remember=True)
    return {os.path.relpath(f, tmp_path / "out"): Image.open(f).convert("RGB") for f in files}, problems, everything


def seen(image):
    return {c for c in (RED, BLUE, GREEN, WHITE) if area(image, c) >= 1200}


def test_one_picture_by_default(monkeypatch, tmp_path):
    files, problems, _ = shots(monkeypatch, tmp_path)
    (name, image), = files.items()
    assert "/" not in name and seen(image) == {RED, BLUE, GREEN, WHITE} and not problems


def test_any_mixture(monkeypatch, tmp_path):
    files, _, _ = shots(monkeypatch, tmp_path, screens={"monitor:DP-1": [True, True], "monitor:DP-2": [False, True], "vm:two": [False, False]})
    files = {os.path.basename(k): seen(v) for k, v in files.items()}
    assert files == {"All screens.png": {RED, GREEN}, "Monitor 1 (DP-1).png": {RED}, "Monitor 2 (DP-2).png": {BLUE}}


def test_all_separate(monkeypatch, tmp_path):
    files, _, _ = shots(monkeypatch, tmp_path, default=[False, True])
    assert sorted(map(os.path.basename, files)) == ["Monitor 1 (DP-1).png", "Monitor 2 (DP-2).png", "VM one.png", "VM two.png"]


def test_the_same_single_screen_is_saved_once(monkeypatch, tmp_path):
    files, _, _ = shots(monkeypatch, tmp_path, default=[False, False], screens={"vm:one": [True, True]})
    assert len(files) == 1


def test_nothing_selected(monkeypatch, tmp_path):
    files, problems, _ = shots(monkeypatch, tmp_path, default=[False, False])
    assert not files and problems == ["Nothing is selected."]


def test_a_vm_with_two_monitors_can_be_split(monkeypatch, tmp_path):
    def two(_vm, _dom):
        return [("Monitor 1", Image.new("RGB", (40, 30), GREEN), (0, 0, 40, 30), "Radeon"), ("Monitor 2", Image.new("RGB", (40, 30), WHITE), (0, 30, 40, 30), "Radeon")], []
    off = {"monitor:DP-1": [False, False], "monitor:DP-2": [False, False]}
    files, _, settings = shots(monkeypatch, tmp_path, two, names=("vm",), screens=off)
    assert [i.size for i in files.values()] == [(40, 60)] and [seen(i) for i in files.values()] == [{GREEN, WHITE}] and settings["seen"] == {"vm": [["Radeon", 40, 30]] * 2} == capture.load()["seen"]
    files, problems, settings = shots(monkeypatch, tmp_path, two, names=("vm",), screens={**off, "vm:vm:Radeon#1": [False, False]})
    assert [seen(i) for i in files.values()] == [{WHITE}] and not problems
    assert settings["notes"] == ["vm - Monitor 1 (Radeon) is left out, because it is not ticked."]


def test_ticks_stay_with_the_monitor():
    before = capture.keys_of("u", ["GeForce", "GeForce", "Radeon"])
    assert before == ["vm:u:GeForce#1", "vm:u:GeForce#2", "vm:u:Radeon#1"] and capture.keys_of("u", ["Radeon", "GeForce"]) == [before[2], before[0]]
    assert capture.keys_of("u", ["Radeon"]) == ["vm:u"]
    assert capture.choice(dict(screens={"vm:u": [False, True]}, default=[True, False]), "vm:u:a:b#1") == [False, True]


def test_ticks_by_number_are_given_up(monkeypatch, tmp_path):
    """The case behind version 1.5: number 3 was not ticked, and now it was another monitor."""
    monkeypatch.setattr(capture, "SETTINGS", str(tmp_path / "s.json"))
    (tmp_path / "s.json").write_text('{"screens": {"vm:a:3": [false, false], "vm:b:1": [false, false], "vm:b:2": [false, false], "monitor:DP-1": [false, false]},'
                                     ' "heads": {"a": 3, "b": 2}}')
    assert capture.load()["screens"] == {"vm:a": [True, False], "vm:b": [False, False], "monitor:DP-1": [False, False]}


def test_the_shipped_helper_is_the_one_we_offer():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    version = ".".join(map(str, helper.SHIPPED)).encode()
    for name in ("virtmenu-helper", "virtmenu-helper.exe"):
        with open(os.path.join(root, "helper", "bin", name), "rb") as f:
            assert b"VM-PICTURE-HELPER " + version + b"\0" in f.read()


def test_debug_report(monkeypatch, tmp_path):
    monkeypatch.setattr(report, "LOG", str(tmp_path / "none"))
    settings = dict(default=[True, False], screens={"vm:u:Radeon#1": [False, False]}, seen={"u": [["GeForce", 4, 3], ["Radeon", 4, 3]]})
    out = report.text(settings, ([dict(id="DP-1", pixels=(4, 3))], [dict(name="win", uuid="u", gpu=True, accelerated=False, link=None)], None))
    assert "Monitor 2, Radeon: NOT TICKED" in out and "Monitor 1, GeForce: combined" in out


def test_settings_from_version_1_0(monkeypatch, tmp_path):
    monkeypatch.setattr(capture, "SETTINGS", str(tmp_path / "s.json"))
    (tmp_path / "s.json").write_text('{"skip": ["vm:x"], "delay": 3}')
    s = capture.load()
    assert capture.choice(s, "vm:x") == [False, False] and capture.choice(s, "vm:y") == [True, False] and s["delay"] == 3


def test_one_failure_does_not_lose_the_others(monkeypatch, tmp_path):
    def vm_shoot(vm, _dom):
        if vm["name"] == "broken":
            raise RuntimeError("boom")
        return [("Screen 1", Image.new("RGB", (4, 4)), (0, 0, 4, 4), "")], []
    files, problems, _ = shots(monkeypatch, tmp_path, vm_shoot, names=("a:b", "a-b", "broken"), default=[False, True])
    assert [os.path.basename(f) for f in files] == ["Monitor 1 (DP-1).png", "Monitor 2 (DP-2).png", "VM a-b.png", "VM a-b (2).png"]
    assert problems == ["broken: RuntimeError: boom"]


def test_nothing_worked(monkeypatch, tmp_path):
    def no(*_):
        raise ShotError("no")
    files, problems, _ = shots(monkeypatch, tmp_path, no, no)
    assert not files and len(problems) == 3 and not (tmp_path / "out").exists()
