"""Where a VM's screen goes: one test for each row of the table in virtmenu/placement.py. A change of a rule has to change its row here, so none changes by accident."""
from types import SimpleNamespace as NS

import pytest

from virtmenu import placement as P

PHILIPS, LG, THIRD = (0, 1080, 1920, 1080), (0, 0, 1920, 1080), (1920, 0, 1920, 1080)
HP = NS(key="hp", name="HP", mine="", owner="b", number=0)          # a monitor at another VM's card
OWN = NS(key="amd", name="AMD", mine="", owner="a", number=0)       # one at this VM's own card
place = lambda name: NS(key=name, name=name, mine=name, owner=None, number=None)


def now(**more):
    """Two monitors, and virtual-virtman on the main one."""
    return P.Now(**{"monitors": {"Philips": PHILIPS, "LG": LG}, "main": "Philips", "here": "Philips", **more})


def one(**more):
    """This computer has its main monitor only."""
    return now(monitors={"Philips": PHILIPS}, **more)


def steps(pressed, how, **wants):
    return [(s.does, getattr(s.to, "name", s.to)) for s in P.decide(pressed, how, P.Wants(**wants))]


def first(pressed, how, **wants):
    return steps(pressed, how, **wants)[0]


@pytest.mark.parametrize("how, wants, does", [
    # the second press ends what the first one began
    (now(beside=True), {}, (P.END_BESIDE, None)),
    (now(on_cards=True), {}, (P.END_BESIDE, None)),
    # only monitors at VMs' cards were chosen
    (now(), {"only_cards": True}, (P.CARDS, None)),
    (now(on_cards=True), {"only_cards": True}, (P.END_CARDS, None)),
    (now(rdp=True), {"only_cards": True}, (P.REFUSE, None)),
    # it has a place
    (now(), {"place": place("LG")}, (P.BESIDE, {"LG": None})),
    (now(), {"place": place("Philips")}, (P.MAIN, None)),
    (now(here="LG"), {"place": place("Philips")}, (P.BESIDE, {"Philips": None})),
    (now(), {"place": HP}, (P.PLACE_CARD, "HP")),
    (now(sends=False), {"place": HP}, (P.BESIDE, {"LG": None})),        # RDP
    (now(placed_on=("LG",)), {"place": place("LG")}, (P.OFF, "LG")),
    (now(waits_on=("LG",)), {"place": place("LG")}, (P.BACK, "LG")),
    # a choice in the arrow beside Full screen
    (now(), {"full_on": P.STAYS, "place": place("LG")}, (P.MAIN, None)),
    (now(), {"full_on": P.FREE, "place": place("Philips")}, (P.BESIDE, {"LG": None})),
    (now(), {"full_on": "LG"}, (P.BESIDE, {"LG": None})),
    (now(), {"full_on": "unplugged"}, (P.BESIDE, {"LG": None})),
    (now(), {"way": True}, (P.MAIN, None)),
    # several monitors
    (now(), {"several": {"Philips": 0, "LG": 1}}, (P.MAIN, None)),
    (now(here="THIRD"), {"several": {"Philips": 0, "LG": 1}}, (P.BESIDE, {"Philips": 0, "LG": 1})),
    (now(here="THIRD", windows=1), {"several": {"Philips": 0, "LG": 1}}, (P.MAIN, "Philips")),
    # nothing was chosen
    (now(), {}, (P.BESIDE, {"LG": None})),
    (now(windows=0, sends=False), {}, (P.MAIN, "LG")),                  # a terminal
    (now(here="LG"), {}, (P.MAIN, None)),
    (now(used=("LG",)), {}, (P.BESIDE, {"LG": None})),                  # it goes before a VM that has its place there
    (now(used=("LG",), monitors={"Philips": PHILIPS, "LG": LG, "Third": THIRD}), {}, (P.BESIDE, {"Third": None})),
    (one(), {}, (P.MAIN, None)),
    (one(helpers_new=True), {}, (P.WAIT, None)),
    (one(other_cards=(HP,)), {"place": place("Philips")}, (P.MAIN, None)),
    (one(other_cards=(HP,)), {"full_on": P.FREE, "place": place("Philips")}, (P.OTHER_CARD, "HP")),
    (one(other_cards=(HP,), sends=False), {}, (P.MAIN, None)),
    (one(other_cards=(HP,), local=False), {}, (P.MAIN, None)),
    (one(other_cards=(HP,), in_vm=True), {}, (P.MAIN, None))])
