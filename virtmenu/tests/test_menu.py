from types import MethodType, SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from virtmenu import core, details, menu, mesh, overview

AT = "qemu:///system|u"


def test_every_page_has_one_place():
    where = {f"screen|{AT}": "show", f"terminal|{AT}": "show", f"hw|{AT}|memory": "set", f"gpu|{AT}": "set", "gpu-auto": "pc", "awake": "pc", "nets|qemu:///system": "net",
             "vms|qemu:///system": "run", "others": "run", "square|empty:1": "run", "part|ai|disk": "set"}
    assert {n: menu.area_of(n) for n in where} == where


def test_no_page_of_a_vm_is_in_two_trees():
    assert not set(menu.SHOW_NODES) & set(menu.SET_NODES)


def test_an_open_branch_is_the_same_for_every_vm():
    m = menu.Menu()
    assert m.branch_name(f"group|{AT}|devices") == m.branch_name("group|qemu:///system|other|devices") == "group|devices"
    assert m.branch_name("gpu-home") == "gpu-home"


DEVS = """<domain><name>v</name><devices><emulator>/q</emulator><disk type='file' device='disk'><target dev='sda'/></disk><interface type='bridge'/>
<disk type='file' device='cdrom'><source file='/a.iso'/><target dev='sdb'/></disk><sound model='ich9'/></devices></domain>"""


def test_a_group_changes_only_its_own_parts():
    root = ET.fromstring(DEVS)
    old = details.group_xml(root, ("disk",))
    assert [d.find("target").get("dev") for d in old] == ["sda", "sdb"]
    new = ET.fromstring(ET.tostring(old).replace(b"/a.iso", b"/b.iso"))
    details.put_group(root, ("disk",), old, new)
    assert root.find(".//source").get("file") == "/b.iso" and [e.tag for e in root.find("devices")].count("disk") == 2
    assert root.find("devices/interface") is not None and root.find("devices/sound") is not None and root.find("devices/emulator") is not None


def test_a_group_refuses_other_parts_and_a_list_that_changed():
    root = ET.fromstring(DEVS)
    old = details.group_xml(root, ("disk",))
    with pytest.raises(core.HostError, match="Only these devices"):
        details.put_group(root, ("disk",), old, ET.fromstring("<devices><sound model='ich9'/></devices>"))
    root.find("devices").remove(root.find("devices/disk"))
    with pytest.raises(core.HostError, match="changed in the meantime"):
        details.put_group(root, ("disk",), old, old)


def test_every_part_has_one_group():
    assert [details.kind_of(k) for k in ("disk-sda", "interface-x", "hostdev-0000:04:00.0", "sound-1", "tpm-1", "controller-3")] == ["disks", "network", "cards", "look", "other", ""]


CARDS = """<domain><vcpu>8</vcpu><memory unit='KiB'>16777216</memory><devices>
<disk type='file' device='disk'><source file='/x/win11.qcow2'/><target dev='sda'/></disk><disk type='file' device='cdrom'><target dev='sdb'/></disk>
<interface type='bridge'><source bridge='br0'/><mac address='52:54:00:00:00:01'/></interface>
<hostdev type='usb'><source><vendor id='0x046d'/><product id='0xc52b'/></source></hostdev>
<hostdev type='pci'><source><address domain='0x0000' bus='0x01' slot='0x00' function='0x0'/></source></hostdev>
<hostdev type='pci'><source><address domain='0x0000' bus='0x01' slot='0x00' function='0x1'/></source></hostdev>
<graphics type='spice'/><graphics type='vnc'/></devices></domain>"""


def test_the_short_hardware_list_names_the_real_devices_first(monkeypatch):
    def dev(addr, cls, name):
        return SimpleNamespace(addr=addr, slot=addr[:-2], cls=cls, is_gpu=cls >> 8 == 3, vendor="10de", name=name)
    monkeypatch.setattr(details.gpu, "scan", lambda: {d.addr: d for d in (dev("0000:01:00.0", 0x300, "NVIDIA Corporation GA106 [Geforce RTX 3050]"), dev("0000:01:00.1", 0x403, "NVIDIA Corporation GA106 High Definition Audio Controller"))})
    monkeypatch.setattr(details, "usb_devices", lambda: [dict(vendor="046d", product="c52b", name="Logitech USB Receiver")])
    win = details.short_list(ET.fromstring(CARDS), True)
    assert [(page, what) for page, what, _names, _icon in win[:2]] == [("hw|hostdev-0000:01:00.0", "NVIDIA RTX 3050"), ("hw|hostdev-1", "Logitech USB Receiver")]
    has = {what: names for _page, what, names, _icon in win}
    assert has["Disks"] == ["win11.qcow2", "empty drive"] and has["Network"] == ["br0"] and has["Display and sound"] == ["SPICE", "VNC"]
    assert has["Memory"] == ["16 GiB"] and has["Processor"] == ["8 threads"] and has["Other devices"] == ["none"]
    none = details.short_list(ET.fromstring("<domain><devices/></domain>"), True)
    assert none[0][1] == "No passed-through hardware" and [x[:2] for x in none[1:]] == [x[:2] for x in win[2:]]      # the same places for every VM


