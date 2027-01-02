"""MeshCentral: what goes to and comes from an agent, the keys, and the list of computers. The connection itself is tried by hand against a real
server, see NOTES.md."""
import struct
import threading
import time
import types

import pytest

pytest.importorskip("websocket")
gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")

from virtmenu import identify, mesh, mesh_list, mesh_pages, mesh_pane  # noqa: E402


@pytest.mark.parametrize("text, url, key", [("mesh.example.com", "https://mesh.example.com/", ""), ("https://mesh.example.com:4430/sub", "https://mesh.example.com:4430/sub/", ""),
                                            ("mesh.example.com/?key=abc", "https://mesh.example.com/", "abc")])
def test_an_address_can_be_typed_in_many_ways(text, url, key):
    assert mesh.address(text) == (url, key)


def test_an_empty_address_is_refused():
    with pytest.raises(mesh.MeshError):
        mesh.address("  ")


def test_messages_are_put_together_from_packets():
    whole = mesh.command(7, struct.pack(">HH", 800, 600)) + mesh.command(88, b"\3")
    p, got = mesh.Parts(), []
    for i in range(len(whole)):                 # one byte at a time is the worst that can happen
        got += p.feed(whole[i:i + 1])
    assert got == [(7, struct.pack(">HH", 800, 600)), (88, b"\3")]


def test_what_fills_up_a_packet_is_no_message():
    """The agent sends one message in a packet, and MeshCentral's own page reads no further either."""
    p = mesh.Parts()
    assert list(p.feed(mesh.command(88, b"\3") + b"\0" * 9)) == [(88, b"\3")]
    assert list(p.feed(mesh.command(88, b"\4"))) == [(88, b"\4")]


def test_a_message_longer_than_its_length_field():
    tile = b"\0\1\0\2" + b"x" * 70000
    big = struct.pack(">HHI", 27, 8, len(tile) + 4) + struct.pack(">HH", 3, 0) + tile
    p = mesh.Parts()
    assert list(p.feed(big[:5000])) == [] and list(p.feed(big[5000:])) == [(3, tile)]


def server(nodes, groups=None):
    """A server object that never connects, with a list as the real one sends it. groups: {id: name}, for nodes that say in which one they are."""
    s = mesh.Server("https://x/", "", "", "u", "p", lambda: None)
    s.sent = []
    s.send = lambda m: s.sent.append(m) or True
    groups = groups or {"g": "Office"}
    s.heard({"action": "meshes", "meshes": [{"_id": i, "name": name} for i, name in groups.items()]})
    s.heard({"action": "nodes", "nodes": {i: [n for n in nodes if n.get("meshid", "g") == i] for i in groups}})
    return s


def test_the_list_follows_what_the_server_says():
    s = server([{"_id": "b", "name": "Two", "conn": 0, "agent": {"id": 4, "caps": 31}}, {"_id": "a", "name": "one", "conn": 1, "agent": {"id": 4, "caps": 31}}])
    assert [(c.name, c.on, c.shows, c.group) for c in s.computers] == [("one", True, True, "Office"), ("Two", False, False, "Office")]
    s.heard({"action": "event", "event": {"action": "nodeconnect", "nodeid": "b", "conn": 1}})
    assert s.computer("b").shows
    s.heard({"action": "event", "event": {"action": "nodeconnect", "nodeid": "a", "conn": 0}})
    assert not s.computer("a").on


def test_an_agent_without_a_desktop_shows_none():
    assert not server([{"_id": "a", "name": "x", "conn": 1, "agent": {"id": 6, "caps": 14}}]).computers[0].shows


def test_answers_of_agents_are_told_apart():
    """All of them have the action "msg"."""
    s = server([])
    put, get = [], []
    s.asked = {"msg:setclip": put, "msg:getclip": get}
    s.heard({"action": "msg", "type": "getclip", "data": "text"})
    assert get and not put


def test_power():
    s = server([])
    s.power("a", mesh.RESTART)
    s.power("a", "wake")
    assert s.sent == [{"action": "poweraction", "nodeids": ["a"], "actiontype": 3}, {"action": "wakedevices", "nodeids": ["a"]}]


class Typing:
    """Keys, with a list of what it sent: +16 for Shift down, -16 for Shift up, letters as they are."""

    def __init__(self, by_number=False):
        self.out = []
        self.k = mesh_pane.Keys(lambda n, down, _ext: self.out.append(n if down else -n), self.out.append, by_number)

    def tap(self, name, code=0, letters="", shortcut=False):
        self.k.press(name, code, letters, shortcut)
        self.k.release(name, code)
        return self


