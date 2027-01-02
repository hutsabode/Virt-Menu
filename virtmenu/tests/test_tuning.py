"""The small settings under Settings: that each one is really read where the program works, and that nothing changes for who changes nothing."""
import ast
import importlib
import json
import os
import pathlib
import subprocess
import sys
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from virtmenu import core, gpu, menu, newvm, tuning

HERE = pathlib.Path(tuning.__file__).parent
ALL = list(tuning.every())
TREES = {p.stem: ast.parse(p.read_text(encoding="utf-8")) for p in HERE.glob("*.py")}       # read once, because there are many modules and many settings

NAMES = {p.stem: p.read_text(encoding="utf-8") for p in HERE.glob("*.py")}


@pytest.fixture(autouse=True)
def as_before():
    """Every test leaves the modules with their usual values."""
    tuning.apply({})
    yield
    tuning.apply({})


def other(s):
    """A value that is not the usual one, as the person would choose it."""
    now = tuning.shown(s, s.usual)
    if s.kind == "number":
        return s.high if now != s.high else s.low
    return {"choice": next((v for v, _w in s.choices if v != now), None), "check": now is False, "colour": (0.1, 0.2, 0.3), "folder": "~/shots"}[s.kind]


@pytest.mark.parametrize("s", ALL, ids=lambda s: s.name)
def test_each_setting_has_a_sensible_line(s):
    importlib.import_module("virtmenu." + s.name.split(".")[0])      # found() looks into the module, and when this file runs by itself nothing has loaded it yet
    tuning.found(s)                             # fills in what is usual
    usual = tuning.shown(s, s.usual)
    assert tuning.fits(s, s.usual), "the usual value is one that can be chosen"
    if s.kind == "number":
        assert s.low < s.high and s.low <= usual <= s.high
    # what is saved is read back as the same, and the code gets a whole number where it had one
    value = tuning.meant(s, other(s))
    assert tuning.fits(s, json.loads(json.dumps(value)))
    if s.kind == "number" and isinstance(s.usual, int) and float(s.step * s.per).is_integer():
        assert isinstance(value, int)
    if s.warn:
        assert not s.warn(usual if s.kind != "colour" else s.usual), "nobody is warned of what is usual"
    tuning.words(s, value)


@pytest.mark.parametrize("s", ALL, ids=lambda s: s.name)
def test_each_setting_is_read_while_the_program_works(s):
    """The name must be used inside of a function's body, and not only when the module is loaded or as the default of a parameter. A copy in another module must be named."""
    module, *_inside, name = s.name.split(".")

    def reads(tree):
        """Whether a function reads the name when it is called."""
        for f in ast.walk(tree):
            if isinstance(f, (ast.FunctionDef, ast.Lambda)):
                for part in f.body if isinstance(f.body, list) else [f.body]:
                    if any(isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load) or isinstance(n, ast.Attribute) and n.attr == name for n in ast.walk(part)):
                        return True
        return False
    trees = {k: t for k, t in TREES.items() if name in NAMES[k]}
    assert any(reads(trees[m]) for m in (module, *s.also))
    for n in ast.walk(trees[module]):
        if isinstance(n, ast.arguments):
            assert not any(isinstance(d, ast.Name) and d.id == name for d in (*n.defaults, *n.kw_defaults) if d), "a default is worked out only once"
    copies = {stem for stem, tree in trees.items() for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.level == 1 and n.module == module and any(a.name == name for a in n.names)}
    assert copies == set(s.also)


def test_names_are_there_once_and_pages_have_a_place_in_the_list():
    assert len({s.name for s in ALL}) == len(ALL) > 70
    app = SimpleNamespace(hosts={gpu.URI: SimpleNamespace(label="This computer", local=True)}, data={gpu.URI: dict(pools=[dict(name="default", active=True)], vms=[], nets=[])}, problems=[])
    rows = list(menu.Menu.rows_pc(app))
    ids = [r[0] for r in rows]
    assert len(set(ids)) == len(ids)
    assert {i.split("|")[1] for i in ids if i.startswith("tune|")} == set(tuning.GROUPS)
    # every row stands below one that was there before it, and exactly the categories are bold and have an icon
    for n, (i, parent, _text, icon) in enumerate(rows):
        assert parent is None or parent in ids[:n]
        assert bool(icon) == menu.is_heading(i) == (parent is None)
        assert menu.area_of(i) == "pc", "or the list would go away with the click"
    # what has a button of its own is not repeated
    assert not {i.split("|")[0] for i in ids} & {k for k, *_x in menu.TOOLS}


