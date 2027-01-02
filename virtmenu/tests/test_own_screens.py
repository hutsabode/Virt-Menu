"""The screens of real computers over VNC, see virtmenu/own_screens.py."""
import hashlib
import os
import socket
import ssl
import struct
import subprocess
import threading
import time

import pytest

from virtmenu import gpu, own_screen_pages, own_screens


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    d = tmp_path_factory.mktemp("cert")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-keyout", d / "key", "-out", d / "crt", "-subj", "/CN=tower"], check=True, capture_output=True)
    return d / "crt", d / "key", hashlib.sha256(ssl.PEM_cert_to_DER_cert((d / "crt").read_text())).hexdigest()


@pytest.fixture
def server(certificate):
    """A VNC server with the login of the complete installer. After the login it sends everything back. Returns (port, [the logins it got])."""
    crt, key, _proof = certificate
    how = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    how.load_cert_chain(crt, key)
    door, logins = socket.create_server(("127.0.0.1", 0)), []

    def serve(s):
        try:
            s.sendall(b"RFB 003.008\n")
            own_screens.get(s, 12)
            s.sendall(b"\1\x13")
            own_screens.get(s, 1)
            s.sendall(b"\0\2")
            own_screens.get(s, 2)
            s.sendall(b"\0\1" + struct.pack(">I", 262))
            own_screens.get(s, 4)
            s.sendall(b"\1")
            t = how.wrap_socket(s, server_side=True)
            a, b = struct.unpack(">II", own_screens.get(t, 8))
            logins.append((own_screens.get(t, a).decode(), own_screens.get(t, b).decode()))
            if logins[-1][1] != "right":
                words = b"The login was right, but there is nothing to show" if logins[-1][1] == "asleep" else b"Wrong password"
                t.sendall(struct.pack(">II", 1, len(words)) + words)
                return
            t.sendall(b"\0\0\0\0")
            while some := t.recv(65536):
                t.sendall(some)
        except (OSError, own_screens.Fault, ssl.SSLError):
            pass
        finally:
            s.close()

    def accept():
        while True:
            try:
                threading.Thread(target=serve, args=(door.accept()[0],), daemon=True).start()
            except OSError:
                return
    threading.Thread(target=accept, daemon=True).start()
    yield door.getsockname()[1], logins
    door.close()


def display(door):
    """What GTK's VNC display does: a login without a password."""
    s = socket.socket(fileno=door.take())
    s.settimeout(10)
    assert own_screens.get(s, 12) == b"RFB 003.008\n"
    s.sendall(b"RFB 003.008\n")
    assert own_screens.get(s, 2) == b"\1\1"
    s.sendall(b"\1")
    assert own_screens.get(s, 4) == b"\0" * 4
    return s


def test_the_picture_comes_through_after_the_login(server, certificate):
    port, logins = server
    known = []
    assert own_screens.has_login("127.0.0.1", port)
    door = own_screens.with_login("127.0.0.1", port, "ann", "right", "", known.append)
    s = display(door)
    data = os.urandom(3_000_000)                # more than either side holds at once, in both directions at the same time
    threading.Thread(target=s.sendall, args=(data,), daemon=True).start()
    assert own_screens.get(s, len(data)) == data
    s.close()
    assert door.why() == "" and logins == [("ann", "right")] and known == [certificate[2]]


def test_a_wrong_password_is_told(server):
    door = own_screens.with_login("127.0.0.1", server[0], "ann", "wrong")
    assert "The VNC server says no. Wrong" in door.why() and door.refused
    s = socket.socket(fileno=door.take())
    assert s.recv(1) == b""


def test_a_no_for_another_reason_does_not_ask_for_a_password(server):
    door = own_screens.with_login("127.0.0.1", server[0], "ann", "asleep")
    assert "The login was right, but there is nothing to show" in door.why() and not door.refused


def test_a_changed_certificate_gets_no_password(server):
    door = own_screens.with_login("127.0.0.1", server[0], "ann", "right", "0" * 64)
    assert "another certificate" in door.why() and not server[1]


def test_what_is_no_vnc_server_is_told():
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
        threading.Thread(target=lambda: s.accept()[0].sendall(b"SSH-2.0-OpenSSH_10\n"), daemon=True).start()
        with pytest.raises(own_screens.Fault, match="no VNC server"):
            own_screens.has_login("127.0.0.1", port)
    with pytest.raises(own_screens.Fault, match="nothing answers"):
        own_screens.has_login("127.0.0.1", port)


def test_a_server_that_refuses_for_a_while_says_so():
    with socket.create_server(("127.0.0.1", 0)) as s:
        def refuse():
            c = s.accept()[0]
            c.sendall(b"RFB 003.003\n" + struct.pack(">II", 0, 26) + b"Too many security failures")
            c.recv(100)
        threading.Thread(target=refuse, daemon=True).start()
        with pytest.raises(own_screens.Fault, match="Too many security failures"):
            own_screens.has_login("127.0.0.1", s.getsockname()[1])


def fake_ssh(tmp_path, monkeypatch, script):
    (tmp_path / "ssh").write_text(f"#!/bin/sh\n{script}\n")
    (tmp_path / "ssh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")


