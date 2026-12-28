import xml.etree.ElementTree as ET

import pytest

from virtmenu import core, net_change

NET = """<network><name>default</name><uuid>5d2a6a4e-1111-4222-8333-444455556666</uuid><forward mode='nat'><nat><port start='1024' end='65535'/></nat></forward>
<bridge name='virbr0' stp='on' delay='0'/><mac address='52:54:00:11:22:33'/><ip address='192.168.122.1' netmask='255.255.255.0'><dhcp>
<range start='192.168.122.2' end='192.168.122.254'/><host mac='52:54:00:aa:bb:cc' ip='192.168.122.50'/></dhcp></ip></network>"""


def form(**new):
    return dict(net_change.facts(ET.fromstring(NET)), **new)


def test_nothing_changes_without_an_answer():
    root = ET.fromstring(NET)
    assert ET.tostring(net_change.edit(root, form())) == ET.tostring(root)
    assert form()["ipv4"] == "192.168.122.1/24" and form()["mode"] == "nat" and form()["ipv6_dhcp"] is False


def test_another_range_keeps_the_rest():
    new = net_change.edit(ET.fromstring(NET), form(ipv4_first="192.168.122.100", ipv4_last="192.168.122.200"))
    assert new.find("ip/dhcp/range").attrib == dict(start="192.168.122.100", end="192.168.122.200")
    assert new.find("ip/dhcp/host") is not None and new.find("forward/nat") is not None and new.findtext("uuid") and new.find("bridge").get("name") == "virbr0"


def test_another_subnet_gets_a_range_that_fits():
    new = net_change.edit(ET.fromstring(NET), form(ipv4="10.5.0.1/24"))
    assert new.find("ip").attrib == dict(family="ipv4", address="10.5.0.1", prefix="24")
    assert new.find("ip/dhcp/range").get("start") == "10.5.0.2" and new.find("ip/dhcp/host") is None


def test_a_range_outside_is_refused():
    with pytest.raises(core.HostError, match="have to be inside"):
        net_change.edit(ET.fromstring(NET), form(ipv4_first="10.0.0.1"))


def test_types():
    to = net_change.edit(ET.fromstring(NET), form(mode="bridge", device="br0"))
    assert to.find("bridge").attrib == {"name": "br0"} and to.find("ip") is None and to.find("mac") is None
    back = net_change.edit(to, dict(net_change.facts(to), mode="nat", device="", ipv4="192.168.50.1/24", ipv4_dhcp=True))
    assert back.find("bridge") is None and back.find("ip").get("address") == "192.168.50.1" and back.find("forward").get("mode") == "nat"
    assert net_change.edit(ET.fromstring(NET), form(mode="isolated")).find("forward") is None
    assert net_change.edit(ET.fromstring(NET), form(ipv4_dhcp=False)).find("ip/dhcp") is None


def test_settings_of_a_connection_are_checked():
    good = dict(method="manual", address="192.168.1.20/24", gateway="192.168.1.1", dns="1.1.1.1, 9.9.9.9", ipv6="auto", auto="yes", stp="no")
    assert net_change.problem(good) == ""
    for k, v in dict(address="192.168.1.20", gateway="10.0.0.1", dns="router", method="magic", ipv6="x", stp="maybe").items():
        assert net_change.problem(dict(good, **{k: v})), k
    assert net_change.problem(dict(good, address="", gateway="")) and not net_change.problem(dict(good, method="auto", address="", gateway=""))


CARD, OWN, PORT = "eno2", "11111111-2222-3333-4444-555555555555", "99999999-2222-3333-4444-555555555555"


@pytest.fixture
def manager(monkeypatch):
    """A stand-in for NetworkManager. state: what it says about the device. saved: its connections. ran: the changes that were asked for."""
    m = type("Manager", (), dict(state="20 (unavailable)\nyes\n\n", ran=[], saved={PORT: {"connection.type": "802-3-ethernet", "connection.master": "br0", "connection.autoconnect": "yes"}}))()

    def nmcli(*a, **_k):
        if a[:2] == ("-t", "-f"):
            return "\n".join(f"{u}:{c['connection.type']}" for u, c in m.saved.items())
        m.ran.append(a)
        return ""

    def add(*a):
        m.saved[OWN] = {"connection.type": "802-3-ethernet", "connection.interface-name": CARD, "ipv4.method": "auto", "ipv6.method": "auto", "connection.autoconnect": "no"}
        m.ran.append(("add", *a))
        return OWN
    monkeypatch.setattr(net_change.gpu, "run", lambda *a, **k: (0, m.state))
    monkeypatch.setattr(net_change.bridge, "nmcli", nmcli)
    monkeypatch.setattr(net_change.bridge, "add", add)
    monkeypatch.setattr(net_change.bridge, "value", lambda u, p: m.saved[u].get(p, ""))
    monkeypatch.setattr(net_change, "checked", lambda dev: dev)
    monkeypatch.setattr(net_change, "cable", lambda dev: False)
    return m


