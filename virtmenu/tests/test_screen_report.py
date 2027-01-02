"""The button Debug, which copies a report about the open screen. See virtmenu/screen_report.py."""
import inspect
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from virtmenu import debug, notebook, sound_graph

screen_report = pytest.importorskip("virtmenu.screen_report")
HERE = Path(debug.__file__).parent


def test_every_part_that_a_page_asks_for_is_there():
    named = {name for areas in (*screen_report.AREAS.values(), *screen_report.VM_PAGES.values()) for name in areas} | {"vm"}
    for name in named:
        assert callable(getattr(screen_report.ScreenReport, f"part_{name}")), name


def test_every_page_in_the_table_exists():
    pages = {name for f in HERE.glob("*.py") for name in re.findall(r"def page_(\w+)\(self", f.read_text())}
    for name in [*(k for kinds in screen_report.AREAS for k in kinds), *screen_report.VM_PAGES, *screen_report.NOTES]:
        assert name.replace("-", "_") in pages, name


def test_a_screen_gets_its_own_parts_and_any_other_page_none():
    app = SimpleNamespace(vm=lambda _uri, uuid: uuid == "u")
    areas = lambda node: screen_report.ScreenReport.debug_areas(app, node.split("|")[0], node.split("|")[1:])
    assert areas("soundgraph") == ("sound",) and areas("gpu-home") == ("gpu",)
    assert areas("gpu|here|u") == ("vm", "gpu") and areas("gpuview|here|u") == ("vm",), "a VM's page, and its display in full screen"
    assert areas("home") == () and areas("a page of tomorrow") == ()


def test_one_part_that_hangs_or_fails_leaves_the_others():
    began = time.monotonic()
    got = dict(screen_report.collect([("good", lambda: "fine"), ("bad", lambda: 1 / 0), ("slow", lambda: time.sleep(20)), ("empty", lambda: "")], wait=0.3))
    assert time.monotonic() - began < 5
    assert got["good"] == "fine" and "ZeroDivisionError" in got["bad"] and "no answer" in got["slow"] and got["empty"] == "(nothing)"


def test_settings_lose_what_lets_somebody_in():
    text = str(screen_report.plain({"host": "a", "password": "x1", "list": [{"api_token": "x2", "port": 5}], "in": {"Code": "x3"}, "serial": "x4"}))
    assert not re.search(r"x\d", text) and "'port': 5" in text


def test_other_computers_and_accounts_are_replaced():
    words = screen_report.strangers(["qemu:///system", "qemu+ssh://Anna@Cellar:22/system", "qemu+ssh://virtmenu@attic/system"], [{"host": "office", "user": "bert"}])
    text = debug.clean("Anna at Cellar, attic, bert at office, /var/lib/virtmenu", words)
    assert not re.search("Anna|Cellar|attic|bert|office", text) and "/var/lib/virtmenu" in text


def test_notes_are_in_no_report(monkeypatch):
    monkeypatch.setattr(notebook, "read", lambda: {"computers": {"here": {"client": "Meyer", "text": "two lines\nof Meyer"}}, "done": [{"client": "", "what": "New disk"}]})
    text = screen_report.without_notes("Client | Meyer\nMeyers stays\nNotes | two lines / of Meyer\n- New disk")
    assert "New disk" not in text and "two lines" not in text and "Client | (a note)" in text and "Meyers stays" in text


def test_a_test_versions_number_is_no_address():
    text = debug.clean("virtual-virtman 1.124.2.5 at 10.1.2.3")
    assert "1.124.2.5" in text and "10.1.2.3" not in text


def test_the_log_keeps_older_errors(monkeypatch):
    monkeypatch.setattr(screen_report, "LINES", 2)
    lines = ["2027-01-01 10:00:00,000 ERROR old fault", "ValueError: this", "2027-01-01 10:00:01,000 INFO dull", "2027-01-01 10:00:02,000 INFO new", "2027-01-01 10:00:03,000 INFO newest"]
    text = screen_report.recent_log("\n".join(lines))
    assert "old fault" in text and "ValueError: this" in text and "dull" not in text and text.endswith("newest")


def run(version, hour, lines):
    return "\n".join([f"2027-01-01 {hour}:00:00,000 INFO virtual-virtman {version} started, Python 3.14", *(f"2027-01-01 {hour}:00:01,000 INFO {version} line {i}" for i in range(lines))]) + "\n"


def test_the_run_before_shows_how_it_ended_and_its_version():
    text = screen_report.run_before(run("1.1.0.1", 10, 5) + run("1.1.0.2", 11, 100) + run("1.1.0.3", 12, 300), crashes="")
    assert "virtual-virtman 1.1.0.2 started" in text and "1.1.0.2 line 99" in text and "1.1.0.2 line 40" in text and "1.1.0.2 line 39\n" not in text
    assert "1.1.0.1" not in text and "1.1.0.3" not in text


