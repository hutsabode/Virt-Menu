"""Add Drivers and Add Deskflow: when they ask, what they run, and that no text names a button that is called something else."""
import glob
import inspect
import os
import types

import pytest

from virtmenu import driver_pages, gpu, gpu_pages, guest, names, screens, virtual_screen

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARED = "<shmem name='x'><model type='ivshmem-plain'/><size unit='M'>64</size></shmem>"
CARD = "<interface><mac address='52:54:00:76:6d:02'/></interface>"
SIZE = "2560x1440"
WINDOW = dict(size=SIZE, mib=gpu.frame_mib(2560, 1440), link=2)


def domain(inside="", system="ubuntu.com/ubuntu/26.04"):
    return (f"<domain xmlns:l='http://libosinfo.org/xmlns/libvirt/domain/1.0'><metadata><l:libosinfo><l:os id='http://{system}'/></l:libosinfo></metadata>"
            f"<devices>{inside}</devices></domain>")


@pytest.fixture(autouse=True)
def quick_card(monkeypatch):
    """The XML of these VMs is only text. What is said about a slow network card is in test_window_only.py."""
    monkeypatch.setattr(gpu, "slow_link", lambda _root: None)


class Window(gpu_pages.GpuPages, driver_pages.DriverPages, virtual_screen.VirtualScreenPages):
    """Only what the two buttons ask of the program's window. It writes down what they do."""
    current = "here"

    def __init__(self, state="running", window=None, now=None, saved=None, yes=True, system="ubuntu.com/ubuntu/26.04", out="READY"):
        self.state, self.yes, self.out = state, yes, out
        self.asked, self.ran, self.went, self.said, self.discs, self.finished = [], [], [], [], [], []
        self.plans = {"u": {"window": window}} if window else {}
        whole = domain(SHARED + CARD, system)
        now, saved = now or whole, saved or whole
        self.hosts = {gpu.URI: types.SimpleNamespace(local=True, dom=lambda _u: types.SimpleNamespace(XMLDesc=lambda flags: saved if flags & 2 else now), xml=lambda _u: saved)}

    copied = lambda self, _what, _host: None                                       # noqa: E731
    blank = False                               # nothing is installed
    if_installed = lambda self, _uri, _uuid, _what, go: None if self.blank else go()    # noqa: E731
    gpu_plans = lambda self: self.plans                                             # noqa: E731
    vm = lambda self, _uri, _uuid: {"name": "box", "state": self.state}             # noqa: E731
    go = lambda self, node: self.went.append(node)                                  # noqa: E731
    say = lambda self, text: self.said.append(text)                                 # noqa: E731
    message = lambda self, text, detail="", kind=None: self.said.append(text)       # noqa: E731
    finish_picture = lambda self, _uri, _uuid, later: self.finished.append(later)   # noqa: E731

    def prove_helper(self, _uri, _uuid, seconds, by_disc=False, more=""):
        self.proved = seconds, by_disc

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

    vm_gpus = lambda self, _uri, _uuid: []                                           # noqa: E731

    def root_steps(self, _title, steps, done, disc=None):
        self.ran += [args for args, _data in steps]
        self.discs.append(disc and disc[0])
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
    # Without a guest agent the disc is offered first, because it needs no restart. Only the other button shuts the VM down
    w = Window("running", WINDOW, yes="other" if yes else False, out="LATER")
    w.add_helper(gpu.URI, "u")
    assert len(w.asked) == 1 and "guest agent" in w.asked[0] and w.finished == ([True] if yes else [])


def test_only_one_question_when_both_need_the_shutdown():
    w = Window("running", WINDOW, now=domain(), out="LATER")
    w.add_helper(gpu.URI, "u")
    assert len(w.asked) == 1 and w.finished == [True]


PUT, SHARE, PICTURE = ["helper-put", "u", "now", "over"], ["share", "u"], ["picture", "u", SIZE]


