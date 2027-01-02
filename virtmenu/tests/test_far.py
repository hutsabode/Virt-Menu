"""Programs on MeshCentral computers: who gets a line, what the person there may do, and what is understood of the agent's answers. No helper, no server and no desktop is needed."""
import socket
import ssl
import struct
import subprocess
import threading
import time

import pytest

pytest.importorskip("gi")

from virtmenu import far, far_mesh, far_rules, lend  # noqa: E402
from virtmenu.picture_memory import BUTTON, KEY, MOVE_TO, WHEEL  # noqa: E402


@pytest.fixture(scope="module")
def sides(tmp_path_factory):
    """(our keys, a helper's keys, a stranger's keys)."""
    return [far.Keys(str(tmp_path_factory.mktemp(n))).make() for n in ("ours", "its", "stranger")]


def calls(ours, caller, known, word=b"VMSHOW1\0"):
    """What far.secure() makes of a call with these keys. Returns (what it gave, or the error; what the caller heard)."""
    a, b = socket.socketpair()
    heard = []

    def helper():
        c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        c.minimum_version = ssl.TLSVersion.TLSv1_3
        c.load_cert_chain(caller.cert, caller.key)
        c.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(ours.der()))
        try:
            s = c.wrap_socket(b, server_hostname=far.NAME)
            heard.append(s.recv(8))
            if heard[0] == far.READY:
                s.sendall(word)
                heard.append(s.recv(5))
        except OSError as e:
            heard.append(e)
    t = threading.Thread(target=helper)
    t.start()
    try:
        got = far.secure(a, ours.rules(known.values()), known)
        if word != far.NOBODY:
            assert got[1].recv(8) == word
            got[1].sendall(b"hello")
    except OSError as e:
        got = e
    t.join(5)
    return got, heard


def test_a_known_computer_gets_a_line(sides):
    ours, its, _stranger = sides
    got, heard = calls(ours, its, {far.mark(its.der()): its.der()})
    assert got[0] == far.mark(its.der()) and heard == [far.READY, b"hello"]
    got[1].close()


def test_a_stranger_gets_nothing(sides):
    ours, its, stranger = sides
    got, heard = calls(ours, stranger, {far.mark(its.der()): its.der()})
    assert isinstance(got, OSError) and far.READY not in heard


def test_nobody_is_signed_in_there(sides):
    ours, its, _stranger = sides
    assert isinstance(calls(ours, its, {"x": its.der()}, far.NOBODY)[0], far.NobodyThere)


def test_the_key_is_for_this_account_alone_and_stays(sides):
    import os
    ours = sides[0]
    before = ours.der()
    assert os.stat(ours.key).st_mode & 0o077 == 0 and far.Keys(ours.folder).make().der() == before


def test_the_settings_of_the_helper(sides):
    text = far.settings_for(sides[0], "Ann\nreplace=1", ["10.0.0.5"], (2, 1, 1, b"12345678")).decode().splitlines()
    assert text[0] == "name=Ann replace=1" and "at=10.0.0.5:47790" in text and text[-3:-1] == ["replace=0", "first=0"] and text[-1].startswith("bar=2,1,1,")


# ---- the person there ----

PROGRAMS = [(7, (0, 0, 400, 300), 2, "Mail"), (8, (200, 100, 400, 300), 2 | 8, "Terminal")]           # 8 is in front and has the keys


def manners(*may):
    m = far_rules.Manners("Ann", lambda n: n in may, lambda n: m.came.append(n))
    m.came, m.moved = [], []
    m.move = lambda n, at: m.moved.append((n, at))
    return m


def does(m, *events, them=PROGRAMS):
    return [one for kind, a, b in events for one in m.let(kind, a, b, them)]


def key(code, down):
    return KEY | code << 16, code, down


