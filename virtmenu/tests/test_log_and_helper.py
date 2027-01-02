"""What must not fill the log, and the line on Move Programs about a VM with an older helper."""
import logging
import types

import libvirt
import pytest

from virtmenu import app, core, programs_pages, speed


def refuse(monkeypatch, words):
    """libvirt.open() fails with the next one of words each time."""
    said = iter(words)

    def fails(_uri):
        raise libvirt.libvirtError(next(said))
    monkeypatch.setattr(core.libvirt, "open", fails)


def knock(host, times=1):
    for _ in range(times):
        with pytest.raises(libvirt.libvirtError) as e:
            host.open()
        assert e.value.told
    host.rest = 0                               # as if the pause were over


def test_two_computers_that_are_off_are_in_the_log_once_each(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    a, b = core.Host("qemu+ssh://one/system"), core.Host("qemu+ssh://two/system")
    refuse(monkeypatch, ["no route"] * 6)
    for _ in range(3):
        knock(a, 5)
        knock(b, 5)
    lines = [r.getMessage() for r in caplog.records if "doesn't answer" in r.getMessage()]
    assert lines == ["one doesn't answer: no route", "two doesn't answer: no route"]


def test_another_reason_and_the_return_are_told(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    h = core.Host("qemu+ssh://one/system")
    refuse(monkeypatch, ["no route", "refused"])
    knock(h)
    knock(h)
    monkeypatch.setattr(core.libvirt, "open", lambda _uri: types.SimpleNamespace(isAlive=lambda: True))
    h._knock(None)
    assert [r.getMessage() for r in caplog.records if r.name == core.log.name] == ["one doesn't answer: no route", "one doesn't answer: refused", "one answers again"]
    assert h.why is None                        # the next loss is news again


def test_background_work_leaves_out_what_is_told(monkeypatch, caplog):
    class Now:                                  # runs the thread at once
        def __init__(self, target, daemon):
            self.start = target
    monkeypatch.setattr(app.threading, "Thread", Now)
    monkeypatch.setattr(app.GLib, "idle_add", lambda *_a: None)
    window = types.SimpleNamespace(last_failed="", say=lambda _t: None, spinner=types.SimpleNamespace(start=lambda: None), jobs=0)

    def fails(error):
        raise error
    app.App.bg(window, lambda: fails(speed.Stopped()))
    assert not caplog.records
    app.App.bg(window, lambda: fails(ValueError("a real fault")))
    assert "a real fault" in caplog.text


def test_an_older_helper_that_does_its_work_is_no_reason_to_say_anything():
    """The page asked for the new one after every version, and people installed it again and again."""
    window = types.SimpleNamespace(helper_in=lambda _u: ((2, 26, 0), True), no_real_windows=lambda _u: False)
    assert programs_pages.ProgramsPages.programs_old(window, "u") == ""


@pytest.mark.parametrize("have, system, wanted, real", [((2, 25, 0), "windows", True, True), ((2, 22, 0), "linux", True, True), ((2, 25, 103), "linux", True, False), ((2, 25, 0), "", True, False), ((2, 25, 0), "windows", False, False), ((2, 25, 100), "windows", True, False)])
def test_a_vm_with_an_older_helper_is_said_to_have_no_real_windows(have, system, wanted, real):
    """The first test version only said that something is new, so its real windows were missing without a word."""
    window = types.SimpleNamespace(helper_brings=lambda _uri, _u: (2, 25, 104), helper_in=lambda _u: (have, True), lender=None, ask_version=lambda _u: None, vm=lambda _uri, _u: {"name": "win"},
                                   cfg=dict(desk_windows=wanted), programs_about=lambda _u: (system, "a"))
    window.no_real_windows = lambda u: programs_pages.ProgramsPages.no_real_windows(window, u)
    assert window.no_real_windows("u") == real
    text = programs_pages.ProgramsPages.programs_old(window, "u")
    assert ("no real windows yet" in text) == bool(text) == real


@pytest.mark.parametrize("sure, can, real", [(False, 0, True), (True, 0, True), (False, programs_pages.lend.CAN_WINDOWS, False), (True, programs_pages.lend.CAN_WINDOWS, False)])
def test_what_the_helper_says_it_can_counts_more_than_its_version(sure, can, real):
    """Its version comes late or not at all, for example while the VM is busy, and then nothing said why there were no real windows."""
    P = programs_pages.ProgramsPages
    window = types.SimpleNamespace(helper_brings=lambda _uri, _u: (2, 25, 101), helper_in=lambda _u: ((2, 25, 0) if sure else None, sure), ask_version=lambda _u: None, vm=lambda _uri, _u: {"name": "win"},
                                   lender=types.SimpleNamespace(guests={"a": types.SimpleNamespace(can=can)}), programs_about=lambda _u: ("windows", "a"), cfg=dict(desk_windows=True))
    window.no_real_windows = lambda u: P.no_real_windows(window, u)
    assert ("no real windows yet" in P.programs_old(window, "u")) == real


def test_the_window_does_not_wait_for_what_libvirt_says_about_a_vm(monkeypatch):
    """It was asked three times a second on the window's thread, and a VM that was starting made the window stand still."""
    monkeypatch.setattr(programs_pages.guest, "likely_system", lambda _dom: "linux")
    clock, jobs = [100.0], []
    monkeypatch.setattr(programs_pages.time, "monotonic", lambda: clock[0])

    class Window(programs_pages.ProgramsPages):
        hosts = {programs_pages.gpu.URI: types.SimpleNamespace(dom=lambda _u: None)}

        def __init__(self):
            pass

        def in_vm_address(self, _uuid):
            return "a"

        def bg(self, fn, done, failed=None):
            jobs.append(lambda: done(fn()))
    w = Window()
    assert w.programs_about("u") == w.programs_about("u") == ("", "") and len(jobs) == 1
    jobs.pop()()
    assert w.programs_about("u") == ("linux", "a") and not jobs
    clock[0] += 21
    assert w.programs_about("u") == ("linux", "a") and len(jobs) == 1, "it is asked again, and the old answer serves meanwhile"


def test_after_moving_only_the_vms_without_real_windows_are_named():
    """A monitor is known by its model, not by its VM. The first letter of that was once taken for the VM, and every move ended with an error."""
    piece = lambda owner, key: types.SimpleNamespace(owner=owner, key=key)
    window = types.SimpleNamespace(vm=lambda _uri, u: None if u == "gone" else {"name": u}, no_real_windows=lambda u: u == "old", programs_old=lambda u: f"{u} is old")
    pieces = [piece("", "410c0fc38f080100"), piece("old", "4975010b00000000@AMD"), piece("old", "220e163801010101"), piece("new", "x"), piece("gone", "y")]
    assert programs_pages.ProgramsPages.programs_lack(window, pieces) == ["old is old"]
