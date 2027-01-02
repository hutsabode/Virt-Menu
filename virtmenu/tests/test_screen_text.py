"""Copied text for other computers over VNC and MeshCentral."""
import time
import types

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib  # noqa: E402

from virtmenu import copying, screen_text  # noqa: E402


def wait(until, seconds=3):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        time.sleep(.005)
    return until()


def test_vnc_gets_the_letters_that_it_knows():
    assert screen_text.for_vnc("zwei\r\näöü ß") == ("zwei\näöü ß".encode("latin-1"), False)
    assert screen_text.for_vnc("“5 €” – ok…") == (b'"5 EUR" - ok...', True)
    assert screen_text.for_vnc("Dvořák 漢") == ("Dvorák ?".encode("latin-1"), True)


def test_text_from_vnc_is_read_right_whatever_the_server_sends():
    assert screen_text.from_vnc("zurück".encode("latin-1")) == screen_text.from_vnc("zurück".encode()) == "zurück"


class Board:
    """This computer's clipboard."""
    def __init__(self, text):
        self.text = text

    def connect(self, _signal, fn):
        self.fn = fn

    def request_text(self, fn):
        fn(self, self.text)

    def set_text(self, text, _n):
        self.text = text
        self.fn()


def vnc(monkeypatch, board):
    sent, said = [], []
    monkeypatch.setattr(screen_text, "Raw", lambda _vnc, heard: types.SimpleNamespace(send=sent.append, heard=heard))
    c = copying.Copies(lambda s: s, board, {})
    screen = screen_text.Vnc(types.SimpleNamespace(vnc=None, ended=False), c.take, said.append)
    return c, screen, sent, said


def test_vnc_in_both_directions(monkeypatch):
    c, screen, sent, _said = vnc(monkeypatch, Board("here"))
    c.look(screen)
    assert sent == [b"here"]
    screen.raw.heard(b"there")
    assert c.clipboard.text == "here"           # not while the person is still in it
    c.look("")
    assert wait(lambda: c.clipboard.text == "there")
    c.look(screen)
    assert sent == [b"here"]                    # it has that already


def test_vnc_text_that_comes_just_after_the_click_outside_counts_and_a_later_one_does_not(monkeypatch):
    c, screen, _sent, _said = vnc(monkeypatch, Board("here"))
    c.look(screen)
    c.look("")
    wait(lambda: False, .05)
    screen.raw.heard(b"just now")
    assert c.clipboard.text == "just now"
    screen.raw.heard(b"unasked")
    assert c.clipboard.text == "just now"


class Agent:
    """A MeshCentral server with one computer."""
    def __init__(self, text="", deaf=False):
        self.there, self.deaf, self.put = text, deaf, []

    def put_copied(self, _node, text):
        self.put.append(text)
        if not self.deaf:
            self.there = text

    def copied(self, _node):
        if not self.there or self.deaf:
            raise RuntimeError("silence")
        return self.there


def mesh(agent, board):
    said = []
    c = copying.Copies(lambda s: s, board, {})

    def came(screen, text, only_note=False):
        c.texts.update({screen: text}) if only_note else c.take(screen, text)
    return c, screen_text.Mesh(types.SimpleNamespace(server=agent, node="n", ended=False), came, said.append), said


def idle(screen):
    """The background work is done, and so is what it left for the window."""
    wait(lambda: False, .7)


def test_meshcentral_in_both_directions():
    agent = Agent()
    c, screen, said = mesh(agent, Board("here"))
    c.look(screen)
    idle(screen)
    assert agent.there == "here" and screen.sure
    agent.there = "there"
    c.look("")
    assert wait(lambda: c.clipboard.text == "there") and not said


def test_an_old_text_there_does_not_replace_a_picture_here():
    agent, board = Agent("old"), Board(None)
    c, screen, _said = mesh(agent, board)
    c.look(screen)
    idle(screen)
    c.look("")
    idle(screen)
    assert board.text is None and not agent.put


def test_an_agent_that_only_claims_to_take_text_is_noticed_and_told_once():
    c, screen, said = mesh(Agent(deaf=True), Board("here"))
    c.look(screen)
    assert wait(lambda: said) and "xclip" in said[0] and screen.trouble
    c.clipboard.set_text("more", -1)
    idle(screen)
    assert len(said) == 1


def test_typing_holds_shift_and_altgr_where_a_letter_needs_them():
    places = {Gdk.KEY_a: 0, Gdk.KEY_A: 1, Gdk.KEY_at: 2}
    keymap = types.SimpleNamespace(get_entries_for_keyval=lambda k: (k in places, [types.SimpleNamespace(group=0, level=places[k])] if k in places else []))
    assert screen_text.presses("aA@\n", keymap) == [[Gdk.KEY_a], [Gdk.KEY_Shift_L, Gdk.KEY_A], [Gdk.KEY_ISO_Level3_Shift, Gdk.KEY_at], [Gdk.KEY_Return]]