def test_a_window_only_shows_until_it_is_allowed():
    click = (MOVE_TO, 300, 250), (BUTTON, 1, 1), (BUTTON, 1, 0), (WHEEL, 120, 0), key(30, 1), key(30, 0)
    assert does(manners(), *click) == [] and does(manners(7), *click) == []         # 7 lies under 8 there
    assert does(manners(8), *click) == [(MOVE_TO, 300, 250), (MOVE_TO, 300, 250), (BUTTON, 1, 1), (BUTTON, 1, 0), (MOVE_TO, 300, 250), (WHEEL, 120, 0), key(30, 1), key(30, 0)]
    assert does(manners(8), (MOVE_TO, 900, 900), (BUTTON, 1, 1)) == []              # beside all windows, where this computer's desktop has a menu


def test_keys_only_go_to_an_allowed_window():
    here = [(8, (200, 100, 400, 300), 2, "Terminal")]
    assert does(manners(8), key(30, 1), them=here) == []                            # a window on this computer's own monitors has the keys
    assert does(manners(8), (MOVE_TO, 50, 250), (BUTTON, 1, 1), key(30, 1)) == []   # clicked on one that only shows, while GNOME's keys are still at the other


def test_what_is_down_comes_up_again():
    m = manners(8)
    does(m, (MOVE_TO, 300, 250), (BUTTON, 1, 1), key(30, 1))
    m.may = lambda _n: False
    assert does(m, (BUTTON, 1, 0), key(30, 0)) == [(BUTTON, 1, 0), key(30, 0)]


@pytest.mark.parametrize("held, code, stays_out", [((), 125, True), ((29, 56), 20, True), ((56,), 60, True), ((56,), 15, True), ((), 99, True), ((), 116, True),
                                                   ((29,), 46, False), ((56,), 62, False), ((56,), 33, False), ((42,), 30, False), ((), 111, False), ((100,), 16, False)])
def test_shortcuts_of_this_desktop_never_come_through(held, code, stays_out):
    assert far_rules.shortcut(code, set(held)) is stays_out


def test_a_menu_belongs_to_the_program_with_the_keys():
    them = [*PROGRAMS, (9, (300, 200, 100, 100), 0, "")]
    assert does(manners(8), (MOVE_TO, 350, 250), them=them) and not does(manners(7), (MOVE_TO, 350, 250), them=them)


def test_a_window_that_only_shows_can_be_pushed_aside_and_closed():
    m = manners()
    assert does(m, (MOVE_TO, 300, 110), (BUTTON, 1, 1), (MOVE_TO, 350, 130), (BUTTON, 1, 0)) == [] and m.moved == [(8, (250, 120, 400, 300))] and not m.came
    assert does(m, (MOVE_TO, 590, 110), (BUTTON, 1, 1), (BUTTON, 1, 0)) == [] and m.came == [8]
    assert m.asked(8, 2) and not m.asked(8, 3) and not m.asked(8, far_rules.CLOSE) and m.came == [8, 8]
    assert manners(8).asked(8, far_rules.CLOSE)


def test_the_titles_say_whose_they_are():
    assert manners().titled(PROGRAMS)[0][3] == "(Ann) Mail" and manners().titled(None) is None


def test_new_windows_of_an_allowed_program():
    u = far_rules.Uses()
    u.learn({1: ("mail", "far:a"), 2: ("mail", None)})
    u.say(1, True)
    u.learn({1: ("mail", "far:a"), 2: ("mail", "far:a"), 3: ("mail", "far:a"), 4: ("files", "far:a"), 5: ("mail", None)})
    assert [u.may(n) for n in range(1, 6)] == [True, False, True, False, False]     # 2 was open before, 4 is another program, 5 is here
    u.learn({2: ("mail", "far:a")})
    assert u.said == {}


# ---- the agent's answers ----

def test_the_answer_of_windows_is_found_between_the_commands():
    line = far_mesh.one_line("echo.", "echo FOLDER %x%")
    out = f"Microsoft Windows\r\nC:\\Windows\\system32>{line}\r\n\r\nFOLDER C:\\Windows\\Temp\\a \r\nMACHINE x86 AMD64\r\n"
    assert "\n" not in line and line.endswith("& exit")
    assert far_mesh.said(out) == {"FOLDER": "C:\\Windows\\Temp\\a", "MACHINE": "x86 AMD64"}


