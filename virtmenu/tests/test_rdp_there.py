"""RDP for the screen of a connected computer, see rdp_there.py and own_screen_pages.py. The program itself is not started here: that needs a screen."""
import gzip
import os
import subprocess

import pytest

from virtmenu import connect, own_screens, rdp_there

T = connect.Target("tower", "", "virtmenu", "virtmenu")
SAYS_SO = b"#!/bin/sh\n[ \"$1\" = --version ] && exit 0\necho pictures\n"


@pytest.fixture
def there(tmp_path, monkeypatch):
    """Another computer: ssh runs the line right here, with a home folder of its own. Returns that folder."""
    home = tmp_path / "home"
    home.mkdir()
    (tmp_path / "ssh").write_text(f'#!/bin/sh\nfor last; do :; done\necho x >> {tmp_path}/logins\nHOME={home} exec sh -c "$last"\n')
    (tmp_path / "ssh").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setattr(rdp_there, "_there", set())
    monkeypatch.setattr(rdp_there, "program", lambda: ("virtmenu-rdp-0123456789ab", gzip.compress(SAYS_SO)))
    return home / rdp_there.FOLDER


def names(folder):
    return sorted(p.name for p in folder.iterdir())


def test_the_program_comes_once_and_replaces_an_older_one(there, tmp_path):
    there.mkdir(parents=True)
    (there / "virtmenu-rdp-ffffffffffff").write_text("old")
    rdp_there.send(T)
    assert names(there) == ["virtmenu-rdp-0123456789ab"]
    assert (there / "virtmenu-rdp-0123456789ab").read_bytes() == SAYS_SO and (there / "virtmenu-rdp-0123456789ab").stat().st_mode & 0o777 == 0o700
    logins = (tmp_path / "logins").read_text()
    rdp_there.send(T)                           # known now, so not even asked
    assert (tmp_path / "logins").read_text() == logins


def test_a_broken_line_leaves_nothing_that_looks_like_the_program(there, monkeypatch):
    monkeypatch.setattr(rdp_there, "program", lambda: ("virtmenu-rdp-0123456789ab", gzip.compress(SAYS_SO)[:-9]))
    with pytest.raises(connect.Trouble, match="could not be put there"):
        rdp_there.send(T)
    assert names(there) == [] and not rdp_there._there


def test_a_system_that_can_not_run_it_says_so(there, monkeypatch):
    monkeypatch.setattr(rdp_there, "program", lambda: ("virtmenu-rdp-0123456789ab", gzip.compress(b"#!/bin/sh\necho too old >&2\nexit 1\n")))
    with pytest.raises(connect.Trouble, match="x86-64.*too old"):
        rdp_there.send(T)


def test_the_display_gets_what_the_program_says(there):
    door = own_screens.to_connected("qemu+ssh://virtmenu@tower/system", rdp=True)
    with os.fdopen(door.take(), "rb") as f:
        assert f.read() == b"pictures\n"
    assert door.why() == ""


def test_a_folder_that_was_emptied_is_filled_again(there):
    rdp_there.send(T)
    (there / "virtmenu-rdp-0123456789ab").unlink()
    door = own_screens.to_connected("qemu+ssh://virtmenu@tower/system", rdp=True)
    os.close(door.take())
    assert "sends it anew" in door.why() and not rdp_there._there


def test_the_shipped_program_starts_and_needs_nothing_but_glibc():
    """Other systems have other libraries, so it may ask for none."""
    path = next(p for p in rdp_there.PROGRAMS if os.path.isfile(p))
    assert b"virtmenu-rdp, with FreeRDP" in subprocess.run([path, "--version"], capture_output=True, check=True).stdout
    needs = {line.split()[0].split(".so")[0] for line in subprocess.run(["ldd", path], capture_output=True, text=True, check=True).stdout.splitlines()}
    assert needs <= {"linux-vdso", "libc", "libm", "/lib64/ld-linux-x86-64"}, needs
    r = subprocess.run([path, "/nowhere"], capture_output=True, stdin=subprocess.DEVNULL, check=False)
    assert r.returncode == 1 and b"FileNotFoundError" in r.stderr       # the word that own_screens.py looks for