def test_letters_go_as_characters_and_without_shift():
    t = Typing()
    t.k.press("Shift_L", 50, "", False)
    t.tap("eacute", 11, "é")
    t.k.release("Shift_L", 50)
    assert t.out == ["é"]


def test_a_shortcut_goes_as_keys():
    t = Typing()
    t.k.press("Control_L", 37, "", False)
    t.tap("c", 54, "", True)
    t.k.release("Control_L", 37)
    assert t.out == [17, 67, -67, -17]


def test_shift_is_let_go_before_a_letter_and_taken_again_for_an_arrow():
    t = Typing()
    t.k.press("Shift_L", 50, "", False)
    t.tap("Left", 113).tap("A", 38, "A").tap("Left", 113)
    t.k.release("Shift_L", 50)
    assert t.out == [16, 37, -37, -16, "A", 16, 37, -37, -16]


def test_super_alone_opens_the_start_menu_but_not_after_a_shortcut():
    assert Typing().tap("Super_L", 133).out == [91, -91]
    t = Typing()
    t.k.press("Super_L", 133, "", False)
    t.tap("r", 27, "", True)
    t.k.release("Super_L", 133)
    assert t.out == [91, 82, -82, -91]


def test_nothing_stays_down_when_the_keyboard_goes_elsewhere():
    t = Typing()
    t.k.press("Control_L", 37, "", False)
    t.k.press("Right", 114, "", True)
    t.k.all_up()
    assert t.out == [17, 39, -39, -17]
    t.k.release("Right", 114)
    t.k.release("Control_L", 37)
    assert len(t.out) == 4


def test_a_held_key_repeats_and_comes_up_once():
    t = Typing()
    for _ in range(3):
        t.k.press("Down", 116, "", False)
    t.k.release("Down", 116)
    assert t.out == [40, 40, 40, -40]


def test_letters_as_keys_for_games():
    assert Typing(True).tap("w", 25, "w").out == [87, -87]
    assert Typing(True).tap("Cyrillic_ef", 38, "ф").out == [65, -65]            # by its place
    assert Typing(True).tap("EuroSign", 999, "€").out == ["€"]                  # no such key


def test_shortcuts_on_other_layouts():
    assert mesh_pane.windows_key("z", 29) == (90, 0)                            # German: Z sits where the US keyboard has Y
    assert mesh_pane.windows_key("exclam", 10) == (49, 0) and mesh_pane.windows_key("Cyrillic_es", 54) == (67, 0)
    assert mesh_pane.windows_key("Nothing", 250) is None


def window(servers, current="vms|x"):
    """Just enough of the main window for the rows and the stops."""
    w = types.SimpleNamespace(cfg={"mesh": [{"id": i, "name": i.upper(), "skip": skip} for i, _s, skip in servers]}, current=current, mesh_at=())
    w.mesh_servers = {i: s for i, s, _skip in servers if s}
    return w


def listed(w, seeking=""):
    w.seeking = seeking
    for s in w.mesh_servers.values():
        s.connected = True
    return [r[:3] for r in mesh_pages.MeshPages.mesh_rows(w)]


def test_the_servers_come_first_then_the_groups_then_the_computers():
    s = server([{"_id": "a", "name": "Till", "conn": 1, "agent": {"id": 4}, "meshid": "x"}, {"_id": "b", "name": "Office", "osdesc": "Ubuntu 26.04", "meshid": "y"}], {"x": "Shop|1", "y": "Home"})
    w = window([("s", s, []), ("t", None, [])])
    assert listed(w) == [("meshin|s", None, "S  (1 of 2 on)"), ("meshin|t", None, "T  (not connected)")] and w.mesh_title == "Server"
    w.mesh_at = mesh_pages.mesh_place("meshin|s")
    assert listed(w) == [("meshin", None, "‹  Back to all servers"), ("meshin|s|Home", None, "Home  (0 of 1 on)"), ("meshin|s|Shop|1", None, "Shop|1  (1 of 1 on)")] and w.mesh_title == "S"
    w.mesh_at = mesh_pages.mesh_place("meshin|s|Shop|1")
    assert listed(w) == [("meshin|s", None, "‹  Back to S"), ("mesh|s|a", None, "Till  (on)")] and w.mesh_title == "Shop|1"
    assert mesh_pages.mesh_place("meshin") == ()


