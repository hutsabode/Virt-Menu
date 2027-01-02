"""The hardware that was chosen for a new VM gets into it without a second step, or the program says plainly why not."""
import types
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("gi")
pytest.importorskip("libvirt")
from test_gpu import UUID, Kernel, nvidia  # noqa: E402

from virtmenu import build_pages, builder, compare, gpu, new_hardware, vm_pages  # noqa: E402

CARD = ["0000:01:00.0", "0000:01:00.1"]
XML = f"<domain type='kvm'><name>fedora</name><uuid>{UUID}</uuid><os><type>hvm</type></os><features/><devices><video><model type='virtio'/></video></devices></domain>"
WITH = XML.replace("</devices>", "<hostdev type='pci'><source><address domain='0' bus='1' slot='0' function='0'/></source></hostdev></devices>")


def answers(**more):
    return dict(dict(uuid=UUID, name="fedora", method="iso", customize=False, cards=CARD[:1], devices=[], usb=[]), **more)


@pytest.fixture(params=["nvidia", "amd"])
def k(request, tmp_path, monkeypatch):
    """A computer with built-in graphics for the desktop and a card of each maker for the VM."""
    kern = Kernel(tmp_path)
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(gpu, "run", kern.run)
    monkeypatch.setattr(gpu, "holders", lambda nodes: {})
    kern.add("0000:00:02.0", "8086:a780", 0x0300, 0, "i915", True, "UHD 770", display="HDMI-A-1")
    if request.param == "nvidia":
        nvidia(kern)
    else:
        kern.add(CARD[0], "1002:73bf", 0x0300, 1, "amdgpu", False, "RX 6800 XT")
        kern.add(CARD[1], "1002:ab28", 0x0403, 1, "snd_hda_intel")
    return kern


def test_the_plan_holds_the_whole_card_and_the_usb_devices(k):
    mouse = dict(vendor="046d", product="c52b", name="Mouse", what="mouse")
    spec, changes, _notes = new_hardware.work_out(answers(usb=[mouse]), XML, types.SimpleNamespace(listAllDomains=lambda: []))
    assert spec["plan"]["devices"] == CARD and spec["plan"]["uuid"] == UUID and not spec["plan"]["no_video"]
    assert spec["plan"]["usb"] == [dict(vendor="046d", product="c52b")]
    assert changes[0].fixed and changes[0].text.count("<hostdev") == 3 and "<hostdev" not in changes[0].before
    assert gpu.check_plan_input(spec["plan"])["devices"] == CARD        # root accepts it


def test_a_card_that_is_gone_is_said_before_anything_is_made(k):
    with pytest.raises(gpu.GpuError, match="not in this computer"):
        new_hardware.work_out(answers(cards=["0000:09:00.0"]), XML, None)


class Dom:
    def __init__(self, on, reboot="restart"):
        self.on, self.reboot, self.set = on, reboot, []

    def isActive(self):
        return self.on

    def name(self):
        return "fedora"

    def XMLDesc(self, _flags):
        return f"<domain><on_reboot>{self.reboot}</on_reboot></domain>"

    def setLifecycleAction(self, *a):
        self.set.append(a)


def made(monkeypatch, dom, out="READY", password=True, wrong=""):
    """create() with a root part that only writes down what it was asked. Returns (what create() gave or raised, what happened in which order)."""
    log = []

    class Root:
        def __init__(self, _spec, _edits):
            log.append("password")
            if not password:
                raise builder.BuildError("The password was not entered, so nothing was changed.")

        def ask(self, what):
            log.append(what)
            if wrong:
                raise builder.BuildError(wrong)
            return out

        def close(self):
            log.append("closed")
    monkeypatch.setattr(builder, "RootHelp", Root)
    host = types.SimpleNamespace(dom=lambda _u: dom)
    try:
        return new_hardware.create(host, answers(), dict(plan=dict(devices=CARD), edits={}), lambda: log.append("made") or UUID), log
    except builder.BuildError as e:
        return e, log


