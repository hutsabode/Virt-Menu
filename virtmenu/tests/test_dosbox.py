"""DOSBox machines: their settings, the DOS commands of a start, what is imported, and that nothing shows before the person has said where DOSBox is.
The last part starts the real DOSBox, where there is one."""
import json
import os
import shutil
import struct
import subprocess
import time
import types

import pytest

from virtmenu import dosbox

OURS = "# mine\n[cpu]\n# a remark, cycles=1\ncycles=auto\n[autoexec]\nmount c ..\nc:\n"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    return tmp_path


def disk(path, start=b"", table=True, cylinders=60):
    """A hard disk image of 16 heads and 63 sectors. start: the program in its first sector."""
    total = cylinders * 16 * 63
    part = struct.pack("<8BII", 0x80, 1, 1, 0, 6, 15, 63, cylinders - 1, 63, total - 63) if table else bytes(16)
    path.write_bytes(start.ljust(446, b"\0") + part + bytes(48) + b"\x55\xaa" + bytes(total * 512 - 512))
    return str(path)


# -- the settings

def test_one_setting_changes_and_the_rest_stays():
    text = dosbox.put(OURS, "cpu", "cycles", "max")
    assert text == OURS.replace("cycles=auto", "cycles=max") and dosbox.get(text, "CPU", "Cycles") == "max"
    assert dosbox.get(OURS, "cpu", "core", "x") == "x"
    new = dosbox.put(OURS, "sdl", "output", "surface")
    assert dosbox.get(new, "sdl", "output") == "surface" and new.index("[sdl]") < new.index("[autoexec]")
    assert dosbox.commands(new) == ["mount c ..", "c:"]


def test_two_files_become_one_as_dosbox_reads_them():
    both = dosbox.join(OURS, "[cpu]\ncycles=fixed 9000\n[sdl]\nfullscreen=true\n[autoexec]\nGAME.EXE\n")
    assert dosbox.get(both, "cpu", "cycles") == "fixed 9000" and dosbox.get(both, "sdl", "fullscreen") == "true"
    assert dosbox.commands(both) == ["mount c ..", "c:", "GAME.EXE"] and "# mine" in both


def test_old_letters_survive(home):
    raw = b"[autoexec]\nREM \x81ber\n"          # a letter in DOS's own code, which is no UTF-8
    (home / "old.conf").write_bytes(raw)
    uuid = dosbox.create({"name": "x"}, dosbox.read_conf(home / "old.conf"))
    dosbox.save_conf(uuid, dosbox.conf(uuid))
    assert raw == open(os.path.join(dosbox.folder(uuid), "dosbox.conf"), "rb").read()


def test_a_new_file_has_no_remark_among_the_commands():
    assert dosbox.commands(dosbox.fresh_conf()) == []         # DOS would try to run it
    assert dosbox.get(dosbox.fresh_conf("de,us"), "dos", "keyboardlayout") == "gr" and dosbox.get(dosbox.fresh_conf("xx"), "dos", "keyboardlayout") == "auto"


@pytest.mark.parametrize("kind", ["classic", "x", "staging"])
def test_the_picture_comes_without_a_graphics_card(kind):
    text = dosbox.force("[sdl]\nfullscreen=true\noutput=opengl\n", kind, "held")
    assert dosbox.get(text, "sdl", "fullscreen") == "false" and "opengl" not in text
    # Found with DOSBox Staging 0.82.2 on Fedora 44: it wants a graphics card even for its plain output, unless it is told to draw by itself
    assert dosbox.get(text, "sdl", "texture_renderer") == ("software" if kind == "staging" else "")
    assert dosbox.get(text, *(("mouse", "mouse_capture") if kind == "staging" else ("sdl", "autolock"))) == ("onclick" if kind == "staging" else "true")


# -- the commands of a start

def machine(**fields):
    return {**dosbox.EMPTY, **fields}


def test_a_program_starts_in_its_own_folder():
    assert dosbox.starting("GAMES/DOOM/DOOM.EXE -skill 4") == ["cd \\GAMES\\DOOM", "DOOM.EXE -skill 4"]
    assert dosbox.starting("d:\\GO.BAT") == ["d:", "call GO.BAT"]         # without call, nothing after it would run


