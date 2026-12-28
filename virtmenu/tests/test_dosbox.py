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
    with pytest.raises(dosbox.DosError):            # Virt Menu's own folder is in there, so the copy would never end
        dosbox.create({"name": "a", "c": str(home)}, "", "c")
    assert os.listdir(dosbox.home()) == []


# -- the menus

def test_nothing_shows_before_the_person_has_said_where_dosbox_is(home):
    pytest.importorskip("gi")
    pages = pytest.importorskip("virtmenu.dos_pages")
    from virtmenu import gpu
    dosbox.create({"name": "Game"}, "")
    w = types.SimpleNamespace(cfg={"dosbox": ""}, closed=False, dos=(), panes={}, current="", rebuild_tree=lambda: None, dos_busy=frozenset(), dos_said={})
    for name in ("dos_on", "dos_look", "dos_rows", "dos_state", "dos_machine"):
        setattr(w, name, types.MethodType(getattr(pages.DosPages, name), w))
    w.dos_look()
    assert not w.dos_on() and w.dos_rows(gpu.URI) == []
    w.cfg["dosbox"] = "/usr/bin/dosbox"
    w.dos_look()
    assert [(text, state) for _id, text, state in w.dos_rows(gpu.URI)] == [("Game  (shut off)", "shut off")] and w.dos_rows("qemu+ssh://elsewhere/system") == []


def test_a_dosbox_that_is_gone_is_named(home):
    assert "Computer > DOSBox" in dosbox.trouble("") and "not there" in dosbox.trouble(str(home / "dosbox"))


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