def test_the_password_comes_first_and_the_card_right_after_the_vm(monkeypatch):
    dom = Dom(True)
    got, log = made(monkeypatch, dom)
    assert got == (UUID, dict(error="", restart=False)) and log == ["password", "made", "apply", "closed"]
    assert len(dom.set) == 1                    # it turns off at the end of the installer, so that the next start has the card
    assert not made(monkeypatch, dom := Dom(True, "destroy"))[0][1]["error"] and not dom.set
    assert made(monkeypatch, Dom(False), out="REBOOT")[0][1]["restart"]


def test_without_the_password_nothing_is_made(monkeypatch):
    got, log = made(monkeypatch, Dom(False), password=False)
    assert isinstance(got, builder.BuildError) and log == ["password"]


def test_a_card_that_did_not_get_in_is_said_with_the_reason(monkeypatch):
    got, log = made(monkeypatch, Dom(True), wrong="The disk is full.")
    assert got == (UUID, dict(error="The disk is full.", restart=False)) and log[-1] == "closed"
    (text, kind), = new_hardware.words(got[1], ET.fromstring(XML), None)
    assert "NOT" in text and "The disk is full." in text and kind == "bad"


def test_the_page_says_when_the_card_comes():
    ok, busy = dict(error="", restart=False), dict(error="", restart=True)
    saved, runs = ET.fromstring(WITH), ET.fromstring(XML.replace("<features/>", "<on_reboot>destroy</on_reboot>"))
    assert "Press Launch" in new_hardware.words(ok, saved, runs)[0][0]
    assert "not enough" in new_hardware.words(ok, saved, ET.fromstring(XML))[0][0]
    assert new_hardware.words(ok, saved, saved) == [] == new_hardware.words(None, saved, None)      # it runs with the card, so there is nothing to wait for
    assert "when the installer is done, and not before" in new_hardware.words(busy, saved, runs)[1][0]
    assert "before you start the VM" in new_hardware.words(busy, saved, None)[1][0]


class Window(new_hardware.NewHardwarePages, build_pages.BuildPages, vm_pages.VmPages):
    """Only what the questions need of the program's window."""
    current = "elsewhere"

    def __init__(self, answer=True):
        self.answer, self.asked, self.ran, self.went, self.builds = answer, [], [], [], {}
        self.hosts = {gpu.URI: types.SimpleNamespace(open=lambda: types.SimpleNamespace(listAllDomains=lambda: []))}

    take_risks = lambda self, _notes: True      # noqa: E731
    run_build = lambda self, spec: self.ran.append(spec["uuid"])        # noqa: E731
    go = lambda self, node: self.went.append(node)      # noqa: E731
    launch = lambda self, _uri, uuid: self.went.append(f"start {uuid}")         # noqa: E731
    confirm_hand_over = lambda self, *_a: True  # noqa: E731
    cfg = dict(confirm=False)

    def ask(self, text, detail, *_a, **_k):
        self.asked.append(f"{text} {detail}")
        return self.answer

    def bg(self, fn, done=None, _doing=None, failed=None):
        try:
            got = fn()
        except Exception as e:
            failed(e)
        else:
            done(got)


BUTTON = types.SimpleNamespace(set_sensitive=lambda _on: None)


def test_nothing_is_asked_for_a_vm_without_hardware_or_on_another_computer():
    w, got = Window(), []
    w.approve_hardware(gpu.URI, answers(cards=[]), None, got.append, BUTTON)
    w.approve_hardware("qemu+ssh://box/system", answers(), None, got.append, BUTTON)
    assert got == [None, None] and not w.asked