def test_the_search_goes_through_all_whatever_is_open():
    s = server([{"_id": "a", "name": "Till", "conn": 1, "agent": {"id": 4}, "meshid": "x"}, {"_id": "b", "name": "Office", "osdesc": "Ubuntu 26.04", "meshid": "y"}], {"x": "Shop", "y": "Home"})
    w = window([("s", s, [])])
    w.mesh_at = ("s", "Home")
    assert listed(w, "SHOP ti") == [("mesh|s|a", None, "Till  (on)")] and listed(w, "ubuntu") == [("mesh|s|b", None, "Office  (off)")]
    assert [r[2] for r in listed(w, "shop ubuntu")] == ["Nothing found"] and [r[0] for r in listed(window([]))] == ["newmesh"]


def test_what_is_gone_leads_back_to_what_is_there():
    s = server([{"_id": "a", "name": "PC", "conn": 1, "agent": {"id": 4}}], {"g": ""})
    settings = [{"id": "s", "name": "S"}]
    assert mesh_list.look(settings, {"s": s}, ("s", "Gone"))[0] == ("s",) and mesh_list.look(settings, {"s": s}, ("x", ""))[0] == ()
    assert mesh_list.look(settings, {"s": s}, ("s", ""))[:2] == (("s", ""), mesh_list.NO_GROUP)      # a computer without a group is not lost
    assert mesh_list.place_of({"s": s}, "s", "a") == ("s", "") and mesh_list.place_of({"s": s}, "s", "z") == () == mesh_list.place_of({}, "s", "a")
    assert [r.kind for r in mesh_list.look(settings, {}, ("s",))[2]] == ["up", "note"]                  # says why there is nothing


def test_the_key_goes_round_within_one_group():
    s = server([{"_id": x, "name": x, "conn": x != "c", "agent": {"id": 4, "caps": 31}, "meshid": "h" if x == "d" else "g"} for x in "abcd"], {"g": "G|1", "h": "H"})
    w = window([("s", s, ["b"])])
    w.mesh_settings = lambda sid: next((x for x in w.cfg["mesh"] if x["id"] == sid), None)
    assert mesh_pages.MeshPages.group_stops(w, ("s", "G|1")) == [("mesh|s|a", "a", True), ("mesh|s|b", "b", False), ("mesh|s|c", "c", False)]
    assert mesh_pages.MeshPages.group_stops(w, ("gone", "H")) == []


def test_which_group_the_person_is_looking_at():
    s = server([{"_id": x, "name": x, "conn": 1, "agent": {"id": 4, "caps": 31}, "meshid": x} for x in "gh"], {"g": "G|1", "h": "H"})
    w = window([("s", s, [])])
    w.full, w.listing, w.pointed = None, "vms", None
    now = lambda: mesh_pages.MeshPages.mesh_place_now(w)
    assert now() is None                                    # among the VMs
    w.listing = "mesh"
    assert now() == ()                                      # only the servers are in the list
    w.mesh_at = ("s", "H")
    assert now() == ("s", "H")
    w.pointed = "meshin|s|G|1"
    assert now() == ("s", "G|1")
    w.pointed = "mesh|s|h"
    assert now() == ("s", "H")
    w.current = "mesh|s|g"                                  # its screen is open, wherever the cursor is
    assert now() == ("s", "G|1")
    w.full = types.SimpleNamespace(view=types.SimpleNamespace(node="screen|x|y"))
    assert now() is None                                    # a VM fills the monitor


def test_the_label_does_not_call_a_real_screen_simulated():
    assert identify.of_other("mesh|s|a", (800, 600), False, {}, False, False) == ["Through MeshCentral", "800 x 600"]


def two(accounts=("user//me", "user//me"), urls=("https://m/", "https://m/"), skips=((), ()), refused=(None, None), current="vms|x", known=("user//me", "user//me")):
    """A window with two entries. accounts: who is signed in now. known: what the settings say about it."""
    w = types.SimpleNamespace(current=current, gone=[], cfg={"mesh": [{"id": i, "name": i.upper(), "url": u, "account": k, "skip": list(x)} for i, u, k, x in zip("ab", urls, known, skips, strict=True)]})
    w.mesh_servers = {i: types.SimpleNamespace(account=a, refused=r, connected=bool(a) and not r) for i, a, r in zip("ab", accounts, refused, strict=True)}

    def forget(s):
        w.gone.append(s["id"])
        w.cfg["mesh"].remove(s)
    w.forget_mesh = forget
    return w


