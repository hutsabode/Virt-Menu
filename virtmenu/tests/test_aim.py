"""The mouse in a Linux VM whose desktop has more screens than the one that is shown. The answers of GNOME have the form that a real Ubuntu 26.04 gave. See virtmenu/aim.py."""
import json
import subprocess
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace as N

import pytest

aim = pytest.importorskip("virtmenu.aim")
from virtmenu import screens, virtual_screen  # noqa: E402

MONITORS = {"DP-1": (1920, 1080), "Virtual-1": (1280, 800), "Virtual-2": (1280, 800), "Virtual-3": (1280, 800)}


def gnome(places, layout=1):
    """places: [(x, y, scale, turned, name)]"""
    def mode(w, h, now):
        return [f"{w}x{h}", w, h, 60.0, 1.0, [1.0], {"is-current": {"type": "b", "data": True}} if now else {}]
    monitors = [[[n, "RHT", "QEMU Monitor", "0"], [mode(640, 480, False), mode(*size, True)], {}] for n, size in MONITORS.items()]
    logical = [[x, y, scale, turned, not i, [[n, "RHT", "QEMU Monitor", "0"]], {}] for i, (x, y, scale, turned, n) in enumerate(places)]
    return "GNOME\n" + json.dumps({"type": "x", "data": [5, monitors, logical, {"layout-mode": {"type": "u", "data": layout}}]})


FOUR = gnome([(0, 0, 1.0, 0, "DP-1"), (1920, 0, 1.0, 0, "Virtual-1"), (3200, 0, 1.0, 0, "Virtual-2"), (4480, 0, 1.0, 0, "Virtual-3")])      # as in the report of 31 December


def at(answer, spot):
    """Where the mouse lands on the VM's desktop, in its pixels."""
    found = aim.screens_in(answer)
    whole = max(x + w for x, _y, w, _h in found.values()), max(y + h for _x, y, _w, h in found.values())
    return [e["data"]["value"] / aim.WHOLE * n for e, n in zip(aim.events_at(aim.part_of(found), spot), whole, strict=True)]


@pytest.mark.parametrize("spot, there", [((0, 0), (1920, 0)), ((0.5, 0.5), (2560, 400)), ((1, 1), (3200, 800))])
def test_the_mouse_lands_on_the_screen_that_is_shown(spot, there):
    assert at(FOUR, spot) == pytest.approx(there, abs=0.2)


def test_enlarged_and_turned_screens():
    found = aim.screens_in(gnome([(0, 0, 2.0, 0, "DP-1"), (960, 0, 1.0, 1, "Virtual-1")]))
    assert found == {"DP-1": (0, 0, 960, 540), "Virtual-1": (960, 0, 800, 1280)}
    assert aim.screens_in(gnome([(0, 0, 2.0, 0, "DP-1")], layout=2)) == {"DP-1": (0, 0, 1920, 1080)}


def test_kde_and_x11():
    kde = "KDE\n" + json.dumps({"type": "s", "data": ["KWin\n\nScreens\n=======\nScreen 0:\nName: Virtual-2\nEnabled: 0\nScreen 1:\nName: DP-1\nEnabled: 1\nGeometry: 0,0,1920x1080\nScale: 1\n"
                                                      "Screen 2:\nName: Virtual-1\nGeometry: 1920,280,1280x800\n"]})
    assert aim.screens_in(kde) == {"DP-1": (0, 0, 1920, 1080), "Virtual-1": (1920, 280, 1280, 800)}
    x11 = ("X11\nScreen 0: minimum 320 x 200, current 3200 x 1080, maximum 16384 x 16384\nDP-1 connected primary 1920x1080+0+0 (normal left) 520mm x 290mm\n   1920x1080 60.00*+\n"
           "Virtual-1 connected 1280x800+1920+0 (normal) 0mm x 0mm\nVirtual-2 connected (normal)\nHDMI-1 disconnected (normal)\n")
    assert aim.screens_in(x11) == {"DP-1": (0, 0, 1920, 1080), "Virtual-1": (1920, 0, 1280, 800)}