def test_short_names_of_cards():
    assert details.plain_name("Advanced Micro Devices, Inc. [AMD/ATI] Navi 21 [Radeon RX 6800/6800 XT / 6900 XT]", "") == "Radeon RX 6800/6800 XT / 6900 XT"
    assert details.plain_name("Intel Corporation Ethernet Controller I225-V", "") == "Intel Ethernet Controller I225-V"


class Parts(menu.Menu):
    """The menu with one VM and only what rebuild_parts() uses."""
    def __init__(self):
        seen = self.seen = []
        self.parts = type("Rows", (list,), {})()
        self.parts_box = SimpleNamespace(on=False, get_visible=lambda: self.parts_box.on, set_visible=lambda on: setattr(self.parts_box, "on", on))
        self.parts_view = SimpleNamespace(get_selection=lambda: SimpleNamespace(unselect_all=lambda: setattr(self, "lit", None), select_path=lambda i: setattr(self, "lit", self.parts[i][0])))
        self.add_button = SimpleNamespace(set_visible=lambda on: setattr(self, "can_add", on))
        self.nodes = {}
        self.hosts, self.desks, self.data = {"qemu:///system": None}, {}, {"qemu:///system": dict(vms=[self.vm("", "u"), self.vm("", "w")])}
        self.fit_side = lambda: seen.append(self.parts_box.on)
        self.lists_shown = lambda: 2 if self.parts_box.on or self.shows_display() else 1

    def vm(self, _uri, uuid):
        return dict(name="v", uuid=uuid, state="running", short=[("hw|memory", "Memory", ["8 GiB"], "x"), ("group|disks", "Disks", [], "x")], hw=[("memory", "Memory", "x"), ("disk-sda", "Disk", "x")])


def test_the_column_stays_on_every_page():
    """What opens shows in the left window. The list and the column beside it don't change with it."""
    m = Parts()
    m.vm_now, first = ("qemu:///system", "u"), None
    for m.current in (f"screen|{AT}", f"power|{AT}", f"facts|{AT}", "vms|qemu:///system", "nets|qemu:///system", "prefs", "create|qemu:///system", "remote|0"):
        m.focus = m.focus_of(m.current)
        m.rebuild_parts()
        first = first or [r[0] for r in m.parts]
        assert m.parts_box.on and [r[0] for r in m.parts] == first, m.current
    assert all(m.seen)                              # the column was there each time that the widths were worked out


def test_the_column_beside_the_list_follows_the_cursor():
    m = Parts()
    m.current, m.focus = f"hw|{AT}|disk-sda", ("run", ())
    m.rebuild_parts()
    ids = [r[0] for r in m.parts]
    assert ids[0] == f"screen|{AT}" and m.lit == f"group|{AT}|disks", "a disk is in its group's line"
    # everything that This VM has can be reached from here: the rows of Display, and those of Details that are no branch and no part
    both = [i for i, parent, *_x in (*m.show_rows("qemu:///system", m.vm("", "u")), *m.vm_rows("qemu:///system", m.vm("", "u"))) if not i.startswith(("sep-", "group|", "hw|"))]
    assert not set(both) - set(ids) and len(set(ids)) == len(ids)
    m.vm_now = ("qemu:///system", "w")                      # the arrow keys moved on, and the page stays
    m.rebuild_parts()
    assert m.parts[0][0] == "screen|qemu:///system|w" and m.lit is None
    assert m.has_part(m.current) and not m.has_part(f"hw|{AT}|disk-sdb")


