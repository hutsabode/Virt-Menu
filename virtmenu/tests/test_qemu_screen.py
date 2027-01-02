"""The virtual screen straight from QEMU: the line in the definition, the pixels, sharing one feed, and the slower way over single pictures. QEMU's own line was tried with real QEMUs."""
import json
import socket
import struct
import threading
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace as N

import cairo
import libvirt
import pytest

from virtmenu import core, lend, qemu_line, qemu_screen, screens, virtual_screen
from virtmenu.picture_memory import BUTTON, KEY, MOVE_TO, WHEEL


def vm(*devices, chip="virtio"):
    return ET.fromstring("<domain><devices>" + "".join(devices) + f"<video><model type='{chip}'/></video></devices></domain>")


SPICE, VNC, LINE = "<graphics type='spice'/>", "<graphics type='vnc' port='5901'/>", "<graphics type='dbus' p2p='yes'/>"
kinds = lambda root: [g.get("type") for g in root.findall("devices/graphics")]


def until(fn, seconds=3):
    end = time.monotonic() + seconds
    while not fn() and time.monotonic() < end:
        time.sleep(0.01)
    assert fn()


# ---- the definition

def test_the_line_comes_once_and_goes():
    root = qemu_line.add_line(qemu_line.add_line(vm(SPICE, VNC)))
    assert kinds(root) == ["spice", "vnc", "dbus"] and qemu_line.has_line(root)
    assert kinds(qemu_line.drop_line(root)) == ["spice", "vnc"]


def test_a_line_for_the_systems_bus_makes_way():
    """QEMU has one of this kind, and that one can't be handed to this program."""
    root = vm("<graphics type='dbus' address='unix:path=/x'/>")
    assert not qemu_line.has_line(root)
    assert kinds(qemu_line.add_line(root)) == ["dbus"] and qemu_line.has_line(root)


def test_a_screen_that_a_card_draws_is_known():
    assert qemu_line.draws_3d(vm("<graphics type='spice'><gl enable='yes'/></graphics>")) and not qemu_line.draws_3d(vm(SPICE))
    assert qemu_line.draws_3d(ET.fromstring("<domain><devices><video><model type='virtio'><acceleration accel3d='yes'/></model></video></devices></domain>"))


def test_whether_qemu_offers_it():
    text = "<domainCapabilities><devices><graphics><enum name='type'><value>vnc</value>{}</enum></graphics></devices></domainCapabilities>"
    assert qemu_line.offered(text.format("<value>dbus</value>")) and not qemu_line.offered(text.format("")) and not qemu_line.offered("nonsense <")


def test_spice_and_vnc_can_both_go_while_qemu_shows_the_screen():
    root = vm(VNC, LINE)
    assert virtual_screen.state(virtual_screen.set_server(root, "vnc", False)) == virtual_screen.ON and kinds(root) == ["dbus"]
    assert virtual_screen.state(virtual_screen.set_server(vm(VNC), "vnc", False)) == virtual_screen.OFF       # nothing would show it then


def test_the_line_goes_and_comes_with_the_virtual_screen():
    root = virtual_screen.change(vm(SPICE, LINE), virtual_screen.OFF)
    assert kinds(root) == []
    assert sorted(kinds(virtual_screen.change(root, virtual_screen.ON))) == ["dbus", "spice"] and qemu_line.has_line(root)


def test_turning_it_on_brings_the_virtual_screen():
    root = virtual_screen.set_server(vm(chip="none"), "qemu", True)
    assert virtual_screen.state(root) == virtual_screen.ON and qemu_line.has_line(root)


@pytest.mark.parametrize("change,lacks", [({}, True), (dict(active=True), False), (dict(saved=True), False), (dict(devices=(SPICE, LINE)), False), (dict(chip="none"), False), (dict(offer=False), False)])
def test_which_vms_get_it_at_their_start(change, lacks):
    """Not one that goes on from its saved state: that only fits the hardware it was saved with."""
    d = N(isActive=lambda: change.get("active", False), isPersistent=lambda: True, hasManagedSaveImage=lambda _f: change.get("saved", False), UUIDString=lambda: "u")
    host = N(xml=lambda _u: vm(*change.get("devices", (SPICE,)), chip=change.get("chip", "virtio")), offers_line=lambda: change.get("offer", True))
    assert core.Host.lacks_line(host, d) == lacks


