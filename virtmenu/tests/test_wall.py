"""Any screen on any monitor: which monitors there are, where they stand, and what goes where. See virtmenu/wall.py."""
import types

import pytest

try:                                            # before anything loads GTK 4, which is on Ubuntu as well
    import gi
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
except (ImportError, ValueError):               # the thinking part needs neither
    pass
from virtmenu import lend, wall  # noqa: E402

OWN = {"HDMI-1": (0, 1080, 1920, 1080), "DP-1": (0, 0, 1920, 1080)}
LG, HP, ACER, DELL = ("1e6d010203040506", "LG TV"), ("22f0112244556677", "HP 24"), ("0472aaaa00000000", "Acer"), ("10acbbbb01010101", "DELL")
MARKS = {"HDMI-1": LG, "DP-1": HP}


def at(marks, x=0, y=0, name="DP-1", main=False):
    return lend.Monitor(x, y, 1920, 1080, main, name, *marks)


def edid(marks):
    """The part of an EDID that is read."""
    data = bytearray(128)
    data[8:16] = bytes.fromhex(marks[0])
    data[72:90] = b"\0\0\0\xfc\0" + marks[1].encode().ljust(13, b"\n")[:13]
    return bytes(data)


def test_a_monitor_says_who_it_is():
    assert wall.marks_of(edid(LG)) == LG
    assert wall.marks_of(b"") == ("", "")


def test_marks_come_from_the_kernel_by_the_name_of_the_socket(tmp_path):
    for folder, data in (("card0-HDMI-A-1", edid(LG)), ("card1-DP-1", b"")):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "edid").write_bytes(data)
    assert wall.own_marks(OWN, str(tmp_path)) == {"HDMI-1": LG}


@pytest.mark.parametrize("text,edid_,model", [(b"DP-1\0E=1E6D010203040506\0M=LG TV\0", LG[0], "LG TV"), (b"DP-1", "", ""), (b"DP-1\0E=xyz\0M=\xff\0", "", "\ufffd"), (b"\0\0\0", "", "")])
def test_what_the_helper_adds_is_read_and_an_old_one_adds_nothing(text, edid_, model):
    m = lend.monitor_of(1, 2, 3, 4, 1, text)
    assert (m.edid, m.model, m.main) == (edid_, model, True)


def test_at_first_only_this_computers_monitors_are_in_place():
    """The two at the VMs' cards wait until the person has put them somewhere."""
    found = wall.pieces(OWN, MARKS, {"win": [at(ACER)], "ubu": [at(DELL)]}, {})
    assert [(p.name, p.where, p.owner) for p in found] == [("LG TV", (0, 1080), ""), ("HP 24", (0, 0), ""), ("Acer", None, "win"), ("DELL", None, "ubu")]


def test_a_monitor_with_two_cables_is_one():
    assert len(wall.pieces(OWN, MARKS, {"ubu": [at(LG), at(DELL)]}, {})) == 3
    other_socket = "1e6d999903040506", "LG TV"
    assert len(wall.pieces(OWN, MARKS, {"ubu": [at(other_socket)]}, {})) == 2


def test_two_alike_without_a_serial_number_are_two():
    found = wall.pieces(OWN, MARKS, {"win": [at(ACER, name="DP-1"), at(ACER, 1920, name="DP-2")]}, {})
    assert len({p.key for p in found}) == 4


@pytest.mark.parametrize("m", [at(("", ""), name="Virtual-1"), at(("4914123400000000", "QEMU Monitor")), at(("", ""), name="Red Hat VirtIO")._replace(name="VirtIO GPU")])
def test_simulated_ones_are_not_on_the_desk(m):
    assert len(wall.pieces(OWN, MARKS, {"win": [m]}, {})) == 2


def test_the_page_follows_the_display_settings():
    moved = {**OWN, "DP-1": (1920, 1080, 1920, 1080)}
    assert wall.pieces(moved, MARKS, {}, {"places": {HP[0]: [5, 5]}})[1].where == (1920, 1080)


