"""Connecting with a code in place of a login, see virtmenu/pairing.py."""
import json
import os
import socket
import threading
import time

import pytest

from virtmenu import connect, pairing, show_code

KEY = "ssh-ed25519 " + "A" * 68 + " virtmenu ann@tower"
HOST_KEY = "ssh-ed25519 " + "B" * 68


@pytest.fixture
def there(monkeypatch):
    """A prepared computer, here on this one: (what it lets in, the requests on its screen)."""
    allowed, shown = [], []
    monkeypatch.setattr(pairing, "ready", lambda: "")
    monkeypatch.setattr(pairing, "let_in", allowed.append)
    monkeypatch.setattr(pairing.ssh_there, "host_keys", lambda: [HOST_KEY])
    listener = pairing.Listener(shown.append, "127.0.0.1", 0)
    monkeypatch.setattr(pairing, "PORT", listener.sock.getsockname()[1])
    yield allowed, shown, listener
    listener.close()


def ended(request):
    for _ in range(200):
        if request.state not in ("shown", "checking"):
            return request.state
        time.sleep(0.01)
    return request.state


def test_the_right_code_lets_the_key_in(there):
    allowed, shown, _l = there
    assert pairing.prepared("127.0.0.1") and not shown          # only looking opens no window
    a = pairing.Asker("127.0.0.1", KEY)
    a.prove(pairing.spaced(shown[0].code))                      # as it stands on the screen, with its gap
    assert allowed == [KEY] and a.keys == [HOST_KEY] and ended(shown[0]) == "done"


@pytest.mark.parametrize("change", [lambda c: f"{(int(c) + 1) % 10 ** 8:08}", lambda c: c[:-1], lambda c: "", lambda c: f"{int(c) ^ (1 << 26 if int(c) ^ 1 << 26 < 10 ** 8 else 1):08}"])
def test_a_wrong_code_ends_it_and_is_never_good_again(there, change):
    allowed, shown, _l = there
    a = pairing.Asker("127.0.0.1", KEY)
    right = shown[0].code
    with pytest.raises(pairing.Wrong):
        a.prove(change(right))
    assert ended(shown[0]) in ("wrong", "gone") and not allowed
    with pytest.raises(OSError):
        a.prove(right)
    b = pairing.Asker("127.0.0.1", KEY)
    assert shown[1].code != right and not allowed
    b.close()


@pytest.mark.parametrize("kind", [pairing.Refused, ImportError])
def test_a_fault_on_the_other_side_is_told(there, monkeypatch, kind):
    _allowed, shown, _l = there

    def broken(_key):
        raise kind("Its disk is full")
    monkeypatch.setattr(pairing, "let_in", broken)
    a = pairing.Asker("127.0.0.1", KEY)
    with pytest.raises(pairing.Refused, match="disk is full"):
        a.prove(shown[0].code)
    assert ended(shown[0]) == "failed" and "disk is full" in shown[0].words()


def test_somebody_in_between_who_changes_a_key_is_found_out(there):
    """He passes everything on, but puts his own key in place of the asker's. The code is right on both sides, and still no note fits."""
    allowed, shown, _l = there
    middle = socket.create_server(("127.0.0.1", 0))
    real = pairing.PORT

    def pass_on():
        one, _ = middle.accept()
        two = socket.create_connection(("127.0.0.1", real))
        first = one.recv(9999)
        two.sendall(first.replace(b"A" * 68, b"C" * 68))

        def pump(a, b):
            try:
                while some := a.recv(9999):
                    b.sendall(some)
            except OSError:
                pass
            for s in (a, b):
                s.close()
        threading.Thread(target=pump, args=(two, one), daemon=True).start()
        pump(one, two)
    threading.Thread(target=pass_on, daemon=True).start()
    pairing.PORT = middle.getsockname()[1]
    a = pairing.Asker("127.0.0.1", KEY)
    with pytest.raises((pairing.Wrong, OSError)):
        a.prove(shown[0].code)
    assert not allowed
    middle.close()


def test_a_note_sent_back_to_its_writer_does_not_fit():
    """Somebody without the code could answer each note with the same one."""
    a, b = socket.socketpair()
    line = pairing.Line(b)

    def mirror():
        try:
            while True:
                line.put(**line.get())
        except OSError:
            pass
    threading.Thread(target=mirror, daemon=True).start()
    with pytest.raises(pairing.Wrong):
        pairing.compare(pairing.Line(a), b"x" * 32, "12345678", True)
    b.close()


