"""USB devices of other computers: the greeting of USB/IP, the rows of the list, the service's orders, and the part that Connect puts on a computer without virtual-virtman.

What the kernel does with a device needs two computers. It was tried between two emulated ones, see the notes of the change."""
import base64
import io
import json
import os
import socket
import subprocess
import sys
import threading
import zipfile

import pytest

pytest.importorskip("libvirt")
from virtmenu import gpu, usb, usb_door, usb_far, usb_ip, virsh  # noqa: E402

ABOUT = dict(bus=2, dev=3, speed=5, vendor="0781", product="5583", release=0x0100, **{"class": (0, 0, 0)}, config=1, configs=1, parts=[(8, 6, 80)])
D = dict(vendor="0781", product="5583", name="SanDisk Ultra", port="1-3", serial="S1", bus=1, dev=5, kinds=["storage"], online=False, drives=dict(names=["sdb"], mounted=[], deep=False, swap=False))
TOWER = dict(kind="ssh", user="virtmenu", host="tower.local", port=22, title="tower")


def vms(**me):
    return dict(me=dict(dict(name="me", on=True, now=[], then=[], disks=set()), **me))


def there(**more):
    """A row as the service of the other computer tells it."""
    return dict(usb.table([dict(D)], usb.HERE, {usb.HERE: dict(name="", on=True, now=[], then=[], disks=set())})[0], **more)


def answer(rows=(), arrived=(), links=(), far=None):
    return dict(name="desk", rows=list(rows), arrived=list(arrived), shared=[], links=list(links), far=[far or dict(way=TOWER, name="tower", rows=[there()], arrived=[])])


# ---------------------------------------------------------------- the greeting

def test_a_list_and_a_device_go_through_the_greeting(monkeypatch):
    monkeypatch.setattr(usb_ip, "facts", lambda port: ABOUT)
    lent = []

    def lend(port, greet):
        greet(ABOUT)
        lent.append(port)

    def once(ask):
        a, b = socket.socketpair()
        t = threading.Thread(target=usb_ip.answer, args=(b, lambda: ["1-3"], lend))
        t.start()
        try:
            return ask(a)
        finally:
            t.join(5)
    got, = once(usb_ip.devices)
    assert (got["port"], got["vendor"], got["product"], got["speed"], got["parts"]) == ("1-3", "0781", "5583", 5, [(8, 6, 80)])
    assert once(lambda s: usb_ip.request(s, "1-3"))["dev"] == 3 and lent == ["1-3"]


def test_the_sizes_are_those_of_the_kernels_program():
    assert (usb_ip.HEAD.size, usb_ip.ONE.size) == (8, 312)


def test_what_is_not_offered_is_refused():
    a, b = socket.socketpair()
    wrong = []

    def serve():
        try:
            usb_ip.answer(b, lambda: [], None)
        except gpu.GpuError as e:
            wrong.append(e)
    t = threading.Thread(target=serve)
    t.start()
    with pytest.raises(usb_ip.IpError):
        usb_ip.request(a, "1-3")
    t.join(5)
    assert wrong


# ---------------------------------------------------------------- the rows

def test_devices_of_another_computer_are_in_the_list():
    rows, wrong = usb_far.merge([], answer(), dict(kind="here"), "me")
    r, = rows
    assert r["far"] == TOWER and usb.state(r) == "free" and usb.can_add(r) and not usb.can_remove(r) and not wrong
    assert "tower" in usb.note(r) and usb.question([r]) is None


def test_a_device_that_a_vm_there_uses_is_asked_about_also_for_a_vm_that_is_off():
    rows, _ = usb_far.merge([dict(there(), on=False, here=True)], answer(far=dict(way=TOWER, rows=[there(other="win11")], arrived=[])), dict(kind="here"), "me")
    r = rows[-1]
    assert usb.user(r) == "win11 on tower" and r["took"] == "win11" and usb.question([r])[0].startswith("SanDisk Ultra is currently in use by win11 on tower.")


