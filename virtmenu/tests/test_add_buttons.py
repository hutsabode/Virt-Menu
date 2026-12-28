"""Add Drivers and Add Deskflow: when they ask, what they run, and that no text names a button that is called something else."""
import glob
import os
import types

import pytest

from virtmenu import driver_pages, gpu, gpu_pages, guest, names, virtual_screen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARED = "<shmem name='x'><model type='ivshmem-plain'/><size unit='M'>64</size></shmem>"
CARD = "<interface><mac address='52:54:00:76:6d:02'/></interface>"
SIZE = "2560x1440"
WINDOW = dict(size=SIZE, mib=gpu.frame_mib(2560, 1440), link=2)


def domain(inside="", system="ubuntu.com/ubuntu/26.04"):
    return (f"<domain xmlns:l='http://libosinfo.org/xmlns/libvirt/domain/1.0'><metadata><l:libosinfo><l:os id='http://{system}'/></l:libosinfo></metadata>"
            f"<devices>{inside}</devices></domain>")


class Window(gpu_pages.GpuPages, driver_pages.DriverPages, virtual_screen.VirtualScreenPages):
    """Only what the two buttons ask of the program's window. It writes down what they do."""
    current = "here"

    def __init__(self, state="running", window=None, now=None, saved=None, yes=True, system="ubuntu.com/ubuntu/26.04", out="READY"):
        self.state, self.yes, self.out = state, yes, out
        self.asked, self.ran, self.went, self.said, self.discs, self.finished = [], [], [], [], [], []
        self.plans = {"u": {"window": window}} if window else {}
        whole = domain(SHARED + CARD, system)
        now, saved = now or whole, saved or whole
        self.hosts = {gpu.URI: types.SimpleNamespace(dom=lambda _u: types.SimpleNamespace(XMLDesc=lambda flags: saved if flags & 2 else now), xml=lambda _u: saved)}

    blank = False                               # nothing is installed
    if_installed = lambda self, _uri, _uuid, _what, go: None if self.blank else go()    # noqa: E731
    gpu_plans = lambda self: self.plans                                             # noqa: E731
    vm = lambda self, _uri, _uuid: {"name": "box", "state": self.state}             # noqa: E731
    go = lambda self, node: self.went.append(node)                                  # noqa: E731
    say = lambda self, text: self.said.append(text)                                 # noqa: E731
    message = lambda self, text, detail="", kind=None: self.said.append(text)       # noqa: E731
    finish_picture = lambda self, _uri, _uuid, later: self.finished.append(later)   # noqa: E731

    new = True                                  # the VM was not in the grid before

    def helper_added(self, uuid, _name):
        self.placed = uuid

    def show_in_grid(self, uuid):
        self.went += [f"others|{uuid}"] if self.new else []
        return self.new

    def bg(self, fn, done=None, _doing=None, failed=None):
        done(dict(empty=self.blank, starts=set(), locked="", unread=False))         # what look_at_disks() says

    def ask(self, text, *_more, **_other):
        self.asked.append(text)
        return self.yes

    def root_steps(self, _title, steps, done, disc=None):
        self.ran += [args for args, _data in steps]
        self.discs.append(disc[0])
        done(self.out)


@pytest.mark.parametrize("state", ["running", "shut off"])
def test_writing_over_the_helper_needs_no_question(state):
    w = Window(state, WINDOW)
    w.add_helper(gpu.URI, "u")
    assert not w.asked and w.ran == [["helper-put", "u", "now", "over"]] and not w.finished and w.discs == [names.HELPER_DISC]
    assert w.placed == "u" and w.went == ["others|u"], "a new one is in the grid, and the person can drag it into place"
    w.new = False
    w.add_helper(gpu.URI, "u")
    assert w.went[1:] == ["here"], "whoever renews the helper stays"


@pytest.mark.parametrize("yes", [True, False])
def test_a_vm_never_goes_down_without_a_yes(yes):
    """The connection for the picture is missing in the running VM, or no guest agent answers there."""
    w = Window("running", WINDOW, now=domain(), yes=yes)
    w.add_helper(gpu.URI, "u")
    assert len(w.asked) == 1 and "Shut down" in w.asked[0] and bool(w.ran) == yes and w.finished == ([False] if yes else [])
    w = Window("running", WINDOW, yes=yes, out="LATER")
    w.add_helper(gpu.URI, "u")
    assert len(w.asked) == 1 and "Shut down" in w.asked[0] and w.finished == ([True] if yes else [])


