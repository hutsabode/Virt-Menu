"""What is in a .zip file or a folder that is imported for DOSBox, which program of it starts, and that nothing lands outside the machine's folder."""
import os
import shutil
import stat
import struct
import zipfile
import zlib

import pytest

from virtmenu import dos_files as files
from virtmenu import dosbox


def packed(path, *names, **contents):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.writestr(name, contents.get("data", b"x"))
    return str(path)


def best(title, *names):
    return [x.name for x in files.programs([files.Item(n, 1, True) for n in names], title)][0]


@pytest.mark.parametrize("title, names, wanted", [
    ("doom", ("SETUP.EXE", "DOOM.EXE", "DM.EXE"), "DOOM.EXE"),
    ("Commander Keen (1990)", ("EDITOR.EXE", "KEEN4E.EXE", "START.BAT"), "KEEN4E.EXE"),
    ("CommanderKeen", ("ABC.EXE", "KEEN1.EXE"), "KEEN1.EXE"),
    ("commander", ("X.EXE", "COMMANDE.COM"), "COMMANDE.COM"),
    ("Prince of Persia", ("INTRO.EXE", "POP.EXE"), "POP.EXE"),
    ("Monkey Island 2", ("INTRO.EXE", "MI2.EXE"), "MI2.EXE"),
    ("civilization", ("SOUND.EXE", "CVLZTN.EXE", "ZOO.EXE"), "CVLZTN.EXE"),
    ("game", ("GAME.BAT", "OTHER.EXE"), "OTHER.EXE"),          # an .exe or .com is the default, and a .bat only without one
    ("game", ("INSTALL.EXE", "SUB/GO.EXE"), "SUB/GO.EXE"),
    ("setup", ("SETUP.EXE", "OTHER.EXE"), "SETUP.EXE"),        # the name decides, also here
    ("Reader Rabbit", ("READER.EXE", "ZZ.EXE"), "READER.EXE"),
    ("xyz", ("A/B/ONE.EXE", "TWO.EXE"), "TWO.EXE"),
])
def test_the_program_that_fits_the_name(title, names, wanted):
    assert best(title, *names) == wanted == best(title, *reversed(names))


def test_names_that_lead_elsewhere_stay_inside(tmp_path):
    path, to = packed(tmp_path / "a.zip", "../../up.txt", "/etc/passwd", "C:\\WIN\\X.TXT", "a/../../b.txt", "__MACOSX/x"), tmp_path / "to"
    to.mkdir()
    files.take(path, "", "", str(to))
    found = sorted(os.path.relpath(os.path.join(d, f), to) for d, _d, fs in os.walk(tmp_path) for f in fs if f != "a.zip")
    assert found == ["c/WIN/X.TXT", "c/a/b.txt", "c/etc/passwd", "c/up.txt"]


def test_a_link_is_left_out(tmp_path):
    info = zipfile.ZipInfo("LINK")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr(info, "/etc")
        z.writestr("A.EXE", "x")
    assert [x.name for x in files.listing(str(tmp_path / "a.zip"))] == ["A.EXE"]


def test_one_folder_around_everything_becomes_the_drive(tmp_path):
    path = packed(tmp_path / "Keen.zip", "Keen/KEEN.EXE", "KEEN/DATA/A.DAT")        # two spellings are one folder for DOS
    items = files.listing(path)
    assert files.root(items) == "Keen" and [x.name for x in items] == ["Keen", "Keen/DATA", "Keen/DATA/A.DAT", "Keen/KEEN.EXE"]
    assert files.command(files.likely(items, "Keen").name, "Keen") == "KEEN.EXE"
    assert os.path.exists(files.take(path, "", "", str(tmp_path))["c"] + "/KEEN.EXE")


def test_names_too_long_for_dos():
    assert files.command("My Game (1990)/GO.EXE") == "MYGAME~1\\GO.EXE"
    assert files.command("GAMES/doom.exe") == "GAMES\\DOOM.EXE" and files.short("README.HTML") == "README~1.HTM"