def test_a_device_that_arrived_is_there_once():
    here = usb.table([dict(D, port="5-1")], "me", vms())
    came = dict(id="x", port="5-1", frm="tower", device=dict(vendor="0781", product="5583", port="1-3"))
    rows, _ = usb_far.merge(here, answer(arrived=[came], far=dict(way=TOWER, rows=[there(lent="desk")], arrived=[])), dict(kind="here"), "me")
    r, = rows
    assert (r["from"], r["link"]) == ("tower", "x") and "tower" in usb.note(r)


def test_the_saved_device_of_a_broken_link_is_the_one_there():
    missing = usb.table([], "me", vms(then=[("0781", "5583", 0, 0, None)]))
    link = dict(id="x", dest=dict(kind="here"), source=TOWER, local="", vm="me", why="It does not answer.", device=dict(vendor="0781", product="5583", port="1-3"))
    r, = usb_far.merge(missing, answer(links=[link]), dict(kind="here"), "me")[0]
    assert r["far"] and r["later"] and r["link"] == "x" and usb.can_remove(r)
    # and when that computer is off, Remove still ends the link
    r, = usb_far.merge(missing, answer(links=[link], far=dict(way=TOWER, why="It is off.", kind="off")), dict(kind="here"), "me")[0]
    assert not r["here"] and r["link"] == "x"


def test_what_another_computer_has_from_here_is_in_use():
    here = usb.table([dict(D, kinds=[])], usb.HERE, {usb.HERE: dict(name="", on=True, now=[], then=[], disks=set())})
    rows, _ = usb_far.merge(here, answer(rows=[there(lent="tower")], far=dict(way=TOWER, rows=[], arrived=[])), dict(kind="here"))
    r, = rows
    assert usb.state_here(r) == "tower has it" and usb.can_come(r) and r["kinds"] == ["storage"]


def test_a_computer_that_is_off_is_named():
    assert usb_far.merge([], answer(far=dict(way=TOWER, why="It is off.", kind="off")), dict(kind="here"))[1] == {"tower": "It is off."}


def test_names_and_addresses():
    assert usb_far.local_name("usb_3_1_2") == "3-1.2" and usb_far.local_name("3-1.2") == "3-1.2"
    assert usb_far.server("pi:3241") == dict(kind="usbip", host="pi", port=3241, title="pi")
    for bad in ("-oProxyCommand=x", "a b", ""):
        with pytest.raises(usb_door.Said):
            usb_far.server(bad)


# ---------------------------------------------------------------- the service

@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    return usb_door.Service()


def through(service, *orders):
    """What the service answers to these lines."""
    a, b = socket.socketpair()
    t = threading.Thread(target=service.serve, args=(b,))
    t.start()
    a.sendall(b"".join(o if isinstance(o, bytes) else json.dumps(o).encode() + b"\n" for o in orders))
    a.shutdown(socket.SHUT_WR)
    lines = a.makefile().read().splitlines()
    t.join(5)
    return [json.loads(x) for x in lines]


def test_wrong_orders_are_answered_and_change_nothing(service):
    got = through(service, dict(do="nonsense"), dict(do="link"), dict(do="recall", port="../x"), b"[]\n")
    assert [x.get("no") for x in got] == ["trouble", "trouble", None, "trouble"] and not service.links


@pytest.mark.parametrize("bad", [dict(TOWER, host="-oProxyCommand=x"), dict(TOWER, user="-l"), dict(TOWER, host="a;b"), dict(kind="file", host="x")])
def test_an_address_can_not_be_an_option_of_ssh(bad):
    with pytest.raises(usb_door.Said):
        usb_door.Way(bad, os.getuid())


def test_what_was_taken_back_does_not_leave_by_itself(service, monkeypatch):
    monkeypatch.setattr(service, "rows", lambda: [there()])
    service.kept_back["1-3"] = {"desk"}
    with pytest.raises(usb_door.Said) as e:
        service.ready(D, "desk", again=True)
    assert e.value.kind == "kept"