def test_several_computers_and_one_that_does_not_answer():
    far = "qemu+ssh://far/system"
    app = SimpleNamespace(hosts={gpu.URI: SimpleNamespace(label="Here", local=True), far: SimpleNamespace(label="Far", local=False)},
                          data={gpu.URI: dict(pools=[], vms=[], nets=[]), far: "no route"}, problems=[1, 2])
    rows = {i: (parent, text) for i, parent, text, _icon in menu.Menu.rows_pc(app)}
    assert rows[f"hosterr|{far}"] == ("cat|computer", "Far: not connected") and f"pools|{far}" not in rows
    assert rows[f"pools|{gpu.URI}"] == ("cat|files", "Storage: Here") and rows["problems"][1] == "Problems found  (2)"


def test_values_go_into_every_copy_and_back():
    from virtmenu import look
    tuning.apply({"look.LEAST_CHARS": 25, "all_off.WAIT": 600, "look.RED": [0, 0, 1]})
    assert look.LEAST_CHARS == menu.LEAST_CHARS == 25 and look.RED == (0, 0, 1)
    from virtmenu import all_off
    assert all_off.Countdown({}).left() > 590 and "10 minutes" in all_off.kill_tip()
    tuning.apply({})
    assert look.LEAST_CHARS == menu.LEAST_CHARS == 18 and "5 minutes" in all_off.kill_tip()


@pytest.mark.parametrize("bad", [None, [], {"all_off.WAIT": "soon"}, {"all_off.WAIT": -4}, {"all_off.WAIT": True}, {"look.RED": [1, 2]}, {"newvm.CACHE": "fast"}, {"no.SUCH": 1}])
def test_a_file_with_nonsense_changes_nothing(bad):
    tuning.apply(bad)
    assert all(tuning.found(s) == s.usual for s in ALL)


def test_a_new_vm_is_as_before_until_something_is_chosen():
    assert not any(newvm.disk().values()) and newvm.machine("current", False) == []
    assert core.opts(newvm.network("", "network=default")) == "" and newvm.network("rtl8139", "bridge=br0")["model"] == "rtl8139"
    assert core.opts(core.disk_type({"bus": "nvme"})) == "bus=nvme,serial=virtmenu"


def test_the_choices_for_new_vms():
    newvm.NIC, newvm.QUEUES, newvm.BALLOON, newvm.CLOCK = "virtio", 4, "none", "utc"
    assert core.opts(newvm.network("", "network=default")) == "model=virtio,driver.queues=4"
    assert core.opts(newvm.network("e1000", "network=default")) == "model=e1000", "what the machine needs counts, and it has no queues"
    assert "--memballoon" not in newvm.machine("dos", False)
    assert "--clock" in newvm.machine("current", False) and "--clock" not in newvm.machine("current", True)


