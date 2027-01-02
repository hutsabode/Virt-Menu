"""Copied text that is typed into a VM: the right keys for it, when that happens, and that nothing of it gets into the log."""
import logging
import time
from types import SimpleNamespace as Thing

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from virtmenu import copying, share, typist  # noqa: E402

CONTROL = Gdk.ModifierType.CONTROL_MASK
KEY = "ABCDE-12345-FGHIJ-67890-KLMNO"


def typed(text, layout="us", caps=False):
    return typist.strokes(text, typist.table(layout), caps)


def test_capitals_and_signs_get_shift():
    assert typed("aA1!") == ([[30], [42, 30], [2], [42, 2]], [])
    assert typed("<\\|") == ([[42, 51], [43], [42, 43]], [])                # not from the key that American keyboards lack


def test_everything_on_an_american_keyboard_can_be_typed():
    assert not typed("".join(map(chr, range(32, 127))) + "\n\t")[1]


def test_another_keyboard_in_the_vm_has_other_keys():
    assert typed("zy@", "de") == ([[21], [44], [100, 16]], [])
    assert typed("é^", "de")[0] == [[13], [18], [41], [57]]                 # keys that wait for a letter, or for Space
    assert typed("'\"", "us+intl")[0] == [[40], [57], [42, 40], [57]]
    assert typed("<", "fr")[0] == [[86]]                                    # not AltGr and W, which only Linux knows
    assert typist.table("nosuchlayout") == {}


def test_what_the_keyboard_does_not_have_is_named_once():
    assert typed("a€b€", "us")[1] == ["€"]


def test_caps_lock_turns_shift_around_for_letters_only():
    assert typed("aA1", caps=True)[0] == [[42, 30], [30], [2]]


def test_line_ends_and_unseen_characters():
    assert typist.tidy("a\r\nb\rc\n\n") == "a\nb\nc"
    assert typist.tidy("\ufeffa\u00a0b\u200b") == "a b"
    assert typist.tidy(None) == ""


def test_stopping_ends_it_between_two_letters():
    sent = []
    dom = Thing(sendKey=lambda _set, _ms, codes, n, _f: sent.append(codes[:n]))
    assert typist.press(dom, [[42, 30], [48]]) and sent == [[42, 30], [48]]
    assert not typist.press(dom, [[1], [2], [3]], lambda: len(sent) == 3) and sent[2:] == [[1]]


# ------------------------------------------------ when it happens

class Window:
    """As much of the main window as the Typist wants."""

    def __init__(self):
        self.sent, self.said, self.asked = [], [], []
        dom = Thing(sendKey=lambda _s, _m, codes, _n, _f: self.sent.append(codes))
        self.hosts = {"here": Thing(dom=lambda _uuid: dom)}
        self.cfg, self.takes, self.front = {"vm_keyboards": {"vm": "us"}}, False, True
        self.copying = Thing(receives=lambda _view: self.takes)
        self.view = Thing(node="gpuview|x", title="win", desk=Thing(uuid="vm", uri="here"), pane=Thing(grab=lambda: None), in_destruction=lambda: False)

    visible_view = lambda self: self.view
    showing_screen = lambda self: True
    typing_in_vm = lambda self: self.front
    get_focus = lambda self: None
    is_active = lambda self: self.front
    get_display = lambda self: Gdk.Display.get_default()
    say = lambda self, text: self.said.append(text)
    message = lambda self, *text: self.said.append(text[0])

    def bg(self, work, done, doing):
        self.said.append(doing)
        done(work())


@pytest.fixture
def two(monkeypatch):
    if not Gdk.Display.get_default():
        pytest.skip("needs a display")
    monkeypatch.setattr(typist, "EACH", 0)
    app = Window()
    t = typist.Typist(app)
    t.clipboard = Thing(request_text=lambda fn: fn(None, app.text))
    monkeypatch.setattr(t, "question", lambda _view, text: app.asked.append(text))
    monkeypatch.setattr(t, "caps", lambda: False)
    app.text = "ab"
    return app, t