def test_the_same_account_on_the_same_server_stands_there_once():
    """The computers of a server were in the list twice after connecting to it a second time."""
    w = two(skips=(["x", "y"], ["y"]))
    mesh_pages.MeshPages.join_mesh(w)
    assert w.gone == ["b"] and w.cfg["mesh"][0]["skip"] == ["y"]
    w = two(current="mesh|b|node")                                              # its screen is open, so it stays, with the name of the older one
    mesh_pages.MeshPages.join_mesh(w)
    assert w.gone == ["a"] and w.cfg["mesh"][0]["id"] == "b" and w.cfg["mesh"][0]["name"] == "A"
    w = two(accounts=("", "user//me"), refused=("no", None))                    # the older sign-in is no longer valid
    mesh_pages.MeshPages.join_mesh(w)
    assert w.gone == ["a"]


def test_different_accounts_and_servers_stay_apart():
    for w in (two(known=("user//me", "user//you"), accounts=("user//me", "user//you")), two(urls=("https://m/", "https://n/")), two(accounts=("", "user//me"))):
        mesh_pages.MeshPages.join_mesh(w)
        assert w.gone == []


def test_connecting_again_finds_the_entry():
    w = two(urls=("https://m/", "https://n/"))
    assert mesh_pages.MeshPages.mesh_known(w, "https://m/", " Me")["id"] == "a"
    assert mesh_pages.MeshPages.mesh_known(w, "https://m/", "you") is None and mesh_pages.MeshPages.mesh_known(w, "https://o/", "me") is None


def test_the_entry_that_works_stays():
    """Joining two entries must never leave the one that can't connect, whatever is open and whichever is the older one."""
    w = two(refused=("no", None), current="mesh|a|node")                        # it had worked, and is refused now
    mesh_pages.MeshPages.join_mesh(w)
    assert w.gone == ["a"]
    w = two(accounts=("", "user//me"), refused=("no", None), known=("", "user//me"))        # from before 1.46, which did not write down whose it is
    mesh_pages.MeshPages.join_mesh(w)
    assert w.gone == ["a"]
    w = two()
    w.mesh_servers["a"].connected = False                                       # it is only connecting again, so wait and see
    mesh_pages.MeshPages.join_mesh(w)
    assert w.gone == []
    w = two(accounts=("", ""), refused=("no", "no"), known=("", ""))            # none works: the person decides
    mesh_pages.MeshPages.join_mesh(w)
    assert w.gone == []


class Line:
    """A connection to an agent that says what the test wants, and then nothing more."""
    def __init__(self, *says):
        self.says, self.sent = list(says), []

    def settimeout(self, _seconds):
        pass

    def recv_data(self):
        if self.says:
            return self.says.pop(0)
        raise mesh.websocket.WebSocketTimeoutException()

    def send(self, data):
        self.sent.append(data)

    send_binary = send


def listen(monkeypatch, *says):
    """Let a screen listen to such a line, with a clock that is a second later each time. Returns (what the person is told, the line)."""
    clock = iter(range(10 ** 6))
    monkeypatch.setattr(mesh, "time", types.SimpleNamespace(monotonic=lambda: next(clock), time=lambda: 0))
    told = []
    s = mesh.Screen(None, "n", lambda what, got=None: told.append((what, got)))
    s.ws, s.join = Line((mesh.websocket.ABNF.OPCODE_TEXT, b"c"), *says), lambda: None
    line, real = s.ws, s.look_dark

    def look(now):
        real(now)
        s.over = s.over or now > 500                                            # it would go on for ever
    s.look_dark = look
    s.run()
    return told, line


def test_an_agent_that_falls_silent_is_noticed(monkeypatch):
    """A computer that is reset can't say goodbye. Its last picture stayed on the screen for ever."""
    text, data = mesh.websocket.ABNF.OPCODE_TEXT, mesh.websocket.ABNF.OPCODE_BINARY
    told, _line = listen(monkeypatch, (text, b'{"ctrlChannel":"102938","type":"rtt","time":0}'))
    assert told == [("lost", "This computer has stopped answering.")]
    told, _line = listen(monkeypatch)                                           # an old agent that does not know the question
    assert told == []
    told, line = listen(monkeypatch, (data, mesh.command(mesh.SIZE, b"\0\x10\0\x10")))
    assert [t[0] for t in told] == ["size", "say"] and mesh.command(mesh.REFRESH) in line.sent, "it is there but sends no picture"