def test_the_vm_is_made_only_after_the_approval(k, monkeypatch):
    for yes in (True, False):
        w, got = Window(), []
        monkeypatch.setattr(compare, "review_each", lambda *_a, yes=yes: yes)
        w.approve_hardware(gpu.URI, answers(), lambda: XML, got.append, BUTTON)
        assert len(got) == yes and all(s["plan"]["devices"] == CARD and "xml" not in s["edits"] for s in got)


def test_hardware_that_cannot_go_leaves_the_choice_to_the_person(k):
    for yes in (True, False):
        w, got, a = Window(yes), [], answers(cards=["0000:09:00.0"])
        w.approve_hardware(gpu.URI, a, lambda: XML, got.append, BUTTON)
        assert "not in this computer" in w.asked[0] and got == ([None] if yes else []) and a["cards"] == ([] if yes else ["0000:09:00.0"])


@pytest.fixture
def half(monkeypatch):
    """A build whose system is installed, and that ended before the card was in."""
    spec = dict(uuid=UUID, system="ubuntu26.04", settings=dict(name="ubuntu"), card=CARD[0], cards=CARD[:1], plan=dict(devices=CARD), done=["image", "disk", "vm", "install", "clean"])
    monkeypatch.setattr(builder, "unfinished", lambda: [spec])
    monkeypatch.setattr(build_pages.GLib, "idle_add", lambda f: f())
    return spec


def test_a_build_that_was_cut_off_says_that_the_card_is_missing(half):
    w = Window()
    w.go_on_with_builds()
    assert "does not have its hardware yet" in w.asked[0] and w.ran == [UUID]
    half["done"].append("card")                 # after the restart it goes on by itself, as before
    w = Window()
    w.go_on_with_builds()
    assert not w.asked and w.ran == [UUID]


def test_a_vm_whose_installation_was_cut_off_says_so(half):
    """Ubuntu starts then, too, but without its desktop. Until 1.121.1 nothing said that, neither at the start of the program nor of the VM."""
    half.update(done=["image", "disk", "vm"], installing=True, desktop="ubuntu", card="", cards=[], plan=None)
    w = Window()
    w.go_on_with_builds()
    assert "is not fully installed yet" in w.asked[0] and w.ran == [UUID]
    for answer, ran, went in ((True, [UUID], []), (False, [], []), ("other", [], [f"start {UUID}"])):
        w = Window(answer)
        w.power(gpu.URI, dict(uuid=UUID, name="ubuntu", state="shut off"), "start")
        assert w.ran == ran and w.went == went and len(w.asked) == 1


def test_a_start_by_hand_before_the_card_is_in_asks(half):
    v = dict(uuid=UUID, name="ubuntu", state="shut off")
    for answer, ran, went in ((True, [UUID], []), (False, [], []), ("other", [], [f"start {UUID}"])):
        w = Window(answer)
        w.power(gpu.URI, v, "start")
        assert w.ran == ran and w.went == went and len(w.asked) == 1


def test_an_error_of_a_build_shows_on_every_page(half):
    w = Window()
    w.build_stopped(half, dict(error="No password.", build=None))
    assert "No password. It does not have the hardware that you chose." in w.asked[0] and w.went == [f"building|{UUID}"]
    w.current, w.asked = f"building|{UUID}", []
    w.build_stopped(half, dict(error="No password.", build=None))
    assert not w.asked                          # the page says it already


def test_a_stop_while_the_cards_driver_goes_in_asks(half):
    """The first start with the card installs its driver without a word on the screen. A stop in the middle left Ubuntu's packages half done."""
    half["done"].append("card")
    v = dict(uuid=UUID, name="ubuntu", state="running")
    for action in ("shutdown", "reboot", "reset", "off"):
        w, sent = Window(False), []
        w.do = lambda *a, sent=sent: sent.append(a)
        w.power(gpu.URI, v, action)
        assert "may still be installing its graphics driver" in w.asked[0] and not sent
        w.answer = True                         # a warning only: the person decides
        w.power(gpu.URI, v, action)
        assert len(sent) == 1
