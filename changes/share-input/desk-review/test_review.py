import pytest
from test_share import *  # noqa
from virtmenu import share, share_desk

def desk(agent, *vms):
    share_desk.write(share_desk.described(True, [(0, 0, 1920, 1080)], vms)); agent.look_at_desk(); agent.changed()

def where(agent): return (agent.inside.uuid if agent.inside else "HOME", type(agent.pointer).__module__[-10:], getattr(agent.pointer, "at", None))

def test_all(agent, monkeypatch):
    # grid: a (1,0) b (2,0) c (1,-1) up (0,-1).  a's monitor stands at the right, as in the grid. b is only in the grid.
    A = ("a", (1920, 0, 1920, 1080), (0, 0), (1920, 1080))
    desk(agent, A)
    print("\nat home sides", agent.capture.sides, "desk", agent.capture.desk)
    s0 = set(agent.capture.sides)
    agent.on_entered_desk("right", 1919, 400); print("1 entered", where(agent), "sides now", agent.capture.sides)
    agent.on_moved(2500, 0); print("  on to the right", where(agent), agent.pointer.place() if agent.inside else "")
    agent.on_moved(-3000, 0); print("  and left again", where(agent), agent.capture.released, agent.capture.back)
    if agent.inside: agent.leave()
    # home after b was lost
    agent.capture.back = agent.capture.released = None
    agent.on_entered_desk("right", 1919, 400); agent.on_moved(2500, 0); agent.leave(); print("2 b hangs:", agent.capture.released, agent.capture.back)
    # hotkey into a
    agent.capture.back = None
    agent.on_entered_desk("right", 1919, 400); agent.on_moved(2500, 0); print("3", where(agent))
    agent.do({"do": "screen", "to": "a", "keys": None}); print("  hotkey to a", where(agent))
    monkeypatch.setattr(share, "arranged", lambda: True)
    agent.on_key(87, True); print("  F11", where(agent))
    monkeypatch.setattr(share, "arranged", lambda: False)
    if agent.inside: agent.leave()
    # the VM's own dead corners
    agent.config["own"]["a"] = {**share_options_screen(), "corners": ["tl"], "corner": 100}
    agent.on_entered_desk("right", 1919, 400); agent.on_moved(0, -380); agent.on_moved(-500, 0); print("4 VM's dead corner:", where(agent))
    if agent.inside: agent.leave()
    # the size of the VM's desktop changed
    agent.on_entered_desk("right", 1919, 400); agent.guests["a"].size = (3840, 1080); agent.on_moved(500, 0); print("5 place told", agent.pointer.place(), "desktop is now", agent.guests["a"].size)

def share_options_screen():
    from virtmenu import share_options; return dict(share_options.SCREEN)

def test_sides(agent):
    agent.guests["b"].on = False
    desk(agent, ("a", (1920, 0, 1920, 1080), (0, 0), (1920, 1080)))
    seen = [set(agent.capture.sides)]
    agent.on_entered_desk("right", 1919, 400); seen.append(set(agent.capture.sides)); agent.on_moved(-500, 0); seen.append(set(agent.capture.sides)); print("\n", seen)