@pytest.mark.parametrize("script,words", [("echo FileNotFoundError: x >&2; exit 1", "not shared, and"), ("echo Permission denied >&2; exit 255", "refused this computer's key"), ("exit 0", "")])
def test_why_a_connected_computer_shows_no_screen(tmp_path, monkeypatch, script, words):
    fake_ssh(tmp_path, monkeypatch, script)
    door = own_screens.to_connected("qemu+ssh://virtmenu@tower/system")
    why = door.why()
    assert words in why and bool(words) == bool(why)


@pytest.mark.parametrize("account,show,repair,words", [
    ("virtmenu", """echo '{"near": null, "running": false}'""", "ask", "not shared yet"),
    ("virtmenu", """echo '{"near": false}'""", "admin", "Somebody turned"),
    ("virtmenu", """echo '{"near": true}'""", "ask", "does not run there now"),
    ("virtmenu", "echo NO-TOOL >&2; exit 1", "admin", "need not be installed"),
    ("root", "echo NO-TOOL >&2; exit 1", "ask", "need not be installed"),
    ("virtmenu", "echo broken >&2; exit 1", "admin", "does not say why: broken")])
def test_a_missing_screen_says_what_to_do(tmp_path, monkeypatch, account, show, repair, words):
    """The first login finds no socket, the second one looks why."""
    fake_ssh(tmp_path, monkeypatch, f'case "$*" in *python3*) echo FileNotFoundError >&2; exit 1;; *"tool why"*) echo it stopped;; *) {show};; esac')
    door = own_screens.to_connected(f"qemu+ssh://{account}@tower/system")
    assert words in door.why() and door.repair == repair
    assert ("it stopped" in door.why()) == (words == "does not run there now")


@pytest.mark.parametrize("script,repair,words", [
    ("exit 0", None, ""),
    ("echo 'virtmenu: TURNED-OFF' >&2; exit 1", "admin", "Somebody turned"),
    ("echo 'sudo: a password is required' >&2; exit 1", "admin", "needs an administrator"),
    ("echo NO-TOOL >&2; exit 1", "admin", "needs an administrator"),
    ("echo 'virtmenu: No graphics card' >&2; exit 1", "ask", "says: No graphics card")])
def test_turning_a_screen_on_from_here(tmp_path, monkeypatch, script, repair, words):
    fake_ssh(tmp_path, monkeypatch, f'case "$*" in *"tool why"*) exit 1;; esac; {script}')
    if repair is None:
        own_screens.turn_on("qemu+ssh://virtmenu@tower/system")
        return
    with pytest.raises(own_screens.Fault) as e:
        own_screens.turn_on("qemu+ssh://virtmenu@tower/system")
    assert words in str(e.value) and e.value.repair == repair