def test_folders_and_images_become_drives(home):
    floppy, cd, hard = home / "a b.img", home / "x.iso", disk(home / "c.img")
    floppy.write_bytes(bytes(1440 * 1024))
    cd.write_bytes(b"")
    assert dosbox.script(machine(a=str(floppy), c=str(home), d=str(cd), run="X.EXE", leave=True), ["set A=1"]) == [
        f'imgmount a "{floppy}" -t floppy', f'mount c "{home}"', f'imgmount d "{cd}" -t iso', "c:", "set A=1", "X.EXE", "exit"]
    assert dosbox.script(machine(c=hard), []) == [f'imgmount c "{hard}" -size 512,63,16,60', "c:"]


@pytest.mark.parametrize("kind, boot", [("classic", "boot -l c"), ("staging", "boot -l c"), ("x", "boot c:")])
def test_a_system_on_the_hard_disk(home, kind, boot):
    """DOSBox-X looks for an image with the name c after the other command. A loop inside script() once took the name kind for itself, so a drive in front is part of this test."""
    hard = disk(home / "c.img")
    assert dosbox.script(machine(c=hard, a=str(home), start="c"), [], kind)[-2:] == [f'imgmount 2 "{hard}" -size 512,63,16,60 -fs none', boot]


def test_a_system_on_a_floppy(home):
    floppy = home / "a.img"
    floppy.write_bytes(bytes(1440 * 1024))
    assert dosbox.script(machine(a=str(floppy), start="a"), []) == [f'boot "{floppy}"']


@pytest.mark.parametrize("fields", [dict(c="/not/there"), dict(start="a"), dict(start="c", c="/"), dict(d="/a%b")])
def test_what_cannot_start_says_why(fields):
    with pytest.raises(dosbox.DosError):
        dosbox.script(machine(**fields), [])


# -- images

def test_what_an_image_is(home):
    for name, size, kind in (("a.ima", 1440 * 1024, "floppy"), ("b.img", 360 * 1024, "floppy"), ("c.img", 1000 * 1024, "disk"), ("d.ISO", 5, "cd"), ("e.cue", 5, "cd"), ("f.conf", 5, "conf")):
        (home / name).write_bytes(bytes(size))
        assert dosbox.what_is(str(home / name)) == kind
    assert dosbox.what_is(str(home)) == "folder"


def test_an_image_of_another_kind_is_named(home):
    (home / "a.vmdk").write_bytes(b"KDMV" + bytes(100))
    (home / "b.img").write_bytes(bytes(100))
    assert "VMDK" in dosbox.doubt(str(home / "a.vmdk")) and dosbox.doubt(str(home / "b.img")) == "" and "not there" in dosbox.doubt(str(home / "c.img"))


def test_the_shape_of_a_disk_without_a_table(home):
    assert dosbox.geometry(disk(home / "a.img")) == (63, 16, 60) == dosbox.geometry(disk(home / "b.img", table=False))


@pytest.mark.skipif(not shutil.which("mdir"), reason="needs mtools")
def test_whether_a_floppy_has_a_system(home):
    path = home / "a.img"
    subprocess.run(["mformat", "-C", "-f", "1440", "-i", path, "::"], check=True)
    assert not dosbox.boots(str(path))
    (home / "IO.SYS").write_bytes(b"x")
    subprocess.run(["mcopy", "-i", path, home / "IO.SYS", "::"], check=True)
    assert dosbox.boots(str(path))
    path.write_bytes(bytes(510) + b"\x55\xaa" + bytes(1440 * 1024 - 512))       # an old game that needs no DOS
    assert dosbox.boots(str(path))
    path.write_bytes(bytes(1440 * 1024))
    assert not dosbox.boots(str(path))


# -- the machines

def test_an_import_leaves_the_original_alone(home):
    (home / "game").mkdir()
    (home / "game" / "GO.BAT").write_text("x")
    (home / "cd.bin").write_text("tracks")
    (home / "cd.cue").write_text('FILE "cd.bin" BINARY\n')
    uuid = dosbox.create({"name": "Game", "c": str(home / "game"), "d": str(home / "cd.cue")}, dosbox.fresh_conf(), "cd")
    m = dosbox.load(uuid)
    assert dosbox.own_drives(m) == ["c", "d"] and os.path.exists(os.path.join(m["c"], "GO.BAT")) and os.path.exists(os.path.join(dosbox.folder(uuid), "cd.bin"))
    assert [x["name"] for x in dosbox.every()] == ["Game"]
    dosbox.delete(uuid)
    assert dosbox.every() == [] and (home / "game" / "GO.BAT").exists() and (home / "cd.bin").exists()


