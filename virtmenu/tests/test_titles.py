"""The title of a VM: what the lists show, and how a double click changes it."""
from types import SimpleNamespace

import pytest

core = pytest.importorskip("virtmenu.core")
from virtmenu import share  # noqa: E402

LIVE, CONFIG = core.libvirt.VIR_DOMAIN_AFFECT_LIVE, core.libvirt.VIR_DOMAIN_AFFECT_CONFIG


class Dom:
    """A VM with a definition that has a title or none."""
    def __init__(self, title="", on=False):
        self.title, self.on, self.asked = title, on, None

    UUIDString, name = lambda self: "u", lambda self: "win11-2"
    isActive, isPersistent, autostart = lambda self: self.on, lambda self: True, lambda self: 0
    state = lambda self: [1, 1] if self.on else [5, 1]

    def XMLDesc(self, _flags):
        return f"<domain><name>win11-2</name><uuid>u</uuid>{'<title>' + self.title + '</title>' if self.title else ''}<devices/></domain>"

    def setMetadata(self, what, text, _key, _uri, flags):
        self.title, self.asked = text or "", (what, text, flags)


def host(dom, monkeypatch):
    h = core.Host("qemu:///system")
    none = lambda: []
    h.conn = SimpleNamespace(isAlive=lambda: True, listAllDomains=lambda: [dom], listAllNetworks=none, listAllStoragePools=none, lookupByUUIDString=lambda _u: dom)
    h.describe = lambda _root, _local: ([], [])
    monkeypatch.setattr(core.vm_order, "in_order", lambda _uri, vms, _ages: vms)
    return h


@pytest.mark.parametrize("on", (False, True))
def test_the_title_is_shown_and_an_empty_one_brings_the_name_back(on, monkeypatch):
    dom = Dom(on=on)
    h = host(dom, monkeypatch)
    names = lambda: [(v["name"], v["real"]) for v in h.snapshot()["vms"]]
    assert names() == [("win11-2", "win11-2")]
    h.set_title("u", "Gaming PC")
    assert names() == [("Gaming PC", "win11-2")]
    assert dom.asked == (core.libvirt.VIR_DOMAIN_METADATA_TITLE, "Gaming PC", CONFIG | (LIVE if on else 0))
    h.set_title("u", "")
    assert dom.asked[1] is None and names() == [("win11-2", "win11-2")]


def test_the_grid_of_shared_screens_follows_the_title(monkeypatch):
    config, saved = {"vms": {"u": {"name": "win11-2"}}}, []
    monkeypatch.setattr(share, "load", lambda: config)
    monkeypatch.setattr(share, "save", saved.append)
    share.renamed("other", "x")
    assert not saved
    share.renamed("u", "Gaming PC")
    assert saved[0]["vms"]["u"]["name"] == "Gaming PC"


def test_a_display_does_not_take_the_keyboard_while_a_title_is_typed():
    """The first click of a double click opens the VM's display, which asks for the keyboard. That used to close the field for the title."""
    app = pytest.importorskip("virtmenu.app")
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("no screen")

    class Window(Gtk.Window):
        naming, do_set_focus = None, app.App.do_set_focus

    w, field, display = Window(), Gtk.Entry(), Gtk.Button()     # a button stands for the display: it can have the keyboard, too
    box = Gtk.Box()
    box.add(field)
    box.add(display)
    w.add(box)
    w.show_all()
    field.grab_focus()
    w.naming = {}
    display.grab_focus()
    assert w.get_focus() is field
    w.naming = None
    display.grab_focus()
    assert w.get_focus() is display
    w.destroy()


def test_arrange_opens_on_every_click():
    """Its entry once did nothing for a VM that had a choice already, because GTK reports a mark only when it moves. So it has none."""
    from gi.repository import Gtk
    if not Gtk.init_check([])[0]:
        pytest.skip("no display here")
    from types import SimpleNamespace as NS

    from virtmenu import screens, wall_pages
    done, b = [], Gtk.MenuButton()
    app = NS(arrange_viewed=lambda: done.append("page"), place_monitors=lambda: done.append("layout"))
    screens.fill(b, [("One", lambda: done.append("one"), False), ("Two", lambda: done.append("two"), True), *wall_pages.WallPages.arrange_items(app)])
    one, two, _line, arrange, _layout = b.get_popup().get_children()
    assert done == [] and two.get_active()              # making the menu is not a click
    assert not isinstance(arrange, Gtk.RadioMenuItem) and arrange.get_label() == "Arrange"
    arrange.activate(); arrange.activate(); one.activate(); arrange.activate()
    assert done == ["page", "page", "one", "page"]