def test_the_cursor_stays_where_the_page_is_about_no_computer():
    m = Parts()
    m.nodes, m.last = {f"vm|{AT}": 1, "vm|qemu:///system|w": 1, "vms|qemu:///system": 1}, {}

    def came(node):
        m.current = node
        m.came_to(node)
        return m.chosen()
    assert came("vms|qemu:///system") is None
    assert came(f"screen|{AT}") == f"vm|{AT}" and m.lit_area() == "run"
    assert came("nets|qemu:///system") == came("prefs") == came("create|qemu:///system") == came("vms|qemu:///system") == f"vm|{AT}"
    m.pointed = "vm|qemu:///system|w"               # a click in the list
    assert came("prefs") == "vm|qemu:///system|w" and m.lit_area() == "pc"
    assert came(f"power|{AT}") == f"vm|{AT}", "a page about a VM takes the cursor there"
    m.pointed = "vms|qemu:///system"                # the line All VMs
    assert m.chosen() is None and came("vms|qemu:///system") is None


def test_which_pages_have_a_menu_inside_the_left_window():
    m = Parts()
    m.drafts = {"d": None}
    assert [m.focus_of(n)[0] for n in (f"screen|{AT}", f"hw|{AT}|memory", "vms|x", "create|x", "remote|0")] == ["run"] * 5
    assert m.focus_of("prefs") == ("pc", ()) and m.focus_of("nets|x") == ("net", ()) and m.focus_of("part|d|cpu") == ("set", ("draft", "d"))


def test_what_has_a_button_below_the_list_is_not_in_it():
    """The list of All VMs has computers only. Each button opens a page of that same screen, or it would vanish under the pointer."""
    m = menu.Menu()
    m.hosts, m.data = {"qemu:///system": None}, {"qemu:///system": dict(vms=[dict(uuid="u", name="v", state="running")])}
    m.cfg, m.here_row, m.drafts_kept, m.dos_rows = {"remotes": [dict(name="pc", host="h", type="rdp")]}, lambda _u: [], lambda _u: [], lambda _u: []
    assert [r[0] for r in m.rows_run()] == ["vms|qemu:///system", f"vm|{AT}"]
    assert [text for _key, text, _tip in menu.TOOLS] == ["Create", "Input", "RemoteDesktop", "RDP/VNC/SPICE", "AI", "Arrange", "Set Screens", "Kill All", "Clear Screens"]
    assert {menu.area_of(key) for key, *_x in menu.TOOLS} | {menu.area_of(page) for page in menu.TOOL_PAGES} == {"run"}


def test_the_columns_of_the_list_of_vms():
    m = menu.Menu()
    m.data = {"qemu:///system": dict(vms=[dict(uuid="u", name="Games  (old)", state="running", boot=True)])}
    m.vm = lambda uri, uuid: next(v for v in m.data[uri]["vms"] if v["uuid"] == uuid)
    assert m.vm_cells(f"vm|{AT}", "x") == ("Games  (old)", "running", "1")
    assert m.vm_cells("mesh|s|n", "Shop  (till)  (off)") == ("Shop  (till)", "off", "")
    assert m.vm_cells("here", "pc  (this computer)") == ("pc  (this computer)", "running", "")       # the bracket is no state
    assert m.vm_cells("later|d", "win11  (not built yet, Dec 23, 14:53)") == ("win11", "not built", "")     # the date would take the names' room
    assert m.vm_cells("meshin|s", "mesh.example.com  (not connected)") == ("mesh.example.com", "not connected", "")
    assert m.vm_cells("meshin|s|Shop", "Shop  (50 of 75 on)") == ("Shop", "50 of 75", "")


def test_launch_starts_only_what_is_off():
    m, did = Parts(), []
    m.go, m.power, m.say = lambda node: (did.append(node), setattr(m, "current", node)), lambda _uri, v, what: did.append(what), did.append
    m.nodes = {f"vm|{AT}": None, "here": None}
    m.current = "vms|qemu:///system"
    m.launch_chosen()
    assert len(did) == 1 and "first" in did[0], "nothing is chosen, so nothing may start"
    m.pointed = f"vm|{AT}"
    for state, then in (("shut off", ["start"]), ("crashed", ["start"]), ("paused", ["resume"]), ("running", []), ("starting", []), ("shutting down", [])):
        did.clear()
        m.vm = lambda _uri, uuid, state=state: dict(name="v", uuid=uuid, state=state)
        m.launch_chosen()
        assert did == [f"screen|{AT}", *then], state
    did.clear()
    m.pointed = "here"
    m.launch_chosen()
    assert did == ["desk"], "this computer runs already, so its screen opens"
    m.current, m.go = "create|x", did.append            # a page with changes that the person does not want to leave
    did.clear()
    m.vm = lambda _uri, uuid: dict(name="v", uuid=uuid, state="shut off")
    m.launch_vm("qemu:///system", "u")
    assert did == [f"screen|{AT}"]