def test_the_run_before_is_not_shown_twice():
    log = run("1.1.0.2", 11, 100) + run("1.1.0.3", 12, 50)
    text = screen_report.run_before(log, crashes="")
    assert "1.1.0.2 started" in text and "in the log below" in text and "line 99" not in text and "1.1.0.2 line 99" in screen_report.recent_log(log)


def test_without_a_run_before_it_says_so():
    assert "none" in screen_report.run_before(run("1.1.0.3", 12, 5), crashes="") and "doesn't go back" in screen_report.run_before("2027-01-01 12:00:00,000 INFO x\n", crashes="")


def test_a_crash_of_the_run_before_is_told():
    crashes = "-- started 2027-01-01 10:00:00\nold crash\n-- started 2027-01-01 11:00:00\nFatal Python error: Segmentation fault\n-- started 2027-01-01 12:00:00\n"
    text = screen_report.run_before(run("1.1.0.2", 11, 3) + run("1.1.0.3", 12, 300), crashes)
    assert "Segmentation fault" in text and "old crash" not in text
    quiet = screen_report.run_before(run("1.1.0.2", 11, 3) + run("1.1.0.3", 12, 300), "-- started 2027-01-01 11:00:00\n-- started 2027-01-01 12:00:00")
    assert "broke down" not in quiet, "a run that only ended has nothing there"


def test_the_run_before_is_found_in_older_files(tmp_path, monkeypatch):
    log = tmp_path / "virtmenu.log"
    monkeypatch.setattr(debug, "LOG", str(log))
    monkeypatch.setattr(debug, "FOLDER", str(tmp_path))
    whole = (run("1.1.0.2", 11, 100) + run("1.1.0.3", 12, 300)).splitlines(True)
    for name, part in (("virtmenu.log.2", whole[:50]), ("virtmenu.log.1", whole[50:150]), ("virtmenu.log", whole[150:])):
        (tmp_path / name).write_text("".join(part))
    text = screen_report.run_before()
    assert "1.1.0.2 started" in text and "1.1.0.2 line 99" in text


def test_the_administrators_part_has_only_what_matters_here():
    report = debug.section("Kernel messages", "kernel") + debug.section("VM a", "on\n<domain/>\n\nQEMU log:\nfine") + debug.section("VM b", "\nQEMU log:\nother")
    assert screen_report.chosen_sections(report, "a", ()) == "QEMU log:\nfine"
    assert "kernel" in screen_report.chosen_sections(report, "", ("Kernel messages",))


def test_no_password_is_asked_for(monkeypatch):
    monkeypatch.setattr(screen_report.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(screen_report.permission, "never", lambda: False)
    monkeypatch.setattr(screen_report.permission, "run", lambda *_a, **_k: pytest.fail("this would ask"))
    assert "password" in screen_report.root_part("a", ())


def test_the_graph_names_no_songs():
    box = sound_graph.Box("app:x", "Player", "app", nodes={5: "Stream/Output/Audio"}, volume=.5)
    text = screen_report.graph(sound_graph.World(boxes={"app:x": box}, facts={5: {"name": "x", "media": "My song"}}), {"held": []}, None)
    assert "Player" in text and "50%" in text and "My song" not in text


def test_what_the_screen_shows(monkeypatch):
    """A page as it stands in a window, with everything that must not get out."""
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("no screen")
    w, box, grid = Gtk.Window(), Gtk.Box(orientation=Gtk.Orientation.VERTICAL), Gtk.Grid()
    for i, c in enumerate((Gtk.Label(label="Name"), Gtk.Entry(text="tux"))):
        grid.attach(c, i, 0, 1, 1)
    store = Gtk.ListStore(str)
    store.append(["a line"])
    code = Gtk.Label(label="4711")
    code.get_style_context().add_class(screen_report.PRIVATE)
    for c in (grid, Gtk.Entry(text="geheim", visibility=False), Gtk.Entry(text="1234", input_purpose=Gtk.InputPurpose.DIGITS), code, Gtk.Button(label="Go", sensitive=False), Gtk.ToggleButton(label="Lit", active=True),
              Gtk.CheckButton(label="Tick", active=True), Gtk.TreeView(model=store)):
        box.add(c)
    box.get_children()[-1].append_column(Gtk.TreeViewColumn("x", Gtk.CellRendererText(), text=0))
    view = Gtk.TextView()
    view.get_buffer().set_text("dear diary")
    box.add(view)
    w.add(box)
    w.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    got = screen_report.seen(w)
    w.destroy()
    assert got == ["Name | <tux>", "<hidden, left out>", "<hidden, left out>", "(private, left out)", "[Go] (grey)", "[Lit] (pressed)", "[x] Tick", "- a line", "(a text of 10 characters, left out)"]


def test_it_can_be_taken_out():
    """The button is for the time of testing. The file says where everything about it is, so that must be true."""
    said = inspect.getdoc(screen_report)
    for f in HERE.glob("*.py"):
        if f.name != "screen_report.py" and re.search(r"screen_report|ScreenReport|debug_(?:button|here|in_bar|pressed_through)\b", f.read_text()):
            assert f.name in said, f.name
