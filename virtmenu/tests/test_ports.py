"""Two VMs with the same fixed port for their screens: the running one is named, and the other can start with an automatic port."""
import xml.etree.ElementTree as ET

import pytest

core = pytest.importorskip("virtmenu.core")


def vm(*screens):
    return ET.fromstring(f"<domain><devices>{''.join(screens)}</devices></domain>")


FIXED = "<graphics type='vnc' port='5900' autoport='no' listen='127.0.0.1'/>"
AUTO = "<graphics type='vnc' port='-1' autoport='yes' listen='127.0.0.1'/>"
SPICE = "<graphics type='spice' port='5901' tlsPort='5902' autoport='no'/>"
WEB = "<graphics type='vnc' port='-1' autoport='yes' websocket='5700'/>"


@pytest.mark.parametrize("screen, ports, running", [(FIXED, [5900], [5900]), (AUTO, [], []), (AUTO.replace("-1", "5903"), [], [5903]), (SPICE, [5901, 5902], [5901, 5902]), (WEB, [5700], [5700]),
                                                    ("<graphics type='spice'><listen type='none'/></graphics>", [], [])])
def test_which_ports_a_screen_asks_for(screen, ports, running):
    g = ET.fromstring(screen)
    assert core.fixed_ports(g) == ports and core.fixed_ports(g, True) == running


def test_only_the_screen_in_the_way_changes():
    vnc, spice = core.automatic(vm(FIXED, SPICE), [5900]).findall("devices/graphics")
    assert (vnc.get("port"), vnc.get("autoport"), vnc.get("listen")) == ("-1", "yes", "127.0.0.1") and spice.get("port") == "5901"
    vnc, spice = core.automatic(vm(FIXED, SPICE), [5902]).findall("devices/graphics")
    assert vnc.get("port") == "5900" and (spice.get("port"), spice.get("tlsPort"), spice.get("autoport")) == ("-1", None, "yes")
    assert core.automatic(vm(WEB), [5700]).find("devices/graphics").get("websocket") == "-1"


class Dom:
    def __init__(self, name, root, on=False, saved=None, title=""):
        self.root, self.on, self.saved, self.title, self.called = root, on, saved, title, name

    isActive = lambda self: self.on
    hasManagedSaveImage = lambda self, _f: self.saved is not None
    managedSaveGetXMLDesc = lambda self, _f: ET.tostring(self.saved, encoding="unicode")
    XMLDesc = lambda self, _f=0: ET.tostring(self.root, encoding="unicode")
    name = UUIDString = lambda self: self.called

    def metadata(self, *_a):
        return self.title


def host(monkeypatch, mine, *others, taken=()):
    h = core.Host("qemu:///system")
    monkeypatch.setattr(core, "port_open", lambda p: p not in taken)
    h.dom, h.xml = lambda _u: mine, lambda _u: mine.root
    h.open = lambda: type("C", (), {"listAllDomains": staticmethod(lambda _f=0: list(others))})
    return h


def test_the_vm_that_has_the_port_is_named(monkeypatch):
    netbsd = Dom("test-netbsd", vm(FIXED), on=True)
    assert host(monkeypatch, Dom("studio", vm(FIXED)), netbsd, taken=[5900]).port_conflict("u") == [("vnc", 5900, "test-netbsd")]
    netbsd.title = "NetBSD"                     # the lists show titles
    assert host(monkeypatch, Dom("studio", vm(SPICE.replace("5901", "5900"))), netbsd).port_conflict("u") == [("spice", 5900, "NetBSD")]
    assert host(monkeypatch, Dom("studio", vm(FIXED)), taken=[5900]).port_conflict("u") == [("vnc", 5900, "")]     # another program
    assert host(monkeypatch, Dom("studio", vm(AUTO)), netbsd, taken=[5900]).port_conflict("u") == []
    assert host(monkeypatch, Dom("studio", vm(FIXED), on=True), netbsd).port_conflict("u") == []


def test_a_saved_vm_wants_the_port_that_it_had(monkeypatch):
    other = Dom("other", vm(AUTO.replace("-1", "5903")), on=True)
    mine = Dom("mine", vm(AUTO), saved=vm(FIXED.replace("5900", "5903")))
    assert host(monkeypatch, mine, other).port_conflict("u") == [("vnc", 5903, "other")]


def test_a_new_vnc_screen_has_no_fixed_port():
    g = core.set_vnc(vm()).find("devices/graphics")
    assert (g.get("port"), g.get("autoport"), g.get("listen")) == ("-1", "yes", "127.0.0.1")


def test_the_setting_for_the_first_port_still_counts(monkeypatch):
    """It is under Settings, so who chose a number there gets fixed ports from it on. Without a choice they are automatic."""
    h = host(monkeypatch, Dom("new", vm()), Dom("other", vm(FIXED.replace("5900", "6000"))), taken=[6001])
    assert h.new_port() == 0 and "port=" not in " ".join(h.screens("vnc"))
    monkeypatch.setattr(core, "FIRST_PORT", 6000)
    assert h.new_port() == 6002 and h.new_port(taken=[6002]) == 6003 and "port=6002" in " ".join(h.screens("vnc"))
