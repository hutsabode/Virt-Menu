"""Deskflow and Barrier as the other side. The clients here are small copies of what Deskflow's ProtocolTypes.h describes."""
import ipaddress
import os
import socket
import ssl
import struct
import subprocess
import time

import pytest

from virtmenu import share, share_foreign
from virtmenu.share_foreign import Foreign, Others, message

pytest.importorskip("OpenSSL")
from gi.repository import GLib  # noqa: E402


class Agent:
    def __init__(self):
        self.config, self.guests, self.texts = {"text": True, "others": True, "port": share.OTHERS_PORT, "unasked": False, "vms": {}}, {}, []

    def changed(self):
        pass

    def lost(self, guest):
        self.guests.pop(guest.uuid, None)

    def text_from(self, _guest, text):
        self.texts.append(text)


def turn(seconds=0.05):
    until, loop = time.monotonic() + seconds, GLib.MainContext.default()
    while time.monotonic() < until:
        if not loop.iteration(False):
            time.sleep(0.002)


@pytest.fixture
def others(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(share_foreign, "PATIENCE", 0.02)
    monkeypatch.setattr(share_foreign, "FAR", 0.02)
    o = Others(Agent())
    yield o
    o.close()


def pair():
    listener = socket.create_server(("127.0.0.1", 0))
    ours = socket.create_connection(listener.getsockname())
    theirs, _ = listener.accept()
    listener.close()
    ours.settimeout(0.2)
    return ours, theirs


def join(others, trusted=True):
    client, there = pair()
    guest = Foreign(others, there, "192.168.122.5", trusted)
    others.guests.append(guest)
    return client, guest


def codes(sock):
    """Everything that came, as [(code, rest)]."""
    data = b""
    try:
        while piece := sock.recv(1 << 16):
            data += piece
    except (TimeoutError, ssl.SSLWantReadError):
        pass
    out = []
    while data:
        size = struct.unpack(">I", data[:4])[0]
        out.append((data[4:8], data[8:4 + size]))
        data = data[4 + size:]
    return out


HELLO_BACK = message(b"Barrier", "hhI", 1, 6, 4, data=b"desk")


def connected(others):
    client, guest = join(others)
    turn()
    assert codes(client) == [(b"Barr", b"ier\0\1\0\6")]
    client.sendall(HELLO_BACK)
    turn()
    others.agent.config["vms"][guest.key] = {"name": "desk", "spot": [1, 0], "address": ""}
    others.look()
    turn()
    client.sendall(message(b"DINF", "hhhhhhh", 10, 20, 1920, 1080, 0, 0, 0))
    turn()
    return client, guest


def test_a_stranger_only_waits(others):
    client, guest = join(others)
    turn()
    codes(client)
    client.sendall(HELLO_BACK)
    turn()
    others.look()
    assert codes(client) == [] and guest.key == "other:192.168.122.5:desk" and others.status()["waiting"][0]["name"] == "desk"
    client.sendall(message(b"DINF", "hhhhhhh", 0, 0, 9, 9, 0, 0, 0) + message(b"DCLP", "BIBI", 0, 0, 1, 1, data=b"5"))
    turn()
    assert guest.size is None and others.agent.texts == []


def test_an_allowed_one_gets_the_mouse_and_keys(others):
    client, guest = connected(others)
    assert guest.size == (1920, 1080) and [c for c, _ in codes(client)] == [b"QINF", b"CIAK", b"CROP", b"DSOP"]
    pointer = share.Pointer("left", guest.size, 0.5)
    guest.enter(pointer, 0x1000)
    guest.press(30, True, 0x61, 0)
    guest.scroll(0, 60)
    guest.scroll(120, 60)
    guest.click(3, True)
    guest.leave(True)
    turn()
    got = codes(client)
    assert got[0] == (b"CINN", struct.pack(">hhIH", 10, 560, 1, 0x1000))
    assert got[1] == (b"DKDN", struct.pack(">HHH", 0x61, 0, 38))
    assert got[2:4] == [(b"DMWM", struct.pack(">hh", 120, 0)), (b"DMWM", struct.pack(">hh", 0, -120))]
    # What was held is let go before it leaves.
    assert got[4:] == [(b"DMDN", b"\3"), (b"DKUP", struct.pack(">HHH", 0x61, 0, 38)), (b"DMUP", b"\3"), (b"COUT", b"")]


def test_copied_text_both_ways(others):
    client, guest = connected(others)
    codes(client)
    text = "äöü €\n" * 60000                    # more than one piece
    guest.text(text.encode())
    turn(0.1)
    got = codes(client)
    assert got[0][0] == b"CCLP"
    box = b"".join(rest[10:] for code, rest in got if code == b"DCLP" and rest[5] == 2)
    assert share_foreign.text_of(box) == text
    client.sendall(message(b"DCLP", "BIBI", 0, 0, 1, 3, data=b"999") + message(b"DCLP", "BIBI", 0, 0, 2, 14, data=struct.pack(">III", 1, 0, 2) + b"hi")
                   + message(b"DCLP", "BIBI", 0, 0, 3, 0))
    turn()
    assert others.agent.texts == ["hi"]


@pytest.mark.parametrize("bad", [struct.pack(">I", 5 << 20), b"\0\0\0\7GET / H", message(b"DINF", "h", 1), message(b"DINF", "hhhhhhh", 0, 0, -5, 3, 0, 0, 0)])
def test_nonsense_ends_the_connection(others, bad):
    _client, guest = connected(others)
    if bad[4:7] == b"GET":
        _client, guest = join(others)
        turn()
    _client.sendall(bad)
    turn()
    assert guest.sock is None and guest not in others.guests


def client_certificate(folder):
    path = os.path.join(folder, "c.pem")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=x", "-keyout", path, "-out", path + "2"], check=True, capture_output=True)
    with open(path, "a", encoding="ascii") as f, open(path + "2", encoding="ascii") as g:
        f.write(g.read())
    return path


def encrypted(others, tmp_path, certificate):
    share_foreign.certificate()
    client, guest = join(others, trusted=False)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    if certificate:
        context.load_cert_chain(client_certificate(str(tmp_path)))
    into, out = ssl.MemoryBIO(), ssl.MemoryBIO()
    tls = context.wrap_bio(into, out)

    def step(data=b""):
        got = b""
        if data:
            tls.write(data)
        for _ in range(4):
            try:
                tls.do_handshake()
            except ssl.SSLWantReadError:
                pass
            if out.pending:
                client.sendall(out.read())
            turn(0.02)
            try:
                into.write(client.recv(1 << 16))
            except (TimeoutError, OSError):
                pass
            try:
                got += tls.read(1 << 16)
            except (ssl.SSLWantReadError, ssl.SSLZeroReturnError):
                pass
        return got
    return step, guest


def test_a_computer_outside_is_known_by_its_certificate(others, tmp_path):
    step, guest = encrypted(others, tmp_path, True)
    assert step() == message(b"Barrier", "hh", 1, 6)
    step(HELLO_BACK)
    assert len(guest.mark) == 64 and guest.key == f"other:{guest.mark}:desk"


def test_a_computer_outside_without_a_certificate_is_sent_away(others, tmp_path):
    step, guest = encrypted(others, tmp_path, False)
    step()
    step(HELLO_BACK)
    assert guest.sock is None and "certificate" in others.status()["away"]["192.168.122.5"]


def test_a_computer_outside_without_encryption_waits_for_its_own_permission(others):
    client, guest = join(others, trusted=False)
    turn()
    client.sendall(HELLO_BACK)
    turn()
    waiting = others.status()["waiting"][0]
    assert waiting["plain"] and waiting["key"] == guest.key == share.PLAIN + "192.168.122.5:desk"
    # The same name with encryption, or from a VM here, does not let this one in.
    others.agent.config["vms"] = {"other:" + "A" * 64 + ":desk": {}, "other:192.168.122.5:desk": {}}
    others.look()
    codes(client)
    assert guest.uuid is None and others.agent.guests == {}
    others.agent.config["vms"][guest.key] = {}
    others.look()
    turn()
    assert codes(client) == [(b"QINF", b"")] and others.agent.guests == {guest.key: guest}


def test_a_computer_outside_the_home_network_has_to_encrypt(others):
    client, there = pair()
    guest = Foreign(others, there, "8.8.8.8", False, False)
    others.guests.append(guest)
    turn()
    assert guest.sock is None and codes(client) == [] and "TLS" in others.status()["away"]["8.8.8.8"]
    there = [("eth0", "8.8.4.4", ipaddress.ip_network("8.8.4.0/24"), False)]
    assert share_foreign.near("192.168.1.9", there) and share_foreign.near("8.8.4.9", there) and not share_foreign.near("8.8.8.8", there)


def test_the_port_can_change(others, monkeypatch):
    monkeypatch.setattr(share_foreign, "certificate", lambda: None)
    monkeypatch.setattr(others, "context", lambda: None)
    ports = []
    for _ in range(2):
        with socket.create_server(("127.0.0.1", 0)) as s:
            ports.append(s.getsockname()[1])
    for port in ports:
        others.agent.config["port"] = port
        others.tick(True)
        assert others.door.getsockname()[1] == port
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", ports[0]), 1)


def test_a_computer_keeps_its_place_when_tls_is_turned_on():
    from virtmenu.share_others_pages import replaced
    old, new = share.PLAIN + "192.168.1.9:desk", "other:" + "A" * 64 + ":desk"
    vms = {old: {"name": "desk"}, share.PLAIN + "192.168.1.8:office": {"name": "office"}, "other:B:desk": {"name": "desk"}}
    assert replaced(vms, new, "52:01", "192.168.1.9") == [old] and replaced(vms, new, "", "192.168.1.9", {old: [1, 1]}) == []
    assert replaced(vms, old, "", "192.168.1.9") == []
    assert replaced(vms, new, "52:01", "192.168.1.7") == [], "another one with the same name, whose square must not go"
    vms[old]["mac"] = "52:01"
    assert replaced(vms, new, "52:01", "192.168.1.7") == [old], "the same network card with another address"
    assert replaced(vms, new, "52:02", "192.168.1.9") == [], "another card that got the address"


def copy_joins(others, mac, address):
    """Two copies of one VM: they give the same name and have the same certificate, which "first" stands for."""
    client, guest = join(others)
    guest.mac, guest.address = mac, address
    guest.name, guest.first, guest.mark = "win11", "other:AB:win11", "AB"
    others.met(guest)
    return client, guest


def test_two_copies_of_a_vm_do_not_push_each_other_out(others):
    vms = others.agent.config["vms"]
    vms["other:AB:win11"] = {"name": "win11", "spot": [1, 0], "address": ""}
    _a, one = copy_joins(others, "52:54:00:00:00:01", "192.168.4.97")
    _b, two = copy_joins(others, "52:54:00:00:00:02", "192.168.4.107")
    assert one.uuid == "other:AB:win11" and one.sock and two.uuid is None and two.key == "other:AB:win11@52:54:00:00:00:02"
    assert [w["key"] for w in others.status()["waiting"]] == [two.key] and share.own_name(two.key) == "win11"
    vms[two.key] = {"name": "win11 (2)", "spot": [2, 0], "address": ""}
    others.look()
    assert two.uuid == two.key and one.sock and set(others.status()["here"]) == {one.key, two.key}
    _c, again = copy_joins(others, "52:54:00:00:00:02", "192.168.4.108")
    assert again.uuid == two.uuid and two.sock is None and one.sock, "the same copy with a new connection and another address"
    one.close("off")
    again.close("off")
    _d, late = copy_joins(others, "52:54:00:00:00:02", "192.168.4.107")
    assert late.uuid == "other:AB:win11@52:54:00:00:00:02", "also when the first one is off"


def test_a_laptop_that_changes_its_network_card_is_no_copy_for_long(others):
    others.agent.config["vms"]["other:AB:win11"] = {"name": "win11", "spot": [1, 0], "address": ""}
    _a, wifi = copy_joins(others, "aa:01", "192.168.4.5")
    _b, cable = copy_joins(others, "aa:02", "192.168.4.6")
    assert cable.uuid is None
    wifi.close("it says nothing")
    others.look()
    assert cable.uuid == "other:AB:win11"


def test_whose_network_card_it_is(tmp_path):
    table = tmp_path / "arp"
    table.write_text("IP address       HW type     Flags       HW address            Mask     Device\n"
                     "192.168.4.97     0x1         0x2         52:54:00:AA:00:01     *        br0\n"
                     "192.168.4.98     0x1         0x0         00:00:00:00:00:00     *        br0\n")
    assert share_foreign.card_of("192.168.4.97", str(table)) == "52:54:00:aa:00:01"
    assert share_foreign.card_of("192.168.4.98", str(table)) == share_foreign.card_of("192.168.4.9", str(table)) == ""


def test_equal_names_and_a_vm_that_joined_twice():
    from virtmenu.share_others_pages import recognise
    vms = {"other:A:win11": {"name": "win11", "spot": [1, 0], "address": ""}, "other:B:win11": {"name": "win11", "spot": [2, 0], "address": ""},
           "u1": {"name": "win11", "spot": [-1, 0], "address": "10.213.77.3"}}
    share.tell_apart(vms)
    assert [v["name"] for v in vms.values()] == ["win11 (2)", "win11 (3)", "win11"], "our own VM keeps its name"
    owners = {"52:01": ("u1", "win11"), "52:02": ("u2", "windows11")}
    here = {"other:A:win11": {"mac": "52:01"}, "other:B:win11": {"mac": "52:02"}}
    config = {"vms": vms}
    assert recognise(config, here, owners) and not recognise(config, here, owners)
    assert [v["name"] for v in vms.values()] == ["win11 (2)", "windows11", "win11"] and vms["other:A:win11"]["vm"] == "u1"
    share.call(config, {"u2": "Gaming PC", "u1": "Gaming PC"})
    assert [v["name"] for v in vms.values()] == ["Gaming PC (2)", "Gaming PC (3)", "Gaming PC"], "two VMs may have one title"
    share.call(config, {"u1": "win11", "u2": "Office"})
    assert [v["name"] for v in vms.values()] == ["win11 (2)", "Office", "win11"], "the numbers go when they are not needed"
    assert share.doubles(vms, {"other:A:win11", "other:B:win11", "u1"}) == {"other:A:win11"}
    assert share.doubles(vms, {"other:A:win11", "other:B:win11"}) == set(), "without the helper, Deskflow has to do"


def test_a_new_vm_does_not_end_up_in_the_square_of_a_deleted_one(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = share.load()
    share.place(config, "gone", "windows11", "10.213.77.4", [1, 0])
    share.place(config, "here", "win11", "10.213.77.3", [2, 0])
    share.place(config, "other:A:nas", "nas", "", [3, 0])
    share.place(config, "new", "windows11-AMDGPU", "10.213.77.4", [-1, 0])      # it got the number that the deleted one had
    assert set(config["vms"]) == {"here", "other:A:nas", "new"}
    config["vms"]["other:A:nas"]["vm"] = "here"
    share.save(config)
    share.titled({"new": "windows11-AMDGPU"})
    assert len(share.load()["vms"]) == 3, "one title says nothing about the other VMs"
    share.titled({"new": "windows11-AMDGPU"}, True)
    assert set(share.load()["vms"]) == {"other:A:nas", "new"} and "vm" not in share.load()["vms"]["other:A:nas"]


def test_a_vm_twice_and_another_one_without_a_square(monkeypatch, tmp_path):
    """As it really happened: win11 joined with the helper and with Deskflow, and windows11-AMDGPU was connected but in no square."""
    from virtmenu import share_others_pages as pages
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(share, "keep_running", lambda *_: None)
    flow = "other:" + "1" * 64 + ":win11"
    config = share.load()
    for uuid, name, address, spot in (("studio", "ubuntu-studio-26.04", "10.213.77.4", [1, 0]), ("win11", "win11", "10.213.77.2", [-1, 0]),
                                      (flow, "win11", "", [3, 0]), ("both", "win11 NVIDIA/AMDGPU", "10.213.77.7", [2, 0])):
        share.place(config, uuid, name, address, spot)
    share.save(config)
    status = {"vms": {"10.213.77.8": [3840, 1080], "win11": [3200, 2160], flow: [3200, 2160]}, "others": {"here": {flow: {"address": "192.168.4.117", "mac": "52:54:00:00:00:09"}}}}
    monkeypatch.setattr(share, "running", lambda: status)

    class Window(pages.ShareOthersPages):
        went = current = ""

        def card_owners(self, _others):
            return {"52:54:00:00:00:09": ("win11", "Win11 Nvidia Display")}

        def vm_list(self, _uri):
            return [("studio", "ubuntu-studio-26.04"), ("win11", "Win11 Nvidia Display"), ("amd", "windows11-AMDGPU")]

        def link_address(self, uuid):
            return {"studio": "10.213.77.4", "win11": "10.213.77.2", "amd": "10.213.77.8"}[uuid]

        def go(self, page):
            self.went = page

        def say(self, text):
            self.said = text
    w = Window()
    w.recognise_screens()
    config = share.load()
    assert share.doubles(config["vms"], status["vms"]) == {flow} and config["vms"]["win11"]["name"] == "Win11 Nvidia Display"
    assert w.unplaced_vms(config, status) == [("amd", "windows11-AMDGPU", "10.213.77.8")]
    w.vm_list = lambda _uri: None               # the window has just opened, and the list of VMs is not there yet
    w.place_new()
    assert "amd" not in share.load()["vms"]
    del w.vm_list
    w.place_new()
    assert share.load()["vms"]["amd"]["address"] == "10.213.77.8" and "windows11-AMDGPU" in w.said, "the helper is all that it needs"
    config = share.load()
    share.remove(config, "amd")
    share.save(config)
    w.place_new()
    config = share.load()
    assert "amd" not in config["vms"] and config["out"] == ["amd"], "taken out on purpose"
    share.welcome("amd")
    w.place_new()
    config = share.load()
    assert "amd" in config["vms"] and config["out"] == [], "but Add Deskflow brings it back"
    del config["vms"]["amd"]
    square = share.add_empty(config, (-2, 0))
    share.save(config)
    w.square_vm(square, "amd", "windows11-AMDGPU")
    config = share.load()
    assert config["vms"]["amd"] == {"name": "windows11-AMDGPU", "address": "10.213.77.8", "spot": [-2, 0]} and not config["empty"]
    assert w.went == "others|amd" and pages.unplaced(status, config) == []
    # Add Deskflow shows a new one in the grid, once, and leaves alone who only renews the helper
    config["vms"].pop("amd")
    share.save(config)
    w.went = ""
    w.helper_added("amd", "windows11-AMDGPU")
    assert w.show_in_grid("amd") and w.went == "others|amd" and not w.show_in_grid("amd")
    w.helper_added("amd", "windows11-AMDGPU")
    assert not w.show_in_grid("amd")
    config = share.load()


def test_the_key_file_is_private(others):
    path = share_foreign.certificate()
    assert os.stat(path).st_mode & 0o777 == 0o600 and len(share_foreign.own_mark()) == 64
    assert share_foreign.certificate() == path


def test_which_networks_end_inside_this_computer(tmp_path):
    for bridge, port, below in (("virbr0", "vnet0", "tun_flags"), ("br0", "enp5s0", "device"), ("br1", "bond0", "bonding"), ("br2", "enp5s0.7", "lower_enp5s0"),
                                ("br3", "tap0", "tun_flags")):
        os.makedirs(tmp_path / bridge / "brif" / port)
        os.makedirs(tmp_path / port / below)
    os.makedirs(tmp_path / "br1" / "brif" / "vnet0")
    os.makedirs(tmp_path / "wlan0")
    assert [share_foreign.ends_here(c, str(tmp_path)) for c in ("lo", "virbr0", "br0", "br1", "br2", "br3", "wlan0")] == [True, True] + [False] * 5
    there = [("virbr0", "192.168.122.1", ipaddress.ip_network("192.168.122.0/24"), True), ("wlan0", "192.168.1.5", ipaddress.ip_network("192.168.1.0/24"), False)]
    assert share_foreign.inside("192.168.122.9", there) and not share_foreign.inside("192.168.1.9", there)


def test_what_keys_mean():
    from virtmenu import share_keys
    named = {0x61: 0x61, 0xff0d: 0xef0d, 0xffbe: 0xefbe, 0xfe20: 0xee20, 0xfe03: 0xef7e, 0xfe51: 0x301, 0x1008ff13: 0xe0af, 0xffe1: 0xefe1}
    assert {sym: share_keys.key_id(sym) for sym in named} == named
    assert share_keys.key_id(0x20ac, 0x20ac) == 0x20ac and share_keys.key_id(0x1001f600, 0x1f600) == 0


def test_a_german_keyboard():
    from virtmenu import share_keys
    try:
        done = subprocess.run(["xkbcli", "compile-keymap", "--layout", "de"], capture_output=True, check=False)
        keys = share_keys.Keys()
    except OSError:
        pytest.skip("no xkbcli here")
    if done.returncode or not keys.layout(done.stdout):
        pytest.skip("no layouts here")
    assert keys.key(40, True) == (0xe4, 0) and keys.key(40, False) == (0xe4, 0)     # ä
    keys.key(42, True)
    assert keys.key(40, True) == (0xc4, 1)                                          # Ä
    keys.key(42, False)
    assert keys.key(40, False) == (0xc4, 0), "it comes up as what it went down as"
    keys.key(100, True)
    assert keys.key(18, True) == (0x20ac, 0x20)                                     # AltGr and e: €


def test_only_deskflow_keeps_the_program_running(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = share.load()
    share.place(config, "other:AB:desk", "desk", "")
    share.save(config)
    assert "other:AB:desk" in share.load()["vms"] and not share.wanted(share.load())
    share.save(config | {"others": True})
    assert share.wanted(share.load())


def test_deskflow_gets_the_settings_that_it_has_to_obey(others):
    from virtmenu import share_options
    client, guest = connected(others)
    codes(client)
    config = others.agent.config
    config["own"] = {guest.uuid: {**share_options.SCREEN, "keys": {"ctrl": "super", "alt": "none"}, "half": ["caps"]}}
    config["options"] = {**share_options.ALL, "beat": 2000, "front": True}
    guest.tell_options()
    turn()
    (reset, _), (code, data) = [c for c in codes(client) if c[0] != b"CALV"]
    n = struct.unpack_from(">I", data)[0]
    pairs = {data[4 + i * 8:8 + i * 8]: struct.unpack_from(">I", data, 8 + i * 8)[0] for i in range(n // 2)}
    assert (reset, code, len(data)) == (b"CROP", b"DSOP", 4 + 4 * n)
    assert pairs == {b"MMFC": 5, b"MMFA": 0, b"HDCL": 1, b"_KFW": 1, b"HART": 2000, b"CLPS": 1, b"CLSZ": 1024}
    guest.tell_options()
    turn()
    assert not [c for c in codes(client) if c[0] == b"DSOP"], "only when something is new"
    guest.beat()
    guest.beat()
    turn()
    assert len(codes(client)) == 1, "as often as chosen"


def test_an_alias_only_counts_for_the_same_computer(others):
    from virtmenu import share_options
    vms = others.agent.config["vms"]
    vms["other:192.168.122.5:old"] = {"name": "Desk", "spot": [1, 0], "address": ""}
    others.agent.config["own"] = {"other:192.168.122.5:old": {**share_options.SCREEN, "aliases": ["desk"]}}
    client, guest = join(others)
    turn()
    client.sendall(HELLO_BACK)
    turn()
    assert guest.uuid == "other:192.168.122.5:old"
    guest.first = "other:192.168.122.6:desk"
    assert others.alias(guest) == guest.first