def test_the_code_is_not_on_the_network_before_the_end():
    """What the asker sends before the other side has proved a bit says nothing about that bit: the note alone looks the same for both."""
    a, b = socket.socketpair()
    out = []

    def ask():
        try:
            pairing.compare(pairing.Line(a), b"x" * 32, "12345678", True)
        except pairing.Wrong:
            out.append("wrong")
    t = threading.Thread(target=ask)
    t.start()
    line = pairing.Line(b)
    note = line.get()
    assert set(note) == {"note"} and len(note["note"]) == 64
    line.put(note="0" * 64)                     # a stranger's guess
    assert set(line.get()) == {"open"}
    line.put(open="00" * 32)
    assert line.get() == {"wrong": True}        # and it ends with the first one that does not fit, after one bit
    t.join(5)
    assert out == ["wrong"]


def test_one_at_a_time_and_a_refused_one_has_to_wait(there):
    _allowed, shown, listener = there
    a = pairing.Asker("127.0.0.1", KEY)
    with pytest.raises(pairing.Refused, match="another computer"):
        pairing.Asker("127.0.0.1", KEY)
    assert len(shown) == 1
    shown[0].refuse()
    with pytest.raises(OSError):
        a.prove(shown[0].code)
    while listener.now:
        time.sleep(0.01)
    with pytest.raises(pairing.Refused, match="refused"):
        pairing.Asker("127.0.0.1", KEY)


def test_a_new_code_comes_right_after_a_wrong_one(there):
    """The next question can arrive before the other side has seen the end of the last one."""
    _allowed, shown, _l = there
    a = pairing.Asker("127.0.0.1", KEY)
    threading.Timer(0.3, a.close).start()
    with pytest.raises(connect.Trouble) as e:
        connect.ask_for_code(connect.Target("127.0.0.1", "", "ann", "virtmenu", 22), KEY, lambda *_: None, "Wrong.")
    assert e.value.kind == "code" and len(shown) == 2
    e.value.asker.close()


@pytest.mark.parametrize("key", ['command="sh" ' + KEY, KEY + "\nssh-ed25519 " + "D" * 68, "ssh-rsa AAAA", None, KEY + "\n"])
def test_only_a_plain_key_is_taken(there, key):
    _allowed, shown, _l = there
    with pytest.raises((OSError, pairing.Refused)):
        pairing.Asker("127.0.0.1", key)
    assert not shown


def test_nonsense_from_the_network_harms_nothing(there):
    _allowed, shown, _l = there
    for junk in (b"\n", b"[1]\n", b"\xff\xfe\n", b"[" * 9000 + b"\n", b"x" * 40000, b'{"ask": 1, "key": {}}\n'):
        with socket.create_connection(("127.0.0.1", pairing.PORT)) as s:
            try:
                s.sendall(junk)
                s.shutdown(socket.SHUT_WR)
                s.settimeout(3)
                s.recv(100)
            except OSError:
                pass
    assert not shown and pairing.prepared("127.0.0.1")


def test_a_computer_that_is_not_prepared_shows_nothing(there, monkeypatch):
    _allowed, shown, _l = there
    monkeypatch.setattr(pairing, "ready", lambda: "Not prepared")
    assert not pairing.prepared("127.0.0.1")
    with pytest.raises(pairing.Refused, match="Not prepared"):
        pairing.Asker("127.0.0.1", KEY)
    assert not shown


def test_only_local_networks():
    assert all(map(pairing.is_local, ("192.168.1.4", "10.0.0.1", "127.0.0.1", "169.254.3.3", "100.101.5.6")))
    assert not pairing.is_local("8.8.8.8")


def test_a_name_cannot_steer_a_terminal():
    assert pairing.plain("\x1b[2Jto\nwer") == "2Jtower" and len(pairing.plain("x" * 500)) == 60


# ---------------------------------------------------------------- as a part of Connect

@pytest.fixture
def asked(monkeypatch):
    """connect.one() for a computer that lets virtmenu in as soon as a code was right. Returns (the target, what was tried)."""
    tried, let = [], []

    def ssh(_address, account, _ask, secret=None, *_more, **_how):
        tried.append((account, secret))
        if account == "virtmenu" and let:
            raise connect.Trouble("rights", "got in")           # far enough for these tests
        raise connect.Trouble("login", "no")

    class Asker:
        used, name, keys, address = False, "tower", [HOST_KEY], "192.0.2.7"

        def __init__(self, _address, _key):
            tried.append("shows a code")

        def prove(self, code):
            self.used = True
            if code != "1":
                raise pairing.Wrong
            let.append(1)

        def close(self):
            tried.append("closed")
    monkeypatch.setattr(connect, "ssh", ssh)
    monkeypatch.setattr(connect.ssh_there, "make_key", lambda: (KEY, False))
    monkeypatch.setattr(connect.ssh_there, "know", lambda *what: tried.append(what))
    monkeypatch.setattr(connect, "keys_refused", {})
    monkeypatch.setattr(pairing, "Asker", Asker)
    return connect.Target("192.0.2.7", "tower", "ann", "virtmenu", 22), tried