def test_a_setup_that_has_its_own_drive_c_gets_no_other():
    assert dosbox.load(dosbox.create({"name": "a"}, OURS))["c"] == ""
    assert os.path.isdir(dosbox.load(dosbox.create({"name": "b"}, ""))["c"])


def test_a_failed_import_leaves_nothing(home):
    with pytest.raises(OSError):
        dosbox.create({"name": "a", "c": str(home / "missing.img")}, "", "c")
    with pytest.raises(dosbox.DosError):            # virtual-virtman's own folder is in there, so the copy would never end
        dosbox.create({"name": "a", "c": str(home)}, "", "c")
    assert os.listdir(dosbox.home()) == []


# -- the menus

def test_nothing_shows_before_the_person_has_said_where_dosbox_is(home):
    pytest.importorskip("gi")
    pages = pytest.importorskip("virtmenu.dos_pages")
    dosbox.create({"name": "Game"}, "")
    w = types.SimpleNamespace(cfg={"dosbox": ""}, closed=False, dos=(), panes={}, current="", rebuild_tree=lambda: None, dos_busy=frozenset(), dos_said={}, dos_looks=0, dos_read=pages.DosPages.dos_read)
    for name in ("dos_on", "dos_look", "dos_take", "dos_rows", "dos_machine"):
        setattr(w, name, types.MethodType(getattr(pages.DosPages, name), w))
    w.dos_look()
    assert not w.dos_on() and list(w.dos_rows()) == []
    w.cfg["dosbox"] = "/usr/bin/dosbox"
    w.dos_look()
    assert [text for _id, text, _icon in w.dos_rows()] == ["Game"]


def test_the_button_shows_the_first_machine_and_starts_nothing():
    pytest.importorskip("gi")
    menu = pytest.importorskip("virtmenu.menu")
    went = []
    w = types.SimpleNamespace(_quiet=False, dos=[({"uuid": "a"}, False), ({"uuid": "b"}, True)], go=went.append, show_list=lambda _which: None, show_tab=lambda: None)
    menu.Menu.open_tool(w, "dosbox", None)
    w.dos = []
    menu.Menu.open_tool(w, "dosbox", None)
    assert went == ["dos|a", "newdos"]         # w has no dos_start, so starting one would fail here


def starter(jobs, uuids="abc", on=""):
    """A window with these machines, whose jobs wait in a list until the test runs them."""
    pages = pytest.importorskip("virtmenu.dos_pages")

    class Window(pages.DosPages):
        cfg, dos_busy, dos_said, current = {"dosbox": "box"}, frozenset(), {}, ""
        dos = [({"uuid": u, "name": u}, u in on) for u in uuids]

        def go(self, node):
            self.current = node

        def rebuild_tree(self):
            pass
        dos_look = rebuild_tree

        def bg(self, fn, done, doing, failed):
            jobs.append(lambda: done(fn()))
    return Window()


def test_only_the_last_of_quick_double_clicks_counts(monkeypatch):
    """Without a question, and one that runs already is only shown."""
    pytest.importorskip("gi")
    jobs, began = [], []
    monkeypatch.setattr(dosbox, "start_alone", lambda uuid, _program: began.append(uuid))
    monkeypatch.setattr(dosbox, "start", lambda uuid, _program: began.append("beside " + uuid))
    w = starter(jobs, on="a")
    w.dos_start("a")
    assert not jobs and w.current == "dos|a"
    for uuid in "bcb":
        w.dos_start(uuid)
    for job in jobs:
        job()
    assert began == ["b"] and w.current == "dos|b" and not w.dos_busy and not w.dos_next
    w.dos_start("c", alone=False)
    jobs[-1]()
    assert began == ["b", "beside c"]


def test_nothing_closes_for_a_machine_that_cannot_start(home, monkeypatch):
    program = home / "dosbox"
    program.write_text("#!/bin/sh\necho DOSBox version 0.74\n")
    program.chmod(0o755)
    old, new = (dosbox.create({"name": n}, dosbox.fresh_conf()) for n in ("Old", "New"))
    dosbox.save({**dosbox.load(new), "start": "a"})          # from a floppy that is not there
    stopped = []
    monkeypatch.setattr(dosbox, "trouble", lambda _program: "")
    monkeypatch.setattr(dosbox, "running", lambda uuid: uuid == old)
    monkeypatch.setattr(dosbox, "stop", stopped.append)
    with pytest.raises(dosbox.DosError, match="floppy"):
        dosbox.start_alone(new, str(program))
    assert not stopped