def test_who_looks_after_a_device(manager):
    assert net_change.look_up(CARD) == dict(uuid="", who="", on=False, foreign=False)       # nobody has set it up, which is no obstacle
    manager.state = f"100 (connected (externally))\nyes\n{OWN}\n"
    assert net_change.look_up("handmade") == dict(uuid=OWN, who="", on=True, foreign=True)
    for dev, who in dict(docker0="Docker", lxdbr0="LXD", podman0="Podman", virbr0="libvirt").items():
        assert net_change.look_up(dev)["who"] == who
    assert net_change.look_up("br-0123456789ab")["who"] == "Docker" and not net_change.look_up("br-home")["who"]
    manager.state = f"100 (connected)\nyes\n{OWN}\n"
    assert net_change.look_up("br0") == dict(uuid=OWN, who="", on=True, foreign=False)


def test_a_card_without_a_cable_gets_settings_that_win_over_br0(manager):
    """br0 takes in every card that gets a cable. A card that was given settings of its own must not end up there."""
    assert net_change.joins()
    net_change.net_save(CARD, '{"method": "manual", "address": "10.8.0.2/24"}')
    assert manager.ran[0][0] == "add" and ("connection", "modify", OWN, "connection.autoconnect-priority", "101") in manager.ran
    assert any("10.8.0.2/24" in a for a in manager.ran) and not any("up" in a for a in manager.ran)


def test_wrong_settings_are_refused_before_anything_is_made(manager):
    with pytest.raises(net_change.GpuError):
        net_change.net_save(CARD, '{"method": "manual", "address": "somewhere"}')
    assert not manager.ran


def test_a_note_of_networkd_about_a_device_it_leaves_alone_is_no_obstacle(manager, monkeypatch):
    manager.state = f"100 (connected (externally))\nyes\n{OWN}\n"
    notes = {"/sys/class/net/handmade/ifindex": "7", "/run/systemd/netif/links/7": "ADMIN_STATE=unmanaged\nOPER_STATE=routable"}
    monkeypatch.setattr(net_change.gpu, "read", lambda path, default="": notes.get(path, default))
    assert not net_change.look_up("handmade")["who"]
    notes["/run/systemd/netif/links/7"] = "ADMIN_STATE=configured\nOPER_STATE=routable"
    assert net_change.look_up("handmade")["who"].startswith("systemd-networkd")


def test_which_bridge_belongs_to_a_network():
    """All Shot named the bridge of its network allshot0. It was listed as a second network, which was locked."""
    net = lambda xml: type("Net", (), dict(XMLDesc=lambda self, _f: xml))()
    assert core.own_bridge(net("<network><name>allshot</name><bridge name='allshot0'/></network>")) == "allshot0"
    assert core.own_bridge(net("<network><name>home</name><forward mode='bridge'/><bridge name='br0'/></network>")) == ""


def test_every_network_can_be_changed(manager, monkeypatch):
    """Nothing is locked: what belongs to another program is changed as it runs, and the text says how long that counts."""
    ran, manager.state = [], f"100 (connected (externally))\nyes\n{OWN}\n"
    monkeypatch.setattr(net_change, "direct", lambda *a: ran.append(a))
    net_change.net_restart("docker0")
    net_change.net_save("lxdbr0", "{}")
    assert ran == [("docker0", "Docker", ""), ("lxdbr0", "LXD", "{}")]
    for who in ("Docker", "LXD", "Podman", "systemd-networkd", "another program"):
        assert "counts until" in net_change.lasting("x0", who)


def test_a_card_loses_its_settings_and_not_itself(manager):
    manager.saved[OWN] = {"connection.type": "802-3-ethernet", "connection.interface-name": CARD}
    net_change.card_reset(CARD)                 # br0 is there, so the card goes into it again
    assert ("connection", "delete", OWN) in manager.ran
    del manager.saved[PORT]
    manager.ran.clear()
    net_change.card_reset(CARD)                 # NetworkManager would not make a new connection, so the old one stays, without settings
    assert not any("delete" in a for a in manager.ran) and any("ipv4.method" in a and "auto" in a for a in manager.ran)
