"""The list of USB devices: a line stays where it is, and chosen, while its device goes to and fro."""
import pytest

pytest.importorskip("gi")
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

if not Gtk.init_check()[0]:
    pytest.skip("needs a display", allow_module_level=True)
from virtmenu import usb, usb_far, usb_panel  # noqa: E402

DESK = {"title": "tower", "kind": "ssh"}


def dev(name, port, product="0032", **more):
    return dict(dict(vendor="8087", product=product, name=name, port=port, serial="", bus=1, dev=3, kinds=[], online=False, drives=None, here=True, on=True, has=False, later=False, other="",
                     other_id="", disk="", disk_id="", mine=False, also=[], twin=False), **more)


class App:
    """What the list needs of the main window. The work is done at once."""
    def __init__(self):
        self.cfg, self.hosts = {}, {"here": type("Host", (), dict(local=True))}

    def save(self):
        pass

    poll = save

    def bg(self, fn, done, failed=None):
        done(fn())


@pytest.fixture
def app():
    return App()


def panel(app, vm="me"):
    p = usb_panel.UsbPanel(app, "here", vm)
    p.look = lambda: True                       # the tests say what a look finds
    return p


def names(p):
    return [c.row["name"] for c in p.list.get_children()]


def pick(p, i):
    p.list.unselect_all()
    p.list.select_row(p.list.get_row_at_index(i))


def test_a_line_stays_in_its_place_and_chosen(app, monkeypatch):
    p = panel(app)
    p.fill([dev("A mouse", "1-1", "0001"), dev("Bluetooth", "1-9", has=True, later=True), dev("Zip drive", "1-3", "0003")])
    assert names(p) == ["A mouse", "Zip drive", "Bluetooth"]            # what is free comes first
    pick(p, 2)
    line = p.list.get_row_at_index(2)
    monkeypatch.setattr(usb_far, "remove", lambda *_a: "")
    p.remove_chosen()
    p.fill([dev("Bluetooth", "1-9"), dev("A mouse", "1-1", "0001"), dev("Zip drive", "1-3", "0003")])
    assert names(p) == ["A mouse", "Zip drive", "Bluetooth"] and p.list.get_selected_rows() == [line]
    assert line.who.get_text() == "free" and p.add_it.get_sensitive() and not p.remove_it.get_sensitive()
    p.shown(None)                               # opened again: now it is sorted, and the device is still chosen
    p.fill([dev("Bluetooth", "1-9"), dev("A mouse", "1-1", "0001"), dev("Zip drive", "1-3", "0003")])
    assert names(p) == ["A mouse", "Bluetooth", "Zip drive"] and [r["name"] for r in p.chosen()] == ["Bluetooth"]


def test_a_device_that_restarts_or_goes_home_keeps_its_line(app, monkeypatch):
    p = panel(app)
    here = dev("Bluetooth", "3-1", has=True, link="x", home="1-9", **{"from": "tower"})
    p.fill([dev("A mouse", "1-1", "0001"), here])
    pick(p, 1)
    line = p.list.get_row_at_index(1)
    p.fill([dev("A mouse", "1-1", "0001")])     # away for a moment
    assert p.list.get_selected_rows() == [line] and "away" in line.who.get_text()
    p.fill([dev("A mouse", "1-1", "0001"), dev("Bluetooth", "1-9", far=DESK)])      # on its own computer again, where it has another port
    assert p.list.get_selected_rows() == [line] and p.chosen()[0]["far"] and p.add_it.get_sensitive()
    now = usb_panel.time.monotonic()
    p.fill([dev("A mouse", "1-1", "0001")])
    monkeypatch.setattr(usb_panel.time, "monotonic", lambda: now + 60)
    p.fill([dev("A mouse", "1-1", "0001")])
    assert names(p) == ["A mouse"]              # it was pulled out