# ---- pixels

def test_pixels_of_every_kind():
    blue_red = b"\xff\0\0\0" + b"\0\0\xff\0"                    # two pixels, as blue, green, red and an unused byte
    assert qemu_screen.plain(blue_red + b"gap!" + blue_red, 2, 2, 12, qemu_screen.XRGB) == blue_red * 2
    assert qemu_screen.plain(b"\xff\0\0\0\0\xff", 2, 1, 6, qemu_screen.BGR24) == blue_red
    low = qemu_screen.plain(b"\x1f\0\0\xf8", 2, 1, 4, qemu_screen.RGB16)
    assert (low[0], low[2], low[4], low[6]) == (255, 0, 0, 255)
    with pytest.raises(ValueError):
        qemu_screen.plain(blue_red, 2, 2, 8, qemu_screen.XRGB)          # less than it says
    with pytest.raises(ValueError):
        qemu_screen.plain(blue_red, 2, 1, 8, 0x12345678)


def picture(w, h, red):
    """The bytes of a picture in one colour, as libvirt gives them."""
    import io
    s, out = cairo.ImageSurface(cairo.Format.RGB24, w, h), io.BytesIO()
    cr = cairo.Context(s)
    cr.set_source_rgb(red, 0, 0)
    cr.paint()
    s.write_to_png(out)
    return out.getvalue()


class Vm:
    """Stands in for libvirt's object of a VM without the line."""
    def __init__(self):
        self.on, self.now, self.asked, self.start = True, picture(4, 2, 1), 0, 1

    def ID(self):
        return self.start if self.on else -1

    def connect(self):
        return self

    def newStream(self):
        self.left = [self.now]
        return self

    def screenshot(self, _s, _screen):
        self.asked += 1
        if not self.on:
            raise libvirt.libvirtError("off")

    def recv(self, _n):
        return self.left.pop() if self.left else b""

    def finish(self):
        pass

    abort = finish

    def isActive(self):
        return self.on


@pytest.fixture
def shown():
    d = Vm()
    f = qemu_screen.Feed("a", lambda: d)
    yield d, f
    f.close()
    f.thread.join(3)
    assert not f.thread.is_alive()


def test_single_pictures(shown):
    d, f = shown
    until(lambda: f.count)
    assert f.size == (4, 2) and bytes(f.pixels)[:4] == b"\0\0\xff\0"
    f.watch(lambda _a: None)
    until(lambda: d.asked > 4)
    assert f.count == 1                         # the same picture again is no change
    d.now = picture(6, 2, 0)
    until(lambda: f.size == (6, 2))
    d.on = False
    until(lambda: f.over)
    assert "off" in f.why


def test_nothing_is_fetched_while_nobody_looks(shown):
    d, f = shown
    until(lambda: f.count)
    time.sleep(0.3)
    before = d.asked
    time.sleep(0.3)
    assert d.asked == before


def test_a_feed_ends_with_its_start_of_the_vm(shown):
    """The next start may have the line, which a feed that went on with pictures would never use."""
    d, f = shown
    until(lambda: f.count)
    d.start = 2                                 # off and on again while nobody looked
    f.watch(lambda _a: None)                    # and now somebody does
    until(lambda: f.over)
    assert "started again" in f.why and d.asked == 1


def test_mouse_and_keys_without_the_line(shown, monkeypatch):
    d, f = shown
    sent = []
    monkeypatch.setattr(qemu_screen, "libvirt_qemu", N(qemuMonitorCommand=lambda _d, text, _f: sent.append(json.loads(text)) or '{"return": [{"current": true, "absolute": true}]}'))
    until(lambda: f.count)
    f.move(3, 1)
    f.button(qemu_screen.RIGHT, True)
    f.key(105, True)                            # the left arrow, which has an extended number
    until(lambda: len(sent) >= 4)
    events = [s["arguments"]["events"] for s in sent if s["execute"] == "input-send-event"]
    assert [e["data"]["value"] for e in events[0]] == [0x7fff, 0x7fff] and events[1][0]["data"] == {"button": "right", "down": True}
    assert events[2][0]["data"]["key"]["data"] == 0xcb