def test_only_one_question_when_both_need_the_shutdown():
    w = Window("running", WINDOW, now=domain(), out="LATER")
    w.add_helper(gpu.URI, "u")
    assert len(w.asked) == 1 and w.finished == [True]


@pytest.mark.parametrize("cards, page", [(["a card"], "picture"), ([], "share")])
def test_a_vm_that_was_never_set_up_gets_the_page_with_the_choices(cards, page):
    w = Window()
    w.vm_gpus = lambda _uri, _uuid: cards
    w.add_helper(gpu.URI, "u")
    assert w.went == [f"{page}|{gpu.URI}|u"] and not w.ran and not w.asked


def test_another_resolution_makes_the_connection_again():
    w = Window("shut off", WINDOW)
    w.add_helper(gpu.URI, "u", "3840x2160")
    assert not w.asked and w.ran[0] == ["picture", "u", "3840x2160"] and w.ran[1][0] == "helper-put"


@pytest.mark.parametrize("system, runs, says", [("ubuntu.com/ubuntu/26.04", False, "has its drivers already"), ("microsoft.com/win/11", True, "The drivers are in"),
                                                ("microsoft.com/win/7", False, "can't add drivers"), ("", True, "The drivers are in")])
def test_add_drivers_says_only_after_the_click_what_is_special(monkeypatch, system, runs, says):
    monkeypatch.setattr(driver_pages.drivers, "seen", dict)
    w = Window(system=system)
    if not system:                              # nobody noted what the VM runs
        w.hosts[gpu.URI].xml = lambda _u: "<domain/>"
    monkeypatch.setattr(driver_pages, "guess", lambda xml, seen, real=driver_pages.guess: real(gpu.ET.fromstring(xml), seen))
    w.driver_disc = lambda _uri, uuid, start=True: w.said.append(f"disc {uuid}")
    w.add_drivers(gpu.URI, "u")
    assert w.ran == ([["drivers-put", "u"]] if runs else []) and says in (w.said if runs else w.asked)[0]
    assert ("disc u" in w.said) != runs, "the CD is offered where Virt Menu can't add anything"
    assert w.discs == ([names.DRIVER_DISC] if runs else [])


def test_memory_from_before_virt_menu_is_no_reason_for_a_shutdown():
    w = Window("running", dict(WINDOW, mib=32, path="/dev/shm/looking-glass"))
    w.add_helper(gpu.URI, "u")
    assert not w.asked and w.ran == [["helper-put", "u", "now", "over"]]


def test_what_counts_as_connected():
    assert gpu.wired(domain(SHARED + CARD), WINDOW) and gpu.wired(domain(SHARED), dict(WINDOW, link=None))
    assert not gpu.wired(domain(SHARED), WINDOW) and not gpu.wired(domain(CARD), WINDOW) and not gpu.wired(domain(SHARED), {})


def test_a_newer_helper_always_stays(monkeypatch):
    """All Shot may have brought it."""
    monkeypatch.setattr(guest, "our_version", lambda _system: (2, 6, 5))
    assert [guest.enough(v, "linux", True) for v in (None, (2, 6, 4), (2, 6, 5), (2, 6, 6))] == [False, False, False, True]
    assert [guest.enough(v, "linux", False) for v in (None, (2, 6, 4), (2, 6, 5), (2, 6, 6))] == [False, False, True, True]


def test_no_text_names_the_old_buttons():
    for path in glob.glob(f"{HERE}/virtmenu/*.py") + [f"{HERE}/README.md"]:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        assert not [old for old in ("Set up again", "Install helper", "Set up helper") if old in text], path