def test_a_dosbox_that_is_gone_is_named(home):
    assert "Settings > DOSBox" in dosbox.trouble("") and "not there" in dosbox.trouble(str(home / "dosbox"))


# -- the real one

PROGRAMS = dosbox.programs() if shutil.which(dosbox.SCREEN) else []


@pytest.mark.skipif(not PROGRAMS, reason="needs DOSBox and Xvfb")
@pytest.mark.parametrize("program", PROGRAMS or [""])
def test_a_machine_runs_takes_keys_and_ends(home, monkeypatch, program):
    pytest.importorskip("Xlib")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    uuid = dosbox.create({"name": "Game"}, dosbox.fresh_conf())
    made = os.path.join(dosbox.load(uuid)["c"], "A")
    dosbox.start(uuid, program)
    try:
        assert dosbox.running(uuid)
        with pytest.raises(dosbox.DosError):
            dosbox.delete(uuid)
        with dosbox.connect(uuid) as s:
            s.settimeout(5)
            kind, w, h = json.loads(s.makefile().readline())
            assert kind == "size" and w >= 320 and h >= 200
            until = time.monotonic() + 15       # DOS may still be reading its commands
            while not any(x.lower() == "a" for x in os.listdir(os.path.dirname(made))) and time.monotonic() < until:
                for code in (50, 32, 57, 30, 28):       # M D space A Enter
                    s.sendall(json.dumps(["key", code, True]).encode() + b"\n" + json.dumps(["key", code, False]).encode() + b"\n")
                    time.sleep(0.06)
                time.sleep(0.5)
            assert [x.lower() for x in os.listdir(os.path.dirname(made))] == ["a"]
    finally:
        dosbox.stop(uuid)
    assert not dosbox.running(uuid) and dosbox.state(uuid) == {"ended": ""}
    dosbox.delete(uuid)


# A DOS program that creates OUT.TXT, writes "saved" into it, and then goes on forever with the file still open
WRITER = bytes.fromhex("b43c31c9ba1701cd2189c3b440b90500ba1f01cd21ebfe") + b"OUT.TXT\0saved"


@pytest.mark.skipif(not PROGRAMS, reason="needs DOSBox and Xvfb")
@pytest.mark.parametrize("program", PROGRAMS or [""])
def test_another_machine_takes_the_place_and_what_was_written_stays(home, monkeypatch, program):
    pytest.importorskip("Xlib")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    old, new = (dosbox.create({"name": n}, dosbox.fresh_conf()) for n in ("Old", "New"))
    m = dosbox.load(old)
    with open(os.path.join(m["c"], "WRITER.COM"), "wb") as f:
        f.write(WRITER)
    dosbox.save({**m, "start": dosbox.OWN, "run": "WRITER.COM"})

    def out():
        return next((os.path.join(m["c"], x) for x in os.listdir(m["c"]) if x.lower() == "out.txt"), None)
    try:
        dosbox.start(old, program)
        until = time.monotonic() + 15
        while not out() and time.monotonic() < until:
            time.sleep(0.05)
        time.sleep(0.5)                         # from creating the file to writing into it
        dosbox.start(new, program)
        begun = time.monotonic()
        dosbox.stop(new)                        # DOSBox 0.74 does not hear the first word this early
        assert time.monotonic() - begun < 4
        dosbox.start_alone(new, program)
        assert dosbox.running(new) and not dosbox.running(old) and dosbox.state(old) == {"ended": ""}
        with open(out(), "rb") as f:
            assert f.read() == b"saved"
    finally:
        for uuid in (old, new):
            dosbox.stop(uuid)