def test_the_relay_hears_why_there_is_no_picture(tmp_path):
    path = str(tmp_path / "vnc")
    s = socket.socket(socket.AF_UNIX)
    s.bind(path)
    s.listen()
    p = subprocess.Popen(["python3", "-c", own_screens.RELAY.replace(own_screens.SOCKET, path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    c, _ = s.accept()
    c.sendall(b"RFB 003.008\n")
    p.stdin.write(b"RFB 003.008\n")
    p.stdin.flush()
    assert own_screens.get(c, 12) == b"RFB 003.008\n"
    c.sendall(b"\0" + struct.pack(">I", 6) + b"asleep")
    assert p.wait(5) == 1 and b"NO-PICTURE asleep" in p.stderr.read()


def test_the_relay_joins_the_two(tmp_path):
    path = str(tmp_path / "vnc")
    s = socket.socket(socket.AF_UNIX)
    s.bind(path)
    s.listen()
    p = subprocess.Popen(["python3", "-c", own_screens.RELAY.replace(own_screens.SOCKET, path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    c, _ = s.accept()
    c.sendall(b"RFB 003.008\n")
    assert p.stdout.read(12) == b"RFB 003.008\n"
    p.stdin.write(b"RFB 003.008\n")
    p.stdin.flush()
    assert own_screens.get(c, 12) == b"RFB 003.008\n"
    c.sendall(b"\1\1and more")
    assert p.stdout.read(10) == b"\1\1and more"
    p.stdin.write(b"hello")
    p.stdin.flush()
    assert c.recv(5) == b"hello"
    p.stdin.close()
    assert p.wait(5) == 0


def test_which_connections_stand_among_the_vms():
    assert own_screen_pages.in_list({"type": "vnc"}) and not own_screen_pages.in_list({"type": "rdp"})
    assert not own_screen_pages.in_list({"type": "vnc", "in_list": False}) and own_screen_pages.in_list({"type": "rdp", "in_list": True})


def test_a_kept_password_belongs_to_one_address():
    r = {"type": "vnc", "host": "tower", "port": 5950, "user": "ann"}
    key = own_screen_pages.OwnScreenPages.own_key
    assert len({key(r), key({**r, "host": "attic"}), key({**r, "port": 5900}), key({**r, "user": "bob"})}) == 4


def test_a_closed_folder_in_the_path_does_not_stop_the_window(monkeypatch):
    """Asking for the firewall at the start raised PermissionError then."""
    def closed(*_a, **_how):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(subprocess, "run", closed)
    assert gpu.run("firewall-cmd", "--state") == (126, "firewall-cmd could not be started: Permission denied")


def test_connect_again_asks_after_a_refused_login_and_only_then(monkeypatch):
    """The same wrong password again would only lock this computer out. After any other end, nobody is asked."""
    from virtmenu import own_screen_pages
    tried, asked, kept = [], [("ann", "right")], []

    class App(own_screen_pages.OwnScreenPages):
        save = staticmethod(lambda: None)
        bg = staticmethod(lambda work, done, *_a, **_k: done(work()))

    def with_login(host, port, user, password, *_more):
        tried.append((user, password))
        door = own_screens.Door()
        door.refused = password == "wrong"
        return door
    monkeypatch.setattr(own_screen_pages.own_screens, "with_login", with_login)
    monkeypatch.setattr(own_screen_pages.displays, "ask_password", lambda *_a: asked.pop(0))
    monkeypatch.setattr(own_screen_pages.keep_secret, "keep", lambda key, _name, password: kept.append((key, password)))
    r = {"type": "vnc", "host": "box", "port": 5950, "user": "bob", "name": "", "remember": True}
    door = App.own_login(App.__new__(App), r, "box", "bob", "wrong", None)
    door()
    asked.insert(0, None)                       # Cancel: nothing is sent, and the next time asks again
    assert "nothing was sent" in door().why() and tried == [("bob", "wrong")]
    door()
    door()
    assert tried == [("bob", "wrong"), ("ann", "right"), ("ann", "right")] and not asked
    assert r["user"] == "ann" and kept == [("remote:vnc:ann@box:5950", "right")]


# ---------------------------------------------------------------- pictures beside SSH

def run_plain(monkeypatch, tmp_path, blocked=False):
    """The relay as it runs on the other computer, only without SSH, and a server there that greets and then echoes. Returns (what the display got, whether told() was called)."""
    path = str(tmp_path / "vnc")
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    server.listen()

    def serve():
        c, _who = server.accept()
        c.sendall(b"RFB 003.008\n")
        c.recv(12, socket.MSG_WAITALL)
        c.sendall(b"\1\1")
        c.sendall(c.recv(5, socket.MSG_WAITALL) * 400000)       # more than any buffer takes, so a slow display matters
        c.close()
    threading.Thread(target=serve, daemon=True).start()
    program = own_screens.PLAIN.replace(own_screens.SOCKET, path)
    monkeypatch.setattr(own_screens, "PLAIN", program)
    env = {"SSH_CONNECTION": "127.0.0.1 1 127.0.0.1 22"}
    monkeypatch.setattr(own_screens.connect, "login", lambda *_how, **_more: (["env"], env))
    popen = own_screens.subprocess.Popen
    monkeypatch.setattr(own_screens.subprocess, "Popen", lambda cmd, **how: popen(["python3", "-c", program], **how))
    if blocked:
        monkeypatch.setattr(own_screens, "PLAIN_WAIT", 0.2)

        def no(*_how):
            raise TimeoutError("a firewall")
        monkeypatch.setattr(own_screens.socket, "create_connection", no)
    told = []
    door = own_screens.to_connected("qemu+ssh://virtmenu@tower/system", True, lambda: told.append(1))
    ours = socket.socket(fileno=door.take())
    ours.settimeout(15)
    got = ours.recv(12, socket.MSG_WAITALL)
    ours.sendall(b"RFB 003.008\n")
    got += ours.recv(2, socket.MSG_WAITALL)
    ours.sendall(b"hello")
    time.sleep(0.3)
    early = bool(told)                          # while the screen is still open
    while some := ours.recv(1 << 16):
        got += some
    ours.close()
    return got, early, door.why()


@pytest.mark.parametrize("blocked", [False, True])
def test_pictures_beside_ssh_or_through_it_when_a_firewall_is_in_the_way(monkeypatch, tmp_path, blocked):
    got, told, why = run_plain(monkeypatch, tmp_path, blocked)
    assert got == b"RFB 003.008\n\1\1" + b"hello" * 400000 and told == blocked and why == ""


def test_nobody_gets_the_pictures_without_the_word(tmp_path):
    """Somebody on the network who is quicker than virtual-virtman gets nothing, and virtual-virtman still gets in."""
    path = str(tmp_path / "vnc")
    server = socket.socket(socket.AF_UNIX)
    server.bind(path)
    server.listen()
    p = subprocess.Popen(["python3", "-c", own_screens.PLAIN.replace(own_screens.SOCKET, path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         env={**os.environ, "SSH_CONNECTION": "127.0.0.1 1 127.0.0.1 22"})
    try:
        host, port, word = p.stdout.readline().split()
        with socket.create_connection((host.decode(), int(port)), 5) as s:
            s.sendall(b"x" * len(word))
            assert s.recv(1) == b""
        with socket.create_connection((host.decode(), int(port)), 5) as s:
            s.sendall(word)
            assert p.stdout.read(1) == b"+"
    finally:
        p.kill()
        p.communicate()
