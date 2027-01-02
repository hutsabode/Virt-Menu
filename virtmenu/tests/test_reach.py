"""This computer's own screen over VNC: the logins, the encryption, and who gets nothing. A small viewer talks to the real server over real connections; only the
helper is missing, and its picture is written into the memory by hand."""
import io
import json
import socket
import ssl
import struct
import subprocess
import threading
import time

import pytest

from virtmenu import reach, reach_serve
from virtmenu.gpu import GpuError
from virtmenu.picture_memory import FRAMES, GUEST, MAGIC, Memory

W, H = 640, 300
WORDS = "Käse & \"Brot\" 123, much longer than eight"


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    d = tmp_path_factory.mktemp("cert")
    subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-subj", "/CN=here", "-keyout", d / "key", "-out", d / "crt"], check=True, capture_output=True)
    return (d / "crt").read_text().strip(), (d / "key").read_text().strip()        # as gpu.read() gives them


@pytest.fixture
def service(tmp_path, pair, monkeypatch):
    """start(old) gives a function that connects a new viewer."""
    path, going = tmp_path / "memory", [True]
    path.write_bytes(bytes(FRAMES + 3 * Memory.slot(W, H)))
    m = Memory(str(path))
    m.map[FRAMES:FRAMES + W * H * 4] = bytes(range(256)) * (W * H // 64)

    def beat():
        n = 0
        while going[0]:
            n += 1
            m.map[GUEST:GUEST + 36] = struct.pack("<9I", n, 7, W, H, 3, 5, 0, 1, 0)
            m.map[:8] = MAGIC
            time.sleep(0.02)
    threading.Thread(target=beat, daemon=True).start()
    monkeypatch.setattr(reach_serve.time, "sleep", lambda s, real=time.sleep: real(min(s, 0.05)))
    listeners = []

    def start(old=""):
        salt = b"0123456789abcdef"
        guard = reach_serve.Guard({"name": "holly", "salt": salt.hex(), "proof": reach.proof(WORDS, salt).hex(), "old": old}, reach_serve._context(*pair))
        listeners.append(socket.create_server(("127.0.0.1", 0)))
        threading.Thread(target=run, args=(listeners[-1], guard), daemon=True).start()
        port = listeners[-1].getsockname()[1]
        dial = lambda: socket.create_connection(("127.0.0.1", port), 5)
        dial.guard = guard
        return dial

    def run(listener, guard):
        try:
            reach_serve._wait(listener, lambda s, who: reach_serve.Stranger(reach_serve.Place((str(path), 0, None), {}), s, guard, who).run())
        except OSError:
            pass
    start.memory = m
    yield start
    going[0] = False
    for x in listeners:
        x.close()


def take(s, n):
    out = b""
    while len(out) < n:
        part = s.recv(n - len(out))
        if not part:
            raise EOFError
        out += part
    return out


def hello(s, version=b"RFB 003.008\n"):
    assert take(s, 12) == b"RFB 003.008\n"
    s.sendall(version)


def sealed(s, name="holly", password=WORDS):
    """Sign in like TigerVNC does. Returns (the encrypted connection, the answer)."""
    hello(s)
    n = take(s, 1)[0]
    assert take(s, n)[0] == 19                  # the encrypted way comes first
    s.sendall(b"\x13")
    assert take(s, 2) == b"\0\2"
    s.sendall(b"\0\2")
    assert take(s, 2) == b"\0\1"
    assert take(s, 4) == struct.pack(">I", 262)
    s.sendall(struct.pack(">I", 262))
    assert take(s, 1) == b"\1"
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode = False, ssl.CERT_NONE
    t = c.wrap_socket(s)
    a, b = name.encode(), password.encode()
    t.sendall(struct.pack(">2I", len(a), len(b)) + a + b)
    return t, struct.unpack(">I", take(t, 4))[0]


def look(s):
    """Ask for the whole picture."""
    s.sendall(b"\1")
    assert struct.unpack(">HH", take(s, 4)) == (W, H)
    take(s, 16)
    assert take(s, struct.unpack(">I", take(s, 4))[0]) == b"Main screen"
    s.sendall(struct.pack(">BxHi", 2, 1, 0) + struct.pack(">BB4H", 3, 0, 0, 0, W, H))
    out = b""
    for _ in range(struct.unpack(">2xH", take(s, 4))[0]):
        _x, _y, w, h, kind = struct.unpack(">4Hi", take(s, 12))
        assert kind == 0
        out += take(s, w * h * 4)
    return out


def test_the_right_login_gets_the_picture_encrypted(service):
    t, said = sealed(service()())
    assert said == 0 and t.version() >= "TLSv1.2"
    assert look(t) == bytes(range(256)) * (W * H // 64)


def test_the_mouse_gets_through_while_pictures_are_sent(service):
    """Reading and writing at the same time, which Python's own TLS socket does not do."""
    t, _ = sealed(service()())
    look(t)
    for i in range(50):
        t.sendall(struct.pack(">BBHH", 5, 0, i, i) + struct.pack(">BB4H", 3, 0, 0, 0, W, H))
        for _ in range(struct.unpack(">2xH", take(t, 4))[0]):
            _x, _y, w, h, _k = struct.unpack(">4Hi", take(t, 12))
            take(t, w * h * 4)
    end = time.monotonic() + 5
    while service.memory.u32(256 + 16) < 50 and time.monotonic() < end:
        time.sleep(0.01)
    assert service.memory.u32(256 + 16) >= 50


@pytest.mark.parametrize("name, password", [("holly", "wrong"), ("other", WORDS), ("", ""), ("holly", WORDS[:8]), ("holly", "x" * 256)])
def test_a_wrong_login_gets_nothing(service, name, password):
    t, said = sealed(service()(), name, password)
    assert said == 1
    assert b"wrong" in take(t, struct.unpack(">I", take(t, 4))[0])
    with pytest.raises((EOFError, OSError)):
        take(t, 1)


def test_viewers_that_cannot_check_a_certificate(service):
    """Remmina's way: encrypted without a certificate. Only when the person allows it, and then the other way is still there for those who can."""
    dial = service()
    assert list(dial.guard.contexts) == [262]
    dial.guard.contexts = {259: reach_serve._easy_context(), **dial.guard.contexts}
    s = dial()
    hello(s)
    take(s, take(s, 1)[0])
    s.sendall(b"\x13")
    take(s, 2)
    s.sendall(b"\0\2")
    assert take(s, 2) == b"\0\2" and struct.unpack(">2I", take(s, 8)) == (259, 262)
    s.sendall(struct.pack(">I", 259))
    assert take(s, 1) == b"\1"
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode, c.maximum_version = False, ssl.CERT_NONE, ssl.TLSVersion.TLSv1_2
    c.set_ciphers("ADH:@SECLEVEL=0")
    t = c.wrap_socket(s)
    a, b = b"holly", WORDS.encode()
    t.sendall(struct.pack(">2I", len(a), len(b)) + a + b)
    assert struct.unpack(">I", take(t, 4))[0] == 0 and look(t)[:4] == bytes(range(4))


def test_without_an_old_password_only_the_encrypted_way_is_offered(service):
    dial = service()
    s = dial()
    hello(s)
    assert take(s, 2) == b"\1\x13"
    s.sendall(b"\1")                            # "no password", which was not offered
    with pytest.raises((EOFError, OSError)):
        take(s, 1)
    s = dial()
    hello(s, b"RFB 003.003\n")
    assert take(s, 4) == bytes(4)
    assert b"too old" in take(s, struct.unpack(">I", take(s, 4))[0])


@pytest.mark.parametrize("version", [b"RFB 003.003\n", b"RFB 003.007\n", b"RFB 003.008\n"])
@pytest.mark.parametrize("right", [True, False])
def test_the_old_password(service, version, right):
    s = service("Abc12345")()
    hello(s, version)
    if version == b"RFB 003.003\n":
        assert take(s, 4) == struct.pack(">I", 2)
    else:
        assert take(s, 3) == b"\2\x13\2"
        s.sendall(b"\2")
    asked = take(s, 16)
    s.sendall(reach_serve.old_answer("Abc12345" if right else "Abc12346", asked))
    assert take(s, 4) == struct.pack(">I", int(not right))
    if right:
        assert len(look(s)) == W * H * 4


def test_the_old_answer_is_the_one_of_the_standard():
    """Worked out by OpenSSL, as another program that knows DES."""
    key = "".join(f"{int(f'{b:08b}'[::-1], 2):02x}" for b in b"secret\0\0")
    r = subprocess.run(["openssl", "enc", "-des-ecb", "-provider", "legacy", "-provider", "default", "-K", key, "-nopad"], input=bytes(range(16)), capture_output=True, check=False)
    if r.returncode:
        pytest.skip("this OpenSSL has no DES")
    assert reach_serve.old_answer("secret", bytes(range(16))) == r.stdout


def test_guessing_gets_slower_and_a_right_login_ends_that():
    g = reach_serve.Guard({"name": "a", "salt": "00", "proof": "00"}, None)
    for _ in range(2):
        g.note("1.2.3.4", False)
    assert g.wait_time("1.2.3.4") == 0          # everybody mistypes sometimes
    for _ in range(4):
        g.note("1.2.3.4", False)
    assert 10 < g.wait_time("1.2.3.4") <= 16 and g.wait_time("5.6.7.8") == 0
    for _ in range(40):
        g.note("1.2.3.4", False)
    assert g.wait_time("1.2.3.4") <= 60
    g.note("1.2.3.4", True)
    assert g.wait_time("1.2.3.4") == 0


def test_too_many_strangers_at_once(service):
    dial = service()
    waiting = [dial() for _ in range(reach_serve.STRANGERS)]
    for s in waiting:
        take(s, 12)
    with pytest.raises((EOFError, OSError)):
        take(dial(), 12)


@pytest.mark.parametrize("change, word", [({"name": ""}, "name"), ({"name": "a b"}, "name"), ({"password": ""}, "password"), ({"password": "a\nb"}, "password"), ({"old": "123456789"}, "8"),
                                          ({"old": "ä"}, "8"), ({"port": 80}, "port"), ({"port": "5950"}, "port")])
def test_answers_that_cannot_be_used(change, word):
    good = {"name": "holly", "password": WORDS, "port": 5950, "old": "12345678"}
    assert reach.wrong_with(good) == ""
    assert word in reach.wrong_with({**good, **change})


def test_the_setup_keeps_the_password_nowhere(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr("virtmenu.gpu.ROOT", str(tmp_path))
    for d in ("etc/virtmenu", "etc/systemd/system"):
        (tmp_path / d).mkdir(parents=True)

    def run(*cmd, **_):
        ran.append(cmd)
        if cmd[0] == "openssl":
            for flag in ("-keyout", "-out"):
                open(cmd[cmd.index(flag) + 1], "w", encoding="ascii").write("pem")
        return 0, ""
    monkeypatch.setattr(reach, "run", run)
    monkeypatch.setattr(reach, "open_port", lambda *a: ran.append(a))
    monkeypatch.setattr(reach, "answers", lambda _p: True)
    monkeypatch.setattr(reach, "print", lambda *_: None, raising=False)
    reach.command(["on"], io.StringIO(json.dumps({"name": "holly", "password": WORDS, "port": 6001})))
    assert reach.settings() == {"name": "holly", "vnc": True, "port": 6001, "old": False, "easy": True, "near": True}
    kept = b"".join(p.read_bytes() for p in tmp_path.rglob("*") if p.is_file())
    assert b"longer than eight" not in kept and "longer than eight" not in repr(ran)
    assert (tmp_path / "etc/virtmenu/reach-secret.json").stat().st_mode & 0o777 == 0o600
    reach.command(["on"], io.StringIO(json.dumps({"name": "holly", "password": WORDS})))
    assert (False, 6001) in ran and (True, reach.PORT) in ran       # the firewall follows another port
    reach.command(["off"], None)
    assert reach.settings()["near"] is False        # another computer must not turn it on again by itself
    reach.command(["remove"], None)
    assert {p.name for p in tmp_path.rglob("*reach*") if p.is_file()} == {"reach.crt", "reach.key"}         # viewers remember the certificate
    with pytest.raises(GpuError):
        reach.command(["on"], io.StringIO("[]"))


def test_letters_follow_the_layout(monkeypatch):
    monkeypatch.setattr(reach_serve, "read", lambda p: 'XKBLAYOUT="de"\nXKBVARIANT=""' if p == "/etc/default/keyboard" else "")
    german = reach_serve.letters()
    if not german:
        pytest.skip("no libxkbcommon or no layouts here")
    assert (german[ord("z")], german[ord("Z")], german[ord("y")]) == (21, 21, 44)       # Z is where others have Y
    monkeypatch.setattr(reach_serve, "read", lambda p: 'XKBLAYOUT="nonsense"' if p == "/etc/default/keyboard" else "")
    assert reach_serve.letters()[ord("z")] == 44


def test_a_picture_that_is_gone_for_an_instant(service, monkeypatch):
    """Right after the login, the helper may just be starting over. The viewer was thrown out then."""
    real, left = reach_serve.card_vnc.Source.picture, [3]

    def picture(self):
        """There for the first look, gone for the second one."""
        left[0] -= 1
        return None if left[0] == 1 else real(self)
    monkeypatch.setattr(reach_serve.card_vnc.Source, "picture", picture)
    t, said = sealed(service()())
    assert said == 0 and len(look(t)) == W * H * 4 and left[0] < 1


@pytest.mark.parametrize("on", [True, False])
def test_a_viewer_does_not_cost_the_desktop_when_a_vm_takes_a_card(tmp_path, monkeypatch, on):
    """The helper has every card open while somebody looks. That is no reason to close the desktop, and it must not open the card again during the hand-over."""
    from test_gpu import UUID, Kernel, intel, nvidia

    from virtmenu import gpu
    NV, kern = "0000:01:00.0", Kernel(tmp_path)
    up, order = {gpu.REACH} if on else set(), []

    def run(*c):
        if c[:2] == ("systemctl", "stop"):
            up.discard(c[2])
        if c[:2] == ("systemctl", "start"):
            up.add(c[-1])
        if c[:2] == ("systemctl", "is-active") and c[2] == gpu.REACH:
            return 0, "active" if gpu.REACH in up else "inactive"
        if c[0] == "systemctl":
            order.append(c[1:])
        return kern.run(*c)
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(gpu, "run", run)
    monkeypatch.setattr(gpu, "sysfs", kern.sysfs)
    monkeypatch.setattr(gpu.time, "sleep", lambda s: None)
    monkeypatch.setattr(gpu, "holders", lambda nodes: {77: "virtmenu-helper"} if gpu.REACH in up else {})
    intel(kern)
    nvidia(kern)
    seen = []
    old = gpu.bind_vfio
    monkeypatch.setattr(gpu, "bind_vfio", lambda a: (seen.append(gpu.REACH in up), old(a)))
    gpu.detach(dict(uuid=UUID, vm="w", devices=[NV]))
    assert gpu.current_driver(NV) == "vfio-pci" and not any(seen)
    assert not any("display-manager.service" in c and "stop" in c for c in order)
    assert (gpu.REACH in up) is on                  # back at once, because another card still shows the desktop


def test_the_name_of_the_service_is_the_same_in_both_files():
    from virtmenu import gpu
    assert gpu.REACH == reach.SERVICE


@pytest.fixture
def pc(monkeypatch, tmp_path):
    """The setup on a computer that is only a folder. Gives the commands that ran."""
    ran = []
    monkeypatch.setattr("virtmenu.gpu.ROOT", str(tmp_path))
    for d in ("etc/virtmenu", "etc/systemd/system"):
        (tmp_path / d).mkdir(parents=True)

    def run(*cmd, **_):
        ran.append(cmd)
        if cmd[0] == "openssl":
            for flag in ("-keyout", "-out"):
                open(cmd[cmd.index(flag) + 1], "w", encoding="ascii").write("pem")
        return 0, "active"
    monkeypatch.setattr(reach, "run", run)
    monkeypatch.setattr(reach, "open_port", lambda *a: ran.append(("port", *a)))
    monkeypatch.setattr(reach, "answers", lambda _p: True)
    monkeypatch.setattr(reach, "door_open", lambda: True)
    monkeypatch.setattr(reach, "print", lambda *_: None, raising=False)
    return ran


def login(name="holly"):
    return io.StringIO(json.dumps({"name": name, "password": WORDS}))


def test_the_door_for_connect_needs_no_login_and_opens_no_port(pc):
    reach.command(["near"], None)
    assert reach.settings() == {"near": True} and ("systemctl", "restart", reach.SERVICE) in pc
    assert not [c for c in pc if c[0] == "port"] and not reach.read(reach.SECRET)


def test_each_door_is_turned_off_by_itself(pc):
    reach.command(["on"], login())
    assert reach.settings()["near"] is True
    reach.command(["login-off"], None)
    assert reach.settings()["near"] is True and not reach.settings()["vnc"] and not reach.read(reach.SECRET) and ("port", False, reach.PORT) in pc
    reach.command(["near-off"], None)
    assert ("systemctl", "disable", "--now", reach.SERVICE) in pc


def test_another_computer_does_not_undo_a_no(pc):
    """It may turn on what nobody has decided about. After a no, only somebody with an administrator's password may."""
    reach.command(["near-ask"], None)
    reach.command(["near-off"], None)
    with pytest.raises(GpuError, match="TURNED-OFF"):
        reach.command(["near-ask"], None)
    reach.command(["on"], login())              # a login for other viewers says nothing about Connect
    assert reach.settings()["near"] is False
    reach.command(["near"], None)
    assert reach.settings()["near"] is True


def test_a_computer_set_up_by_an_earlier_version_keeps_both_doors(pc):
    reach.write(reach.SETTINGS, json.dumps({"name": "holly", "vnc": True, "port": 5950, "old": False}))
    assert reach.settings()["near"] is True


def test_a_reinstall_brings_everything_back(pc):
    """The person has removed the package and installs it anew. The login that they know has to work again without typing it in here."""
    reach.command(["on"], login())
    before = reach.settings(), reach.read(reach.SECRET)
    pc.clear()
    reach.command(["suspend"], None)
    assert ("port", False, reach.PORT) in pc and not reach.read(reach.UNIT) and (reach.settings(), reach.read(reach.SECRET)) == before
    pc.clear()
    reach.command(["resume"], None)
    assert ("port", True, reach.PORT) in pc and reach.read(reach.UNIT) and (reach.settings(), reach.read(reach.SECRET)) == before


@pytest.mark.parametrize("was", [{}, {"near": False}, {"vnc": True, "near": False}])       # the last one: its login is gone
def test_an_update_turns_nothing_on_that_was_off(pc, was):
    reach.write(reach.SETTINGS, json.dumps(was))
    reach.command(["resume"], None)
    assert not reach.read(reach.UNIT)


def test_nobody_is_thrown_out_when_it_is_on_already(pc):
    reach.command(["near"], None)
    pc.clear()
    reach.command(["near-ask"], None)
    assert ("systemctl", "restart", reach.SERVICE) not in pc
    reach.command(["near", "fresh"], None)      # but new files need it
    assert ("systemctl", "restart", reach.SERVICE) in pc


@pytest.mark.parametrize("before, runs", [({}, True), ({"near": False}, False)])
def test_sharing_the_vms_shows_the_screen_too_unless_somebody_said_no(pc, monkeypatch, before, runs):
    from virtmenu import ssh_server
    monkeypatch.setattr(ssh_server, "turn_on", lambda: None)
    monkeypatch.setattr(ssh_server, "pairing_port", lambda _on: None)
    monkeypatch.setattr(ssh_server.ssh_there, "do", lambda _ask: {})
    monkeypatch.setattr(ssh_server.ssh_there, "drop_account", lambda: None)
    if before:
        reach.write(reach.SETTINGS, json.dumps(before))
    ssh_server.share_vms(True, "key")
    assert bool(reach.settings().get("near")) is runs
    ssh_server.share_vms(False)
    assert reach.settings().get("near") is (None if runs else False)        # the end of sharing is no decision about the next time


def test_the_piece_for_other_computers_has_all_that_it_needs(tmp_path, monkeypatch):
    """Unpacked in an empty folder and with nothing but Python's own library, as on a computer without virtual-virtman."""
    import base64
    import sys

    from virtmenu import reach_kit
    helper = tmp_path / "helper"
    helper.write_bytes(b"helper")
    monkeypatch.setattr(reach_kit, "HELPERS", (str(helper),))
    for path, (mode, data) in reach_kit.part("libvirt")["files"].items():
        to = tmp_path / "there" / path.removeprefix(reach_kit.FOLDER + "/")
        to.parent.mkdir(parents=True, exist_ok=True)
        to.write_bytes(base64.b64decode(data))
        to.chmod(mode)
    r = subprocess.run([sys.executable, "-I", "-S", "-c", "import sys; sys.path.insert(0, sys.argv[1]); from virtmenu import reach, reach_serve; "
                        "print(*sorted(m[9:] or '__init__' for m in sys.modules if m.split('.')[0] == 'virtmenu'))", tmp_path / "there"], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == sorted(reach_kit.MODULES)        # nothing is missing, and nothing is sent for nothing
    assert (tmp_path / "there/virtmenu-screen").stat().st_mode & 0o111
    assert reach.KIT == reach_kit.FOLDER        # it stands in two files, because reach.py goes without the other
    compile(reach_kit.START, "start", "exec")


def test_looking_wakes_a_screen_that_went_black(service, monkeypatch):
    """A desktop that nobody touched for minutes shows black. The mouse moves by one point and back for each viewer."""
    sent = []
    monkeypatch.setattr(Memory, "send", lambda _self, *what: sent.append(what))
    t, _said = sealed(service()())
    look(t)
    assert [s for s in sent if s[0] == reach_serve.card_vnc.MOVE_BY] == [(reach_serve.card_vnc.MOVE_BY, 1), (reach_serve.card_vnc.MOVE_BY, -1)]