@pytest.mark.parametrize("state, cards, system, ran, asks, off", [
    ("running", ["a card"], "ubuntu.com/ubuntu/26.04", [[*PICTURE, "direct"], SHARE, PUT], "Shut down", [False]),
    ("running", ["a card"], "microsoft.com/win/11", [PICTURE, PUT], "Shut down", [False]),             # the picture's step makes the network card
    ("running", [], "ubuntu.com/ubuntu/26.04", [SHARE, PUT], "Connect", []),                            # no picture to bring, so no restart
    ("shut off", ["a card"], "ubuntu.com/ubuntu/26.04", [[*PICTURE, "direct"], SHARE, PUT], "Connect", [])])
def test_one_press_does_everything_after_one_question(state, cards, system, ran, asks, off):
    """A VM needed the button on up to three pages: for the picture, for the mouse, and for the helper. Each made only what its page was about."""
    w = Window(state, now=domain(system=system), saved=domain(system=system))
    w.vm_gpus = lambda _uri, _uuid: cards
    w.add_helper(gpu.URI, "u")
    assert w.ran == ran and len(w.asked) == 1 and asks in w.asked[0] and w.finished == off


def test_the_restart_can_wait():
    """Everything goes in all the same, and the person shuts the VM down when it suits them."""
    w = Window("running", now=domain(), saved=domain(), yes="other")
    w.vm_gpus = lambda _uri, _uuid: ["a card"]
    w.add_helper(gpu.URI, "u")
    assert w.ran == [[*PICTURE, "direct"], SHARE, PUT] and len(w.asked) == 1 and not w.finished and w.proved == (40, False)


def test_a_network_card_that_cannot_go_into_a_running_vm_leads_to_the_restart():
    w = Window("running", now=domain(), saved=domain(), out="RESTART READY")
    w.add_helper(gpu.URI, "u")
    assert len(w.asked) == 2 and "Shut down" in w.asked[1] and w.finished == [False]


@pytest.mark.parametrize("state", ["running", "shut off"])
@pytest.mark.parametrize("yes", [True, False])
def test_the_disc_brings_the_connections_too_and_restarts_nothing(state, yes):
    w = Window(state, now=domain(), saved=domain(), yes=yes)
    w.desks, w.started, order = {}, [], []
    w.hosts[gpu.URI].bring_ours, w.hosts[gpu.URI].insert_disc = (lambda path, *_: path), (lambda *_a: order.append("disc"))
    w.do = lambda _doing, fn, then: then(fn())
    w.bg = lambda fn, done, failed=None: done(fn())
    w.vm_gpus, w.start_afresh = lambda _uri, _uuid: ["a card"], lambda _uri, uuid: w.started.append((uuid, len(w.ran)))
    w.helper_disc(gpu.URI, "u")
    assert order == ["disc"] and len(w.asked) == 1 and w.ran == ([[*PICTURE, "direct"], SHARE] if yes else []) and not w.finished
    assert w.started == ([("u", 2 * yes)] if state == "shut off" else []), "it starts last, with everything in it"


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
    assert ("disc u" in w.said) != runs, "the CD is offered where virtual-virtman can't add anything"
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
    """BitLocker keeps virtual-virtman from writing to the disk. Then the CD is the coloured button, but no way is ever taken away."""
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
        w.hosts = {gpu.URI: types.SimpleNamespace(local=True, bring_ours=lambda path, *_: path, insert_disc=lambda *a: put.append(a))}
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
    w.hosts = {gpu.URI: types.SimpleNamespace(local=True, bring_ours=lambda path, *_: path, insert_disc=lambda *_a: None)}
    w.do = lambda _doing, fn, then: then(fn())
    w.start_afresh = lambda _uri, uuid: w.started.append(uuid)
    w.lacking = None
    w.bg = lambda _fn, done, failed=None: done(types.SimpleNamespace(steps=[], card=False))        # the VM has all it needs
    w.virtual_state = lambda _uri, _uuid: (None, None, "box")
    w.from_here_fits = lambda _uri, _uuid: True
    w.helper_disc(gpu.URI, "u")
    assert w.went == [f"screen|{gpu.URI}|u"] and not w.said and w.started == ["u"] * (state == "shut off") and desk.picked == ("gpu" if picked == "gpu" else None)
    w.desk_note(gpu.URI, "u", desk, "gpu", [], True)
    text, acts = desk.said[-1]
    assert "virtmenu-helper" in text and "install.sh" in text
    acts[0][1]()                                # the way without the VM's desktop, see second_door.py
    assert w.went[-1] == f"fromhere|{gpu.URI}|u"
    acts[-1][1]()
    assert desk.said[-1][0] == "" and not w.installs_by_hand


