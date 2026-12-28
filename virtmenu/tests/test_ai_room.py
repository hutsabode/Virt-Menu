"""Each VM has a talk of its own with the AI, and an answer goes to the one where the question was asked."""
import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from virtmenu.advice import KEPT, AdvicePages  # noqa: E402

ONE, TWO = ("vm", "u", "1"), ("vm", "u", "2")


class Pages(AdvicePages):
    """As much of the window as the talks need."""
    def __init__(self):
        self.talks, self.advised, self.current, self.drafts, self.said, self.shown = {}, ONE, "ask", {"ai": 1}, [], 0
        self.ai_room = type("Room", (), dict(show_talk=lambda _s: setattr(self, "shown", self.shown + 1)))()
        self.say = self.said.append

    def vm(self, _uri, uuid):
        return dict(name="vm" + uuid)

    def vm_of(self, _node):
        return None

    def chosen(self):
        return "vm|u|1"


def test_an_answer_stays_with_its_vm():
    p = Pages()
    p.ai_asked(ONE, "why?")
    assert p.talk_about(ONE) == (("why?", None),) and p.talk_about(TWO) == ()
    p.advised = TWO                                 # the cursor went on while the AI was thinking
    p.ai_said("Because.")
    assert p.talk_about(ONE) == (("why?", "Because."),) and p.talk_about(TWO) == () and "vm1" in p.said[0]
    p.ai_said("Nobody asked.")
    assert p.talk_about(ONE) == (("why?", "Because."),)


def test_a_long_talk_keeps_the_newest():
    p = Pages()
    for i in range(KEPT + 5):
        p.ai_asked(ONE, str(i))
        p.ai_said("x")
    assert len(p.talk_about(ONE)) == KEPT and p.talk_about(ONE)[-1][0] == str(KEPT + 4)


def test_from_a_new_vm_the_questions_are_about_that_one():
    p = Pages()
    assert p.advice_subject() == ONE
    p.current = "ask|ai"
    assert p.advice_subject() == ("draft", "ai")
    p.drafts = {}                                   # it was given up
    assert p.advice_subject() == ONE