def test_pieces_go_to_their_place(shown):
    _d, f = shown
    until(lambda: f.count)
    f.whole(3, 2, bytes(24))
    f.piece(1, 1, 2, 1, b"abcdefgh")
    assert bytes(f.pixels) == bytes(16) + b"abcdefgh"
    with pytest.raises(ValueError):
        f.piece(-1, 1, 2, 1, b"abcdefgh")


def test_a_new_size_that_only_shows_in_the_pieces(shown):
    """The BIOS goes from one text screen to a larger one, and QEMU sends the lines before anybody says how large it is."""
    _d, f = shown
    until(lambda: f.count)
    f.whole(2, 1, b"aaaabbbb")
    f.piece(0, 1, 3, 1, b"ccccddddeeee")        # wider and lower than what is there
    assert f.size == (3, 2) and bytes(f.pixels) == b"aaaabbbb" + bytes(4) + b"ccccddddeeee"
    f.fit(2, 2)                                 # and QEMU's answer, which counts
    assert f.size == (2, 2) and bytes(f.pixels) == b"aaaabbbbccccdddd"
    with pytest.raises(ValueError):
        f.piece(0, 0, qemu_screen.BIGGEST + 1, 1, b"")


def test_one_feed_for_all_who_show_a_vm():
    made = []

    def make():
        made.append(N(over=False, closed=False))
        made[-1].close = lambda f=made[-1]: setattr(f, "closed", True)
        return made[-1]
    feeds = qemu_screen.Feeds()
    a, b = feeds.take("x", make), feeds.take("x", make)
    assert a is b and feeds.take("y", make) is not a
    feeds.give_back("x", a)
    assert not a.closed
    a.over = True                               # the VM went off and is on again: who comes now gets a new one
    c = feeds.take("x", make)
    feeds.give_back("x", b)
    assert c is not a and not c.closed
    feeds.give_back("x", c)
    assert c.closed and "x" not in feeds.there


def test_a_monitor_at_another_vms_card(shown):
    """What the helper there sends goes on to QEMU, and nothing stays pressed when the monitor is given back."""
    _d, f = shown
    until(lambda: f.count)
    done, back = [], []
    for name in ("move", "button", "click", "key"):
        setattr(f, name, lambda *a, name=name: done.append((name, *a)))
    source = lend.FromFeed(lambda: f, back.append)
    assert source.state(0)[1:3] == (4, 2) and source.pointer()[0][1]
    source.send(MOVE_TO, 3, 1, 0)
    source.send(BUTTON, 2, 1, 0)
    source.send(WHEEL, 240, 0, 0)
    source.send(KEY | 30 << 16, 30, 1, 0)
    source.close()
    assert done == [("move", 3, 1), ("button", qemu_screen.MIDDLE, True), ("click", qemu_screen.UP), ("click", qemu_screen.UP), ("key", 30, True), ("key", 30, False)] and back == [f]


# ---- which display opens

@pytest.mark.parametrize("types,smooth,rdp,view", [(["spice", "vnc", "qemu"], True, None, "qemu"), (["spice", "vnc", "qemu"], True, "login", "qemu"), (["spice", "vnc", "qemu"], False, None, "spice"),
                                                   (["spice", "qemu"], False, "login", "rdp"), (["qemu"], False, None, "qemu"), ([], False, None, "console")])
def test_what_opens_for_a_vm_without_a_card(types, smooth, rdp, view):
    app = N(will_be_smooth=lambda *_a: smooth)
    assert virtual_screen.VirtualScreenPages.first_view(app, "here", "u", N(rdp=rdp, card_on=False), [], False, True, types) == view


# ---- a VM with a graphics card of its own

@pytest.mark.parametrize("cards, words", [([N(name="Radeon RX 7600")], ("Radeon RX 7600", "Direct Access shows it")), ([], ("virtual screen", "is off"))])
def test_it_says_why_there_is_no_picture(cards, words):
    """With a card and no virtual screen the picture never passes through QEMU. "Turned off" would send people looking for a switch."""
    assert all(w in screens.no_picture(cards) for w in words)