def test_after_it_was_plugged_in_elsewhere_it_is_found_by_its_number(service, monkeypatch):
    monkeypatch.setattr(service, "rows", lambda: [there(port="1-1", serial="S2"), there(port="1-7")])
    assert service.find(D, again=True)["port"] == "1-7"
    with pytest.raises(usb_door.Said):          # the person chose the one in that port, not any of this kind
        service.find(D)


def test_the_links_are_kept(service, monkeypatch):
    monkeypatch.setattr(service, "keep_up", lambda *a: None)
    x = usb_door.Link(dict(source=TOWER, dest=dict(kind="here"), device=D, vm="me"), os.getuid())
    service.links[x.id] = x
    service.save()
    assert os.stat(gpu.P(usb_door.KEPT)).st_mode & 0o777 == 0o600
    new = usb_door.Service()
    monkeypatch.setattr(new, "keep_up", lambda *a: None)
    new.load()
    assert new.links[x.id].as_dict() == x.as_dict()


def test_strangers_are_only_answered_at_home():
    assert usb_door.near("192.168.1.4") and usb_door.near("100.90.1.1") and not usb_door.near("8.8.8.8")


# ---------------------------------------------------------------- a computer without virtual-virtman

def test_the_part_runs_with_pythons_own_library_alone(tmp_path):
    part = usb_door.part("virtmenu")
    assert part == usb_door.part("virtmenu")    # the same version is the same file
    text = base64.b64decode(part["files"]["/etc/systemd/system/virtmenu-usb.socket"][1]).decode()
    assert "SocketGroup=virtmenu" in text and usb_door.ALONE in base64.b64decode(part["files"]["/etc/systemd/system/virtmenu-usb.service"][1]).decode()
    packed = base64.b64decode(part["files"][usb_door.ALONE][1])
    assert zipfile.ZipFile(io.BytesIO(packed)).testzip() is None
    (tmp_path / "usb.pyz").write_bytes(packed)
    # With -S, Python does not find anything that was installed on this computer, such as libvirt
    code = f"import sys; sys.path.insert(0, {str(tmp_path / 'usb.pyz')!r}); from virtmenu import usb, usb_door; print(usb.libvirt.__name__, len(usb_door.RELAY) > 0)"
    r = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, text=True, check=False)
    assert r.stdout.split() == ["virtmenu.virsh", "True"], r.stderr