def virt_install():
    """Whether virt-install and a libvirt answer here."""
    try:
        return subprocess.run(["virt-install", "--connect", "test:///default", "--version"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.mark.skipif(not virt_install(), reason="needs virt-install")
def test_virt_install_understands_all_of_it():
    """virt-install turns the options into the definition that they stand for. libvirt's own test driver is enough for that."""
    newvm.CACHE, newvm.IO, newvm.DISCARD, newvm.ZEROES, newvm.NIC, newvm.QUEUES = "none", "native", "unmap", "unmap", "virtio", 2
    newvm.BALLOON, newvm.RNG, newvm.WATCHDOG, newvm.CRASH, newvm.CLOCK, newvm.SHARES, newvm.BOOT_MENU = "none", "none", "poweroff", "preserve", "localtime", False, 5
    got = subprocess.run(["virt-install", "--connect", "test:///default", "--name", "x", "--memory", "512", "--osinfo", "detect=on,require=off", "--import",
                          "--disk", core.opts({"path": "/default-pool/new.qcow2", "size": 1, "format": "qcow2", **core.disk_type({"bus": "virtio"})}),
                          "--network", "network=default," + core.opts(newvm.network("", "network=default")), *newvm.machine("current", False), "--dry-run", "--print-xml"],
                         capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stderr
    root = ET.fromstring(got.stdout)
    assert {k: root.find("devices/disk/driver").get(k) for k in ("cache", "io", "discard", "detect_zeroes")} == dict(cache="none", io="native", discard="unmap", detect_zeroes="unmap")
    assert root.find("devices/interface/driver").get("queues") == "2" and root.find("devices/memballoon").get("model") == "none" and root.find("devices/rng") is None
    assert root.find("devices/watchdog").get("action") == "poweroff" and root.findtext("on_crash") == "preserve" and root.find("clock").get("offset") == "localtime"
    assert root.find("memoryBacking/nosharepages") is not None and root.find("os/bootmenu").attrib == dict(enable="yes", timeout="5000")


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a screen")
def test_every_page_can_be_made_saved_and_put_back():
    """In a program of its own, because the settings of the window count for all of GTK."""
    code = """
import gi
gi.require_version("Gdk", "3.0")          # a computer with GTK 4 as well would take its Gdk first
gi.require_version("Gtk", "3.0")
from types import SimpleNamespace
from virtmenu import tuning, tuning_pages
from tests.test_tuning import other
class App(tuning_pages.TuningPages):
    cfg, said = dict(tuned={}), ""
    save = use_tuned = lambda self: None
    def say(self, text): self.said = text
tuning.apply({})
app, made = App(), []
real = tuning_pages.Field
tuning_pages.Field = lambda f, s: made.append(real(f, s)) or made[-1]
pages = [app.page_tune(g) for g in tuning.GROUPS]       # kept, because GTK takes a page apart that nobody holds
app.save_tuned(made)
assert app.cfg["tuned"] == {}, "a page that is only looked at changes nothing"
for x in made:
    x.set(other(x.s))
    assert not x.s.warn or x.warning.get_text() == x.s.warn(x.get()), x.s.name
app.save_tuned(made)
kept = app.cfg["tuned"]
assert set(kept) == {x.s.name for x in made}, {x.s.name for x in made} ^ set(kept)
assert all(tuning.fits(x.s, kept[x.s.name]) for x in made)
for x in made:
    x.to_usual()
app.save_tuned(made)
assert app.cfg["tuned"] == {} and all(tuning.found(x.s) == x.s.usual for x in made), [x.s.name for x in made if tuning.found(x.s) != x.s.usual]
print("fine")
"""
    got = subprocess.run([sys.executable, "-c", code], cwd=HERE.parent, capture_output=True, text=True, timeout=60)
    assert got.stdout.strip() == "fine", got.stderr


@pytest.mark.parametrize("whole, most", [(1000, 500), (920, 460), (600, 140), (300, 96)])
def test_a_page_keeps_its_height_in_a_small_window(whole, most):
    assert menu.under_height(whole) == most


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a screen")
def test_names_in_the_list_are_broken_where_the_room_ends():
    """All the letters stay, and only the spaces at the breaks go."""
    code = """
import gi
gi.require_version("Gdk", "3.0")          # a computer with GTK 4 as well would take its Gdk first
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
from virtmenu import menu
w = Gtk.Label()
for name in ("Next VM", "Speicher für Größen und Töne", "Averylongnamewithoutaspace"):
    for bold in (False, True):
        assert menu.broken(w, name, bold, 2000) == name
        lines = menu.broken(w, name, bold, 60).split("\\n")
        assert len(lines) > (name != "Next VM") and "".join(lines).replace(" ", "") == name.replace(" ", "")
print("fine")
"""
    got = subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=HERE.parent, capture_output=True, text=True, timeout=60)
    assert got.stdout.strip() == "fine", got.stderr


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a screen")
def test_a_long_name_has_room_for_all_its_lines():
    """In a plain list, such as that of the VMs. At some widths the last line of a long name was cut off, because GTK was told that there is more room than there was."""
    code = """
import gi
gi.require_version("Gdk", "3.0")          # a computer with GTK 4 as well would take its Gdk first
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk, Pango
from virtmenu import menu
store = Gtk.TreeStore(str, str, str)
store.append(None, ("a", "ubuntu-studio-26.04-NVIDIA", ""))
tree = menu.lean_tree(store, headed=True)
tree.set_show_expanders(False)
win = Gtk.OffscreenWindow()
win.add(tree)
win.show_all()
col, seen = tree.names, set()
text = col.get_cells()[0]
for wide in range(90, 260, 3):
    tree.set_size_request(wide, 200)
    win.resize(wide, 200)
    loop = GLib.MainLoop()
    GLib.timeout_add(30, loop.quit)
    loop.run()
    path = Gtk.TreePath.new_first()
    look = tree.create_pango_layout(store[path][1])
    look.set_wrap(Pango.WrapMode.WORD_CHAR)
    look.set_width((tree.get_cell_area(path, col).width - 2 * text.get_padding()[0]) * Pango.SCALE)
    lines = look.get_line_count()
    seen.add(lines)
    assert tree.get_background_area(path, col).height >= look.get_pixel_size()[1] + 2 * text.get_padding()[1], (wide, lines)
assert len(seen) > 1, seen
print("fine")
"""
    got = subprocess.run([sys.executable, "-W", "ignore", "-c", code], cwd=HERE.parent, capture_output=True, text=True, timeout=60)
    assert got.stdout.strip() == "fine", got.stderr