def hit(t, name, state=CONTROL):
    """Press and release a key. Returns whether the VM was kept from it."""
    ev = Thing(keyval=Gdk.keyval_from_name(name), state=state, hardware_keycode=len(name) + ord(name[0]))
    down = t.key(ev)
    assert t.key_up(ev) == down                  # the VM hears of both or of neither
    return down


def settle(seconds=0.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        GLib.MainContext.default().iteration(False)


def test_ctrl_v_types_while_nothing_in_the_vm_takes_text(two):
    app, t = two
    assert hit(t, "v")
    assert hit(t, "x", Gdk.ModifierType(0))       # until it is typed, no other key may come in between
    settle(1)                                   # a busy computer takes longer than the usual moment
    assert app.sent == [[30], [48]] and not app.asked
    assert not hit(t, "x", Gdk.ModifierType(0))


def test_ctrl_v_belongs_to_the_vm_otherwise(two):
    app, t = two
    app.takes = True                            # the helper answers
    assert not hit(t, "v")
    app.takes = False
    assert not hit(t, "v", CONTROL | Gdk.ModifierType.SHIFT_MASK) and not hit(t, "v", Gdk.ModifierType(0))
    app.front = False                           # the keys go to a field of virtual-virtman
    assert not hit(t, "v")
    app.front, app.view.node = True, "rdpview|x"
    assert not hit(t, "v")
    settle()
    assert not app.sent


def test_the_newest_copy_counts(two):
    app, t = two
    assert not hit(t, "c")                      # copied in the VM
    assert not hit(t, "v")
    t.newer_there.clear()                       # what the clipboard's signal does
    assert hit(t, "v")
    settle()


def test_without_copied_text_the_vm_gets_its_ctrl_v(two):
    app, t = two
    app.text = None
    hit(t, "v")
    settle()
    assert app.sent == [[29, 47]]


def test_esc_while_waiting_types_nothing(two):
    app, t = two
    hit(t, "v")
    assert hit(t, "Escape", Gdk.ModifierType(0))
    settle()
    assert not app.sent and hit(t, "v")         # and it works again
    settle()
    assert app.sent


def test_a_vm_that_is_left_meanwhile_gets_nothing(two):
    app, t = two
    hit(t, "v")
    app.front = False
    settle()
    assert not app.sent and not t.waiting


def test_lines_and_unknown_signs_are_asked_about(two):
    app, t = two
    for app.text in ("a\nb", "€", "x" * (typist.LONG + 1)):
        hit(t, "v")
        settle()
    assert len(app.asked) == 3 and not app.sent
    app.text = "dir\n"                          # one line that was copied with its end
    hit(t, "v")
    settle()
    assert len(app.asked) == 3 and [28] not in app.sent


def test_a_product_key_goes_without_its_dashes(two):
    app, t = two
    app.text = f" {KEY}\n"
    hit(t, "v")
    settle()
    assert len(app.sent) == 25 and [12] not in app.sent


def test_nothing_of_the_text_is_said_or_logged(two, caplog):
    app, t = two
    caplog.set_level(logging.DEBUG)
    app.text = "Geheim77"
    hit(t, "v")
    settle()
    assert app.sent and "Geheim77" not in caplog.text + " ".join(app.said)


def test_the_menu_entry_with_remote_desktop_only_explains(two):
    app, t = two
    app.view.node = "rdpview|x"
    t.asked(app.view)
    app.view.node = "vncview|x"
    t.asked(app.view)
    assert app.said == ["Remote Desktop pastes by itself."] and app.asked == ["ab"] and not app.sent


def test_who_takes_copied_text(monkeypatch):
    d = copying.Doorkeeper.__new__(copying.Doorkeeper)
    d.guests, d.shared, d.address = {}, False, lambda _uuid: "10.213.77.3"
    view = Thing(pane=None, desk=Thing(uri=copying.gpu.URI, uuid="vm"))
    assert not d.receives(view)
    d.guests["10.213.77.3"] = Thing(alive=lambda: True)
    assert d.receives(view)
    d.shared = True                             # the other program has the connections. That it runs does not mean that this VM has a helper
    for vms, takes in (({}, False), ({"other": None}, False), ({"vm": None}, True), ({"10.213.77.3": None}, True)):
        monkeypatch.setattr(share, "running", lambda vms=vms: {"vms": vms})
        assert d.receives(view) == takes