@pytest.mark.parametrize("running, words, press", [(True, "still installing itself. Its desktop comes later. Leave it on", "Show how far it is"),
                                                   (False, "not fully installed. Its desktop can be missing", "Finish the installation")])
def test_an_ubuntu_without_its_desktop_says_why(monkeypatch, running, words, press):
    """Its screen shows a sign-in in text, like a finished system without a desktop."""
    from virtmenu import builder
    monkeypatch.setattr(builder, "unfinished", lambda: [dict(uuid="u", system="ubuntu26.04", desktop="ubuntu", installing=True, done=["vm"])])
    w, said = Window("running", WINDOW), []
    w.builds = {"u": {"running": running}}
    desk = types.SimpleNamespace(picked=None, kind="spice", card_on=False, missing=False, say=lambda text, acts=(), first=False: said.append((text, acts)))
    w.desk_note(gpu.URI, "u", desk, "spice", [], False)
    assert words in said[0][0] and said[0][1][0][0] == press
    said[0][1][0][1]()
    assert w.went[-1] == "building|u"


FAR = "qemu+ssh://root@far/system"


@pytest.mark.parametrize("press, disc", [("add_helper", "helper_disc"), ("add_drivers", "driver_disc")])
def test_a_vm_on_another_computer_has_the_same_buttons_and_gets_the_cd(press, disc):
    """They were hidden there until 1.80.0, and nobody could know why. Writing into its disk from here is not possible, so the click says that and offers the CD."""
    for yes in (True, False):
        w, put = Window(yes=yes), []
        w.hosts[FAR] = types.SimpleNamespace(local=False, label="far")
        setattr(w, disc, lambda _uri, uuid, *_: put.append(uuid))
        getattr(w, press)(FAR, "u")
        assert w.asked == ["box runs on another computer."] and put == ["u"] * yes and not w.ran


def test_no_button_below_the_screen_depends_on_where_the_vm_runs():
    source = inspect.getsource(screens.VmDesk.__init__)
    assert "set_visible(uri" not in source and all(name in source for name in ("ADD_DRIVERS", "ADD_HELPER", "PUT_CD", "HELPER_DISC"))


@pytest.mark.parametrize("answers, by_disc, said", [
    ([None, (2, 25, 101), (2, 25, 104)], False, "The helper runs in box."),
    ([(2, 25, 101)], False, "The new helper does not run in box."),
    ([None], False, "The new helper does not run in box."),
    ([(2, 25, 101)], True, "box still runs helper 2.25.101. The Deskflow CD brings 2.25.104")])
