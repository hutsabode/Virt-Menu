"""Move Programs shows only the programs' windows on a VM's monitor, and what goes with that: which rows are sent, the name tags, the warnings, and the network card."""
import ctypes
import struct
import threading
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from virtmenu import advice, gpu, lend, programs, share, share_agent

SLOW = "52:54:00:76:6d:09"


def packed(*parts):
    return 1, 1, b"".join(struct.pack("<4iI", *p) for p in parts)


def test_spans_join_what_overlaps():
    assert lend.spans(None) is None and lend.spans((0, 1, b"")) is None         # the whole monitor
    assert lend.spans(packed()) == []
    assert lend.spans(packed((0, 50, 9, 10, 1), (5, 0, 9, 20, 0), (9, 10, 9, 15, 0))) == [(0, 25), (50, 60)]


def test_only_rows_with_windows_are_sent_and_later_ones_are_not_forgotten():
    w, r = 4, lend.ROWS                                                         # they are compared in blocks of so many
    h = 10 * r
    loan, sent = lend.Loan.__new__(lend.Loan), []
    loan._pixels = lambda first, rows, pixels, at, packed: sent.append((first, rows))
    pixels, copy = ctypes.create_string_buffer(bytes(w * h * 4), w * h * 4), (ctypes.c_char * (w * h * 4))()
    ctypes.memset(copy, 1, w * h * 4)
    state = 1, w, h, ctypes.addressof(pixels)
    assert loan._rows(state, copy, None, [(r, 3 * r)]) == 2 * r and sum(n for _f, n in sent) == 2 * r and min(f for f, _n in sent) == r
    assert loan._rows(state, copy, None, [(r, 3 * r)]) == 0                     # nothing new there
    pixels[8 * r * w * 4] = 7
    assert loan._rows(state, copy, None, [(r, 3 * r)]) == 0                     # beside the windows it doesn't matter
    assert loan._rows(state, copy, None, [(r, 4 * r)]) == r                     # black rows, too, because the VM may have an older picture there
    assert loan._rows(state, copy, None) == h - 3 * r


def vm(model, name="pc-7"):
    return ET.fromstring(f"<domain><name>{name}</name><devices><interface><mac address='52:54:00:62:ac:28'/><model type='e1000e'/></interface>"
                         f"<interface><mac address='{SLOW}'/>{model}</interface></devices></domain>")


def test_the_private_card_of_every_vm_can_be_switched(monkeypatch):
    said, saved = [], []
    monkeypatch.setattr(gpu, "log", said.append)
    conn = SimpleNamespace(defineXML=saved.append)
    for model in ("<model type='e1000e'/>", ""):                                # libvirt may leave the model out
        gpu.faster_link(conn, SimpleNamespace(XMLDesc=lambda _f, m=model: ET.tostring(vm(m), encoding="unicode")))
        assert [m.get("type") for m in ET.fromstring(saved.pop()).iter("model")] == ["e1000e", "virtio"] and "next start" in said.pop()
    gpu.faster_link(conn, SimpleNamespace(XMLDesc=lambda _f: ET.tostring(vm("<model type='virtio'/>"), encoding="unicode")))
    assert not said and not saved


def test_warnings_on_move_programs_are_about_the_vms_there():
    class Host:
        uri = gpu.URI

        def __init__(self, later, now):
            self.later, self.now = vm(later), ET.tostring(vm(now), encoding="unicode")

        def xml(self, _u):
            return self.later

        def dom(self, _u):
            return SimpleNamespace(isActive=lambda: 1, XMLDesc=lambda _f: self.now)
    old, new = "<model type='e1000e'/>", "<model type='virtio'/>"
    link = advice.tip("tip", "slow card", f"fast-card|{gpu.URI}|a")
    found = advice.about_shown([(Host(old, old), "a", [advice.tip("caution", "other"), link]), (Host(new, old), "b", []), (Host(new, new), "c", [])])
    assert [t["text"] for t in found][0] == "pc-7: slow card" and found[0]["level"] == "caution"
    assert "still the simulated e1000e" in found[1]["text"] and found[2]["text"] == "pc-7: other" and len(found) == 3

    page = advice.AdvicePages()
    page.programs_vms, page.went = lambda: ("a", "b"), []
    page.go, page.chosen, page.vm_of, page.drafts, page.vm = page.went.append, lambda: "vm|x|y", lambda _n: None, {}, None
    for page.current in ("programs", "warnings|programs", "home"):
        page.open_warnings()
    assert page.went == ["warnings|programs", "warnings|programs", "warnings"]


def test_all_icons_of_a_monitor_have_room():
    for wide, high in ((400, 250), (200, 110), (120, 70)):
        for count in (0, 1, 7, 15):
            size, across, rows = programs.shelf(count, wide, high, 46)
            assert across * rows >= count and rows >= 1 and across * (size + 4) + 4 <= wide
            assert rows * (size + 4) + 4 <= high
    assert programs.shelf(3, 400, 250, 46)[0] == 46 and programs.shelf(12, 400, 250, 46)[0] >= 24


def test_a_program_of_root_is_told_apart():
    w = programs.Window(1, "Terminal", "", (0, 0, 9, 9), False, False)
    assert all(programs.is_root(w._replace(title=t)) for t in ("root@pc: ~", "root: /etc", "pc root:"))
    assert programs.is_root(w._replace(key="gnome-terminal-root.desktop"))
    assert not any(programs.is_root(w._replace(title=t)) for t in ("me@pc: ~", "grassroots", "Roots: a film", "my root folder"))


def test_no_edge_is_watched_while_the_monitors_change(tmp_path, monkeypatch):
    """Mutter ends with the whole desktop when the pointer touches a watched edge just before the monitors change, see Capture.pause()."""
    monkeypatch.setattr(share, "still_path", lambda: str(tmp_path / "still.json"))
    done, status = [], {"still": 0}
    monkeypatch.setattr(share, "running", lambda: dict(status))
    agent = share_agent.Agent.__new__(share_agent.Agent)
    agent.still, agent.leave, agent.changed = 0, lambda: done.append("leave"), lambda: status.update(still=agent.quieted)
    agent.capture = SimpleNamespace(pause=lambda then: done.append(then), resume=lambda: done.append("resume"))
    still, inside, end = share.Still(), threading.Event(), threading.Event()

    def window():
        with still, still:                      # two monitors at once
            inside.set()
            end.wait(5)
    t = threading.Thread(target=window)
    t.start()
    while not share.held_still():
        pass
    agent.look_if_still()
    assert done[1] == "leave" and not inside.wait(0.1)      # the desktop hasn't answered yet, so the monitors must not change
    done[0]()
    while not inside.wait(0.01):
        agent.look_if_still()                   # the second one needs no new answer of the desktop
    assert len(done) == 2
    end.set()
    t.join()
    agent.look_if_still()
    assert done[2:] == ["resume"] and share.held_still() == 0
    status.clear()                              # no program in the background: nothing to wait for
    with share.Still():
        assert share.held_still() == 0