def test_an_agent_that_is_not_ready_yet_is_tried_again(monkeypatch):
    """After a restart it is on the server's list a moment before it can show its screen. The person was left with "The connection ended"."""
    for says, how in ((None, "lost"), (b'{"ctrlChannel":"102938","type":"console","msg":"Denied"}', "end")):
        told = []
        s = mesh.Screen(None, "n", lambda what, got=None, told=told: told.append((what, got)))
        s.ws, s.join = Line(*([(mesh.websocket.ABNF.OPCODE_TEXT, says)] if says else []), (mesh.websocket.ABNF.OPCODE_CLOSE, b"")), lambda: None
        s.run()
        assert told[-1][0] == how


def test_this_computer_does_not_show_itself_in_itself():
    """Its own screen contains this window, and so on without end. The monitor that the window is not on doesn't."""
    from virtmenu.mesh_pane import other_monitor
    above, below = (0, 0, 1920, 1080), (0, 1080, 1920, 1080)
    assert other_monitor({1: above, 2: below}, [above, below], 0) == 2 and other_monitor({1: above, 2: below}, [above, below], 1) == 1
    assert other_monitor({1: below, 2: above}, [above, below], 0) == 1                                  # the agent may count in another order
    assert other_monitor({1: (0, 0, 3840, 2160), 2: (0, 2160, 3840, 2160)}, [(0, 0, 1920, 1080), (0, 1080, 1920, 1080)], 1) == 1       # and in other units
    assert other_monitor({1: above}, [above], 0) is None                                                # nothing to step aside to
    assert other_monitor({1: above, 2: below}, [above], 0) is None                                      # another computer of the same name
    assert other_monitor({1: above, 2: above}, [above, below], 0) is None                               # an agent that doesn't know the places
    assert other_monitor({}, [above, below], 0) is None


def test_a_computer_knows_itself_by_its_own_name(monkeypatch):
    monkeypatch.setattr(mesh.socket, "gethostname", lambda: "Desk.example")
    assert mesh.Computer({"_id": "1", "name": "My own name for it", "rname": "DESK"}).here
    assert not mesh.Computer({"_id": "1", "name": "desk", "rname": "other"}).here and not mesh.Computer({"_id": "1"}).here


def test_several_servers_connect_by_themselves_and_each_can_be_turned_off(monkeypatch):
    """All at the same time. One that the person has disconnected stays so when they look at the list, and one whose keyring was locked is tried again."""
    did = []
    w = mesh_pages.MeshPages()
    w.cfg, w.panes = {"mesh": [{"id": "a", "name": "A"}, {"id": "b", "name": "B", "auto": False}, {"id": "c", "name": "C"}]}, {}     # those from before 1.50 have no "auto"
    w.connect_mesh, w.go, w.mesh_news = lambda s: did.append(s["id"]), lambda _n: None, lambda _s: None
    w.start_mesh()
    assert did == ["a", "c"] and w.mesh_off == {"b"}
    w.mesh_servers = {"a": types.SimpleNamespace(connected=True, close=lambda: did.append("closed"))}
    did.clear()
    w.retry_mesh()
    assert did == ["c"]
    w.mesh_switch(w.cfg["mesh"][0], False)
    w.mesh_switch(w.cfg["mesh"][1], True)
    assert did == ["c", "closed", "b"] and w.mesh_off == {"a"} and not w.mesh_servers


def test_two_servers_on_one_host_have_different_names():
    w = mesh_pages.MeshPages()
    w.cfg, w.mesh_secrets, w.mesh_off = {"mesh": []}, {}, set()
    w.save = w.connect_mesh = w.go = w.bg = lambda *_a, **_k: None
    for url in ("https://home/", "https://home:4440/"):
        w.mesh_signed_in(None, url, "", "", "u", "p", True)
    assert [s["name"] for s in w.cfg["mesh"]] == ["home", "home:4440"] and w.mesh_at == (w.cfg["mesh"][1]["id"],)


# ---- one monitor out of several

LG, PHL = (1, 0, 0, 1920, 1080), (2, 0, 1080, 1920, 1080)


