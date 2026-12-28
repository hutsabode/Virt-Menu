"""The VMs stand in the order in which they were created."""
import json

import pytest

from virtmenu import vm_order


@pytest.fixture
def file(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_order, "FILE", str(tmp_path / "config" / "order.json"))
    return tmp_path / "config" / "order.json"


def vms(*names):
    return [dict(uuid=n.lower(), name=n) for n in names]


def names(found):
    return [v["name"] for v in found]


def test_the_oldest_is_on_top_and_a_new_one_at_the_bottom(file):
    old = {"a": 300, "b": 100, "c": 200}
    assert names(vm_order.in_order("x", vms("A", "B", "C", "D"), lambda _n: old)) == ["B", "C", "A", "D"]
    # Later the files do not count any more, also when a new VM uses an old disk image.
    assert names(vm_order.in_order("x", vms("A", "Aa", "B", "C", "D"), lambda new: {v["uuid"]: 1 for v in new})) == ["B", "C", "A", "D", "Aa"]
    assert names(vm_order.in_order("x", vms("A", "B"), None)) == ["B", "A"]         # nothing new, so nothing is looked at
    assert names(vm_order.in_order("y", vms("B", "A"), lambda _n: {})) == ["A", "B"]


def test_the_person_can_correct_the_order_past_deleted_vms(file):
    vm_order.in_order("x", vms("A", "B", "C"), lambda _n: {})
    vm_order.shift("x", ["a", "c"], "c", -1)                                        # B was deleted
    assert names(vm_order.in_order("x", vms("A", "C"), None)) == ["C", "A"]
    vm_order.shift("x", ["c", "a"], "c", -1)                                        # it is on top already
    assert json.loads(file.read_text()) == {"x": ["c", "b", "a"]}


def test_a_damaged_file_is_no_problem(file):
    file.parent.mkdir()
    file.write_text("[1")
    assert names(vm_order.in_order("x", vms("B", "A"), lambda _n: {})) == ["A", "B"]


def test_the_oldest_file_of_a_vm_tells_its_age(monkeypatch):
    monkeypatch.setattr(vm_order.glob, "glob", lambda p: [p[:-1], p[:-1] + ".1"])
    times = {"/l/win.log": 500, "/l/win.log.1": 300, "/d/win.xml": 900, "/win.img": 400, "/both.img": 1, "/d/mac.xml": 800}
    monkeypatch.setattr(vm_order, "births", lambda paths: {p: times[p] for p in paths if p in times})
    monkeypatch.setattr(vm_order, "LOGS", "/l")
    monkeypatch.setattr(vm_order, "DEFINITIONS", "/d")
    assert vm_order.ages([("1", "win", ["/win.img", "/both.img"]), ("2", "mac", ["/both.img"]), ("3", "none", [])]) == {"1": 300, "2": 800}