def test_only_what_was_marked(tmp_path):
    path = packed(tmp_path / "a.zip", "disc/game.cue", "disc/game.bin", "big.img", "sub/A.EXE", "box/x.conf", data=b"[cpu]\n")
    for name, kind, field, there in (("disc/game.cue", "cd", "d", ["game.bin", "game.cue"]), ("big.img", "disk", "c", ["big.img"]), ("sub", "folder", "c", ["c"])):
        to = tmp_path / kind
        to.mkdir()
        assert list(files.take(path, name, kind, str(to))) == [field] and sorted(os.listdir(to)) == there
    to = tmp_path / "conf"
    to.mkdir()
    assert files.take(path, "box/x.conf", "conf", str(to)) == {"conf": "[cpu]\n", "cwd": str(to / "files/box")}


def test_a_machine_from_a_zip_and_a_failed_one(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    path = packed(tmp_path / "a.zip", "A.EXE")
    m = dosbox.load(dosbox.create({"name": "a"}, "", fill=lambda where: files.take(path, "", "", where)))
    assert os.listdir(m["c"]) == ["A.EXE"] and dosbox.own_drives(m) == ["c"]
    (tmp_path / "bad.zip").write_bytes(b"PK\3\4 nothing")
    with pytest.raises(dosbox.DosError):
        dosbox.create({"name": "b"}, "", fill=lambda where: files.take(str(tmp_path / "bad.zip"), "", "", where))
    assert os.listdir(dosbox.home()) == [m["uuid"]]


def test_a_folder_looks_the_same(tmp_path):
    (tmp_path / "Doom" / "SUB").mkdir(parents=True)
    (tmp_path / "Doom" / "DOOM.EXE").write_bytes(b"x")
    items = files.entries(str(tmp_path / "Doom"))
    assert [(x.name, x.kind) for x in items] == [("SUB", "folder"), ("DOOM.EXE", "program")] and files.likely(items, "Doom", surely=True).name == "DOOM.EXE"


def collection(tmp_path):
    """A folder like the one in which files were missed: many .zip files, folders, and names of all kinds."""
    for n in range(300):
        packed(tmp_path / f"game{n:03}.zip", "RUN.EXE")
    for name in ("Keen", "Doom"):
        (tmp_path / name / "SUB").mkdir(parents=True)
        (tmp_path / name / f"{name}.EXE").write_bytes(b"x")
    for name in (b"caf\xe9.txt", b".hidden", b"zz.txt"):
        with open(os.path.join(os.fsencode(tmp_path), name), "w"):
            pass
    (tmp_path / "broken.zip").write_bytes(b"no zip")
    (tmp_path / "lost").symlink_to("/nowhere")
    (tmp_path / "round").symlink_to(tmp_path)
    return str(tmp_path)


def test_all_of_a_folder_is_there_and_no_zip_is_opened(tmp_path, monkeypatch):
    path = collection(tmp_path)
    monkeypatch.setattr(zipfile, "ZipFile", None)
    items = files.entries(path)
    assert sorted(x.name for x in items) == sorted(os.listdir(path)) and sum(x.kind == "zip" for x in items) == 301
    assert [x.kind for x in items].index("") == 304           # 301 .zip files and 3 folders come before all others
    found = files.near(path)
    assert "Keen/KEEN.EXE" in [x.name.replace("Keen.EXE", "KEEN.EXE") for x in found] and not any(x.name.startswith("round/") for x in found)
    assert files.likely(found, "games", surely=True) is None and files.likely([x for x in found if "Doom" not in x.name], "games", surely=True) is None and files.likely(found, "Keen", surely=True).name == "Keen/Keen.EXE"


def test_a_search_for_programs_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "NEAR", 10)
    for n in range(50):
        (tmp_path / f"d{n}" / "e").mkdir(parents=True)
    assert len(files.near(str(tmp_path))) == 50