def test_the_program_says_which_helper_runs_afterwards(monkeypatch, answers, by_disc, said):
    """Somebody pressed the buttons five times, because nothing told whether the helper had gone in."""
    clock = [0.0]
    monkeypatch.setattr(gpu_pages.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gpu_pages.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    left = list(answers)
    monkeypatch.setattr(guest, "answers", lambda _dom: left.pop(0) if len(left) > 1 else left[0])
    w = Window()
    w.helpers_now, w.helper_brings = {}, lambda _uri, _uuid: (2, 25, 104)
    w.bg = lambda fn, done, failed=None: done(fn())
    gpu_pages.GpuPages.prove_helper(w, gpu.URI, "u", 10, by_disc)
    assert w.said[-1] == said
    assert w.helpers_now == ({"u": answers[-1]} if answers[-1] else {}), "the line on Move Programs goes at once"


@pytest.mark.parametrize("window, now, saved, lacks, ran", [
    (None, domain(), domain(), "connection", [["picture", "u", SIZE, "direct"]]),
    (dict(WINDOW, link=None), domain(), domain(SHARED), "start", []),
    (dict(WINDOW, link=None), domain(SHARED), domain(SHARED), "", None)])
def test_the_cd_leads_to_direct_access_as_well(monkeypatch, window, now, saved, lacks, ran):
    """On Fedora only the CD can bring the helper. It answered, and Direct Access showed nothing, because the VM lacked the connection or had not been off since."""
    monkeypatch.setattr(guest, "answers", lambda _dom: (2, 27, 0))
    w = Window("running", window, now=now, saved=saved)
    w.helpers_now, w.helper_brings, w.vm_gpus, again = {}, lambda _uri, _uuid: (2, 27, 0), lambda _uri, _uuid: ["card"], []
    w.start_afresh = lambda _uri, uuid: again.append(uuid)
    w.root_steps = lambda _title, steps, done: (w.ran.extend(a for a, _d in steps), done("READY"))
    w.bg = lambda fn, done, failed=None: done(fn())
    assert w.picture_lacks(gpu.URI, "u") == lacks
    gpu_pages.GpuPages.prove_helper(w, gpu.URI, "u", 10, True)
    assert w.ran == (ran or []) and again == ([] if ran is None else ["u"])
    assert bool(w.asked) == (ran is not None)
    w = Window("running", window, now=now, saved=saved, yes=False)              # without the click the VM stays as it is
    w.vm_gpus, w.start_afresh = lambda _uri, _uuid: ["card"], None
    w.offer_picture(gpu.URI, "u", "")
    assert not w.ran


def test_a_vm_that_is_off_is_not_asked_for_its_helper():
    w = Window("shut off", WINDOW)
    w.add_helper(gpu.URI, "u")
    assert not hasattr(w, "proved")
    w = Window("running", WINDOW)
    w.add_helper(gpu.URI, "u")
    assert w.proved == (40, False)


def test_a_vm_whose_helper_answers_does_not_go_down_for_a_newer_one():
    """The disc never asked for a restart, and Add Deskflow did."""
    bare = domain(CARD)                         # what runs lacks the shared memory that was written down meanwhile
    w = Window("running", WINDOW, now=bare)
    w.helpers_now = {"u": (2, 25, 101)}
    w.add_helper(gpu.URI, "u")
    assert not w.asked and not w.finished and w.ran == [["helper-put", "u", "now", "over"]] and w.proved == (40, False)
    w = Window("running", WINDOW, now=bare)
    w.add_helper(gpu.URI, "u")
    assert w.finished == [False], "nothing answers, so the picture needs the start"


@pytest.mark.parametrize("answer, disc, finished", [(True, 1, []), ("other", 0, [True]), (False, 0, [])])
def test_without_a_guest_agent_the_disc_is_offered_first(answer, disc, finished):
    w = Window("running", WINDOW, out="LATER", yes=answer)
    w.helper_disc = lambda *_a: w.went.append("disc")
    w.add_helper(gpu.URI, "u")
    assert len(w.asked) == 1 and w.went.count("disc") == disc and w.finished == finished


def test_a_report_from_move_programs_is_made_once_and_holds_its_vms():
    """The button Debug report there saves at once. A second click while it collects does nothing."""
    w, jobs, wrote = Window(), [], []
    w.panes, w.screen_facts = {}, lambda _uri, uuid: lambda: f"facts of {uuid}"
    w.write_report = lambda path, shown, look: wrote.append(look()) or (path, True)
    w.bg = lambda fn, done=None, _doing=None, failed=None: jobs.append((fn, done))
    w.report_now(("a", "b"))
    w.report_now(("a", "b"))
    assert len(jobs) == 1
    fn, done = jobs[0]
    done(fn())
    assert wrote == ["facts of a\n\nfacts of b"] and w.said == ["The report is saved."] and not w.reporting