def test_a_place_is_kept_and_the_monitor_stays_while_its_vm_is_off():
    kept = wall.remember({"places": {ACER[0]: [-1920, 1080]}}, wall.pieces(OWN, MARKS, {"win": [at(ACER)]}, {}))
    last = wall.pieces(OWN, MARKS, {}, kept)[-1]
    assert (last.name, last.where, last.owner, last.number) == ("Acer", (-1920, 1080), "win", None)
    assert wall.remember(kept, wall.pieces(OWN, MARKS, {}, kept)) is None


def test_a_monitor_that_was_unplugged_goes():
    kept = wall.remember({}, wall.pieces(OWN, MARKS, {"win": [at(ACER), at(DELL)]}, {}))
    found = wall.pieces(OWN, MARKS, {"win": [at(DELL)]}, kept)
    assert [p.name for p in found] == ["LG TV", "HP 24", "DELL"]
    assert set(wall.remember(kept, found)["seen"]) == {DELL[0]}


def test_one_of_this_computers_pushes_a_vms_aside_but_its_place_is_kept():
    kept = {"places": {ACER[0]: [1920, 1080]}}
    moved = {**OWN, "DP-1": (1920, 1080, 1920, 1080)}
    found = wall.pieces(moved, MARKS, {"win": [at(ACER)]}, kept)
    assert not any(wall.overlap(wall.area(found[-1]), wall.area(p)) for p in found[:2])
    assert wall.pieces(OWN, MARKS, {"win": [at(ACER)]}, kept)[-1].where == (1920, 1080)


@pytest.mark.parametrize("bad", [{"places": 3, "seen": [1], "now": "x"}, {"places": {ACER[0]: ["a", 1]}, "seen": {"k": 1, "l": {"size": [0, 0]}}, "now": {LG[0]: 5}}])
def test_a_broken_settings_file_does_no_harm(bad):
    found = wall.pieces(OWN, MARKS, {"win": [at(ACER)]}, bad)
    assert found[-1].where is None and len(found) == 3 and wall.shown(bad, found) == {}


def test_letting_go_near_an_edge_makes_it_flush():
    others = list(OWN.values())
    assert wall.snap((1950, 1100, 1920, 1080), others) == (1920, 1080)
    assert wall.snap((-1900, 1050, 1920, 1080), others) == (-1920, 1080)


def test_it_may_stand_apart_and_half_way_but_never_on_another_one():
    others = list(OWN.values())
    assert wall.snap((2900, 560, 1920, 1080), others) == (2880, 540)
    x, y = wall.snap((300, 900, 1920, 1080), others)
    assert not any(wall.overlap((x, y, 1920, 1080), o) for o in others)


def test_three_wide_and_one_on_top():
    """The desk that this was made for."""
    kept = {"places": {ACER[0]: [-1920, 1080], DELL[0]: [1920, 1080]}}
    found = wall.pieces(OWN, MARKS, {"win": [at(ACER)], "ubu": [at(DELL)]}, kept)
    assert sorted(p.where for p in found) == [(-1920, 1080), (0, 0), (0, 1080), (1920, 1080)]


def test_the_vms_own_arrangement_is_an_offer():
    monitors = [at(ACER, 1920), at(DELL, 0)]
    found = wall.pieces(OWN, MARKS, {"win": monitors}, {})
    assert wall.like_the_vm(found, "win", monitors) == {ACER[0]: (3840, 0), DELL[0]: (1920, 0)}
    assert wall.like_the_vm(found, "ubu", []) == {}