class Agent:
    """A MeshCentral server whose agent does what it is told in a shell on this computer."""
    connected = True

    def __init__(self, refuses=""):
        self.lock, self.asked, self.refuses = threading.Lock(), {}, refuses

    def send(self, m):
        if self.refuses:
            self.asked["runcommands"].append({"result": self.refuses})
        else:
            self.asked["msg:runcommands"].append({"result": subprocess.run(["sh"], input=m["cmds"], capture_output=True, text=True).stdout})
        return True


def test_a_missing_right_is_said_plainly():
    with pytest.raises(far_mesh.MeshError, match="may not run commands"):
        far_mesh.run(Agent("Access denied"), "n", "true", 3, 5)


@pytest.mark.parametrize("says, error", [("TAKEN Bob", far_mesh.Taken), ("PROBLEM No room", far_mesh.MeshError), ("", far_mesh.MeshError), ("VERSION 2.30.0\nCERT aGk=\nDONE", None)])
def test_putting_the_helper_in(monkeypatch, says, error):
    import os
    import platform
    from types import SimpleNamespace
    if platform.machine() != "x86_64":
        pytest.skip("the helper is made for other processors")
    folders = []

    def put(_server, _node, folder, files):
        folders.append(folder)
        for name, data in files.items():
            with open(os.path.join(folder, name), "wb") as f:
                f.write(data)
    monkeypatch.setattr(far_mesh, "put", put)
    monkeypatch.setattr(far_mesh, "boot_id", lambda: "another")         # or it would notice that this "other" computer is this one
    helper = f"#!/bin/sh\n[ \"$1 $2\" = 'far on' ] && printf '%s\\n' '{says}' > \"$4\"\n".encode()
    what = lambda: far_mesh.put_in(Agent(), SimpleNamespace(kind=6, system="Ubuntu", id="n", name="it"), {"linux": helper}, b"settings")          # noqa: E731
    if error:
        with pytest.raises(error):
            what()
    else:
        assert what() == (b"hi", "2.30.0")
    assert folders and not os.path.exists(folders[0])           # nothing stays behind, whatever happened


# ---- more than one computer, and those that are none ----

def test_every_computer_gets_a_line_and_not_only_the_first(sides, tmp_path):
    """All helpers' certificates have the same name and say nothing else about whose they are. OpenSSL's own ones have more in them, with which the fault didn't show."""
    (tmp_path / "plain.cnf").write_text("[req]\ndistinguished_name=dn\n[dn]\n")
    from types import SimpleNamespace
    its = []
    for n in range(3):
        key, cert = str(tmp_path / f"{n}.key"), str(tmp_path / f"{n}.crt")
        subprocess.run(["openssl", "req", "-config", str(tmp_path / "plain.cnf"), "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "9000", "-subj",
                        "/CN=virtual-virtman helper", "-keyout", key, "-out", cert], check=True, capture_output=True)
        with open(cert) as f:
            its.append(SimpleNamespace(key=key, cert=cert, der_=ssl.PEM_cert_to_DER_cert(f.read())))
    known = {str(n): one.der_ for n, one in enumerate(its[:2])}
    for n, one in enumerate(its[:2]):
        got, _heard = calls(sides[0], one, known)
        assert not isinstance(got, OSError) and got[0] == str(n)
        got[1].close()
    got, heard = calls(sides[0], its[2], known)                 # the same name, but nobody knows it
    assert isinstance(got, OSError) and far.READY not in heard