def test_an_empty_disk_stops_before_any_question(monkeypatch):
    """A VM without a system was set up for the picture and told to shut down, which it could not do, and only then came the word that it is empty."""
    monkeypatch.setattr(driver_pages.drivers, "seen", dict)
    w = Window("running", WINDOW, now=domain())
    w.blank = True
    w.add_helper(gpu.URI, "u")
    monkeypatch.setattr(driver_pages, "guess", lambda _xml, _seen: ("windows", "Windows 11"))
    assert not w.asked and not w.ran
    inserted = []
    w.driver_disc = lambda _uri, uuid, start=True: inserted.append((uuid, start))
    w.add_drivers(gpu.URI, "u")
    assert "No system is installed" in w.asked[0] and not w.ran and inserted == [("u", False)], "Windows Setup may need the CD, but nothing starts by itself"


@pytest.mark.parametrize("state", ["running", "shut off"])
@pytest.mark.parametrize("locked, answer, disc", [("BitLocker", True, True), ("BitLocker", "other", False), ("BitLocker", False, None),
                                                  ("", True, False), ("", "other", True), ("", False, None)])
def test_add_drivers_offers_the_cd_too(state, locked, answer, disc):
    """BitLocker keeps Virt Menu from writing to the disk. Then the CD is the coloured button, but no way is ever taken away."""
    w = Window(state, yes=answer)
    texts, inserted = [], []
    w.ask = lambda title, text, yes, danger=False, other="": texts.append((text, {yes, other})) or answer
    w.driver_disc = lambda _uri, uuid, start=True: inserted.append(uuid)
    w.ask_drivers(gpu.URI, "u", dict(empty=False, starts=set(), locked=locked, unread=False))
    assert texts[0][1] == {names.ADD_DRIVERS, names.DRIVER_DISC} and ("BitLocker" in texts[0][0]) == bool(locked)
    assert inserted == ["u"] * (disc is True) and w.ran == [["drivers-put", "u"]] * (disc is False)


def test_the_driver_cd_ends_on_the_screen_of_the_vm(monkeypatch):
    monkeypatch.setattr(driver_pages.drivers, "disc", lambda: "/drivers.iso")
    for state, start in (("running", True), ("shut off", True), ("shut off", False)):
        w = Window(state, WINDOW)
        w.desks, started, put, said = {}, [], [], []
        w.hosts = {gpu.URI: types.SimpleNamespace(insert_disc=lambda *a: put.append(a))}
        w.do = lambda _doing, fn, then: then(fn())
        w.start_afresh = lambda _uri, uuid: started.append(uuid)
        w.driver_disc(gpu.URI, "u", start)
        assert w.went == [f"screen|{gpu.URI}|u"] and put == [("u", "/drivers.iso")] and started == ["u"] * (start and state == "shut off") and not w.said
        desk = types.SimpleNamespace(kind="gpu", card_on=True, say=lambda text, acts=(), first=False: said.append((text, acts)))
        w.desk_note(gpu.URI, "u", desk, "gpu", [], True)
        assert "virtio-win-guest-tools" in said[0][0]


@pytest.mark.parametrize("state, picked", [("running", None), ("shut off", "gpu"), ("running", "terminal")])
def test_the_disc_by_hand_ends_on_the_screen_of_the_vm(state, picked):
    """No window to read and close comes first. The screen itself says what to do, until the person hides that."""
    w = Window(state, WINDOW)
    desk = types.SimpleNamespace(picked=picked, kind="gpu", card_on=False, missing=True, said=[])
    desk.say = lambda text, acts=(), first=False: desk.said.append((text, acts))
    w.desks, w.started = {f"{gpu.URI}|u": desk}, []
    w.hosts = {gpu.URI: types.SimpleNamespace(insert_disc=lambda *_a: None)}
    w.do = lambda _doing, fn, then: then(fn())
    w.start_afresh = lambda _uri, uuid: w.started.append(uuid)
    w.virtual_state = lambda _uri, _uuid: (None, None, "box")
    w.helper_disc(gpu.URI, "u")
    assert w.went == [f"screen|{gpu.URI}|u"] and not w.said and w.started == ["u"] * (state == "shut off") and desk.picked == ("gpu" if picked == "gpu" else None)
    w.desk_note(gpu.URI, "u", desk, "gpu", [], True)
    text, acts = desk.said[-1]
    assert "virtmenu-helper" in text and "install.sh" in text
    acts[0][1]()
    assert desk.said[-1][0] == "" and not w.installs_by_hand
