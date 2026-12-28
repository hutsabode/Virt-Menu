"""The notes on computers and what was done there: what is kept, who it belongs to, and that nothing gets lost."""
import datetime
import json
import os
import stat
import threading
import types

import pytest

from virtmenu import mesh_list, notebook

DAY = datetime.date(2026, 3, 1)
PC, VM = "mesh:node//a", "vm:1111"


@pytest.fixture(autouse=True)
def book(tmp_path, monkeypatch):
    """A file of its own for each test."""
    monkeypatch.setattr(notebook, "FILE", str(tmp_path / "config" / "notebook.json"))
    monkeypatch.setattr(notebook, "_seen", {"at": None, "what": notebook.EMPTY})
    return tmp_path / "config" / "notebook.json"


@pytest.mark.parametrize("node, key", [("vm|qemu:///system|1111", VM), ("notes|qemu:///system|1111", VM), ("mesh|3|node//a", PC), ("meshnotes|9|node//a", PC),
                                       ("here", "here"), ("herenotes", "here"), ("vms|qemu:///system", None), ("meshserver|3", None), ("work", None)])
def test_every_kind_of_computer_has_a_key(node, key):
    assert notebook.key_of(node) == key


def test_notes_are_kept_and_an_empty_one_goes(book):
    notebook.keep(PC, "Front desk", " Smith & Co ", "Call Ann first\n\n")
    assert notebook.about(PC) == {"name": "Front desk", "client": "Smith & Co", "text": "Call Ann first"}
    assert stat.S_IMODE(book.stat().st_mode) == 0o600
    notebook.keep(PC, "Front desk", "", " ")
    assert notebook.about(PC) == {"client": "", "text": ""} and not notebook.lines(PC)
    assert notebook.EMPTY == {"version": 1, "computers": {}, "done": []}


def test_a_file_that_can_not_be_read_is_never_written_over(book):
    book.parent.mkdir()
    for text in ("{ half", "[]", '{"computers": 3}'):
        book.write_text(text)
        assert notebook.done() == []            # the lists go on without it
        with pytest.raises(notebook.Unreadable):
            notebook.keep(PC, "x", "y", "z")
        assert book.read_text() == text


def test_work_done_belongs_to_the_client_of_that_time():
    notebook.write_down(PC, "Desk", "Set it up", "2026-01-02")          # nobody has said yet whose it is
    notebook.keep(PC, "Desk", "Smith", "")
    notebook.write_down(PC, "Desk", "New disk", "2026-01-03", 45)
    notebook.keep(PC, "Desk", "Jones", "")
    assert [(d["what"], d["client"]) for d in notebook.done()] == [("New disk", "Smith"), ("Set it up", "Jones")]
    assert notebook.clients() == ["Jones", "Smith"]
    notebook.rename("Smith", "Jones")
    assert notebook.clients() == ["Jones"] and len(notebook.done(client="Jones")) == 2


def test_the_list_can_be_narrowed():
    notebook.keep(VM, "win11", "Smith", "")
    notebook.write_down(VM, "win11", "Updates", "2026-01-31", 30)
    notebook.write_down(PC, "Old name", "Cleaned the fan", "2026-02-01")
    notebook.write_down(VM, "win11", "More updates", "2026-02-01")
    what = lambda **kw: [d["what"] for d in notebook.done(**kw)]
    assert what() == ["More updates", "Cleaned the fan", "Updates"]     # the newest first, also within a day
    assert what(client="") == ["Cleaned the fan"] and what(client="Smith") == ["More updates", "Updates"]
    assert what(since="2026-02-01", key=VM) == ["More updates"] and what(until="2026-01-31") == ["Updates"]
    assert what(words="SMITH more") == ["More updates"] and what(words="new", names={PC: "New name"}) == ["Cleaned the fan"]


def test_a_line_can_be_changed_and_deleted():
    notebook.write_down(PC, "Desk", "One", "2026-01-02", 5)
    notebook.write_down(PC, "Desk", "Two", "2026-01-02")
    two, one = notebook.done()
    notebook.write_down(PC, "Desk", "First", "2026-01-01", 10, one["id"])
    assert [(d["what"], d["day"], d["minutes"]) for d in notebook.done()] == [("Two", "2026-01-02", 0), ("First", "2026-01-01", 10)]
    notebook.take_out(two["id"])
    assert [d["what"] for d in notebook.done()] == ["First"]


@pytest.mark.parametrize("text, day", [("", "2026-03-01"), ("-1", "2026-02-28"), (" 2026-2-3 ", "2026-02-03"), ("2026-02-30", None), ("3/4", None), ("yesterday", None)])
def test_the_day_that_was_typed(text, day):
    assert notebook.day_of(text, DAY) == day


@pytest.mark.parametrize("which, days", [("month", ("2026-03-01", "")), ("last", ("2026-02-01", "2026-02-28")), ("year", ("2026-01-01", "")), ("all", ("", ""))])
def test_periods(which, days):
    assert notebook.period(which, DAY) == days


def test_what_a_client_gets():
    notebook.keep(PC, "=cmd()", "Smith, Ann", "")
    notebook.write_down(PC, "=cmd()", "New disk", "2026-01-02", 90)
    notebook.write_down(PC, "=cmd()", "Looked at it", "2026-01-03")
    assert notebook.as_text(notebook.done()) == "2026-01-02  =cmd(): New disk  (1:30 h)\n2026-01-03  =cmd(): Looked at it\n\nTogether: 1:30 h\n"
    assert notebook.as_table(notebook.done()).splitlines()[1:] == ["2026-01-02,\"Smith, Ann\",'=cmd(),New disk,90", "2026-01-03,\"Smith, Ann\",'=cmd(),Looked at it,"]


def test_two_programs_at_once_lose_nothing(book):
    """Each thread opens the lock by itself, as another program would."""
    ts = [threading.Thread(target=lambda n=n: [notebook.write_down(PC, "Desk", f"{n} {i}", "2026-01-02") for i in range(20)]) for n in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(json.loads(book.read_text())["done"]) == 80 and not os.path.exists(f"{book}.new")


def test_the_search_finds_a_computer_by_its_client():
    notebook.keep(PC, "DESKTOP-7Q", "Smith & Co", "the one in the kitchen")
    computers = [types.SimpleNamespace(id=i, name=n, group="", system="Windows", on=True) for i, n in (("node//a", "DESKTOP-7Q"), ("node//b", "DESKTOP-8R"))]
    find = lambda text: [r.name for r in mesh_list.find([{"id": "3", "name": "home"}], {"3": types.SimpleNamespace(computers=computers)}, text, lambda c: notebook.words_of(f"mesh:{c.id}"))]
    assert find("smith kitchen") == ["DESKTOP-7Q"] and find("desktop") == ["DESKTOP-7Q", "DESKTOP-8R"] and find("jones") == []
