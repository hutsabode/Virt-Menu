"""The short report of Move Programs, which is pasted into a chat. See virtmenu/programs_report.py."""
from types import SimpleNamespace

from virtmenu import debug, lend, programs, programs_report

LOG = """2026-12-31 17:30:25,403 INFO Lending monitors: the VM at 10.0.0.1 is ready
2026-12-31 17:30:26,000 INFO Page home
2026-12-31 17:30:27,000 ERROR It broke
Traceback (most recent call last):
ValueError: this
2026-12-31 17:30:28,000 INFO Page programs
"""


def test_the_log_is_sorted_and_a_traceback_stays_whole():
    about, faults = programs_report.log_parts(LOG)
    assert about == [LOG.splitlines()[0]]
    assert faults == LOG.splitlines()[2:5]


def app():
    loan = SimpleNamespace(on=True, shows="a window for each program", pictures=7, why="", times=SimpleNamespace(screen="DP-1"))
    there = lend.monitor_of(0, 0, 1920, 1080, True, b"DP-1")
    return SimpleNamespace(
        cfg={"desk_way": "", "desk_windows": True, "wall": {}}, wall_both={}, lent={("u" * 36, 0): ("desk", loan)}, lender=SimpleNamespace(guests={"10.0.0.1": SimpleNamespace(can=255, monitors=[there])}),
        wall_guests=lambda: {"u" * 36: [there]}, wall_pieces=list, pictures_say=lambda: lambda: "a picture", cards_of_vms=lambda: {"0000:03:00.0": ("AMD Radeon", "u" * 36)}, vm=lambda _uri, _uuid: {"name": "Win11"}, in_vm_address=lambda _u: "10.0.0.1",
        data={"here": {"vms": [{"name": "Win11", "uuid": "u" * 36, "state": "running"}, {"name": "Off", "uuid": "o" * 36, "state": "shut off"}]}},
        helper_in=lambda _u: ((2, 25, 103), True), helper_brings=lambda _uri, _u: (2, 25, 104), hosts={"here": SimpleNamespace(dom=lambda _u: None)})


def test_it_says_what_runs_and_names_no_titles(monkeypatch):
    monkeypatch.setattr(programs, "how", lambda: programs.READY)
    monkeypatch.setattr(programs, "offers", lambda: {"Drag"})
    monkeypatch.setattr(programs, "look", lambda: ([programs.Window(1, "Chrome", "My bank", (5, 6, 700, 800), False, False)], {"DP-1": (0, 0, 1920, 1080)}))
    monkeypatch.setattr(programs_report, "inside", lambda _dom: 1 / 0)
    monkeypatch.setattr(debug, "tail", lambda *_a: LOG)
    text = programs_report.gather(app(), "here")()
    assert "AMD Radeon, at Win11" in text and "screen 1: 1920 x 1080 at 0, 0, DP-1" in text and "a picture" in text
    assert "helper 2.25.103, this virtual-virtman brings 2.25.104" in text and "a window for each program, 7 pictures" in text and "Off" not in text
    assert "Chrome: 700 x 800 at 5, 6, on DP-1" in text and "My bank" not in text and "10.0.0.1" not in text
    assert "ZeroDivisionError" in text and "ValueError: this" in text, "one part that fails doesn't take the others along"
    monkeypatch.setattr(debug, "tail", lambda *_a: LOG.splitlines()[0] * 9 + "\n" + (LOG.splitlines()[0] + " x" * 300 + "\n") * 200)
    monkeypatch.setattr(programs_report, "MOST", 5000)
    assert len(programs_report.gather(app(), "here")()) < 5100
