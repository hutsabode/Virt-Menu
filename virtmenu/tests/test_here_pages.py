"""This computer's line in the list of VMs, and what its power buttons say and do."""
import types

import pytest

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
pages = pytest.importorskip("virtmenu.here_pages")


def window(yes=True):
    """Just enough of the main window: this computer with two connections, and another computer. asked and done record what happens."""
    def host(local):
        return types.SimpleNamespace(local=local)
    w = types.SimpleNamespace(asked=[], done=[], hosts={"qemu:///session": host(True), pages.gpu.URI: host(True), "qemu+ssh://other/system": host(False)}, data={
        pages.gpu.URI: {"vms": [{"name": "A", "state": "running"}, {"name": "B", "state": "shut off"}, {"name": "C", "state": "paused"}]},
        "qemu:///session": "no answer", "qemu+ssh://other/system": {"vms": [{"name": "Far", "state": "running"}]}})
    w.here_host = lambda: pages.HerePages.here_host(w)
    w.running_here = lambda: pages.HerePages.running_here(w)
    w.ask = lambda text, detail, button, danger=False: w.asked.append((text, detail, button, danger)) or yes
    w.bg = lambda fn, *_a, **_k: fn()
    return w


def test_it_is_in_one_list_only():
    w = window()
    assert [uri for uri in w.hosts if pages.HerePages.here_row(w, uri)] == [pages.gpu.URI]
    del w.hosts[pages.gpu.URI]
    assert [uri for uri in w.hosts if pages.HerePages.here_row(w, uri)] == ["qemu:///session"]


def test_names_in_words():
    assert [pages.names(x) for x in ([], ["A"], ["A", "B"], ["A", "B", "C"])] == ["", "A", "A and B", "A, B and C"]


@pytest.mark.parametrize("what", list(pages.POWER))
def test_power_asks_first_and_names_the_vms(monkeypatch, what):
    ran = []
    monkeypatch.setattr(pages.core, "tool", ran.append)
    no = window(yes=False)
    pages.HerePages.here_power(no, what)
    assert not ran
    text, detail, _button, danger = no.asked[0]
    assert pages.computer() in text and "A and C" in detail and "Far" not in detail and danger
    pages.HerePages.here_power(window(), what)
    assert ran == [["systemctl", what]]
