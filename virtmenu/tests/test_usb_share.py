"""The language of usbshare: the encrypted greeting, the password, the names, and the connection between the kernel and the encryption.

The real usbshare 1.0.27 was tried in both directions between two emulated computers, see the notes of the change."""
import hashlib
import os
import socket
import threading
import time

import pytest

pytest.importorskip("libvirt")
from virtmenu import gpu, usb, usb_door, usb_ip, usb_share  # noqa: E402

ABOUT = dict(bus=2, dev=3, speed=5, vendor="0781", product="5583", release=0x0100, **{"class": (0, 0, 0)}, config=1, configs=1, parts=[(8, 6, 80)])


@pytest.fixture
def there(tmp_path, monkeypatch):
    """A service that shares the device 1-3 at a free port, with the password "secret"."""
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(usb_ip, "facts", lambda port: ABOUT)
    s = usb_door.Service()
    s.shared, s.password, s.context = [dict(port="1-3", vendor="0781", product="5583")], "secret", usb_share.server()
    monkeypatch.setattr(s, "offered", lambda: ["1-3"])
    monkeypatch.setattr(s, "rows", lambda: [dict(usb.table([dict(vendor="0781", product="5583", name="SanDisk Ultra", port="1-3", serial="S1", bus=1, dev=5, kinds=[], online=False, drives=None)],
                                                           usb.HERE, {usb.HERE: dict(name="", on=True, now=[], then=[], disks=set())})[0])])
    door = socket.create_server(("127.0.0.1", 0))
    threading.Thread(target=s.strangers, args=(door,), daemon=True).start()
    s.at = usb_door.Way(dict(kind="usbip", host="127.0.0.1", port=door.getsockname()[1], title="tower"), os.getuid())
    yield s
    door.close()


def test_a_wrong_password_is_refused_and_the_right_one_shows_names(there):
    with pytest.raises(usb_door.Said) as e:
        there.at.open()
    assert e.value.kind == "password" and "asks for a password" in str(e.value)
    name = f"127.0.0.1:{there.at.port}"
    usb_door.Way.known[name] = dict(password="secret")
    with there.at.talking() as t:
        d, = usb_ip.devices(t.s)
    with there.at.talking() as t:
        more = usb_share.names(t.s)
    r = usb_door.foreign(d, more[d["port"]])
    assert (r["name"], r["serial"], r.get("lent")) == ("SanDisk Ultra", "S1", None)
    assert len(usb_door.Way.known[name]["fingerprint"]) == 64
    assert "secret" in gpu.read(usb_door.KEPT) and "secret" not in str(there.list())


def test_with_a_password_nobody_gets_in_without_encryption(there):
    with socket.create_connection(("127.0.0.1", there.at.port)) as s, pytest.raises((usb_ip.IpError, OSError)):
        s.settimeout(5)
        usb_ip.devices(s)


def test_one_that_does_not_encrypt_is_found_out_and_one_that_did_is_not_believed(there, monkeypatch):
    there.password = ""
    monkeypatch.setattr(usb_share, "enter", lambda s, p: (_ for _ in ()).throw(usb_share.Plain("no")))
    with there.at.talking() as t:
        assert t.p is None and usb_ip.devices(t.s)[0]["vendor"] == "0781"
    usb_door.Way.known[f"127.0.0.1:{there.at.port}"] = dict(fingerprint="0" * 64)
    with pytest.raises(usb_door.Said, match="no longer encrypts"):
        there.at.open()


def test_much_data_goes_both_ways_at_once(there):
    """Like a drive that is written to and read at the same time. If one side waited for the other, this would stand still."""
    a, b = socket.create_connection(("127.0.0.1", there.at.port)), socket.socketpair()
    a.close()
    context, left = usb_share.server(), []
    t = threading.Thread(target=lambda: left.append(usb_share.admit(b[1], context, "")))
    t.start()
    # tune() is for TCP only, and enter() does not need it
    ours, _who = usb_share.enter(b[0], "")
    t.join(5)
    x, y = usb_share.Carrier(ours), usb_share.Carrier(left[0])
    data, sums = os.urandom(20 << 20), {}

    def write(s):
        s.sendall(data)

    def read(s, name):
        h, n = hashlib.sha256(), 0
        while n < len(data):
            d = s.recv(1 << 18)
            h.update(d)
            n += len(d)
        sums[name] = h.digest()
    threads = [threading.Thread(target=f, args=v, daemon=True) for f, v in ((write, (x.end,)), (write, (y.end,)), (read, (x.end, "x")), (read, (y.end, "y")))]
    begin = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(40)
    assert sums == dict.fromkeys("xy", hashlib.sha256(data).digest()), time.monotonic() - begin
    x.end.close()                               # one side ends, and the other hears of it
    y.end.settimeout(5)
    assert y.end.recv(1) == b"" and y.poll() is None or y.over.wait(5)


def test_what_usbshare_knows_here_is_used(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc/usbshare.conf").write_text("# usbshare\n[general]\nname = desk\npassword = own\n\n[computer 192.168.1.9:3240]\nhost = 192.168.1.9\nport = 3240\nname = Tower\npassword = p=%1\n")
    assert usb_share.saved() == [dict(host="192.168.1.9", port=3240, title="Tower", password="p=%1", computer=True)]


def test_a_call_is_answered():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("127.0.0.1", 0))
    threading.Thread(target=usb_share.respond, args=(s, lambda: dict(name="desk")), daemon=True).start()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as c:
        c.settimeout(5)
        c.sendto(usb_share.CALL, s.getsockname())
        assert c.recv(100) == b'{"name": "desk"}'
    assert usb_share.our_own("127.0.0.1") and not usb_share.our_own("192.0.2.1")