def test_this_vm_is_a_switch():
    """Not pressed, as at the start: the left side shows the screen of the VM that has the cursor. Pressed: the information about it."""
    m, was = Parts(), []
    m.nodes = {f"vm|{AT}": 1, "vm|qemu:///system|w": 1, "vms|qemu:///system": 1, "here": 1}
    m.moving = 0
    m.last, m.show_tab, m.first_page = {}, lambda: None, lambda: "vms|qemu:///system"

    def go(node):
        was.append(node)
        m.current = node.replace("back|", "vms|")
        m.came_to(m.current)
    m.go, m.current = go, "vms|qemu:///system"
    assert m.live and m.follows() and m.main_page() == f"screen|{AT}", "the first VM at the start"
    m.show_main()
    assert m.current == f"screen|{AT}" and m.lit_area() == "run" and not m.follows() and m.on_main() and not m.moving
    m.pointed = "vm|qemu:///system|w"
    m.vm_now = ("qemu:///system", "w")
    assert m.follows()
    m.show_main()
    assert m.current == "screen|qemu:///system|w"
    m.pointed = "here"                              # this computer has a screen, too, but not in a window on a VM's monitor
    m.shows_here = lambda: False
    assert m.follows() and m.main_page() == "vms|qemu:///system"
    m.shows_here = lambda: True
    assert m.follows() and m.main_page() == "desk"
    m.show_main()
    assert m.current == "desk" and m.on_main() and not m.follows() and m.chosen() == "here"
    m.open_area("vm")
    assert m.current == "vms|qemu:///system" and not m.live and m.chosen() == "here", "the information about it"
    m.open_area("vm")
    assert m.current == "desk" and m.live
    m.open_area("vm")
    go("desk")                                      # Launch
    assert m.live
    assert m.lit_area() == "run" and m.live
    for page in ("ask", "prefs", "nets|qemu:///system", "create|qemu:///system"):
        go(page)
        m.pointed = f"vm|{AT}"
        assert not m.follows(), page
    m.vm_now = ("qemu:///system", "u")
    m.open_area("vm")                               # from another page it shows the information, too
    assert m.current == "vms|qemu:///system" and not m.live and m.lit_area() == "vm" and m.chosen() == f"vm|{AT}"
    m.pointed = "vm|qemu:///system|w"
    assert not m.follows()                          # the information changes in place
    m.pointed = f"vm|{AT}"
    m.open_area("vm")                               # let go
    assert m.current == f"screen|{AT}" and m.live and m.lit_area() == "run"
    m.open_area("vm")
    go(f"screen|{AT}")                              # Launch
    assert m.live and m.lit_area() == "run"
    m.open_area("vm")
    m.open_area("run")
    assert m.live and m.current == f"screen|{AT}"
    was.clear()
    m.open_area("run")
    assert not was, "the screen that shows already is not opened again"
    go("vms|qemu:///system")
    m.pointed = "vms|qemu:///system"                # the line All VMs is about all of them, and the next VM that is chosen shows its screen
    assert m.live and not m.follows() and m.on_main() and m.lit_area() == "run"
    m.open_area("vm")
    assert not m.live and m.chosen() == f"vm|{AT}"
    m.pointed = "vms|qemu:///system"
    m.open_area("run")
    assert m.current == f"screen|{AT}" and m.live


def test_shut_down_stops_only_what_runs():
    m, did, said = Parts(), [], []
    m.power, m.here_power, m.say = lambda _uri, v, what: did.append(what), did.append, said.append
    m.nodes, m.current = {f"vm|{AT}": 1, "here": 1, "mesh|s|n": 1, "later|d": 1}, "vms|qemu:///system"
    m.stop_chosen()
    assert not did and "first" in said[0], "nothing is chosen, so nothing may stop"
    m.pointed = f"vm|{AT}"
    for state, then in (("running", ["shutdown"]), ("shutting down", ["shutdown"]), ("shut off", []), ("crashed", []), ("paused", [])):
        did.clear()
        said.clear()
        m.vm = lambda _uri, uuid, state=state: dict(name="v", uuid=uuid, state=state)
        m.stop_chosen()
        assert did == then and bool(said) != bool(then), state
    m.pointed = "here"
    did.clear()
    m.stop_chosen()
    assert did == ["poweroff"]
    m.mesh_power = lambda sid, c, what: did.append((sid, what))
    m.mesh_computer = lambda _sid, _node: SimpleNamespace(on=True)
    m.pointed = "mesh|s|n"
    did.clear()
    m.stop_chosen()
    assert did == [("s", mesh.OFF)]
    m.mesh_computer = lambda _sid, _node: SimpleNamespace(on=False)
    for m.pointed in ("mesh|s|n", "later|d"):
        did.clear()
        said.clear()
        m.stop_chosen()
        assert not did and said, m.pointed


