"""Windows computers that call home: home_net.py, without a real tunnel."""
import ipaddress
import json
import types

import pytest

from virtmenu import home_net, home_net_pages

KEY = "A" * 43 + "="


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """This computer, as a folder and a list of commands."""
    ran = []

    def run(*cmd, put=None):
        ran.append(cmd)
        if cmd[:2] == ("wg", "show"):
            return (0, f"{KEY}\t1000\n") if "latest-handshakes" in cmd else (0, "")
        return 0, {("wg", "genkey"): "SECRET\n", ("wg", "pubkey"): "PUBLIC\n", ("ufw", "status"): "Status: active", ("ip", "route"): "10.70.0.0/16 dev x\n10.80.1.0/24 dev y"}.get(cmd[:2], "")
    monkeypatch.setattr(home_net, "run", run)
    for name in ("CONF", "NOTE", "RULES"):
        monkeypatch.setattr(home_net, name, str(tmp_path / name))
    monkeypatch.setattr(home_net.os, "makedirs", lambda *_a, **_k: None)
    monkeypatch.setattr(home_net.shutil, "which", lambda _x: "/usr/bin/x")
    monkeypatch.setattr("virtmenu.distro.firewalld", lambda: False)
    return tmp_path, ran


def test_computers_come_and_go(pc, capsys):
    folder, ran = pc
    for name in ("One", "Two\nPostUp = evil"):
        home_net.add({"name": name, "key": KEY, "port": 45111})
    got = home_net.told(capsys.readouterr().out)
    text = (folder / "CONF").read_text()
    assert text.count("[Peer]") == 2 and got["address"].endswith(".3") and got["here"].endswith(".1") and got["key"] == "PUBLIC"
    assert "\nPostUp = evil" not in text and (folder / "CONF").stat().st_mode & 0o777 == 0o600
    assert ("ufw", "allow", "45111/udp") in ran and [c for c in ran if c[:2] == ("systemctl", "restart")] == [("systemctl", "restart", home_net.UNIT)]      # the second one ends nobody's picture
    home_net.remove(got["address"])
    assert (folder / "CONF").read_text().count("[Peer]") == 1 and ("systemctl", "disable", "--now", home_net.UNIT) not in ran
    home_net.remove(got["address"][:-1] + "2")
    assert not list(folder.iterdir()) and ("systemctl", "disable", "--now", home_net.UNIT) in ran and ("ufw", "delete", "allow", "45111/udp") in ran


@pytest.mark.parametrize("ask", [{"key": "x\nPostUp = evil"}, {"port": 0}])
def test_what_root_does_not_take(pc, ask):
    with pytest.raises(home_net.Fault):
        home_net.add({"name": "x", "key": KEY, "port": 45111, **ask})
    assert not list(pc[0].iterdir())


def test_the_net_is_a_free_one():
    used = "default via 10.0.0.1 dev e\n10.64.0.0/10 dev a\n10.128.0.0/10 dev b\n10.192.0.0/11 dev c"
    assert not any(home_net.free_net(used).overlaps(ipaddress.ip_network(u)) for u in ("10.64.0.0/10", "10.128.0.0/10", "10.192.0.0/11"))


def test_the_file_for_windows():
    text = home_net.windows_file("S", {"address": "10.99.1.2", "here": "10.99.1.1", "port": 5, "key": "K"}, "2001:db8::1")
    assert "Endpoint = [2001:db8::1]:5\r\n" in text and "AllowedIPs = 10.99.1.1/32" in text
    assert home_net.is_name("home.example.com") and not home_net.is_name("a\nPostUp = x") and not home_net.is_name("https://a")
    assert home_net.file_name("Büro / 1") == "B-ro-1-home.conf" and len(home_net.file_name("x" * 99)) <= 32 + len(".conf")


def test_the_secret_key_never_goes_to_root(monkeypatch):
    """What root's tool reads and prints is in the log."""
    w, steps, saved = home_net_pages.HomeNetPages(), [], []
    w.cfg = {"remotes": []}
    w.save = w.rebuild_tree = w.go = lambda *_a: None
    w.home_save = lambda text, *_a: saved.append(text)
    monkeypatch.setattr(home_net, "new_keys", lambda: ("SECRET", KEY))

    def root_steps(_title, todo, done):
        steps.extend(todo)
        done('HOME {"address": "10.99.1.2", "here": "10.99.1.1", "port": 51820, "key": "K"}\nREADY\n')
    w.root_steps = root_steps
    w.home_add(types.SimpleNamespace(answers=lambda: {"name": "Tower", "host": "home.example.com", "port": 51820}))
    assert "SECRET" not in str(steps) and json.loads(steps[0][1])["key"] == KEY and "PrivateKey = SECRET" in saved[0]
    assert w.cfg["remotes"][0]["host"] == "10.99.1.2" and w.cfg["home_pcs"] == [{"name": "Tower", "address": "10.99.1.2"}]
    assert w.home_at("10.99.1.2") == ("Tower", 0)