def test_what_was_removed_is_chosen_in_the_list_of_the_next_vm(app, monkeypatch):
    p, q = panel(app), panel(app, "other")
    p.fill([dev("Dongle", "1-1", has=True), dev("Dongle", "1-2")])
    pick(p, 1)
    monkeypatch.setattr(usb_far, "remove", lambda *_a: "")
    monkeypatch.setattr(usb_far, "add", lambda *_a: "")
    assert p.chosen()[0]["port"] == "1-1"
    p.remove_chosen()
    q.fill([dev("Dongle", "1-2"), dev("Dongle", "1-1")])
    assert [r["port"] for r in q.chosen()] == ["1-1"]                  # and not the equal one beside it
    q.add_chosen()
    r = panel(app, "third")
    r.fill([dev("Dongle", "1-2"), dev("Dongle", "1-1")])
    assert not r.chosen()


def test_equal_dongles_are_not_mixed_up():
    a, b = dev("Dongle", "1-1"), dev("Dongle", "1-2")
    assert usb.paired([a, b], [b]) == ([None, b], [])
    assert usb.paired([a, b], [dev("Dongle", "1-3"), dev("Dongle", "1-4")])[0] == [None, None]
    moved = dev("Dongle", "1-5")
    assert usb.paired([a], [moved]) == ([moved], [])                    # there is only one that it can be


def test_pairings_are_asked_about_once(app, monkeypatch):
    """Both answers add the adapter. Only the first adapter brings the question, and the service hears the answer before each move."""
    did = []
    monkeypatch.setattr(usb, "carry", lambda _h, yes: did.append(("carry", yes)))
    monkeypatch.setattr(usb_panel.UsbPanel, "work", lambda _p, _a, _b, fn, rows, **k: did.append((fn.__name__, len(rows), k)))
    p, blue = panel(app), dev("Bluetooth", "1-9", kinds=["Bluetooth"])
    p.give([dev("A mouse", "1-1", "0001")])
    assert did == [("add", 1, {})] and not p.asked      # other devices have no question
    did.clear()
    p.give([blue], force=True)
    assert p.asked and not did
    p.never_mind()                              # "Leave them alone" is an answer, not Cancel
    assert app.cfg["bt_pairings"] is False and did == [("carry", False), ("add", 1, {"force": True})] and not p.asked and not p.working
    did.clear()
    app.cfg.pop("bt_pairings")
    p.give([blue])
    p.agreed()
    p.give([blue])
    assert app.cfg["bt_pairings"] is True and did == [("carry", True), ("add", 1, {})] * 2


def test_a_line_that_nobody_chose_stays_as_well(app):
    """An adapter restarts while another VM takes it. Its line stays in its place, also in a list that is opened just then."""
    p, q = panel(app), panel(app, "other")
    blue, both = dev("Bluetooth", "1-9"), [dev("A mouse", "1-1", "0001"), dev("Zip drive", "1-3", "0003")]
    p.fill([both[0], blue, both[1]])
    p.fill(both)
    q.fill(both)
    for x in (p, q):
        assert names(x) == ["A mouse", "Bluetooth", "Zip drive"] and "away" in x.list.get_row_at_index(1).who.get_text()
    p.fill([*both, dict(blue, other="win11", other_id="w")])
    assert names(p) == ["A mouse", "Bluetooth", "Zip drive"] and p.list.get_row_at_index(1).who.get_text() == "win11 has it"


def test_add_takes_a_device_at_once_but_asks_about_a_drive(app, monkeypatch):
    did = []
    monkeypatch.setattr(usb_panel.UsbPanel, "work", lambda _p, _a, _b, fn, rows, **_k: did.append([r["name"] for r in rows]))
    p = panel(app)
    p.fill([dev("A mouse", "1-1", "0001", other="win11", other_id="w"), dev("Stick", "1-3", "0003", other="win11", other_id="w", kinds=["storage"])])
    pick(p, 0)
    assert p.add_it.get_sensitive() and p.remove_it.get_sensitive()
    p.add_chosen()
    assert did == [["A mouse"]] and not p.asked
    pick(p, 1)
    p.add_chosen()
    assert len(did) == 1 and "damaged" in p.asked["text"]