def attempt(target, password="", may=frozenset()):
    with pytest.raises(connect.Trouble) as e:
        connect.one(target, password, may, lambda _text: None)
    return e.value


def test_a_prepared_computer_is_asked_for_a_code_and_not_for_a_login(asked):
    target, tried = asked
    e = attempt(target)
    assert e.kind == "code" and tried == [("virtmenu", None), "shows a code"]
    tried.clear()
    again = attempt(target, may={pairing.Answer(e.asker, "2")})
    assert again.kind == "code" and again.asker is not e.asker and tried == ["shows a code"]           # no login that would count there
    tried.clear()
    assert str(attempt(target, may={pairing.Answer(again.asker, "1")})) == "got in"
    assert tried == [(["192.0.2.7"], 22, [HOST_KEY]), ("virtmenu", None)]


def test_a_password_or_another_account_goes_the_usual_way(asked):
    target, tried = asked
    assert attempt(target, "pw").kind == "login" and attempt(target._replace(manager="root")).kind == "login" and "shows a code" not in tried


def test_a_computer_without_that_program_asks_for_the_login(asked, monkeypatch):
    monkeypatch.setattr(pairing, "Asker", lambda *_: (_ for _ in ()).throw(ConnectionRefusedError()))
    assert attempt(asked[0]).kind == "login"


# ---------------------------------------------------------------- what shows the code

def test_the_terminal_repeats_what_the_desktop_shows(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    monkeypatch.setattr(pairing, "ready", lambda: "")
    monkeypatch.setattr(pairing, "Listener", lambda _show: (_ for _ in ()).throw(OSError()))
    said = iter([{"pid": 1}, {"code": "12345678", "name": "tower", "address": "10.0.0.2"}, {"words": "tower is connected and can manage the VMs here."}])
    monkeypatch.setattr(show_code, "noted", lambda: next(said))
    assert show_code.terminal() == 0
    out = capsys.readouterr().out
    assert "1234 5678" in out and "tower is connected" in out


def test_the_note_with_the_code_is_only_for_this_account(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    show_code.note(code="12345678")
    assert os.stat(show_code.notes()).st_mode & 0o077 == 0
    assert json.loads(open(show_code.notes(), encoding="utf-8").read())["code"] == "12345678"
    assert show_code.noted() == {}              # this is no virtmenu-pair


def test_the_port_is_opened_for_local_networks_only_and_noted(tmp_path, monkeypatch):
    """A rule for everybody would also let strangers in who reach this computer from the internet. The note keeps the window from asking again."""
    from types import SimpleNamespace

    from virtmenu import ssh_server
    done, note = [], tmp_path / "etc" / "pairing"

    def run(cmd, **_more):
        done.append(cmd)
        return SimpleNamespace(returncode=0, stdout=b"Status: active" if cmd == ["ufw", "status"] else "", stderr="")
    monkeypatch.setattr(ssh_server, "PAIRING_NOTE", str(note))
    monkeypatch.setattr(ssh_server.shutil, "which", lambda name, **_k: f"/usr/sbin/{name}" if name == "ufw" else None)
    monkeypatch.setattr(ssh_server.distro, "firewalld", lambda: False)
    monkeypatch.setattr(ssh_server.subprocess, "run", run)
    ssh_server.pairing_port(True)
    rules = [c for c in done if "allow" in c]
    assert len(rules) == len(ssh_server.PAIRING_NETS) and all(c[2] == "from" and c[3] in ssh_server.PAIRING_NETS for c in rules)
    assert note.exists() and ssh_server.PAIRING == pairing.PORT
    ssh_server.pairing_port(False)
    assert not note.exists() and ["ufw", "delete"] == done[-1][:2]


def test_no_package_opens_the_port_by_itself():
    """The person decides about the firewall, in the window. An update only brings the program."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ("debian/postinst", "rpm/virtmenu.spec"):
        with open(os.path.join(here, name), encoding="utf-8") as f:
            assert "open-pairing" not in f.read()