def test_the_machines_are_in_the_second_column(monkeypatch):
    """Not among the VMs. A click only shows one, Enter or a double click runs it, Edit opens its settings, and Edit File the whole file."""
    pytest.importorskip("gi")
    from gi.repository import Gdk, Gtk
    if not Gdk.Display.get_default():
        pytest.skip("needs a display")
    dos_list, menu, pages = (pytest.importorskip(f"virtmenu.{x}") for x in ("dos_list", "menu", "dos_pages"))
    monkeypatch.setattr(dos_list, "WAIT", 1)

    class Window(menu.Menu, pages.DosPages):
        cfg, current, nodes, went, ran = {"dosbox": "box"}, "dos|b", {"vm|x|y": 1}, [], []
        dos = [({"uuid": u, "name": u.upper()}, u == "c") for u in "abc"]

        def go(self, node):
            self.current = node
            self.fill_dos_list()
            self.went.append(node)
        show_main = go

        def dos_start(self, uuid):
            self.ran.append(uuid)

    def wait():
        until = time.monotonic() + 0.1
        while time.monotonic() < until:
            Gtk.main_iteration_do(False)
    w = Window()
    w.make_dos_list(menu.lean_tree, menu.GAP)
    w.fill_dos_list()
    assert [r[1] for r in w.dos_store] == ["A", "B", "C  (running)"] and w.dos_marked() == "dos|b" and w.dos_box.get_visible()
    w.dos_tree.get_selection().select_path(0)
    w.dos_edit.get_children()[0].get_child().clicked()                         # at once, before the screen of the marked one shows
    wait()
    assert w.went == ["dosset|a"] and not w.ran
    w.dos_edit.get_children()[1].get_child().clicked()
    assert w.went.pop() == "dosconf|a"
    w.dos_tree.get_selection().select_path(2)
    wait()
    assert w.went[1:] == ["dos|c"] and not w.ran
    w.dos_tree.row_activated(Gtk.TreePath(0), w.dos_tree.names)
    wait()
    assert w.ran == ["a"]
    w.dos = w.dos[1:]                           # one was deleted: the mark stays with its machine
    w.fill_dos_list()
    assert w.dos_marked() == "dos|c" and w.dos_tree.get_selection().get_selected_rows()[1][0].get_indices() == [1]
    w.pointed = "vm|x|y"                        # a click on a VM
    w.fill_dos_list()
    assert not w.dos_box.get_visible() and w.dos_marked() is None


def test_a_look_at_the_machines_reads_only_what_changed(monkeypatch):
    """The window looks each second, and a mass import can make thousands of machines. A change must show all the same, also one by another program."""
    one, two = (dosbox.create({"name": n, "start": dosbox.OWN}, "") for n in ("One", "Two"))
    assert [m["name"] for m in dosbox.every()] == ["One", "Two"]
    read, load = [], dosbox.load
    monkeypatch.setattr(dosbox, "load", lambda u: read.append(u) or load(u))
    dosbox.every()[0]["name"] = "changed, but not saved"
    assert [m["name"] for m in dosbox.every()] == ["One", "Two"] and read == []
    path = os.path.join(dosbox.folder(two), "machine.json")
    with open(path) as f:
        text = f.read()
    with open(path, "w") as f:                  # in place, as an editor may do it
        f.write(text.replace("Two", "Other"))
    assert [m["name"] for m in dosbox.every()] == ["One", "Other"] and read == [two]
    # Asking whether one runs leaves nothing behind
    assert not dosbox.running(one) and not os.path.exists(dosbox.run_path(one))
    dosbox.delete(one)
    assert [m["name"] for m in dosbox.every()] == ["Other"]


def test_a_look_that_is_older_than_another_one_changes_nothing():
    """The regular look goes on beside the window. A machine that was started meanwhile must not seem to have ended, which would close its screen."""
    pytest.importorskip("gi")
    pages = pytest.importorskip("virtmenu.dos_pages")
    jobs, found = [], []

    class Window(pages.DosPages):
        cfg, closed, current, panes = {"dosbox": "box"}, False, "", {}
        dos_read = staticmethod(lambda: list(found))

        def bg(self, fn, done=None, doing=None, failed=None):
            answer = fn()
            jobs.append(lambda: done(answer))

        def rebuild_tree(self):
            pass
    w, game = Window(), {"uuid": "a", "name": "A"}
    found[:] = [(game, False)]
    assert w.dos_look_aside() and w.dos_look_aside() and len(jobs) == 1     # one at a time, and the timer goes on
    found[:] = [(game, True)]
    w.dos_look()                                # right after the start
    jobs.pop()()
    assert w.dos == [(game, True)]
    found[:] = [(game, False)]
    w.dos_look_aside()
    jobs.pop()()
    assert w.dos == [(game, False)]             # and one that is not outdated counts