def test_without_virsh_there_are_no_vms(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    assert usb.all_vms(virsh.Host()) == {}


# ---------------------------------------------------------------- each device once

VM = "11111111-2222-3333-4444-555555555555"
UBUNTU = dict(kind="ssh", user="virtmenu", host="ubuntu", port=22, title="ubuntu")


def dongles(*ports, **more):
    """Equal dongles without a serial number, as most of them are."""
    return [there(vendor="046d", product="c52b", name="Receiver", port=p, serial="", **more) for p in ports]


def in_a_connected_vm(inside, machine=VM.upper().lower(), has=("1-1",)):
    """The list of a computer with two equal dongles, whose VM has some of them and is connected itself."""
    own = [dict(r, other="ubuntu" if r["port"] in has else "", other_id=VM if r["port"] in has else "") for r in dongles("1-1", "1-2")]
    got = dict(answer(rows=own), machine="host", boot="a", far=[dict(way=UBUNTU, name="ubuntu", rows=inside, arrived=[], machine=machine, boot="b")])
    return [(r["port"], (r.get("far") or {}).get("title"), r["other"]) for r in usb_far.merge([dict(r) for r in own], got, dict(kind="here"), "me")[0]]


def test_what_a_connected_vm_has_from_its_host_is_there_once():
    assert in_a_connected_vm(dongles("2-1", virtual=True)) == [("1-1", None, "ubuntu"), ("1-2", None, "")]
    assert in_a_connected_vm(dongles("2-1", "2-2", virtual=True), has=("1-1", "1-2")) == [("1-1", None, "ubuntu"), ("1-2", None, "ubuntu")]


def test_equal_dongles_that_may_be_two_stay_two():
    left = ("2-1", "ubuntu", "")
    assert left in in_a_connected_vm(dongles("2-1", virtual=True), machine="another")       # another computer, with a dongle of its own
    assert left in in_a_connected_vm(dongles("2-1", virtual=True), machine="")              # an older part there does not say who it is
    assert left in in_a_connected_vm(dongles("2-1", virtual=False))                         # in a real controller that the VM has as a whole
    assert left in in_a_connected_vm(dongles("2-1", virtual=True), has=())                  # its host has given it none
    assert len(in_a_connected_vm(dongles("2-1", "2-2", virtual=True))) == 3                  # it has two of them, and only one is from there


def test_a_computer_that_is_connected_twice_is_there_once():
    again = dict(TOWER, host="192.168.1.9", title="192.168.1.9")
    pair = lambda **more: [dict(way=w, name="tower", rows=[there(serial="")], arrived=[], **more) for w in (TOWER, again)]
    count = lambda far, base=dict(kind="here"): len(usb_far.merge([], dict(answer(), far=far), base, "me")[0])
    assert count(pair(boot="b")) == 1 and count(pair()) == 2         # without proof both stay
    rows, _ = usb_far.merge([there(serial="")], dict(answer(), far=pair(boot="b")), again, "me")
    assert [r.get("far") for r in rows] == [None]                    # the list for that computer itself, by its second name
    off = [dict(way=w, why="It is off.", kind="off", address=a) for w, a in ((TOWER, "192.168.1.9:22"), (again, "192.168.1.9:22"), (UBUNTU, ""))]
    assert list(usb_far.merge([], dict(answer(), far=off), dict(kind="here"))[1]) == ["tower", "ubuntu"]


def test_remove_reaches_whoever_has_it(monkeypatch):
    asked = []
    monkeypatch.setattr(usb_far, "ask", lambda what, *_: asked.append(what) or {"said": ""})
    monkeypatch.setattr(usb, "bring_back", lambda host, uuid, r, rest=False: asked.append(("here", usb.user(r))) or "")
    r = usb_far.merge([], answer(far=dict(way=TOWER, rows=[there(other="win11", other_id=VM)], arrived=[])), dict(kind="here"), "me")[0][0]
    assert usb.can_remove(r) and usb.can_go(r)
    usb_far.remove(None, "me", r)
    assert asked.pop()["order"] == dict(do="free", device={k: D[k] for k in ("vendor", "product", "port", "serial", "name")}, took_from="win11")
    usb_far.remove(None, "me", there(other="win11", other_id=VM))
    assert asked.pop() == ("here", "win11")
    with pytest.raises(usb.UsbError, match="that program"):
        usb_far.remove(None, "me", dict(r, far=dict(kind="usbip", host="x", port=3240, title="x")))


def test_free_takes_only_what_the_person_saw(service, monkeypatch):
    monkeypatch.setattr(service, "rows", lambda: [there(other="win11", other_id=VM)])
    monkeypatch.setattr(service, "host", lambda: usb_door.contextlib.nullcontext())
    did = []
    monkeypatch.setattr(usb, "bring_back", lambda _h, _u, r, rest=False: did.append(r["port"]) or "")
    assert through(service, dict(do="free", device=D, took_from="debian"))[0]["no"] == "busy" and not did
    assert through(service, dict(do="free", device=D, took_from="win11")) == [{"said": ""}] and did == ["1-3"]


def test_a_vms_own_tablet_is_no_device():
    assert usb_far.merge([], answer(far=dict(way=TOWER, rows=[there(vendor="0627", product="0001")], arrived=[])), dict(kind="here"), "me")[0] == []


def test_add_takes_a_far_device_from_the_computer_that_has_it(monkeypatch):
    """Its own computer takes it back from there. It is not one of this computer that has to be called back first."""
    monkeypatch.setattr(usb_far, "recall", lambda *_: pytest.fail("It is not ours."))
    monkeypatch.setattr(usb_far, "bring", lambda _h, r, *_: dict(id="x", port="4-1"))
    monkeypatch.setattr(usb_far, "wait_for", lambda *_: "row")
    monkeypatch.setattr(usb, "add", lambda _h, _u, r: r)
    r = usb_far.merge([], answer(far=dict(way=TOWER, rows=[there(lent="attic")], arrived=[])), dict(kind="here"), "me")[0][0]
    assert usb_far.add(None, "me", r) == "SanDisk Ultra was taken from attic. row"


@pytest.fixture
def known(monkeypatch):
    monkeypatch.setattr(usb_far, "KNOWN", {})


def listed(got, base=dict(kind="here"), uuids=()):
    usb_far.remember(got, uuids)
    return usb_far.merge([], got, base, "me")[0]


def test_devices_stay_in_the_list_when_their_computer_does_not_answer(known):
    off = lambda **more: answer(far=dict(way=TOWER, why="It is off.", kind="off", **more))
    assert listed(off()) == []                  # never seen, so nothing is known
    listed(answer(far=dict(way=TOWER, name="tower", machine="M", boot="b", arrived=[], rows=[there(other="win11"), there(port="2-1", virtual=True)])))
    r, = listed(off())                          # without what a VM had from its host
    assert usb.state(r) == "tower doesn't answer" and not usb.user(r) and usb.can_add(r) and "It is off." in usb.note(r)
    r, = listed(answer(far=dict(way=TOWER, why="Still connecting.", kind="wait")))
    assert usb.state(r) == "win11 on tower has it"
    assert listed(off(), uuids={"m"}) == []     # a VM that is off gave its devices back to its host
    twice = answer(far=dict(way=dict(TOWER, host="192.168.1.9", title="again"), name="tower", boot="b", rows=[], arrived=[]))
    twice["far"].append(off()["far"][0])
    assert listed(twice) == []                  # it does answer, by its other name


def test_a_program_that_hides_what_is_in_use(known):
    way = dict(kind="usbip", host="pi", port=3240, title="pi")
    listed(answer(far=dict(way=way, name="pi", program="USB/IP", arrived=[], rows=[there()])))
    for _ in range(2):
        r, = listed(answer(far=dict(way=way, name="pi", program="USB/IP", arrived=[], rows=[])))
        assert "in use there" in usb.state(r) and usb.can_add(r)
    r, = listed(answer(far=dict(way=way, name="pi", program="USB/IP", arrived=[], rows=[there()])))
    assert usb.state(r) == "free"


def test_a_device_of_usbshare_is_taken_from_the_computer_that_has_it(known, monkeypatch):
    way, asked = dict(kind="usbip", host="pi", port=3240, title="pi"), []
    got = answer(far=dict(way=way, name="pi", program="usbshare", arrived=[], rows=[there(lent="tower")]))
    r, = listed(got)
    assert "holder" not in r                    # nobody whom we could ask has it
    monkeypatch.setattr(usb_far, "ask", lambda what, *_: asked.append(what) or dict(id="y", port="5-1"))
    got["far"].append(dict(way=TOWER, name="tower", rows=[], arrived=[dict(id="x", port="5-1", frm="pi", device=dict(vendor="0781", product="5583", port="1-3"))]))
    r, = listed(got)
    assert usb.question([r])                    # a stick
    usb_far.bring(type("H", (), dict(local=True)), r, "me")
    assert asked[0] == dict(do="at", way=TOWER, order=dict(do="unlink", id="x")) and asked[1]["do"] == "link"


def test_add_says_from_whom_it_was_taken(monkeypatch):
    monkeypatch.setattr(usb, "add", lambda *_a, **_k: "More.")
    assert usb_far.add(None, "me", there(other="win11", other_id=VM)) == "SanDisk Ultra was taken from win11. More."
    assert usb_far.add(None, "me", there()) == "More."