def test_each_list_keeps_its_cursor():
    """MeshCentral has a list of its own. A page about a computer brings the list that it is in, and other pages leave the list as it is."""
    m = Parts()
    m.retry_mesh = m.mesh_show = lambda *_: None
    m.search, m.cursors, m.cfg, m.last = SimpleNamespace(set_visible=lambda _on: None), {}, {"mesh": [{"id": "s", "name": "S"}]}, {}
    m.first_page, m.show_tab, m.moving = lambda: "vms|qemu:///system", lambda: None, 0
    m.rebuild_tree = lambda: setattr(m, "nodes", {f"vm|{AT}": 1, "vm|qemu:///system|w": 1} if m.listing == "vms" else {"mesh|s|a": 1, "mesh|s|b": 1})
    m.rebuild_tree()

    def go(node):
        m.current = node.replace("back|", "vms|")
        m.came_to(m.current)
    m.go = go
    go(f"screen|{AT}")
    m.open_area("mesh")
    assert m.current == "vms|qemu:///system" and m.lit_area() == "mesh" and m.chosen() is None and not m.follows()
    m.pointed = "mesh|s|b"
    go("create|qemu:///system")
    assert m.listing == "mesh" and m.lit_area() == "mesh" and m.chosen() == "mesh|s|b"
    go("nets|qemu:///system")
    assert m.lit_area() == "net" and m.listing == "mesh"
    m.open_area("run")
    assert m.current == f"screen|{AT}" and m.listing == "vms" and m.live
    go("mesh|s|a")                                  # Pause
    assert m.listing == "mesh" and m.chosen() == "mesh|s|a"
    m.pointed = "mesh|s|b"
    assert m.follows() and m.main_page() == "vms|qemu:///system", "another computer's screen does not open by itself"
    m.open_area("run")
    assert m.listing == "vms" and m.lit_area() == "run" and m.chosen() == f"vm|{AT}"
    m.open_area("mesh")
    assert m.chosen() == "mesh|s|b"


def test_a_click_on_a_running_vm_shows_its_screen(monkeypatch):
    """Whatever is open, also when that VM is chosen already. The arrow keys and a VM that is off leave the page open."""
    m, was, timers = Parts(), [], []
    monkeypatch.setattr(overview.GLib, "timeout_add", lambda _ms, fn: timers.append(fn) or 1)
    monkeypatch.setattr(overview.GLib, "source_remove", lambda _i: None)
    for name in ("follow_cursor", "clicked_vm"):
        setattr(m, name, MethodType(getattr(overview.OverviewPages, name), m))
    m.clicked_line, m.soon, m.naming, m.moving, m.last = "", 0, None, 0, {}
    m.show_tab, m.on_overview, m.advised, m.advice_subject = lambda: None, lambda: False, None, lambda: None
    m.nodes = {f"vm|{AT}": 1, "vm|qemu:///system|w": 1}
    states = {"u": "running", "w": "shut off"}
    m.vm = lambda _uri, uuid: dict(uuid=uuid, name=uuid, state=states[uuid])

    def go(node):
        was.append((node, m.moving))
        m.current = node
        m.came_to(node)
    m.go = go

    def click(uuid):
        m.pointed = f"vm|qemu:///system|{uuid}"
        m.clicked_vm(m.pointed)
        if timers:
            timers.pop()()
        timers.clear()
    for page in ("ask", "nets|qemu:///system", "create|qemu:///system", "remote|0", f"hw|{AT}|memory"):
        go(page)
        click("w")
        assert m.current == page, "off"
        click("u")
        assert was[-1] == (f"screen|{AT}", 0), "it is a step for the back arrow"
    m.live = False
    go("vms|qemu:///system")
    click("u")
    assert m.live and was[-1] == (f"screen|{AT}", 0), "This VM is let go"
    n = len(was)
    click("u")
    assert len(was) == n, "it shows already"
    go("ask")
    m.clicked_vm(f"vm|{AT}")
    m.pointed = "vm|qemu:///system|w"               # an arrow key right after the click
    timers.pop()()
    assert m.current == "ask" and not m.clicked_line


def test_a_click_in_the_list_keeps_what_was_chosen_for_new_vms():
    """Both are parts of the same window. The clicked line once had the same name as those choices, and creating a VM after a click would have failed."""
    from virtmenu import overview, vm_pages
    assert isinstance(vm_pages.VmPages.wanted, dict)
    assert not hasattr(overview.OverviewPages, "wanted")