def test_this_computer_is_no_target(monkeypatch):
    """A call from one of its own addresses, and the agent's answer, both say so. Nothing is installed."""
    from types import SimpleNamespace

    from virtmenu import far_lines
    assert far.is_here("127.0.0.1") and not far.is_here("192.0.2.77")
    a, b = socket.socketpair()
    found, met = [], []
    lines = far_lines.Lines.__new__(far_lines.Lines)
    lines.state, lines.closed, lines.rows, lines.here = {}, False, lambda: {"n": {"name": "mine"}}, found.append
    lines.lender = lambda: SimpleNamespace(_meet=lambda *x: met.append(x), guests={})
    lines.files, lines.own = None, lambda _n: False
    import threading
    line = threading.Thread(target=lines.came, args=("n", a, "straight from 127.0.0.1", "127.0.0.1"), daemon=True)
    line.start()
    b.sendall(b"what the helper says first")
    b.settimeout(3)
    sign = (lend.BEAT, 0, 0, 0)                 # it stays open, with signs of life and nothing else. The helper ends a silent line after 2.5 seconds and calls again at once
    began = time.monotonic()
    assert [struct.unpack("<4I", b.recv(16, socket.MSG_WAITALL)) for _ in range(3)] == [sign] * 3 and time.monotonic() - began < 2
    assert found == ["n"] and not met
    monkeypatch.setattr(lines, "find", lambda _r: pytest.fail("it is not called through MeshCentral either"), raising=False)
    lines.look("n", {}, 0)
    lines.forget("n")                           # Remove
    line.join(5)
    while (rest := b.recv(16)) and not line.is_alive():         # the signs that were on their way
        pass
    assert not line.is_alive() and not rest
    monkeypatch.setattr(far_mesh, "put", lambda *_: pytest.fail("installed"))
    with pytest.raises(far_mesh.Here):
        far_mesh.put_in(Agent(), SimpleNamespace(kind=6, system="Ubuntu", id="n", name="mine"), {"linux": b""}, b"")


def test_this_computer_is_known_at_the_next_start():
    """Without a call. One through MeshCentral has no address that could tell it, and its monitors were lent to itself for a moment."""
    from virtmenu import far_lines
    lines = far_lines.Lines.__new__(far_lines.Lines)
    lines.state, lines.own = {}, lambda number: number == "me"
    assert lines.itself("me", lines.of("me")) and lines.of("me").here and not lines.itself("other", lines.of("other"))


def test_a_vm_of_this_computer_is_recognized(monkeypatch):
    from types import SimpleNamespace
    vm = "12345678-9abc-4def-b111-222222222222"
    windows = f"C:\\>reg query HKLM\\SYSTEM\\HardwareConfig /v LastConfig & exit\r\n\r\nHKEY_LOCAL_MACHINE\\SYSTEM\\HardwareConfig\r\n    LastConfig    REG_SZ    {{{vm}}}\r\n\r\n"
    assert vm in far_mesh.hardware(windows) and vm in far_mesh.hardware(f"HARDWARE {vm.upper()}\n") and vm in far_mesh.hardware("HARDWARE 78563412-bc9a-ef4d-b111-222222222222\n")
    assert far_mesh.hardware("HARDWARE \n") == set()
    monkeypatch.setattr(far_mesh, "put", lambda *_: pytest.fail("installed"))
    monkeypatch.setattr(far_mesh, "hardware", lambda _text: {vm})
    monkeypatch.setattr(far_mesh, "boot_id", lambda: "another")
    with pytest.raises(far_mesh.OurVm) as e:
        far_mesh.put_in(Agent(), SimpleNamespace(kind=6, system="Ubuntu", id="n", name="it"), {"linux": b""}, b"", (vm,))
    assert e.value.uuid == vm