def test_fifteen_monitors():
    own = {f"DP-{n}": (n % 5 * 1920, n // 5 * 1080, 1920, 1080) for n in range(15)}
    found = wall.pieces(own, {}, {}, {})
    assert len(found) == 15 and wall.bounds(found) == (-1920, -1080, 7 * 1920, 5 * 1080)


@pytest.mark.parametrize("source,what", [(wall.vm_source("qemu:///system", "u", 2), ("vm", "qemu:///system", "u", 2)), (wall.vm_source("a", "u"), ("vm", "a", "u", None)),
                                         (wall.mesh_source("1", "node//x"), ("mesh", "1", "node//x", None)), ("here", ("here",)), ("vm|a|u|x", None), (None, None), ("", None)])
def test_sources_have_names(source, what):
    assert wall.parsed(source) == what


def test_each_monitor_is_reached_in_its_own_way():
    """This computer's get a window, a VM's card shows another VM through that VM, also when it is another screen of the same VM."""
    found = wall.pieces(OWN, MARKS, {"win": [at(ACER)], "ubu": [at(DELL)]}, {})
    of = lambda u, n=None: wall.vm_source("q", u, n)
    chosen = {LG[0]: of("win", 1), HP[0]: "here", ACER[0]: of("ubu"), DELL[0]: of("ubu")}
    assert wall.plan(found, chosen) == ([("HDMI-1", of("win", 1))], [("win", 0, of("ubu")), ("ubu", 0, of("ubu"))])


def test_what_was_chosen_for_a_missing_monitor_is_left_out_but_kept():
    kept = {"now": {LG[0]: wall.vm_source("q", "u"), "gone": wall.vm_source("q", "u")}}
    assert list(wall.shown(kept, wall.pieces(OWN, MARKS, {}, kept))) == [LG[0]]


def test_one_vm_over_all_monitors():
    found = wall.pieces(OWN, MARKS, {"win": [at(ACER)]}, {})
    assert wall.spread_out(found, ["a", "b", "c"]) == {HP[0]: "a", LG[0]: "b"}


# -- the full screen of one VM

VMS = {"u": [at(ACER), at(DELL, 1920)], "o": [at(("aa" * 8, "BenQ"))]}


def test_what_one_vm_has_under_arrange():
    found = wall.pieces(OWN, MARKS, VMS, {})
    lg, hp, benq = LG[0], HP[0], "aa" * 8
    vm = lambda n="", u="u": f"vm|q|{u}|{n}"
    told = lambda now, **more: wall.of_vm({"now": now, **more}, found, "u")
    assert told({lg: vm(0), benq: vm(1), hp: vm(0, "other"), "away": vm(2), "off@AMD": vm(3)}) == ({"HDMI-1": 0}, {benq: 1, "off@AMD": 3})
    assert told({lg: vm(), hp: vm(1)}) == ({"HDMI-1": None, "DP-1": 1}, {})
    assert told({lg: vm()}) == ({}, {})                 # just its place, and full screen shows there what the person looks at
    assert told({lg: vm(), hp: vm(1)}, auto=[lg, vm()]) == ({"DP-1": 1}, {})     # virtual-virtman's own suggestion isn't a choice
    assert told({}) == ({}, {})


def test_the_choices_of_both_former_pages_are_kept():
    found = wall.pieces(OWN, MARKS, VMS, {})
    lg, hp, benq = LG[0], HP[0], "aa" * 8
    bring = lambda kept, own: wall.adopted(kept, "q", "u", "Win", own, 0, found)
    old = {lg: "vm|q|u|", benq: "vm|q|u|1"}
    kept, rest = bring({"over": {"u": {benq: 1}, "z": {benq: 0}}}, {"HDMI-1": 0, "gone": 2, "DP-1": "x"})
    assert kept == {"over": {"z": {benq: 0}}, "now": old} and rest == {"gone": 2}         # an unplugged monitor waits
    # Another VM has one of the monitors: that stays, and the old choice can be loaded by its name
    other = {lg: "vm|q|z|"}
    kept, rest = bring({"now": other, "over": {"u": {benq: 1}}}, {"HDMI-1": 0})
    assert kept["now"] == other and list(kept["saved"].values()) == [old] and "Win" in list(kept["saved"])[0] and not rest
    assert bring({"now": old, "over": {"u": {benq: 1}}}, {"HDMI-1": 0}) == ({"now": old, "over": {}}, {})      # both said the same
    assert bring({"now": {hp: "vm|q|u|"}}, {"HDMI-1": 0})[0]["now"] == {hp: "vm|q|u|"}
    assert bring({}, {}) == ({"over": {}}, {})


@pytest.mark.parametrize("bad", [None, [], "here", {"now": 3}, {"now": {LG[0]: 5}}, {"now": {LG[0]: "vm|q"}}, {"now": {LG[0]: "vm|q|u|-1"}}])
def test_a_broken_choice_for_one_vm_is_none(bad):
    assert wall.of_vm(bad if isinstance(bad, dict) else {}, wall.pieces(OWN, MARKS, {}, {}), "u") == ({}, {})


def test_a_vm_s_monitor_is_matched_to_its_screen_by_its_place():
    """The two parts of the helper count differently, and the desktop can begin anywhere."""
    found = wall.pieces(OWN, MARKS, VMS, {})
    stands = {0: (1920, 0, 1920, 1080), 1: (0, 0, 1920, 1080)}
    assert wall.itself(found, "u", VMS["u"], stands) == {ACER[0]: 1, DELL[0]: 0}
    assert wall.itself(found, "u", VMS["u"], {0: (0, 0, 1920, 1080), 1: (0, 1080, 1920, 1080)}) == {ACER[0]: 0}
    assert wall.itself(found, "u", VMS["u"], {0: (1917, 1, 1920, 1080), 1: (0, 0, 1920, 1080)}) == {ACER[0]: 1, DELL[0]: 0}
    assert wall.itself(found, "u", VMS["u"], {}) == {}


def test_only_a_monitor_that_nobody_was_asked_about_leads_back_to_the_first_step():
    from virtmenu.lend import Monitor
    guests = {"u": [Monitor(0, 0, 1920, 1080, True, "Generic PnP Monitor, NVIDIA GeForce RTX 3050", "10ac000001020304", ""), Monitor(1920, 0, 1920, 1080, False, "DP-2", "10ac000002020304", "")]}
    own = {"HDMI-1": (0, 0, 1920, 1080)}
    found = wall.pieces(own, {}, guests, {})
    assert [p.card for p in found] == ["", "NVIDIA GeForce RTX 3050", ""]
    assert [p.number for p in wall.unknown(found, None)] == [0, 1]
    assert wall.unknown(found, ["10ac000001020304", "10ac000002020304"]) == []
    kept = wall.remember({"places": {"10ac000001020304": [1920, 0]}}, found)
    assert [p.number for p in wall.unknown(wall.pieces(own, {}, guests, kept), [])] == [1]
    off = wall.pieces(own, {}, {}, kept)
    assert off[1].card == "NVIDIA GeForce RTX 3050" and off[1].where == (1920, 0)      # its VM is off, and the page still says which card it is


def test_the_screens_of_all_vms_stand_side_by_side_and_those_that_run_come_first():
    pytest.importorskip("gi")
    from virtmenu.wall_board import Rows
    a, b, c, d = wall.vm_source("u", "a"), wall.vm_source("u", "b"), wall.vm_source("u", "b", 1), wall.vm_source("u", "c")
    class R:
        tall = {b, c, d}
        groups = [("This computer", 0, [(wall.HERE, "Its desktop", "")]), ("off one  (is off)", 1, [(a, "Its screen", "")]), ("two", 2, [(b, "Screen 1", "main"), (c, "Screen 2", "")]),
                  ("one", 3, [(d, "Its screen", "")]), ("MeshCentral", 4, [("mesh|s|n", "pc", "")])]
    out = Rows.blocks(R)
    assert [t for t, _tiles in out] == ["This computer", "Screens of the VMs", "VMs that are not running", "MeshCentral"]
    assert out[1][1] == [(b, "two", "Screen 1, main", 2), (c, "two", "Screen 2", 2), (d, "one", "", 3)]
    assert out[2][1] == [(a, "off one", "is off", 1)]
    R.groups = R.groups[:1] + R.groups[2:3]     # the page of one VM: its name is the heading, and the screens have their own
    assert Rows.blocks(R)[1] == ("two", [(b, "Screen 1", "main", 2), (c, "Screen 2", "", 2)])


def test_a_card_whose_monitors_nobody_told_gets_one_by_hand_and_the_real_one_takes_its_place():
    from virtmenu.lend import Monitor
    own = {"HDMI-1": (0, 0, 1920, 1080)}
    cards = {"01": ("NVIDIA GA107 [GeForce RTX 3050]", "u"), "02": ("Advanced Micro Devices, Inc. [AMD/ATI] Navi 21", "u")}
    kept = wall.cards_told({}, cards, wall.pieces(own, {}, {}, {}))
    waiting = wall.unknown(wall.pieces(own, {}, {}, kept), None)
    assert [p.name for p in waiting] == ["NVIDIA 1", "AMD 1"] and all(p.owner == "u" for p in waiting)
    assert wall.cards_told({**kept, "hand": {}}, cards, []) is None        # one that was removed stays away
    kept = wall.by_hand(kept, "01", *cards["01"])
    assert "card:01:2" in kept["hand"]
    kept = {**kept, "places": {"card:01:1": [-1920, 0], "card:02:1": [1920, 0]}, "over": {"x": {"card:02:1": 1}}, "left": ["card:01:2"]}
    guests = {"u": [Monitor(0, 0, 2560, 1440, True, "Generic PnP Monitor, NVIDIA GeForce RTX 3050", "10ac000001010101", ""),
                    Monitor(2560, 0, 1920, 1080, False, "Generic PnP Monitor, AMD Radeon RX 6800 XT", "", "")]}
    found = wall.pieces(own, {}, guests, kept)
    after = wall.matched(kept, found, {"u": ["01", "02"]})
    assert list(after["hand"]) == ["card:01:2"]
    now = {p.number: p.where for p in wall.pieces(own, {}, guests, after) if p.number is not None}
    assert now[1] == (1920, 0) and now[0] is not None and now[0][0] < 0
    assert list(after["over"]["x"].values()) == [1] and "card:02:1" not in after["over"]["x"]
    assert wall.matched(after, wall.pieces(own, {}, guests, after), {"u": ["01", "02"]}) is None        # both have a place, so the second one by hand stays


def test_one_monitor_of_this_computer_can_be_only_one_of_the_vms():
    """Three of the same cheap kind, one here and two at the VM's card: only one of those two can be this one with a second cable."""
    from virtmenu.lend import Monitor
    marks = {"HDMI-1": ("10ac0a0a01010101", "Same kind")}
    found = wall.pieces({"HDMI-1": (0, 0, 1920, 1080)}, marks, {"u": [Monitor(x, 0, 1920, 1080, not x, "", "10ac0a0a01010101", "Same kind") for x in (0, 1920)]}, {})
    assert len([p for p in found if p.owner]) == 1 and len({p.key for p in found}) == 2


def test_two_monitors_with_the_same_name_on_one_card_stay_two():
    from virtmenu.lend import Monitor
    name = "Generic PnP Monitor, NVIDIA GeForce RTX 3050"
    found = wall.pieces({}, {}, {"u": [Monitor(0, 0, 1920, 1080, True, name, "", ""), Monitor(1920, 0, 1920, 1080, False, name, "", "")]}, {})
    assert len({p.key for p in found}) == 2


def test_a_card_that_no_vm_has_gets_a_monitor_too_and_it_goes_to_the_vm_that_takes_the_card():
    kept = wall.cards_told({}, {"01": ("NVIDIA RTX 3050", "")}, [])
    assert [p.owner for p in wall.pieces({}, {}, {}, kept)] == [""]
    kept = wall.cards_told(kept, {"01": ("NVIDIA RTX 3050", "u")}, wall.pieces({}, {}, {}, kept))
    assert [p.owner for p in wall.pieces({}, {}, {}, kept)] == ["u"]
    assert wall.cards_told(kept, {"01": ("NVIDIA RTX 3050", "u")}, wall.pieces({}, {}, {}, kept)) is None


def test_the_monitors_of_a_real_desk():
    """This computer has a Philips and an LG TV. The VM's NVIDIA card has a cheap monitor and a second cable of the same TV, and its AMD card has another cheap monitor of the same kind. The
    TV and the cheap ones have no real serial number."""
    from virtmenu.lend import Monitor
    own = {"HDMI-1": (0, 1080, 1920, 1080), "DP-1": (0, 0, 1920, 1080)}
    marks = {"HDMI-1": ("410c0fc38f080100", "PHL 221V8L"), "DP-1": ("1e6d010001010101", "LG TV")}
    nvidia, amd = "Generic PnP Monitor, NVIDIA GeForce RTX 3050", "Generic PnP Monitor, AMD Radeon RX 6800 XT"
    both = [Monitor(0, 0, 1920, 1080, True, nvidia, "220e163801010101", ""), Monitor(1920, -1080, 1920, 1080, False, nvidia, "1e6d010001010101", "LG TV"),
            Monitor(1920, 0, 1920, 1080, False, amd, "220e163801010101", ""), Monitor(3840, 0, 1920, 1080, False, "Generic PnP Monitor, Red Hat VirtIO GPU DOD controller", "", "")]
    # 1.50.4 had kept one place for both cheap ones, under a name without the card
    kept = {"places": {"220e163801010101": [-1920, 1080]}, "over": {"ubuntu": {"220e163801010101": 0}}}
    kept = wall.matched(kept, wall.pieces(own, marks, {"u": both}, kept), {})
    found = wall.pieces(own, marks, {"u": both}, kept)
    assert [(p.number, p.where) for p in found if p.owner] == [(0, (-1920, 1080)), (2, None)]           # the TV is there once, and the virtual screen isn't there
    assert kept["over"]["ubuntu"] == {"220e163801010101@NVIDIA": 0}
    kept = {**kept, "places": {**kept["places"], "220e163801010101@AMD": [1920, 1080]}}
    older = {"places": {"220e163801010101": [-1920, 1080], "u:" + amd: [1920, 1080]}}
    older = wall.matched(older, wall.pieces(own, marks, {"u": both}, older), {})
    assert older["places"] == {"220e163801010101@NVIDIA": [-1920, 1080], "220e163801010101@AMD": [1920, 1080]}
    alone = wall.pieces(own, marks, {"v": [both[2]]}, kept)                 # another VM that has only the AMD card
    assert [p.where for p in alone if p.number == 0] == [(1920, 1080)]
    text = wall.offered(found, {"u": both}, wall.doubles(own, marks, {"u": both}, kept), kept)
    assert sum(t.startswith("left out") for t in text) == 2 and any("same monitor as 1e6d010001010101" in t for t in text)
    kept["two"] = ["1e6d010001010101"]
    assert [p.number for p in wall.pieces(own, marks, {"u": both}, kept) if p.owner] == [0, 1, 2]


def cards_page(monkeypatch, data, before=None):
    """The part of the page that knows the cards, with work that runs only when the test says so."""
    pytest.importorskip("gi")
    pages = pytest.importorskip("virtmenu.wall_pages")
    page, jobs = pages.WallPages.__new__(pages.WallPages), []
    page.wall_cards, page.data = (-100, before or {}), {pages.gpu.URI: data}
    page.gpu_plans, page.bg = dict, lambda work, done, failed: jobs.append((work, done, failed))
    monkeypatch.setattr(pages.gpu, "scan", lambda: pytest.fail("the window's thread reads the devices"))
    return pages, page, jobs


def test_the_window_never_waits_for_the_cards(monkeypatch):
    """Reading the devices held the window for a second each time, and once for 33, while a VM with a card crashed."""
    pages, page, jobs = cards_page(monkeypatch, {"vms": [{"uuid": "a", "state": "running"}, {"uuid": "b", "state": "shut off"}]})
    xml = "<domain><devices><hostdev type='pci'><source><address domain='0' bus='1' slot='0' function='0'/></source></hostdev></devices></domain>"
    root = pages.ET.fromstring(xml)
    page.hosts = {pages.gpu.URI: types.SimpleNamespace(xml=lambda _u: root, dom=lambda _u: types.SimpleNamespace(XMLDesc=lambda _f: xml))}
    assert page.cards_of_vms() == {} and page.cards_of_vms() == {} and len(jobs) == 1, "asked once, and not again while that is under way"
    work, done, failed = jobs.pop()
    card = types.SimpleNamespace(addr="0000:01:00.0", name="RTX 3050", is_gpu=True, driver="vfio-pci")
    monkeypatch.setattr(pages.gpu, "scan", lambda: {card.addr: card})
    done(work())
    assert page.cards_of_vms() == {card.addr: ("RTX 3050", "a")} and not jobs, "the VM that runs has it"
    page.wall_cards = -100, page.wall_cards[1]
    page.cards_of_vms()
    jobs.pop()[2](OSError("busy"))
    assert page.cards_of_vms() == {card.addr: ("RTX 3050", "a")}, "what was known stays"


@pytest.mark.parametrize("data", ["libvirt does not answer", None])
def test_a_connection_with_an_error_takes_no_cards_away(monkeypatch, data):
    """There is a text in place of the lists then. The page with the arranged screens failed on it."""
    before = {"0000:01:00.0": ("RTX 3050", "a")}
    pages, page, jobs = cards_page(monkeypatch, data, before)
    page.hosts = {pages.gpu.URI: object()}
    assert page.cards_of_vms() == before and not jobs
    assert not pages.core.listed(page.data, pages.gpu.URI) and not pages.core.listed({}, "other", "nets")


def test_devices_are_known_without_waiting(monkeypatch):
    import threading

    from virtmenu import gpu
    go, looks = threading.Event(), []

    def scan():
        looks.append(threading.current_thread().name)
        if len(looks) > 1:
            go.wait(5)
        return {"n": len(looks)}
    monkeypatch.setattr(gpu, "ROOT", "")
    monkeypatch.setattr(gpu, "scan", scan)
    monkeypatch.setattr(gpu, "kept", gpu._Kept())
    assert gpu.known() == {"n": 1} == gpu.known() and looks == ["devices"]
    gpu.kept.at -= 100                          # it is old now, and the next look hangs
    assert gpu.known() == {"n": 1} == gpu.known()
    job = gpu.kept.job
    go.set()
    job.join(5)
    assert gpu.known() == {"n": 2} and looks == ["devices"] * 2


def test_a_monitor_goes_with_the_card_to_the_vm_that_runs():
    """Two VMs take turns with the NVIDIA card. The one whose helper told of the monitor is off, and the other one runs."""
    kept = {"seen": {"x@NVIDIA": {"name": "HP", "size": [1920, 1080], "owner": "old", "card": "NVIDIA GeForce RTX 3050"}}, "places": {"x@NVIDIA": [-1920, 1080]}, "now": {"x@NVIDIA": "vm|q|u|"}}
    cards = {"01:00.0": ("NVIDIA Corporation GA106 [Geforce RTX 3050]", "new"), "04:00.0": ("Navi 21 [Radeon RX 6800]", "amd")}
    got = wall.follow(kept, cards, {"new", "amd"}, {"amd"})
    assert got["seen"]["x@NVIDIA"]["owner"] == "new" and got["places"] == kept["places"] and got["now"] == kept["now"]
    assert kept["seen"]["x@NVIDIA"]["owner"] == "old"
    assert wall.plan(wall.pieces({}, {}, {}, got), got["now"]) == ([], [("new", None, "vm|q|u|")])
    assert wall.follow(got, cards, {"new", "amd"}, {"amd"}) is None                 # nothing new, so nothing is saved twice a second
    assert wall.follow(kept, cards, {"amd"}, {"amd"}) is None                       # the other one is off, too
    assert wall.follow(kept, cards, {"new"}, {"new"}) is None                       # its helper answers, and doesn't tell of this monitor
    assert wall.follow(kept, cards, {"new", "old"}, {"old"}) is None                # the monitor's own VM answers
    two = {**cards, "05:00.0": ("NVIDIA Corporation GA102 [GeForce RTX 3080]", "amd")}
    assert wall.follow(kept, two, {"new", "amd"}, set()) is None                    # which of the two cards it is, nobody knows


def test_windows_that_stay():
    """Show leaves a monitor alone whose source is the same, so that a MeshCentral computer isn't connected anew because of another monitor."""
    pytest.importorskip("gi")
    wall_windows = pytest.importorskip("virtmenu.wall_windows")
    window = lambda source, pane=True, leader=None: type("W", (), {"source": source, "leader": leader, "pane": lambda _s: pane})()
    owner = wall_windows.Wall.__new__(wall_windows.Wall)
    first = window("vm|q|a|0")
    owner.windows = {"A": first, "B": window("vm|q|a|1", leader=first), "C": window("mesh|s|n"), "D": window("mesh|s|m", pane=None)}
    now = lambda *also: sorted(owner.staying([(m, w.source) for m, w in owner.windows.items() if m not in also]))
    assert now() == ["A", "B", "C"]             # D failed, and Show tries it again
    assert now("A") == ["C"]                    # B only draws from A's display, which goes
    assert owner.staying([("C", "vm|q|a|"), ("E", "mesh|s|n")]) == {}


def test_a_monitor_of_a_meshcentral_computer():
    assert wall.parsed("mesh|s|n") == ("mesh", "s", "n", None) and wall.parsed(wall.mesh_source("s", "n", 2)) == ("mesh", "s", "n", 2)
    assert wall.parsed(wall.mesh_source("s", "n", "all")) == ("mesh", "s", "n", "all") and wall.parsed("mesh|s|n|x") is None
    ours = {"HDMI-1": (0, 1080, 1920, 1080), "DP-1": (0, 0, 1920, 1080)}
    assert wall.paired([[1, 0, 0, 1920, 1080], [2, 0, 1080, 1920, 1080]], ours) == {1: "DP-1", 2: "HDMI-1"}
    assert wall.paired([[1, 0, 0, 0, 0], [2, 0, 0, 0, 0]], ours) == {} == wall.paired([[1, 0, 0, 1920, 1080]], ours)      # no places, or another number of them


def test_what_stood_for_a_cards_monitors_goes_when_the_real_ones_are_there():
    card, real = "0000:04:00.0", wall.Piece("49@AMD", "100012590", (1920, 1080), (1920, 1080), "", "w", 0, "AMD Radeon RX 6800 XT")
    kept = {"hand": {f"card:{card}:1": {"name": "AMD 1", "card": "Advanced Micro Devices, Inc. [AMD/ATI]", "addr": card, "owner": "w"}}, "places": {f"card:{card}:1": [1920, 0], "49@AMD": [1920, 1080]}}
    now = wall.settled(kept, [real], {"w": [card]})
    assert now["hand"] == {} and now["places"] == {"49@AMD": [1920, 1080]}
    assert wall.settled(kept, [real._replace(number=None)], {}) is None                     # its VM is off, so nobody knows
    assert wall.settled(kept, [real._replace(where=None)], {"w": [card]}) is None           # matched() gives it the place first
    assert wall.settled({**kept, "now": {f"card:{card}:1": "vm|q|a|"}}, [real], {"w": [card]}) is None
    added = wall.by_hand({"hand": {}}, card, "AMD Radeon", "w")
    assert wall.settled(added, [real], {"w": [card]}) is None                               # the person wants it
    assert wall.settled(wall.by_hand({"hand": {}}, card, "AMD Radeon", "w", auto=True), [real], {"w": [card]})["hand"] == {}


def test_where_a_vm_is_already():
    now = {"a": "here", "b": wall.vm_source("u", "one", 2), "c": wall.mesh_source("s", "one")}
    assert wall.placed_at(now, "u", "one") == "b"
    assert wall.placed_at(now, "u", "two") is None and wall.placed_at({}, "u", "one") is None


def test_a_monitor_that_a_windows_and_a_linux_vm_take_turns_with_is_there_once():
    """The helper in Linux names no card. Then the Radeon's monitor stood on the page twice, and the one of the Windows VM that was off took no window."""
    marks, radeon = ("4975010b00000000", "100012590"), "Advanced Micro Devices, Inc. Navi 21 [Radeon RX 6800 XT]"
    kept = {"places": {"4975010b00000000@AMD": [1920, 1080]}, "seen": {
        "4975010b00000000@AMD": {"name": "100012590", "size": [1920, 1080], "owner": "win", "card": "AMD Radeon RX 6800 XT"},
        "4975010b00000000": {"name": "100012590", "size": [1920, 1080], "owner": "ubuntu", "card": ""}}}
    off = [p for p in wall.pieces(OWN, MARKS, {}, kept) if not p.mine]
    assert [p.key for p in off] == ["4975010b00000000@AMD"], "also while both are off"
    told = [at(marks), lend.Monitor(1920, 0, 1280, 800, False, "Virtual-1")]
    guests = {"ubuntu": wall.at_card(told, [radeon])}
    assert guests["ubuntu"][1] == told[1], "a simulated monitor has no card"
    there = [p for p in wall.pieces(OWN, MARKS, guests, kept) if not p.mine]
    assert [(p.key, p.owner, p.number, p.where) for p in there] == [("4975010b00000000@AMD", "ubuntu", 0, (1920, 1080))]
    assert wall.at_card(told, [radeon, "NVIDIA GeForce RTX 3050"]) == told == wall.at_card(told, []), "nobody knows which"