def test_the_list_opens_a_folder_or_zip_only_when_asked(tmp_path, monkeypatch):
    pytest.importorskip("gi")
    from gi.repository import Gdk
    if not Gdk.Display.get_default():
        pytest.skip("needs a display")
    from virtmenu import dos_file_list
    path, read, real = collection(tmp_path), [], files.listing
    monkeypatch.setattr(files, "listing", lambda p, *a, **k: read.append(os.path.basename(p)) or real(p, *a, **k))
    box = dos_file_list.FileList()
    box.open(path)
    assert len(box.store) == 1 + len(os.listdir(path)) and not read and box.chosen is None and box.source == path
    assert {r[dos_file_list.ICON] for r in box.store if r[dos_file_list.NAME].endswith((".zip", "Keen"))} == {"folder"}

    def open_line(name):
        row = box._row(name)
        box.view.row_activated(row.path, box.view.get_column(0))
        return box._row(name)
    row = open_line("game007.zip")
    assert box.view.row_expanded(row.path) and read == ["game007.zip"]
    box.view.get_selection().select_iter(next(row.iterchildren()).iter)
    assert box.chosen.name == "RUN.EXE" and box.source == os.path.join(path, "game007.zip")
    box.view.get_selection().select_iter(row.iter)
    assert box.chosen is None and box.source == os.path.join(path, "game007.zip")        # the line itself is all that is in it
    open_line("broken.zip")
    assert "can't be read" in box.note.get_children()[0].get_text()
    assert box.mark("Doom/Doom.EXE") and box.chosen.name == "Doom/Doom.EXE" and box.source == path


@pytest.mark.parametrize("name, contents, folder, run, sure", [
    ("Keen (1990).zip", ("KEEN/GO.EXE", "KEEN/SETUP.EXE", "OTHER/KEEN.EXE", "read.txt"), "KEEN", "GO.EXE", True),       # the folder with the name of the .zip
    ("doom.zip", ("SETUP.EXE", "DM.COM", "DOOM.EXE", "SUB/A.EXE"), "", "DOOM.EXE", True),
    ("abc.zip", ("ONE.EXE", "TWO.EXE"), "", "ONE.EXE", False),
    ("abc.zip", ("RUN.EXE", "ABC1/ABC1.EXE", "INSTALL.EXE"), "", "RUN.EXE", True),         # the root directory goes before a better name further down
    ("abc.zip", ("START.BAT", "read.txt"), "", "START.BAT", False),
    ("abc.zip", ("SUB/ABC.EXE", "read.txt"), "", "SUB\\ABC.EXE", False),
    ("keen.zip", ("KEEN/pic.txt", "GAME.EXE"), "", "GAME.EXE", True),                      # that folder has no program
    ("abc.zip", ("WRAP/GAME.EXE", "WRAP/A/B.DAT"), "", "GAME.EXE", True),                  # one folder around everything is the drive itself
    ("setup.zip", ("SETUP.EXE", "OTHER.EXE"), "", "SETUP.EXE", True),
    ("abc.zip", ("read.txt",), "", "", False),
])
def test_what_a_mass_import_makes_of_a_zip(tmp_path, name, contents, folder, run, sure):
    p = files.plan(packed(tmp_path / name, *contents))
    assert (p.name, p.run, p.sure) == (folder, run, sure) and not p.broken and bool(p.note) != sure


def test_an_image_or_a_damaged_zip_in_a_mass_import(tmp_path):
    p = files.plan(packed(tmp_path / "a.zip", "disk.iso", "read.txt"))
    assert (p.kind, p.name, p.run, p.sure) == ("cd", "disk.iso", "", True)
    (tmp_path / "b.zip").write_bytes(b"no")
    packed(tmp_path / "c.zip")
    assert files.plan(str(tmp_path / "b.zip")).broken and files.plan(str(tmp_path / "c.zip")).broken