def test_a_line_through_mesh_is_kept_while_somebody_may_use_it():
    from types import SimpleNamespace

    from virtmenu import far_lines
    ended, guest = [], SimpleNamespace(loans={})
    lines = far_lines.Lines.__new__(far_lines.Lines)
    lines.state, lines.own, lines.lender, lines.end = {}, lambda _n: False, lambda: SimpleNamespace(guests={far.PREFIX + "n": guest}), ended.append
    st = lines.of("n")
    st.way, st.since = far_lines.RELAY, 0
    for used, loans in (True, {}), (False, {0: 1}), (False, {}):
        guest.loans, lines.used = loans, lambda used=used: used
        lines.look("n", {"name": "x"}, 1e6)
        assert len(ended) == (not used and not loans)


def test_both_move_screens_have_the_desktops_colours():
    """The person wants them light on a light desktop and dark on a dark one, with its accent colour. Whatever the desktop has, the words on a monitor stand out."""
    from types import SimpleNamespace

    from virtmenu import far_desk, look, programs_pages
    for text, base, accent in (((0, 0, 0), (1, 1, 1), (0.91, 0.33, 0.13)), ((1, 1, 1), (0.1, 0.1, 0.1), (0.5, 0.3, 0.8))):
        its = {"theme_text_color": text, "theme_base_color": base, "theme_bg_color": base, "theme_selected_bg_color": accent, "theme_selected_fg_color": (1, 1, 1)}
        found = lambda name: (True, SimpleNamespace(red=its[name][0], green=its[name][1], blue=its[name][2]))          # noqa: B023, E731
        for kind, owners in ((programs_pages.ProgramDesk, ("", "a-vm")), (far_desk.MeshDesk, ("", far.PREFIX + "1"))):
            d = kind.__new__(kind)
            d.get_style_context = lambda: SimpleNamespace(lookup_color=found)           # noqa: B023
            d.desktop_colours()
            for owner in owners:
                ground, _edge, words = d.colours(SimpleNamespace(owner=owner, where=(0, 0)))
                assert look.contrast(ground, words) >= 4.5
                assert (ground == accent) is not far.is_far(owner)
            assert d.paper == base and d.ink().red == text[0]


# ---- a VM of this computer that is a MeshCentral computer, too ----

OUR_VM = "12345678-9abc-4def-b111-222222222222"


def window(**far_of):
    """As much of the window as far_pages.py needs to know which computer is a VM."""
    from types import SimpleNamespace

    from virtmenu import far_pages, wall_pages
    w = type("Window", (far_pages.FarPages, wall_pages.WallPages), {"__init__": lambda self: None})()
    w.cfg, w.wall_addresses = {"far": far_of, "far_vm": {}, "far_here": {}}, {}
    w.data = {"qemu:///system": {"vms": [{"uuid": OUR_VM, "name": "win", "state": "running"}]}}
    w.vm = lambda _uri, uuid: next((v for v in w.data["qemu:///system"]["vms"] if v["uuid"] == uuid), None)
    w.in_vm_address, w.save, w.cards_of_vms = lambda _u: "10.0.0.9", lambda: None, dict
    w.lender = SimpleNamespace(guests={})
    return w


def test_a_vm_keeps_its_monitors_for_the_mouse_while_it_uses_mesh():
    from types import SimpleNamespace

    from virtmenu import lend
    w = window(ab={"sid": "s", "node": "n", "name": "win", "first": True})
    there = SimpleNamespace(monitors=[lend.monitor_of(0, 0, 1920, 1080, True, b"HP\0card")])
    w.lender.guests["far:ab"] = there
    assert w.wall_guests() == {}                                # nobody knows yet whose monitors these are
    w.far_vm_found("n", OUR_VM)
    assert w.far_meshed(OUR_VM) == "far:ab" and w.far_normal("n") == "" and len(w.wall_guests()[OUR_VM]) == 1
    assert [u for u, _text in w.far_away()] == [OUR_VM]         # the normal Move screen says so, with a button that brings it back
    asked, w.mesh_servers = [], {}
    w.ask = lambda *what, **_kw: asked.append(what)
    w.far_back(OUR_VM)
    assert len(asked) == 1 and "normal line" in asked[0][0] and w.cfg["far"]        # "no" changes nothing
    w.cfg["far"] = {}                                           # Remove. What it is stays known, so programs take its own line at once
    assert w.far_meshed(OUR_VM) == "" and w.far_normal("n") == OUR_VM and w.far_of_vm({"node": "n"}) == "win" and w.wall_guests() == {} and not w.far_away()
    w.lender.guests["10.0.0.9"] = there
    assert len(w.wall_guests()[OUR_VM]) == 1