class Agent:
    """A computer with two monitors, one above the other. Like the real agent it has one picture for all who look at it."""

    def __init__(self):
        self.server, self.now, self.screens = types.SimpleNamespace(viewers={}, layouts={}, computer=lambda _node: None), mesh.ALL, []

    def look(self, display):
        heard = []
        s = mesh.Screen(self.server, "n", lambda what, got=None: heard.append((what, got)), display=display)
        s.live, s.post, s.heard_ = True, self.told, heard
        s._viewers().append(s)
        self.screens.append(s)
        self.tell(s)
        return s

    def tell(self, *screens):
        size = (1920, 2160) if self.now == mesh.ALL else (1920, 1080)
        for s in screens or list(self.screens):
            s.message(mesh.SIZE, struct.pack(">HH", *size))
            s.message(mesh.DISPLAY, struct.pack(">H", self.now))
            s.message(mesh.PLACES, struct.pack(">10H", *LG, *PHL))
            s.message(mesh.DISPLAYS, struct.pack(">5H", 3, mesh.ALL, 1, 2, self.now))

    def told(self, data):
        what, _size, *rest = struct.unpack(f">{len(data) // 2}H", data) if len(data) % 2 == 0 else (0, 0)
        if what == mesh.DISPLAY and rest[0] != self.now:
            self.now = rest[0]
            self.tell()


def tile(s, x, y):
    """What a tile of 32 x 32 pixels at this place becomes for this display."""
    del s.heard_[:]
    s.message(mesh.PICTURE, struct.pack(">HH", x, y) + b"\xff\xd8\xff\xc0\0\x11\x08\0\x20\0\x20\3")
    return next((got[:2] for what, got in s.heard_ if what == "tile"), None)


def size_of(s):
    return [got for what, got in s.heard_ if what == "size"][-1]


def test_one_monitor_is_asked_for_when_nobody_wants_another():
    a = Agent()
    s = a.look(mesh.FIRST)
    assert a.now == 1 and size_of(s) == (1920, 1080) and s.part is None and tile(s, 64, 32) == (64, 32)
    assert a.server.layouts == {"n": [LG, PHL]}


def test_two_displays_each_cut_out_their_own():
    a = Agent()
    one, two = a.look(1), a.look(2)
    assert a.now == mesh.ALL and one.part == (0, 0, 1920, 1080) and two.part == (0, 1080, 1920, 1080)
    assert size_of(one) == size_of(two) == (1920, 1080)
    assert tile(one, 64, 32) == (64, 32) and tile(two, 64, 32) is None
    assert tile(one, 64, 1112) is None and tile(two, 64, 1112) == (64, 32) and tile(two, 0, 1070) == (0, -10)      # one that lies across the edge
    sent = []
    two.post = sent.append
    two.mouse(10, 20)
    assert struct.unpack(">BBHH", sent[0][4:]) == (0, 0, 10, 1100)
    two.post = a.told
    one.close()                                 # now there is nothing to share, and the agent sends only the other one
    assert a.now == 2 and two.part is None and tile(two, 64, 32) == (64, 32)


def test_all_in_one_beside_a_single_one():
    a = Agent()
    every, two = a.look(mesh.ALL), a.look(2)
    assert a.now == mesh.ALL and every.part is None and size_of(every) == (1920, 2160) and size_of(two) == (1920, 1080)
    every.show(2)
    assert a.now == 2 and size_of(every) == (1920, 1080)


def test_another_program_that_wants_another_monitor_is_not_fought(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(mesh, "time", types.SimpleNamespace(monotonic=lambda: clock[0], time=lambda: 0))
    a = Agent()
    s = a.look(1)
    a.now = 2                                   # somebody in the server's web page picks the other one
    a.tell(s)
    assert a.now == 2
    clock[0] += 6
    a.tell(s)
    assert a.now == 1


def test_two_entries_with_one_name_are_told_apart():
    """A computer that was installed anew has a new entry, and the old one stays on the server."""
    s = mesh.Server.__new__(mesh.Server)
    s.nodes, s.groups, s.last, s.problem, s.connected, s.computers = {}, {"g": "Office"}, {}, "", True, []
    s.changed, s.asked, s.lock, s.listed = lambda: None, {}, threading.Lock(), False
    s.heard({"action": "nodes", "nodes": {"g": [{"_id": "old", "name": "pc-7"}, {"_id": "new", "name": "PC-7", "conn": 1}, {"_id": "x", "name": "x"}]}})
    s.heard({"action": "lastconnects", "lastconnects": {"old": 1700000000000, "new": 1800000000000, "x": 1700000000000}})
    names = {c.id: mesh_list.named(c, s.computers) for c in s.computers}
    assert names == {"old": "pc-7, last on " + time.strftime("%Y-%m-%d", time.localtime(1700000000)), "new": "PC-7", "x": "x"}
    assert [r.name for r in mesh_list.look([{"id": "s", "name": "S"}], {"s": s}, ("s", "Office"))[2]][1:] == [names[c.id] for c in s.computers]