def test_a_mass_import_goes_on_after_a_failure_and_knows_what_it_made(tmp_path, monkeypatch):
    pytest.importorskip("gi")
    mass = pytest.importorskip("virtmenu.dos_mass")
    from virtmenu import dos_pages
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(mass.distro, "keyboard", lambda: ["us"])
    zips = tmp_path / "zips"
    zips.mkdir()
    for n in ("Keen (1990).zip", "Keen (1991).zip", "Doom.zip"):
        packed(zips / n, "GO.EXE")
    (zips / "bad.zip").write_bytes(b"no")

    class Window(dos_pages.DosPages):
        dos, current, said = [], "", []

        def bg(self, work, done=None, doing=None, failed=None):
            done(work())

        def go(self, node):
            self.current = node

        def say(self, text):
            self.said.append(text)

        def image_job(self, title, back):
            return dict(title=title, stop=False)

        def dos_look(self):
            self.dos = [(m, False) for m in dosbox.every()]
    w = Window()
    w.dos_mass(str(zips))
    lines = w.mass["lines"]
    assert [(x.name, x.on) for x in lines] == [("bad", False), ("Doom", True), ("Keen", True), ("Keen", True)]
    lines[0].on = True                          # the person may try it anyway
    w.mass_run(w.mass)
    assert [m["name"] for m, _on in w.dos] == ["Doom", "Keen", "Keen-2"] and {m["run"] for m, _on in w.dos} == {"GO.EXE"}
    assert min(lines, key=lambda x: x.order).name == "bad" and not lines[0].uuid and len(os.listdir(dosbox.home())) == 3
    w.dos_mass(str(zips))
    assert [x.on for x in w.mass["lines"]] == [False] * 4 and [x.state for x in w.mass["lines"]][1:] == ["Imported before"] * 3
    for x in w.mass["lines"]:
        x.on = True
    monkeypatch.setattr(files, "take_plan", lambda *_a: w.mass.update(stop=True) or {})
    w.mass_run(w.mass)                          # stopped during the first one, which is finished
    assert sum(bool(x.uuid) for x in w.mass["lines"]) == 1 and w.mass["phase"] == "done"


@pytest.mark.skipif(not shutil.which("7z"), reason="needs 7z")
def test_a_zip_from_dos_times(tmp_path):
    """PKZIP 1 packed with Shrink, which Python can't read. This one has only its simplest codes, of 9 bits for each byte."""
    data, bits, n = b"old text", 0, 0
    for c in data:
        bits, n = bits | c << n, n + 9
    small, name = bits.to_bytes((n + 7) // 8, "little"), b"POP\\NOTE.TXT"
    head = struct.pack("<5H3I2H", 10, 0, 1, 0, 0x1621, zlib.crc32(data), len(small), len(data), len(name), 0)
    first, table = b"PK\3\4" + head + name + small, b"PK\1\2" + struct.pack("<H", 10) + head + struct.pack("<HHHII", 0, 0, 0, 0, 0) + name
    (tmp_path / "old.zip").write_bytes(first + table + b"PK\5\6" + struct.pack("<4H2IH", 0, 0, 1, 1, len(table), len(first), 0))
    to = files.take(str(tmp_path / "old.zip"), "", "", str(tmp_path))["c"]
    assert open(os.path.join(to, "NOTE.TXT"), "rb").read() == data


def test_the_files_and_what_is_in_one_are_equally_wide(tmp_path):
    """In any window, also with long names, and with a file that is no .zip."""
    pytest.importorskip("gi")
    from gi.repository import Gdk, Gtk
    if not Gdk.Display.get_default():
        pytest.skip("needs a display")
    from virtmenu import cards, dos_file_list
    packed(tmp_path / ("long name " * 20 + ".zip"), "a very long name too " * 8 + ".exe")
    chooser, beside, window = Gtk.FileChooserWidget(), dos_file_list.ZipPreview(), Gtk.OffscreenWindow()
    chooser.set_current_folder(str(tmp_path))
    chooser.set_preview_widget(beside)
    chooser.set_preview_widget_active(True)
    cards.equal_sides(chooser, beside)
    window.add(chooser)
    window.show_all()
    both = beside.get_parent().get_parent()
    for wide in (650, 1200):
        for path in (str(next(tmp_path.iterdir())), "/etc/passwd"):
            assert beside.offer(path)
            window.set_size_request(wide, 400)
            for _ in range(200):
                Gtk.main_iteration_do(False)
            left, right = (w.get_allocated_width() for w in both.get_children() if w.get_visible())
            assert abs(left - right) <= 1 and chooser.get_allocated_width() <= wide, (wide, left, right)
    window.destroy()