@pytest.mark.parametrize("answer", ["", "GNOME\nnonsense", "GNOME\n{}", "KDE\n[]", "OTHER\nx", gnome([(0, 0, 1.0, 0, "Virtual-1")]), gnome([(0, 0, 1.0, 0, "DP-1"), (1920, 0, 1.0, 0, "HDMI-1")]),
                                    gnome([(0, 0, 1.0, 0, "Virtual-1"), (0, 0, 1.0, 0, "Virtual-2")])])
def test_nothing_is_changed_without_a_reason(answer):
    """No answer, one screen alone, a shown screen that isn't on the desktop, or the same picture on all."""
    assert aim.part_of(aim.screens_in(answer)) is None


def test_the_edge_beside_the_picture():
    assert aim.on_picture((0, 50), (300, 100), (100, 100)) == (0, 0.5) and aim.on_picture((150, 25), (300, 100), (100, 100)) == (0.5, 0.25)
    assert aim.on_picture((125, 50), (300, 100), (100, 100), 0.5) == (0, 0.5)       # real size on a monitor that is enlarged twice


def test_the_question_is_a_script():
    assert subprocess.run(["sh", "-n"], input=aim.ASK, text=True).returncode == 0


def test_cards():
    assert aim.cards_in(ET.fromstring("<domain><devices><video><model type='virtio'/></video><video><model type='none'/></video></devices></domain>")) == 1


class Widget:
    focused = False

    def get_allocation(self):
        return N(width=640, height=400)

    def grab_focus(self):
        self.focused = True


@pytest.fixture
def mouse(monkeypatch):
    """(an Aim whose VM has given its answer, what QEMU was told)."""
    done, E = [], aim.Gdk.EventType
    monkeypatch.setattr(aim, "libvirt_qemu", N(qemuMonitorCommand=lambda _d, text, _f: done.append(json.loads(text)["arguments"]["events"])))
    monkeypatch.setattr(aim.guest, "Agent", lambda _d: N(run=lambda *_a, **_k: (0, FOUR)))
    a = aim.Aim("vm", lambda: None, lambda: (1280, 800), lambda: False)
    until(lambda: a.part)
    yield a, done, E
    a.close()


def until(fn):
    end = time.monotonic() + 3
    while not fn() and time.monotonic() < end:
        time.sleep(0.01)
    assert fn()


def test_a_click(mouse):
    a, done, E = mouse
    w = Widget()
    assert a.motion(w, N(x=320, y=200, state=0)) and a.button(w, N(x=320, y=200, type=E.BUTTON_PRESS, button=1)) and w.focused
    assert a.button(w, N(x=320, y=200, type=E.BUTTON_RELEASE, button=1))
    until(lambda: done and done[-1][0]["data"] == {"button": "left", "down": False})
    assert [e[0]["data"]["down"] for e in done if e[0]["type"] == "btn"] == [True, False]
    assert next(e for e in done if e[0]["type"] == "abs")[0]["data"]["value"] == round(2560 / 5760 * aim.WHOLE)


def test_a_button_doesnt_stay_down(mouse):
    a, done, E = mouse
    a.button(Widget(), N(x=1, y=1, type=E.BUTTON_PRESS, button=1))
    a.let_go()
    until(lambda: done[-1:] == [[{"type": "btn", "data": {"button": "left", "down": False}}]])
    assert not a.button(Widget(), N(x=1, y=1, type=E.BUTTON_RELEASE, button=1))         # that one is the display's own


def test_without_an_answer_the_display_does_it(monkeypatch):
    def run(*_a, **_k):
        raise aim.libvirt.libvirtError("no agent")
    monkeypatch.setattr(aim.guest, "Agent", lambda _d: N(run=run))
    a = aim.Aim("vm", lambda: None, lambda: (1280, 800), lambda: False)
    until(lambda: a.said)
    E = aim.Gdk.EventType
    assert not a.motion(Widget(), N(x=1, y=1, state=0)) and not a.button(Widget(), N(x=1, y=1, type=E.BUTTON_PRESS, button=1)) and not a.scroll(None, N(direction=aim.Gdk.ScrollDirection.UP))