@pytest.mark.parametrize("says, anew", [("DONE", True), ("DONE removed", False)])
def test_remove_starts_a_helper_anew_that_stays(monkeypatch, tmp_path, says, anew):
    """It reads only at its start that the line through here is gone, and would wait for it until the VM starts anew."""
    from types import SimpleNamespace
    for name, does_ in (("helper", f'echo "{says}" > "$3"'), ("systemctl", f'echo "$@" > {tmp_path}/told')):
        (tmp_path / name).write_text(f"#!/bin/sh\n{does_}\n")
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=":")
    agent, sent = Agent(), Agent.send
    monkeypatch.setattr(Agent, "send", lambda self, m: sent(self, {**m, "cmds": m["cmds"].replace("/usr/local/sbin/virtmenu-helper", str(tmp_path / "helper"))}))
    assert far_mesh.take_out(agent, SimpleNamespace(kind=6, system="Ubuntu", id="n", name="it")) is not anew
    assert (tmp_path / "told").exists() is anew


def test_a_mesh_monitor_keeps_out_of_the_place_of_a_vms_one():
    from virtmenu import desk_more
    base = {"a": (0, 0, 1920, 1080)}
    right = (1920, 0, 1920, 1080)
    assert desk_more.places(base, {"far": right}, (), {"far"})["far"] == right
    now = desk_more.places(base, {"far": right}, desk_more.taken_by(base, base, [right]), {"far"})
    assert now["far"][:2] != right[:2] and len(now) == 2
    both = desk_more.places(base, {"far": right, "vm": right}, [right], {"far"})         # the VM's one is part of the desktop as well, and gets its own place
    assert both["vm"][0] - both["a"][0] == 1920 and both["vm"][1] == both["a"][1] and both["far"] != both["vm"]
    # halves, as GNOME counts on an enlarged desktop
    assert desk_more.taken_by({"a": (0, 0, 960, 540)}, base, [right]) == [(960, 0, 960, 540)]


def test_a_vm_with_a_new_helper_keeps_everything_and_only_its_drives_use_mesh():
    from types import SimpleNamespace

    from virtmenu import far_drives_pages, far_lines
    row = {"sid": "s", "node": "n", "name": "win", "first": True, "version": "2.33.0", "cert": "", "drives": 1}
    assert far.is_beside(row) and not far.is_beside({**row, "version": "2.32.0"}) and not far.is_beside({**row, "first": False}) and not far.is_beside({})
    w = window(ab=row)
    w.far_vm_found("n", OUR_VM)
    assert w.far_meshed(OUR_VM) == "" and w.far_normal("n") == OUR_VM and not w.far_away() and w.far_pieces() == []
    w.wall_guests()                                             # finds the VM's address
    assert far_drives_pages.FarDrivesPages.drives_where(w, "ab") == "10.0.0.9" and far_drives_pages.FarDrivesPages.drives_way(w, "ab") == far_lines.STRAIGHT
    w.cfg["far"]["ab"]["version"] = "2.32.0"                    # an older helper gave up the line, and answers only on the other one
    assert w.far_meshed(OUR_VM) == "far:ab" and far_drives_pages.FarDrivesPages.drives_where(w, "ab") == "far:ab"
    lines = far_lines.Lines.__new__(far_lines.Lines)
    lines.state, lines.own, lines.lender = {}, lambda _n: False, lambda: SimpleNamespace(guests={})
    lines.find = lambda _r: pytest.fail("nobody waits for a line for windows there")
    lines.look("ab", row | {"version": "2.33.0"}, 0)