def test_full_screen(how, wants, does):
    assert first(P.FULL, how, **wants) == does


def test_the_nearest_thing_comes_next():
    """What can't be done shows only when it is tried. Then the next step is there, and the last one is always possible."""
    assert steps(P.FULL, one(other_cards=(HP,), own_cards=(OWN,))) == [(P.OTHER_CARD, "HP"), (P.OWN_CARD, (OWN,)), (P.MAIN, None)]
    assert steps(P.FULL, now(), place=HP) == [(P.PLACE_CARD, "HP"), (P.BESIDE, {"LG": None}), (P.MAIN, "LG")]


def test_every_step_says_why():
    for pressed in (P.FULL, P.SET, P.APART, P.ARRANGE):
        for how in (now(), one(other_cards=(HP,), own_cards=(OWN,)), now(beside=True), now(arranged=True), now(piece=place("Philips"))):
            for wants in ({}, {"place": place("LG")}, {"only_cards": True}):
                answer = P.decide(pressed, how, P.Wants(**wants))
                assert answer and all(s.why for s in answer)


@pytest.mark.parametrize("how, wants, does", [
    (now(waits_on=("LG",), arranged=True), {"place": place("LG")}, (P.BACK, "LG")),
    (now(), {"place": place("LG")}, (P.SHOW_ALL, None)),
    (now(arranged=True), {"place": place("LG")}, (P.END_ALL, None)),
    (now(), {}, (P.SHOW_WITH, None)),
    (now(arranged=True), {}, (P.SHOW_WITH, None)),
    (now(beside=True, arranged=True), {}, (P.END_ALL, None)),
    (now(on_cards=True), {}, (P.END_ALL, None)),
    (P.Now(windows=0), {}, (P.SHOW_ALL, None)),                         # no VM is open
    (P.Now(windows=0, arranged=True), {}, (P.END_ALL, None))])
def test_set_screens(how, wants, does):
    assert first(P.SET, how, **wants) == does


def test_set_screens_leaves_the_main_window_alone():
    assert first(P.APART, one()) == (P.BESIDE, {"Philips": None})
    assert first(P.APART, now()) == (P.BESIDE, {"LG": None})
    assert first(P.APART, now(here="LG")) == (P.BESIDE, {"LG": None})


@pytest.mark.parametrize("how, does", [
    (dict(at="lg", runs=False), (P.SELECT, "lg")), (dict(away=True), (P.NOTHING, None)), (dict(piece=None), (P.NOTHING, None)),
    (dict(runs=False), (P.TELL_OFF, None)), ({}, (P.SUGGEST, "Philips"))])
def test_arrange(how, does):
    assert first(P.ARRANGE, now(**{"piece": place("Philips"), **how})) == does


def test_the_key_for_the_next_vm_leaves_assigned_monitors_alone():
    two = {"HDMI-1": (0, 1080, 1920, 1080), "DP-1": (0, 0, 1920, 1080)}
    at = lambda pressed, owners=(), going=(), monitors=two: P.next_monitor(pressed, monitors, "HDMI-1", owners, going)
    assert at("DP-1") == "DP-1" and at("HDMI-1") == "HDMI-1"                # nobody has it: there
    assert at("DP-1", {"DP-1": "a"}) == "HDMI-1" and at("HDMI-1", {"HDMI-1": "a"}) == "DP-1"
    assert at("DP-1", {"DP-1": "a"}, ["HDMI-1"]) == "HDMI-1"                # where they go round already
    assert at("DP-1", {"DP-1": "a", "HDMI-1": "b"}) == "DP-1"               # every monitor has one: on top, where it was pressed
    assert at("card", {"DP-1": "a"}) == "HDMI-1" and at("card") == "DP-1" and at("card", {"DP-1": "a", "HDMI-1": "b"}) is None


def test_who_takes_part_in_the_round():
    assert P.takes_part([], "DP-1") and P.takes_part(["DP-1"], "DP-1") and not P.takes_part(["HDMI-1"], "DP-1")