@pytest.mark.parametrize("system, videos, cards, channel, yes", [("linux", 1, 1, True, True), ("linux", 3, 0, True, True), ("linux", 1, 0, True, False), ("windows", 1, 1, True, False), ("linux", 1, 1, False, False)])
def test_which_vms_need_it(monkeypatch, system, videos, cards, channel, yes):
    text = "<domain><devices>" + "<video><model type='virtio'/></video>" * videos + ("<channel><target name='org.qemu.guest_agent.0'/></channel>" if channel else "") + "</devices></domain>"
    monkeypatch.setattr(screens.guest, "likely_system", lambda _d: system)
    monkeypatch.setattr(screens.aim, "Aim", lambda *_a: "aim")
    got = []
    app = N(has_line=lambda *_a: False, hosts={"here": N(dom=lambda _u: N(XMLDesc=lambda _f: text))}, vm_gpus=lambda *_a: [0] * cards, vm=lambda *_a: {"name": "vm"})
    pane = N(aim_with=got.append, source_size=None)
    assert screens.Screens.aimed(app, pane, "here", "u") is pane and got == ["aim"] * yes


# ---- the page of a VM with a card opens on the card's picture

@pytest.mark.parametrize("seen, ready, view", [(True, True, "gpu"), (False, True, "spice"), (True, False, "spice")])
def test_what_opens_once_the_card_has_shown_its_picture(seen, ready, view):
    app = N(virtual_state=lambda *_a: (virtual_screen.ON,), card_seen=lambda _u: seen)
    assert virtual_screen.VirtualScreenPages.first_view(app, "here", "u", N(rdp=None, card_on=False), ["card"], ready, True, ["spice", "vnc"]) == view


@pytest.mark.parametrize("picked, stays", [("spice", None), ("qemu", None), ("vnc", "vnc"), ("gpu", "gpu"), (None, None)])
def test_a_choice_from_before_the_card(picked, stays):
    desk = N(uuid="u", picked=picked)
    desk.pick = lambda kind: setattr(desk, "picked", kind)
    app = N(card_seen=lambda _u: False, cfg={}, save=lambda: None, desks={"here|u": desk})
    virtual_screen.VirtualScreenPages.note_card_works(app, "u")
    assert desk.picked == stays and app.cfg["cards_seen"] == ["u"]


# ---- a VM that doesn't say how its screens stand, such as Fedora with SELinux

def pointer(screen, desktop, off=(-3, -2), lost=()):
    """look() for a VM whose shown screen is (x, y, width, height) of a desktop (width, height). off: how far the pointer's picture is from its tip."""
    tries = []

    def look(u, v):
        tries.append((u, v))
        x, y = u * desktop[0] - screen[0], v * desktop[1] - screen[1]
        return None if len(tries) in lost or not (0 <= x < screen[2] and 0 <= y < screen[3]) else (int(x) + off[0], int(y) + off[1])
    look.tries = tries
    return look


@pytest.mark.parametrize("screen, desktop", [((1920, 0, 1280, 800), (3200, 1080)), ((0, 0, 1280, 800), (3200, 1080)), ((0, 0, 1280, 800), (1280, 800)), ((1920, 0, 1280, 800), (5760, 1080)),
                                             ((0, 2160, 1280, 800), (3840, 2960))])
def test_the_place_is_found_by_trying(screen, desktop):
    look = pointer(screen, desktop)
    found = aim.measure(look, screen[2:])
    wanted = [screen[i] / desktop[i % 2] for i in range(4)]
    assert found and all(abs(a - b) * desktop[i % 2] < 6 for i, (a, b) in enumerate(zip(found, wanted, strict=True))) and len(look.tries) < 30


def test_nothing_is_claimed_when_the_pointer_never_shows():
    assert aim.measure(lambda *_a: None, (1280, 800)) is None
    assert aim.measure(lambda *_a: (5, 5), (1280, 800)) is None         # a pointer that doesn't move


