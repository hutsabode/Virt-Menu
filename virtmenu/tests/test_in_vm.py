"""virtual-virtman on a VM's monitors: who gets in, what goes over the connection, and that two virtual-virtmans keep each other's settings."""
import base64
import json
import os
import socket
import struct
import threading
import time

import pytest

from virtmenu import core, in_vm

CODE = "abcd-efgh-jkmn"
KEY = "dGhlIHNhbXBsZSBub25jZQ=="                # the example of the standard, whose answer is known


class Echo:
    """Stands in for the screen: sends back what it gets."""

    def open(self):
        ours, its = socket.socketpair()

        def run():
            while data := its.recv(65536):
                its.sendall(data)
            its.close()
        threading.Thread(target=run, daemon=True).start()
        return ours


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(in_vm, "there", lambda: True)
    monkeypatch.setattr(in_vm.time, "sleep", lambda _s: None)
    may = {"127.0.0.1": ("u", CODE)}
    w = in_vm.Web(lambda: may, lambda _uuid: Echo(), "127.0.0.1", 0)
    until = time.monotonic() + 5
    while not w.port and time.monotonic() < until:
        pass
    w.may = may
    yield w
    w.close()


def ask(web, path, **more):
    """One question like a browser's. more: lines that are different."""
    lines = {"Host": f"127.0.0.1:{web.port}", **{k.replace("_", "-"): v for k, v in more.items()}}
    s = socket.create_connection(("127.0.0.1", web.port), 5)
    s.sendall((f"GET {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in lines.items()) + "\r\n").encode())
    return s


def answer(s):
    got = b""
    while part := s.recv(65536):
        got += part
    s.close()
    return got


def test_the_page_and_nothing_beside_it(web):
    assert b"Connecting to virtual-virtman" in answer(ask(web, "/"))
    assert b"class RFB" in answer(ask(web, "/core/rfb.js")) and b"text/javascript" in answer(ask(web, "/window.js"))
    for path in ("/../in_vm.py", "/..%2fin_vm.py", "/nothing.js", "//etc/passwd", "/core"):
        assert b" 404 " in answer(ask(web, path)), path


def test_every_file_that_the_page_asks_for_is_there():
    """A missing part of noVNC would leave the page black, and only the browser would know why."""
    import re
    found = 0
    for folder, _d, names in os.walk(in_vm.PAGE):
        for name in names:
            if name.endswith(".js"):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    for part in re.findall(r"""^\s*(?:import|export)[^;"']*["'](\.[^"']+)["']""", f.read(), re.M):
                        assert os.path.isfile(os.path.join(folder, part)), (name, part)
                        found += 1
    assert found > 40


def test_who_gets_in(web):
    assert answer(ask(web, f"/ask/{CODE}")).endswith(b"\r\n\r\nyes")
    assert answer(ask(web, "/ask/ABCD%20")).endswith(b"code") and answer(ask(web, "/ask/abcdefghjkmn")).endswith(b"yes")      # typed without the lines
    assert answer(ask(web, "/ask/")).endswith(b"code") and answer(ask(web, "/screen/wrong")).endswith(b"code")
    # another site in the VM's browser, by its own name for our address or from its own page
    assert b" 403 " in answer(ask(web, f"/ask/{CODE}", Host="evil.example")) and b" 403 " in answer(ask(web, f"/screen/{CODE}", Origin="http://evil.example"))
    web.may.clear()
    try:
        assert answer(ask(web, f"/ask/{CODE}")) == b""      # a VM without permission gets no word
    except ConnectionResetError:
        pass                                    # the question was not even read


def masked(data, kind=2):
    n, mask = len(data), b"\x11\x22\x33\x44"
    size = bytes([128 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
    return bytes([128 | kind]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


@pytest.mark.parametrize("size", [0, 1, 125, 126, 70000])
def test_bytes_go_both_ways(web, size):
    s = ask(web, f"/screen/{CODE}", Origin=f"http://127.0.0.1:{web.port}", Upgrade="websocket", Sec_WebSocket_Key=KEY, Sec_WebSocket_Protocol="binary")
    f = s.makefile("rb")
    head = b"".join(iter(f.readline, b"\r\n"))
    assert b" 101 " in head and b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=" in head
    data = os.urandom(size)
    s.sendall(masked(b"hi", 9) + masked(data) + masked(b"end"))
    got = b""
    pong = False
    while not got.endswith(b"end"):
        first, n = f.read(2)
        n = struct.unpack(">H", f.read(2))[0] if n == 126 else struct.unpack(">Q", f.read(8))[0] if n == 127 else n
        part = f.read(n)
        if first & 15 == 10:
            pong = part == b"hi"
        else:
            got += part
    assert got == data + b"end" and pong
    s.sendall(masked(struct.pack(">H", 1000), 8))
    s.close()


def test_too_much_or_not_from_a_browser():
    def reader(data):
        at = [0]

        def read(n):
            at[0] += n
            return data[at[0] - n:at[0]]
        return read
    for bad in (b"\x82\x01x", b"\x82\xff" + struct.pack(">Q", 1 << 40)):
        with pytest.raises(ValueError):
            in_vm.message(reader(bad))


def test_turning_it_off_ends_the_connection(web):
    s = ask(web, f"/screen/{CODE}", Origin=f"http://127.0.0.1:{web.port}", Upgrade="websocket", Sec_WebSocket_Key=KEY)
    s.recv(4096)
    web.close("127.0.0.1")
    s.settimeout(5)
    while s.recv(4096):
        pass


def test_rooms_open_the_door_only_while_a_vm_may(monkeypatch):
    made = []

    class Door:
        lines = {}

        def __init__(self, *_a):
            made.append(self)
            self.ended = []

        def close(self, address=None):
            self.ended.append(address)
    monkeypatch.setattr(in_vm, "Web", Door)
    r = in_vm.Rooms("10.213.77.", dict, None)
    r.set({})
    assert not made
    r.set({"10.213.77.2": ("a", CODE), "10.213.77.3": ("b", CODE)})
    r.set({"10.213.77.2": ("a", "new"), "10.213.77.3": ("b", CODE)})        # another code: whoever had the old one leaves
    assert len(made) == 1 and made[0].ended == ["10.213.77.2"]
    with pytest.raises(RuntimeError):
        r.session("c")
    r.set({})
    assert made[0].ended[-1] is None and r.web is None


def test_codes():
    a, b = in_vm.new_code(), in_vm.new_code()
    assert a != b and len(in_vm.plain(a)) == 12 and in_vm.plain(a.upper().replace("-", " ")) == in_vm.plain(a)
    assert in_vm.address("10.213.77.1", CODE) == f"http://10.213.77.1:47801/#{CODE}"


def test_two_virt_menus_keep_each_others_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(core, "_known", {})
    first = core.load_config()
    first["interval"] = 3
    core.save_config(first)
    knows = dict(core._known)
    # The second one, with a state of its own
    monkeypatch.setattr(in_vm, "SHOWN_IN", "u")
    monkeypatch.setattr(core, "_known", {})
    second = core.load_config()
    assert second["interval"] == 3 and second["chosen_views"] == {} and not second["next_here"]
    second.update(window={"at": [0, 0, 1, 1]}, text_size=5)
    second["chosen_views"]["x"] = "vnc"
    core.save_config(second)
    # and the first one again, which does not know what the second one did
    monkeypatch.setattr(in_vm, "SHOWN_IN", "")
    monkeypatch.setattr(core, "_known", knows)
    first["remotes"].append({"name": "r"})
    core.save_config(first)
    with open(core.CONFIG, encoding="utf-8") as f:
        now = json.load(f)
    assert now["text_size"] == 5 and now["interval"] == 3 and now["remotes"] == [{"name": "r"}]
    assert now["window"] is None and now["next_here"] is True and "chosen_views" not in now
    assert core.DEFAULTS["remotes"] == []       # the usual value stays what it was


def test_a_setting_that_was_taken_out_stays_out(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG", str(tmp_path / "config.json"))
    monkeypatch.setattr(core, "_known", {})
    cfg = core.load_config()
    cfg["old"] = 1
    core.save_config(cfg)
    del cfg["old"]
    core.save_config(cfg)
    assert "old" not in core.load_config()


class Agent:
    def __init__(self, system):
        self.kind, self.files, self.ran = system, {}, []

    def system(self):
        return self.kind and (self.kind, "")

    def write(self, data, path):
        self.files[path] = data.decode()

    def run(self, *args, **_k):
        self.ran.append(args)
        return 0, ""


def test_the_icon_in_linux():
    a, url = Agent("linux"), in_vm.address("10.213.77.1", CODE)
    in_vm.put_icon(a, url, True)
    assert url in a.files[in_vm.SCRIPT] and in_vm.START in a.files and "<svg" in a.files[in_vm.PICTURE] and ("/bin/chmod", "755", in_vm.SCRIPT) in a.ran
    b = Agent("linux")
    in_vm.put_icon(b, url, False)
    assert in_vm.START not in b.files and ("/bin/rm", "-f", in_vm.START) in b.ran


def test_the_icon_in_windows():
    a, url = Agent("windows"), in_vm.address("10.213.77.1", CODE)
    in_vm.put_icon(a, url, True)
    script = base64.b64decode(a.ran[0][-1]).decode("utf-16-le")
    assert f"$url = '{url}'" in script and "$desktop, $startup" in script and "--app=$url" in script
    assert len(a.ran[0][-1]) < 32000            # the longest command that Windows takes


class Helper:
    """virtual-virtman's own helper in a VM, as in_vm.py sees it."""

    def __init__(self, can=1, works=True):
        self.can, self.works, self.asked = can, works, []

    def icon(self, url, start=False):
        self.asked.append((url, start))
        return self.works


def test_our_own_helper_makes_the_icon_when_there_is_no_agent():
    url, h = in_vm.address("10.213.77.1", CODE), Helper()
    assert "desktop" in in_vm.put_icon(Agent(None), url, True, h) and h.asked == [(url, True)]
    assert in_vm.take_icon(Agent(None), h) is True and h.asked[-1] == ("", False)
    in_vm.put_icon(Agent("linux"), url, True, h)
    assert len(h.asked) == 2                    # the agent comes first
    with pytest.raises(RuntimeError, match="log says why"):
        in_vm.put_icon(Agent(None), url, True, Helper(works=False))
    old = Helper(can=0)
    with pytest.raises(RuntimeError, match=in_vm.ICON_HELPER):
        in_vm.put_icon(Agent(None), url, True, old)
    assert in_vm.take_icon(Agent(None), old) is False and not old.asked      # an older one would end the connection over a message that it does not know


def test_no_agent():
    with pytest.raises(RuntimeError, match="agent"):
        in_vm.put_icon(Agent(None), "http://x", False)
    assert in_vm.take_icon(Agent(None)) is False


@pytest.mark.skipif(not in_vm.there(), reason="needs Xvnc")
def test_a_real_screen(tmp_path, monkeypatch):
    """The screen starts, speaks VNC, and lets nobody on it without the key. The second virtual-virtman itself is a stand-in."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(in_vm.sys, "executable", "/bin/cat")        # ends at once: it cannot read "-c"
    s = in_vm.Session("u")
    try:
        c = s.open()
        c.settimeout(5)
        assert c.recv(12).startswith(b"RFB 003.")
        c.close()
        assert os.stat(s.at).st_mode & 0o077 == 0 and os.stat(tmp_path / "virtmenu-in-vm" / "u").st_mode & 0o077 == 0
    finally:
        server = s.server
        s.close()
    assert server.poll() is not None


def test_the_first_window_starts_a_vm_after_the_one_that_shows_the_second_window():
    """"Shut down and start" in a second window ends that window with its VM. The first one gets the order over the line, and later questions still work."""
    import socket
    asked, mine_its = [], socket.socketpair()
    s = in_vm.Session("u", door=lambda uuid: 5901, turns=lambda uuid, others: asked.append((uuid, others)))
    threading.Thread(target=s._listen, args=(mine_its[0],), daemon=True).start()
    line = in_vm.Line(mine_its[1].detach(), lambda: None)
    line.start_after("next", ["this one"])
    assert line.port("x") == 5901
    assert asked == [("next", ["this one"])]
