"""The card on the private network becomes a virtio one only when the person says so, and they are told first whether Windows has the driver. Without it the VM loses its picture here."""
from types import SimpleNamespace

import pytest

from virtmenu import advice, driver_pages, drivers, gpu, guest

SLOW = "52:54:00:76:6d:02"


def vm(model="e1000e", windows=True, active=True):
    text = (f"<domain><name>pc-7</name><features>{'<hyperv/>' if windows else ''}</features><devices><interface><mac address='{SLOW}'/><model type='{model}'/></interface></devices></domain>")
    return SimpleNamespace(XMLDesc=lambda _f=0: text, name=lambda: "pc-7", isActive=lambda: active, UUIDString=lambda: "u")


@pytest.mark.parametrize("answer, word", ((True, "LINK-YES"), (False, "LINK-NO"), (None, "LINK-UNKNOWN")))
def test_the_root_tool_says_what_it_found(monkeypatch, answer, word):
    monkeypatch.setattr(guest, "network_driver", lambda _d: answer)
    monkeypatch.setattr("virtmenu.nested.is_windows", lambda root: root.find("features/hyperv") is not None)
    assert gpu.link_ready(vm()) == word
    assert gpu.link_ready(vm("virtio")) == "LINK-FINE" and gpu.link_ready(vm(windows=False)) == "LINK-YES"


def test_windows_own_store_of_drivers_is_asked(monkeypatch):
    noted, said = [], []
    monkeypatch.setattr(drivers, "remember", lambda uuid, **what: noted.append(what))
    monkeypatch.setattr(guest, "log", said.append)
    for code, out, wanted in ((0, "netkvm.inf_amd64_0123456789abcdef\r\n", True), (1, "File Not Found", False)):
        monkeypatch.setattr(guest.Agent, "run", lambda *_a, answer=(code, out), **_k: answer)
        assert guest.network_driver(vm()) is wanted and noted.pop() == {"network": wanted} and "NetKVM" in said.pop()

    def silent(*_a, **_k):
        raise guest.GpuError("no agent")
    monkeypatch.setattr(guest.Agent, "run", silent)
    assert guest.network_driver(vm()) is None and not noted


class Window(driver_pages.DriverPages):
    def __init__(self, finds="", agrees=True):
        self.finds, self.agrees, self.ran, self.asked, self.said = finds, agrees, [], [], []

    def vm(self, *_a):
        return {"name": "pc-7", "state": "running"}

    def root_steps(self, _title, steps, done, disc=None):
        self.ran.append(steps[0][0])
        done(self.finds + "\nREADY\n")

    def ask(self, title, text, yes, **_k):
        self.asked.append((text, yes))
        return self.agrees

    def say(self, text):
        self.said.append(text)


@pytest.mark.parametrize("finds, button, words", (("LINK-YES", "Change it", "is there"), ("LINK-NO", "Change it anyway", "loses its picture"), ("LINK-UNKNOWN", "Change it anyway", "couldn't be found out")))
def test_the_person_decides_in_every_case(finds, button, words):
    for agrees in (True, False):
        w = Window(finds, agrees)
        w.fast_card(gpu.URI, "u")
        assert w.asked[0][1] == button and words in w.asked[0][0] and "e1000e" in w.asked[0][0]
        assert w.ran == [["link-look", "u"]] + [["link-fast", "u"]] * agrees


def test_nothing_is_asked_when_the_card_is_fast_or_windows_was_off():
    w = Window("LINK-FINE")
    w.fast_card(gpu.URI, "u")
    assert not w.asked and w.ran == [["link-look", "u"]]
    w.drivers_are_in(gpu.URI, "u", True, "LINK-NO\nREADY\n")
    w.drivers_are_in(gpu.URI, "u", False, "LINK-NO\nREADY\n")
    assert not w.asked and "when it starts" in w.said[1]
    w.drivers_are_in(gpu.URI, "u", False, "LINK-YES\nREADY\n")
    assert len(w.asked) == 1 and w.ran[-1] == ["link-fast", "u"]


def test_the_button_of_the_warning_asks_and_opens_no_page():
    ran = []
    panel = SimpleNamespace(tips=[advice.tip("tip", "x", f"fast-card|{gpu.URI}|u"), advice.tip("tip", "y", "awake")], app=SimpleNamespace(fast_card=lambda *a: ran.append(a), go=ran.append))
    owner = next(c for c in vars(advice).values() if isinstance(c, type) and "act" in vars(c))
    owner.act(panel, 0)
    owner.act(panel, 1)
    assert ran == [(gpu.URI, "u"), "awake"]