def test_the_point_of_the_arrow():
    """An arrow in a picture of 4 x 4 whose point is at 2, 1. It is found in the picture when the VM doesn't name it."""
    pixels = b"".join(bytes((0, 0, 0, 255 if (x, y) in ((2, 1), (2, 2), (3, 2)) else 0)) for y in range(4) for x in range(4))
    assert aim.tip((2, pixels, 0, 0, 4, 4)) == (2, 1) and aim.tip((2, pixels, 3, 3, 4, 4)) == (3, 3) and aim.tip((0, b"", 0, 0, 0, 0)) == (0, 0)


@pytest.mark.parametrize("screen", [(1920, 0), (1920, 280), (0, 280)])
@pytest.mark.parametrize("off", [(0, 0), (-8, -7)])
def test_what_the_vm_means_by_the_place_of_its_pointer(screen, off):
    """The arrow's point, or the corner of its picture, as in Fedora 45."""
    found = aim.settle(aim.measure(pointer((*screen, 1280, 800), (4480, 1080), off), (1280, 800)), (1280, 800), (8, 7))
    assert abs(found[0] * 4480 - screen[0]) < 3 and abs(found[1] * 1080 - screen[1]) < 3


class Line:
    """QEMU's line, with a pointer that goes where the tablet says."""
    smooth, count, size, spot, shape = True, 1, (1280, 800), (0, 0, 0, False), (0, b"", 0, 0, 0, 0)
    watched = given = 0

    def watch(self, _fn):
        self.watched += 1

    def leave(self, _fn):
        self.watched -= 1


@pytest.fixture
def silent(monkeypatch):
    """(an Aim whose VM forbids the question, the line, what QEMU was told). The shown screen is right of one with 1920 x 1080."""
    line, done = Line(), []

    def tell(_dom, text, _flags):
        events = json.loads(text)["arguments"]["events"]
        done.append(events)
        if events[0]["type"] == "abs":
            x, y = (e["data"]["value"] / aim.WHOLE * n for e, n in zip(events, (3200, 1080), strict=True))
            line.spot = line.spot[0] + 1, int(x) - 1920, int(y), x >= 1920 and y < 800
    monkeypatch.setattr(aim, "libvirt_qemu", N(qemuMonitorCommand=tell))
    monkeypatch.setattr(aim.guest, "Agent", lambda _d: N(run=lambda *_a, **_k: (3, "")))
    monkeypatch.setattr(aim, "SETTLE", 0.001)
    monkeypatch.setattr(aim, "PATIENCE", 0.02)
    a = aim.Aim("vm", lambda: None, lambda: (1280, 800), lambda: False, (lambda: line, lambda _f: setattr(line, "given", line.given + 1)))
    until(lambda: a.said)
    yield a, line, done
    a.close()


def test_it_tries_only_when_the_mouse_is_here(silent):
    a, line, done = silent
    assert not done and not a.part                          # the person may be at the VM's own monitor
    a.motion(Widget(), N(x=320, y=200, state=0))
    until(lambda: a.part)
    assert a.part == pytest.approx((0.6, 0, 0.4, 800 / 1080), abs=0.003) and not line.watched and line.given == 1
    assert a.motion(Widget(), N(x=320, y=200, state=0))
    until(lambda: done[-1][0]["data"]["value"] == pytest.approx(0.8 * aim.WHOLE, abs=60))


def test_it_never_tries_with_a_button_down(silent):
    a, _line, done = silent
    a.motion(Widget(), N(x=320, y=200, state=int(aim.Gdk.ModifierType.BUTTON1_MASK)))
    until(lambda: not a.asking)
    assert not done and not a.part


def test_a_later_look_moves_the_pointer_only_twice(silent):
    a, _line, done = silent
    a.motion(Widget(), N(x=320, y=200, state=0))
    until(lambda: a.part and not a.asking)
    n, was = len(done), a.part
    a.asked = 0
    a.ask()
    until(lambda: not a.asking)
    assert len(done) == n + 2 and a.part == was