@pytest.mark.parametrize("smooth, act", [(True, "Shut down and start again"), (False, "Make it smooth…")])
@pytest.mark.parametrize("cards", [[], [N(name="Radeon RX 7600")]])
def test_single_pictures_say_how_to_get_smooth_ones(cards, smooth, act):
    """The same for a VM with a card of its own. smooth: whether a start from virtual-virtman gives this VM the line."""
    said = []
    app = N(installs_by_hand=(), drivers_by_hand=(), virtual_state=lambda *_a: (virtual_screen.ON, virtual_screen.ON, "SPICE"), gpu_plans=dict, panes={}, cfg={"no_line": []},
            hosts={"here": N(local=True, dom=lambda _u: None)}, vm=lambda *_a: {"state": "running"}, has_line=lambda *_a: False, will_be_smooth=lambda *_a: smooth)
    virtual_screen.VirtualScreenPages.desk_note(app, "here", "u", N(missing=False, say=lambda text, acts=(), **_k: said.append((text, acts))), "qemu", cards, False)
    (text, acts), = said
    assert "a few times a second" in text and [a[0] for a in acts] == [act] and ("Radeon" in text) == bool(cards)


# ---- the beginning of the line

class Door(threading.Thread):
    """QEMU's side of the sign-in: it takes one user only, which is whoever made the socket and not who runs virtual-virtman."""

    def __init__(self, line, user, says=b"AGREE_UNIX_FD"):
        super().__init__(daemon=True)
        self.line, self.user, self.says, self.heard = line, user, says, []
        self.start()

    def run(self):
        f = self.line.makefile("rb")
        assert f.read(1) == b"\0"
        while (said := f.readline().strip()) and said != b"BEGIN":
            self.heard.append(said)
            good = bytes.fromhex(said.split()[-1].decode()).decode() == str(self.user) if said.startswith(b"AUTH") else None
            self.line.sendall({True: b"OK 1234", False: b"REJECTED EXTERNAL", None: self.says}[good] + b"\r\n")


@pytest.mark.parametrize("maker, accepts, tries", [(0, 0, 1), (0, 1000, 2), (1000, 1000, 1)])
def test_the_sign_in_names_who_made_the_socket(monkeypatch, maker, accepts, tries):
    """libvirt makes QEMU's line as root. An ordinary user who signs in as themselves is refused, and so 1.58.0 showed nothing on a real computer."""
    ours, qemus = socket.socketpair()
    monkeypatch.setattr(qemu_screen.os, "getuid", lambda: 1000)
    with ours, qemus:
        line = N(getsockopt=lambda *_a: struct.pack("3i", 1, maker, maker), settimeout=ours.settimeout, sendall=ours.sendall, recv=ours.recv)
        door = Door(qemus, accepts)
        qemu_screen.sign_in(line)
        door.join(3)
        assert len(door.heard) == tries + 1 and not door.is_alive()


def test_a_refusal_and_silence_are_said(monkeypatch):
    """Both end in an error, after which the single pictures come. Waiting forever left the page empty."""
    monkeypatch.setattr(qemu_screen, "PATIENCE", 0.2)
    ours, qemus = socket.socketpair()
    with ours, qemus:
        Door(qemus, 7)
        with pytest.raises(ConnectionError, match="refuses"):
            qemu_screen.sign_in(ours)
    ours, qemus = socket.socketpair()
    with ours, qemus, pytest.raises(TimeoutError):
        qemu_screen.sign_in(ours)


def test_a_feed_that_is_stuck_can_be_given_up():
    """A call that never returns must not leave the page empty: it says so, and "Connect again" gets a new feed."""
    stuck, told, feeds = threading.Event(), [], qemu_screen.Feeds()

    def dom():
        stuck.wait(5)
        raise libvirt.libvirtError("late")
    f = feeds.take("a", lambda: qemu_screen.Feed("a", dom))
    f.watch(lambda _area: told.append(f.why))
    f.give_up()
    assert f.over and "not answered" in told[0]
    d = Vm()
    again = feeds.take("a", lambda: qemu_screen.Feed("a", lambda: d))
    assert again is not f
    until(lambda: again.count)
    again.give_up()                             # it has a picture, so nothing happens
    assert not again.over
    stuck.set()
    again.close()