def test_when_rdp_ends_vnc_goes_on_once(monkeypatch):
    """The choice stays RDP. Only this time VNC takes over, and Connect again begins with RDP."""
    pytest.importorskip("gi")
    from virtmenu import own_screen_pages
    monkeypatch.setattr(own_screen_pages.GLib, "idle_add", lambda f: f())
    kinds = []

    class Pane:
        def __init__(self, on_end, _mode, door=None, get_fd=None, takes_text=True):
            kinds.append("rdp" if door else "vnc")
            self.on_end = on_end
    monkeypatch.setattr(own_screen_pages.displays, "RealRdpPane", Pane)
    monkeypatch.setattr(own_screen_pages.displays, "VncPane", Pane)

    class View:
        """What ScreenView does with a display."""
        def __init__(self, make):
            self.make, self.pane = make, None

        def start(self):
            self.pane = self.make(self.ended, "fit")

        def ended(self, _message="", _offers=()):
            self.pane = None

    class App(own_screen_pages.OwnScreenPages):
        cfg = {"rdp_screens": ["u"]}
        panes = {}
        said = []
        say = said.append
        own_news = staticmethod(lambda: None)
        bg = staticmethod(lambda work, done, *_a, **_k: done(work()))

        def show_view(self, node, _title, make, _extra):
            self.panes[node] = View(make)
            self.panes[node].start()
    app = App.__new__(App)
    door = lambda rdp=False: own_screens.Door().begin(lambda: "")
    app.own_view("there|u", "tower", door, [], None, rdp=lambda: app.own_way("u") == "rdp")
    view = app.panes["there|u"]
    view.pane.on_end("The RDP session ended.")
    assert kinds == ["rdp", "vnc"] and view.pane and "VNC" in app.said[-1]
    view.pane.on_end("over")                    # VNC has ended as well: now the reason stands there, and nothing starts by itself
    assert kinds == ["rdp", "vnc"] and not view.pane
    view.start()
    assert kinds == ["rdp", "vnc", "rdp"]


@pytest.mark.parametrize("fails", [False, True])
def test_rdp_comes_together_with_vnc(monkeypatch, fails):
    """In the same go, and VNC stays when RDP can't be put there."""
    sent, asked = [], []
    look = {"near": False, "screen": False, "group": "virtmenu", "port": 0, "usb": False, "usb_own": False, "parts": {}, "arch": "x86_64"}
    monkeypatch.setattr(connect, "ssh", lambda host, account, ask, *a, **k: asked.append(ask) or {"there": look})

    def send(t):
        sent.append(t.address)
        if fails:
            raise connect.Trouble("other", "too old")
    monkeypatch.setattr(rdp_there, "send", send)
    monkeypatch.setattr(connect.reach_kit, "part", lambda _group: {"name": "screen", "version": "1"})
    connect.add_pieces(T, ["screen"], "ann", "pw")
    assert sent == ["tower"] and asked


def test_a_web_proxy_does_not_get_in_the_way(monkeypatch):
    """FreeRDP sends even a connection that is open already through the web proxy of the environment, and then RDP ends at once."""
    import os
    from virtmenu import displays
    seen = {}
    monkeypatch.setenv("https_proxy", "http://proxy.example:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:3128")
    monkeypatch.setattr(displays.subprocess, "Popen", lambda cmd, **k: seen.update(k))
    ours, theirs = os.pipe()
    pane = type("Pane", (), {"door": staticmethod(lambda: ours)})()
    displays.RealRdpPane.launch(pane, "xfreerdp3", 1, 800, 600)
    os.close(theirs)
    assert not [k for k in seen["env"] if k.lower() in ("http_proxy", "https_proxy", "all_proxy")] and "PATH" in seen["env"]
