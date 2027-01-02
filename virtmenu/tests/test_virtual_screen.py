import subprocess
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

from virtmenu import core
from virtmenu import virtual_screen as vs

SPICE = """<domain><name>x</name><metadata><a:b xmlns:a="urn:a"/></metadata><devices>
<channel type="unix"><target type="virtio" name="org.qemu.guest_agent.0"/></channel>
<channel type="spicevmc"><target type="virtio" name="com.redhat.spice.0"/><address type="virtio-serial" port="2"/></channel>
<graphics type="spice" autoport="yes" listen="127.0.0.1"><image compression="off"/></graphics><sound model="ich9"/><audio id="1" type="spice"/>
<video><model type="qxl" ram="65536" heads="1" primary="yes"/><address type="pci" bus="0x01"/></video>
<redirdev bus="usb" type="spicevmc"/></devices></domain>"""


def tags(root):
    return sorted(d.tag for d in root.find("devices"))


def again(root):
    return ET.fromstring(ET.tostring(root, encoding="unicode"))


@pytest.mark.parametrize("way", [["off"], ["sound"], ["sound", "off"], ["off", "sound"], ["off", "off"], ["sound", "sound", "off", "sound"]])
def test_everything_comes_back_as_it_was(way):
    before = ET.fromstring(SPICE)
    root = ET.fromstring(SPICE)
    for want in way:
        root = again(vs.change(root, want))
        assert vs.state(root) == want
        assert vs.server(root) == "SPICE"
        assert len(root.findall("devices/video")) == 1
        assert root.find("devices/channel/target").get("name") == "org.qemu.guest_agent.0"
    root = again(vs.change(root, "on"))
    assert vs.state(root) == "on" and not vs.kept(root) and "screen" not in ET.tostring(root, encoding="unicode").replace("<name>", "")
    assert tags(root) == tags(before)
    assert root.find("devices/video/model").attrib == before.find("devices/video/model").attrib
    assert root.find("devices/graphics/image").get("compression") == "off"
    assert root.find("devices/video/address") is None


def test_sound_stays_with_spice():
    root = vs.change(ET.fromstring(SPICE), "sound")
    assert root.find("devices/audio").get("type") == "spice" and root.find("devices/video/model").get("type") == "none"
    root = vs.change(root, "off")
    assert [d.get("type") for d in root.findall("devices/channel")] == ["unix"]
    assert root.find("devices/graphics") is None and root.find("devices/audio") is None and root.find("devices/redirdev") is None
    ET.SubElement(root.find("devices"), "audio", id="1", type="none")     # libvirt adds this by itself
    root = vs.change(root, "on")
    assert [d.get("type") for d in root.findall("devices/audio")] == ["spice"]


def test_a_vm_that_never_had_a_screen_gets_one():
    root = vs.change(ET.fromstring("<domain><devices><video><model type='none'/></video></devices></domain>"), "on")
    assert vs.state(root) == "on" and root.find("devices/graphics").get("type") == "spice"
    assert root.find("devices/channel/target").get("name") == "com.redhat.spice.0"


def test_a_chip_that_the_passthrough_setup_took_out_comes_back():
    root = ET.fromstring("<domain><devices><graphics type='spice'/><video><model type='none'/></video></devices></domain>")
    root = vs.change(root, "on", ["<video><model type='qxl' heads='2'/></video>"])
    assert [m.attrib for m in root.findall("devices/video/model")] == [{"type": "qxl", "heads": "2"}]
    assert len(root.findall("devices/graphics")) == 1


def test_vnc():
    root = vs.change(ET.fromstring("<domain><devices><graphics type='vnc' port='5901'/><video><model type='vga'/></video></devices></domain>"), "off")
    assert vs.state(root) == "off" and vs.server(root) == "VNC"
    root = vs.change(root, "on")
    assert root.find("devices/graphics").get("port") == "5901" and root.find("devices/video/model").get("type") == "vga"
    assert root.find("devices/channel") is None


@pytest.mark.parametrize("text, level, word", [
    ("CARD 0x1af4 virtio-pci 1 1\nCARD 0x10de none 0 0", "bad", "ubuntu-drivers"), ("CARD 0x1002 amdgpu 4 0", "bad", "dummy plug"),
    ("CARD 0x1002 amdgpu 4 1", "good", "works"), ("CARD 0x1af4 virtio-pci 1 1", "bad", "does not see"), ("", None, "")])
def test_what_linux_says(text, level, word):
    found = vs.explain_linux(text)
    assert not found if level is None else found[0][0] == level and word in found[0][1]


def test_the_basic_driver_and_a_card_for_a_vm_inside():
    """As seen in the person's Ubuntu Studio VM: a virtio screen, and the RTX 3050 with nouveau."""
    (level, text), = vs.explain_linux("CARD 0x1af4 virtio-pci 1 1\nCARD 0x10de nouveau 4 1")
    assert level == "caution" and "nouveau" in text and "sudo ubuntu-drivers install" in text and "No monitor" not in text
    assert "No monitor" in vs.explain_linux("CARD 0x10de nouveau 4 0", False)[0][1] and "ubuntu-drivers" not in vs.explain_linux("CARD 0x10de nouveau 4 0", False)[0][1]
    assert vs.explain_linux("CARD 0x10de vfio-pci 0 0")[0][0] == "note"
    assert vs.explain_linux("CARD 0x10de nvidia 4 1")[0][0] == "good"


@pytest.mark.parametrize("said, driver", [("amdgpu 0000:09:00.0: probe with driver amdgpu failed with error -62", "failed:-62"), ("amdgpu: probe of 0000:09:00.0 failed with error -12", "failed:-12"),
                                          ("amdgpu 0000:08:00.0: probe with driver amdgpu failed with error -62", "none"), ("", "none")])
def test_a_driver_that_gave_up_is_not_called_missing(tmp_path, said, driver):
    """The real script, with a card that has no driver now and with the kernel's words of it. Another card's trouble doesn't count."""
    card = tmp_path / "devices" / "0000:09:00.0"
    card.mkdir(parents=True)
    (card / "class").write_text("0x030000\n")
    (card / "vendor").write_text("0x1002\n")
    (tmp_path / "dmesg").write_text(f"#!/bin/sh\necho '[    8.1] {said}'\n")
    (tmp_path / "dmesg").chmod(0o755)
    script = vs.LINUX.replace("/sys/bus/pci/devices", str(tmp_path / "devices"))
    out = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env={"PATH": f"{tmp_path}:/usr/bin:/bin"}).stdout
    assert out == f"CARD 0x1002 {driver} 0 0\n"
    (level, text), = vs.explain_linux(out)
    assert level == "bad" and (vs.GAVE_UP in text) == (driver != "none") and ("has no driver" in text) == (driver == "none")


def test_a_card_kept_for_a_vm_inside_is_no_fault():
    """The person's Ubuntu Studio VM with the Radeon kept it for a VM of its own, and the page promised its picture all the same."""
    kept = vs.held_back(vs.explain_linux("CARD 0x1af4 virtio-pci 1 1\nCARD 0x1002 vfio-pci 0 0"))
    assert "AMD card is kept free" in kept and "not a fault" in kept
    for other in ("CARD 0x1002 amdgpu 4 1\nCARD 0x10de vfio-pci 0 0", "CARD 0x1002 none 0 0\nCARD 0x10de vfio-pci 0 0", "CARD 0x1002 amdgpu 4 0", ""):
        assert vs.held_back(vs.explain_linux(other)) == ""


@pytest.mark.parametrize("kind", ["gpu", "spice", "qemu"])
@pytest.mark.parametrize("held, inside, page", [("kept", "", "inside|h|u"), ("", "but the driver could not start the card (error -62).", "")])
def test_the_screen_says_why_the_card_stays_dark_and_leads_there(kind, held, inside, page):
    class Page(vs.VirtualScreenPages):          # only what desk_note() asks for
        cfg, panes, went = {"no_line": ["u"]}, {}, []
        hosts = {"h": SimpleNamespace(local=True)}
        virtual_state = staticmethod(lambda _uri, _uuid: (vs.ON, vs.ON, "x"))
        vm = staticmethod(lambda _uri, _uuid: {"state": "running"})
        gpu_plans = staticmethod(lambda: {"u": {"helper": True}})
        has_line = staticmethod(lambda _uri, _uuid: True)
        go = went.append
    said = []
    desk = SimpleNamespace(missing=False, card_on=False, no_helper=True, reason=vs.GONE, held=held, inside_vm=inside, say=lambda text, acts=(): said.append((text, acts)))
    Page().desk_note("h", "u", desk, kind, [SimpleNamespace(name="Radeon")], True)
    (text, acts), = said
    for _word, press in acts:
        press()
    assert text == held + inside and Page.went == [page] * bool(page)        # a card that failed gets no button: a reset or a start can crash the computer


@pytest.mark.parametrize("text, level, word", [
    (r"CARD|PCI\VEN_10DE&DEV_2507|43|0|NVIDIA GeForce RTX 3050", "bad", "code 43"), (r"CARD|PCI\VEN_10DE&DEV_2507|28|0|Video Controller", "bad", "no driver"),
    (r"CARD|PCI\VEN_1002&DEV_73BF|0|0|AMD Radeon", "bad", "dummy plug"), (r"CARD|PCI\VEN_1002&DEV_73BF|0|1920|AMD Radeon", "good", "works"),
    (r"CARD|PCI\VEN_1B36&DEV_0100|0|1920|Red Hat QXL", None, "")])
def test_what_windows_says(text, level, word):
    found = vs.explain_windows(text)
    assert not found if level is None else found[0][0] == level and word in found[0][1]


@pytest.mark.parametrize("name, virtual", [("virtio_gpu", True), ("qxl", True), ("amdgpu", False), ("nvidia-drm", False), ("NVIDIA GeForce RTX 3050", False),
                                           ("Red Hat QXL controller", True), ("Microsoft Basic Display Adapter", True), ("AMD Radeon RX 6800 XT", False), ("xe", False)])
def test_virtual_cards_are_known(name, virtual):
    assert bool(vs.VIRTUAL.search(name)) == virtual


BOTH = SPICE.replace("<graphics", '<graphics type="vnc" port="5903" autoport="no" listen="127.0.0.1"/><graphics', 1)


@pytest.mark.parametrize("way", [["off"], ["sound"], ["sound", "off"], ["off", "sound"], ["off", "sound", "off"]])
def test_vnc_and_spice_come_back_together(way):
    root = ET.fromstring(BOTH)
    for want in way:
        root = again(vs.change(root, want))
        assert vs.state(root) == want and vs.server(root) == "SPICE and VNC"
        assert [g.get("type") for g in root.findall("devices/graphics")] == ([] if want == "off" else ["spice"])
    root = again(vs.change(root, "on"))
    assert tags(root) == tags(ET.fromstring(BOTH)) and vs.vnc_port(root) == 5903


def test_a_vnc_screen_is_added_beside_spice():
    root = core.set_vnc(ET.fromstring(SPICE), 5902)
    vnc, spice = root.findall("devices/graphics")
    assert vnc.attrib == {"type": "vnc", "listen": "127.0.0.1", "port": "5902", "autoport": "no"} and vs.vnc_port(root) == 5902
    assert spice.attrib == {"type": "spice"} and spice.find("listen").get("type") == "none" and spice.find("image") is not None
    assert len(core.set_vnc(root, 5907).findall("devices/graphics")) == 2 and vs.vnc_port(root) == 5907


def test_a_port_that_the_person_opened_to_others_stays():
    root = core.set_vnc(ET.fromstring("<domain><devices><graphics type='spice' port='5950' autoport='no' listen='0.0.0.0'/></devices></domain>"), 5900)
    assert root.findall("devices/graphics")[1].attrib == {"type": "spice", "port": "5950", "autoport": "no", "listen": "0.0.0.0"}


def test_no_setting_is_used_for_two_things():
    """1.8.5 kept the chosen views under a name that was in use, and no screen opened any more."""
    import glob
    import os
    import re
    from virtmenu import core
    here = os.path.dirname(core.__file__)
    text = "\n".join(open(f, encoding="utf-8").read() for f in glob.glob(here + "/*.py"))
    kept = set(re.findall(r'cfg\.setdefault\("(\w+)", (?:\{\}|\[\])', text)) | set(re.findall(r'cfg\.get\("(\w+)", (?:\{\}|\[\])', text))
    assert "chosen_views" in kept
    assert not [k for k in kept if k in core.DEFAULTS and not isinstance(core.DEFAULTS[k], (dict, list))]


BARE = """<domain><name>w</name><metadata><l:libosinfo xmlns:l="http://libosinfo.org/xmlns/libvirt/domain/1.0"><l:os id="http://microsoft.com/win/11"/></l:libosinfo></metadata>
<devices><input type="mouse" bus="ps2"/><audio id="1" type="pipewire"/><hostdev mode="subsystem" type="pci"/></devices></domain>"""


def test_every_screen_at_once_beside_a_card():
    root = ET.fromstring(BARE)
    assert vs.lacks(root)[:2] == ["SPICE", "VNC"] and len(vs.lacks(root)) == 4
    vs.every_screen(root, 5903)
    root = again(root)
    assert vs.state(root) == "on" and vs.vnc_port(root) == 5903 and vs.lacks(root) == []
    assert sorted(g.get("type") for g in root.findall("devices/graphics")) == ["spice", "vnc"]
    assert [a.get("type") for a in root.findall("devices/audio")] == ["pipewire"], "its sound stays as it was"
    before = ET.tostring(root)
    assert ET.tostring(vs.every_screen(root, 5903)) == before, "a second time changes nothing"
    assert "In Windows" in vs.two_monitors(root)


def test_screens_that_were_turned_off_come_back_as_they_were():
    root = again(vs.change(ET.fromstring(SPICE), "off"))
    assert vs.lacks(root)[:2] == ["SPICE", "VNC"]
    vs.every_screen(root, 5901)
    assert root.find("devices/video/model").get("type") == "qxl" and len(root.findall("devices/channel")) == 2 and not vs.kept(root)


def test_which_servers_show_the_screen():
    """SPICE without the emulated chip carries sound only, so it does not count. What was saved while the VM runs comes at the next start."""
    from types import SimpleNamespace as N

    from virtmenu.screens import Screens

    def look(live, saved, on=True):
        dom = N(isActive=lambda: on, XMLDesc=lambda _f: live)
        host = N(xml=lambda _u: ET.fromstring(saved), dom=lambda _u: dom, graphics=lambda _u: [(g.get("type"),) for g in ET.fromstring(live).iter("graphics")])
        app = N(hosts={"here": host})
        app.virtual_state = lambda *a: vs.VirtualScreenPages.virtual_state(app, *a)
        return Screens.servers_of(app, "here", "x")[1:]
    xml = lambda chip, *kinds: ("<domain><devices>" + "".join(f"<graphics type='{k}'/>" for k in kinds) + f"<video><model type='{chip}'/></video></devices></domain>")
    assert look(xml("none"), xml("none")) == ([], [])
    assert look(xml("none", "spice"), xml("none", "spice")) == ([], [])
    assert look(xml("none"), xml("virtio", "vnc", "spice")) == ([], ["spice", "vnc", "qemu"])
    assert look(xml("virtio", "vnc"), xml("virtio", "vnc")) == (["vnc", "qemu"], ["vnc", "qemu"])


@pytest.mark.parametrize("version, warned", [([2, 3, 0], True), ([9, 0, 0], False)])
def test_an_old_helper_is_named_above_a_picture_that_works(monkeypatch, version, warned):
    """The mouse can be off with an old helper although the picture comes, so the line has to show then, too, for every VM."""
    class Page(vs.VirtualScreenPages):          # only what desk_note() asks for
        cfg = {"keep_screen": ["u"]}
        panes = {}
        hosts = {"h": SimpleNamespace(dom=lambda _uuid: None)}
        virtual_state = staticmethod(lambda _uri, _uuid: (vs.ON, vs.ON, "x"))
        vm = staticmethod(lambda _uri, _uuid: {"state": "running"})
        gpu_plans = staticmethod(lambda: {"u": {"helper": True, "helper_version": version}})
    said = []
    button = SimpleNamespace(set_label=lambda _t: None, set_tooltip_text=lambda _t: None)
    desk = SimpleNamespace(helper=button, missing=False, card_on=True, draws_virtual=False, picked=None, no_helper=False, silent=False, reason="", main_aside=False, extra=False, held="", say=lambda text, acts=(): said.append((text, acts)))
    for system in ("linux", "windows"):
        monkeypatch.setattr(vs.guest, "likely_system", lambda _dom, system=system: system)
        Page().desk_note("h", "u", desk, "gpu", [SimpleNamespace(name="Radeon")], True)
    assert len(said) == 2 and all(("mouse can land beside" in text) == warned and ("Insert Deskflow CD" in text) == warned and not acts for text, acts in said)


@pytest.mark.parametrize("card_on, silent, aside, words, acts", [
    (True, False, True, "main screen is the simulated one", ["Make Screen 1 the main one", "Leave it"]),
    (False, True, False, "Add Deskflow puts it in again", []),
    (True, False, False, "", [])])
@pytest.mark.parametrize("system", ["linux", "windows"])
def test_what_is_said_when_the_boot_screen_is_in_the_way(monkeypatch, system, card_on, silent, aside, words, acts):
    class Page(vs.VirtualScreenPages):          # only what desk_note() asks for
        cfg = {"keep_screen": ["u"]}
        panes = {}
        hosts = {"h": SimpleNamespace(dom=lambda _uuid: None)}
        virtual_state = staticmethod(lambda _uri, _uuid: (vs.ON, vs.ON, "x"))
        vm = staticmethod(lambda _uri, _uuid: {"state": "running"})
        gpu_plans = staticmethod(lambda: {"u": {"helper": True, "helper_version": [9, 0, 0]}})
    said = []
    nothing = SimpleNamespace(set_label=lambda _t: None, set_tooltip_text=lambda _t: None)
    desk = SimpleNamespace(helper=nothing, missing=False, card_on=card_on, draws_virtual=False, picked=None, no_helper=silent, silent=silent, reason="", main_aside=aside, extra=False,
                           inside_vm="", held="", why="", say=lambda text, acts=(): said.append((text, [name for name, _fn in acts])))
    monkeypatch.setattr(vs.guest, "likely_system", lambda _dom: system)
    Page().desk_note("h", "u", desk, "gpu", [SimpleNamespace(name="Radeon")], True)
    assert len(said) == 1 and words in said[0][0] and said[0][1] == acts


@pytest.mark.parametrize("kind", ["gpu", "spice", "vnc"])
@pytest.mark.parametrize("system", ["linux", "windows"])
def test_a_vm_without_the_helper_is_said_to_show_only_its_boot_screen(monkeypatch, system, kind):
    """A setup that failed leaves a VM whose main screen can't come. People waited for it in front of the boot screen."""
    class Page(vs.VirtualScreenPages):          # only what desk_note() asks for
        cfg, panes = {}, {}
        hosts = {"h": SimpleNamespace(dom=lambda _uuid: None)}
        virtual_state = staticmethod(lambda _uri, _uuid: (vs.ON, vs.ON, "x"))
        vm = staticmethod(lambda _uri, _uuid: {"state": "running"})
        gpu_plans = staticmethod(lambda: {"u": {"window": {}}})
        sends_main = staticmethod(lambda _uri, _uuid: True)
    said = []
    nothing = SimpleNamespace(set_label=lambda _t: None, set_tooltip_text=lambda _t: None)
    desk = SimpleNamespace(helper=nothing, missing=False, card_on=False, draws_virtual=False, picked=kind, no_helper=True, silent=False, reason="", main_aside=False,
                           inside_vm="", held="", why="", say=lambda text, acts=(): said.append((text, [name for name, _fn in acts])))
    monkeypatch.setattr(vs.guest, "likely_system", lambda _dom: system)
    Page().desk_note("h", "u", desk, kind, [SimpleNamespace(name="Radeon")], True)
    assert "only the VM's boot screen" in said[0][0] and said[0][1] == [] and "Press Add Deskflow, or Insert Deskflow CD" in said[0][0]


def test_the_helper_itself_says_which_version_it_is(monkeypatch):
    """A helper from the disc or from All Shot is not in virtual-virtman's note, and the note can be ahead of what runs. Then only the helper knows."""
    monkeypatch.setattr(vs.guest, "PICTURE_NEEDS", {"linux": (2, 6, 4), "windows": (2, 5, 1)})

    class Page(vs.VirtualScreenPages):
        hosts = {"h": SimpleNamespace(dom=lambda _uuid: None)}
        plan = {"helper": True, "helper_version": [2, 6, 4]}

        def gpu_plans(self):
            return {"u": self.plan}
    for system, old, new in (("linux", (2, 6, 3), (2, 6, 4)), ("windows", (2, 5, 0), (2, 6, 1))):
        monkeypatch.setattr(vs.guest, "likely_system", lambda _dom, system=system: system)
        page = Page()
        assert not page.old_helper("h", "u") and "was given helper 2.6.4" in page.helper_words("h", "u")
        page.helpers_now = {"u": old}
        assert page.old_helper("h", "u") and f"runs helper {vs.dotted(old)}, but it needs" in page.helper_words("h", "u")
        page.plan = {}                          # it came from the disc
        assert page.old_helper("h", "u")
        page.helpers_now = {"u": new}
        assert not page.old_helper("h", "u") and "new enough" in page.helper_words("h", "u")
        page.helpers_now = {}
        assert page.helper_in("u") == (None, False) and not page.old_helper("h", "u") and page.helper_words("h", "u") == ""


def test_the_version_from_the_log():
    old, new = "Helper started on Linux 7.0 with 128 MiB of shared memory.", "Helper 2.6.4 started on Linux 7.0 with 128 MiB of shared memory."
    assert vs.version_in_log(old) == () and vs.version_in_log(f"{old}\nx\n{new}") == (2, 6, 4)
    assert vs.version_in_log("Helper started with 128 MiB") is None            # Windows, whose helper is asked over the network


@pytest.mark.parametrize("asked, text, words", [
    ((2, 6, 3), "", "runs helper 2.6.3, but it needs"),                                     # it answers on the private network
    (None, "Helper started on Linux 7.0 with 128 MiB", "is an old one. It needs")])         # it does not, so its log has to do
def test_an_old_helper_is_noticed_while_the_picture_shows(monkeypatch, asked, text, words):
    """virtual-virtman's note says that the VM got the new helper, but an old one runs. After three seconds the line has to be there."""
    class Page(vs.VirtualScreenPages):          # only what watch_card() and desk_note() ask for
        cfg, current, full = {"keep_screen": ["u"]}, "", False
        hosts = {"h": SimpleNamespace(dom=lambda _uuid: None)}
        virtual_state = staticmethod(lambda _uri, _uuid: (vs.ON, vs.ON, "x"))
        vm = staticmethod(lambda _uri, _uuid: {"state": "running"})
        vm_gpus = staticmethod(lambda _uri, _uuid: [SimpleNamespace(name="RTX")])
        gpu_plans = staticmethod(lambda: {"u": {"helper": True, "helper_version": [2, 6, 4]}})
        note_card_works = staticmethod(lambda _uuid: None)
        keep_size = staticmethod(lambda _uuid, _pane: None)
        bg = staticmethod(lambda fn, done=None, doing=None, failed=None: done(fn()))
    said, ticks = [], []
    memory = SimpleNamespace(adapter=lambda: "RTX", state=lambda: (1,), log=lambda: text)
    pane = SimpleNamespace(follow=lambda: None, area=SimpleNamespace(get_mapped=lambda: True), shows_picture=lambda: True, memory=memory,
                           main_aside=lambda: False, tidying=lambda: False, simulated=frozenset(), both=lambda: False, text=SimpleNamespace(get_text=lambda: ""))
    page = Page()
    page.panes = {"gpuview|h|u": SimpleNamespace(pane=pane)}
    desk = SimpleNamespace(helper=SimpleNamespace(set_label=lambda _t: None), watching=False, kind="gpu", missing=False, card_on=False, draws_virtual=False, picked=None,
                           no_helper=False, silent=False, main_aside=False, extra=False, reason="", why="", inside_vm="", held="", say=lambda text, acts=(): said.append(text))
    monkeypatch.setattr(vs.GLib, "timeout_add", lambda _ms, fn: ticks.append(fn))
    monkeypatch.setattr(vs.guest, "likely_system", lambda _dom: "linux")
    monkeypatch.setattr(vs.guest, "PICTURE_NEEDS", {"linux": (2, 6, 4)})
    monkeypatch.setattr(vs.guest, "answers", lambda _dom: asked)
    page.watch_card("h", "u", desk)
    for _ in range(12):
        assert not any("needs" in t for t in said)
        ticks[0]()
    assert words in said[-1]


@pytest.mark.parametrize("extra, can, words, acts", [
    (False, True, "", []),                                                      # the virtual screen is on, but the desktop does not use it
    (True, True, "also uses the virtual screen", ["Use only the card's screens", "Keep both"]),
    (True, False, "Press Add Deskflow to renew the helper", ["Keep both"])])
@pytest.mark.parametrize("system", ["linux", "windows"])
def test_the_virtual_screen_is_named_only_when_the_desktop_uses_it(monkeypatch, system, extra, can, words, acts):
    """win-amd had one screen, and the line below it spoke of one more."""
    told = []
    view = SimpleNamespace(pane=SimpleNamespace(memory=SimpleNamespace(can_only=lambda: can)), use_virtual=told.append)

    class Page(vs.VirtualScreenPages):          # only what desk_note() asks for
        cfg, panes = {}, {"gpuview|h|u": view}
        hosts = {"h": SimpleNamespace(dom=lambda _uuid: None)}
        virtual_state = staticmethod(lambda _uri, _uuid: (vs.ON, vs.ON, "x"))
        vm = staticmethod(lambda _uri, _uuid: {"state": "running"})
        gpu_plans = staticmethod(lambda: {"u": {"helper": True, "helper_version": [9, 0, 0]}})
        save = staticmethod(lambda: None)
    said = []
    desk = SimpleNamespace(missing=False, card_on=True, draws_virtual=False, picked=None, no_helper=False, silent=False, reason="", main_aside=False, extra=extra,
                           inside_vm="", held="", why="", say=lambda text, acts=(): said.append((text, acts)))
    monkeypatch.setattr(vs.guest, "likely_system", lambda _dom: system)
    page = Page()
    page.desk_note("h", "u", desk, "gpu", [SimpleNamespace(name="Radeon")], True)
    assert words in said[0][0] and bool(said[0][0]) == extra and [name for name, _fn in said[0][1]] == acts
    for _name, fn in said[0][1]:
        fn()
    assert told == [False, True] * (extra and can) and page.cfg == ({"both_screens": ["u"]} if extra and not can else {})


@pytest.mark.parametrize("answers, ticks, repeats", [([None, None, True], 3, True), ([None, False], 2, False), ([None] * 99, 61, False)])
def test_spice_waits_until_it_shows_what_the_card_shows(monkeypatch, answers, ticks, repeats):
    """The view of the card tells the helper what SPICE needs, so it may not close before that is done. But it does not wait for ever."""
    class Page(vs.VirtualScreenPages):          # only what watch_card() asks for
        helpers_now = {"u": (9, 0, 0)}
        vm_gpus = staticmethod(lambda _uri, _uuid: [])
        keep_size = staticmethod(lambda _uuid, _pane: None)
        desk_note = staticmethod(lambda *_a: None)
        helper_needed = staticmethod(lambda _uri, _uuid: (2, 6, 4))
        helper_brings = staticmethod(lambda _uri, _uuid: (2, 6, 4))
    left, clock, shut = list(answers), [], []
    pane = SimpleNamespace(follow=lambda: None, area=SimpleNamespace(get_mapped=lambda: False), shows_picture=lambda: True, main_aside=lambda: False, tidying=lambda: False,
                           simulated=frozenset(), both=lambda: False, covered=lambda copied=True: False, repeated=lambda: left.pop(0), text=SimpleNamespace(get_text=lambda: ""),
                           memory=SimpleNamespace(adapter=lambda: "RTX", state=lambda: (1,), log=lambda: "", can_only=lambda: True))
    page = Page()
    page.panes = {"gpuview|h|u": SimpleNamespace(pane=pane, shut=lambda: shut.append(1))}
    desk = SimpleNamespace(watching=False, kind="spice", picked="spice", card_on=True, draws_virtual=False, no_helper=False, silent=False, main_aside=False, extra=False,
                           repeats=False, refused=False, beside_loan=False, same_until=None, reason="", why="", inside_vm="", held="")
    monkeypatch.setattr(vs.GLib, "timeout_add", lambda _ms, fn: clock.append(fn))
    monkeypatch.setattr(vs.identify, "of_picture", lambda _pane, _names: None)
    page.watch_card("h", "u", desk)
    count = 1
    while clock[0]():
        count += 1
    assert (count, desk.repeats, desk.refused, shut) == (ticks, repeats, answers[-1] is False, [1])


@pytest.mark.parametrize("have, system, words", [((2, 11, 0), "windows", "renew the helper"), ((2, 22, 0), "windows", "renew the helper"), ((2, 23, 0), "windows", "debug report"), ((2, 10, 0), "linux", "debug report"), (None, "windows", "renew the helper")])
@pytest.mark.parametrize("kind", ["qemu", "spice"])
def test_a_black_virtual_screen_is_explained(monkeypatch, kind, have, system, words):
    """Windows refused to duplicate the card's picture on the virtual screen (31), and QEMU Screen stayed black without a word."""
    said, gone = [], []

    class Page(vs.VirtualScreenPages):          # only what desk_note() asks for
        cfg, panes = {"no_line": []}, {}
        hosts = {"h": SimpleNamespace(dom=lambda _uuid: None, local=True)}
        virtual_state = staticmethod(lambda _uri, _uuid: (vs.ON, vs.ON, "x"))
        vm = staticmethod(lambda _uri, _uuid: {"state": "running"})
        gpu_plans = staticmethod(lambda: {"u": {"helper": True}})
        helper_in = staticmethod(lambda _uuid: (have, True))
        old_helper = staticmethod(lambda *_a: False)
        has_line = staticmethod(lambda *_a: True)
        pick_view = staticmethod(lambda _desk, to: gone.append(to))
    monkeypatch.setattr(vs.guest, "likely_system", lambda _dom: system)
    desk = SimpleNamespace(missing=False, card_on=True, draws_virtual=False, picked=kind, no_helper=False, silent=False, reason="", main_aside=False, extra=False, beside_loan=False, repeats=False, refused=True,
                           inside_vm="", held="", why="", say=lambda text, acts=(): said.append((text, acts)))
    Page().desk_note("h", "u", desk, kind, [SimpleNamespace(name="Radeon")], True)
    (text, acts), = said
    assert words in text and vs.NAMES[kind] in text and acts[0][0] == "Show the main screen"
    acts[0][1]()
    assert gone == ["gpu"]


def test_rdp_asks_for_the_size_of_the_vms_screen():
    """The size of our window would change the VM's screen, and move the windows in it, each time that somebody looks at it over RDP."""
    saved = []

    class Page(vs.VirtualScreenPages):          # only what keep_size() asks for
        cfg = {}
        save = staticmethod(lambda: saved.append(1))
    head = lambda i, w, h: SimpleNamespace(index=i, memory=SimpleNamespace(state=lambda: (1, w, h)))
    pane = SimpleNamespace(heads=[head(0, 1280, 800), head(1, 1920, 1080)], main=None, order=lambda: [1, 0])
    page = Page()
    page.keep_size("u", pane)
    page.keep_size("u", pane)
    assert page.cfg == {"screen_sizes": {"u": [1920, 1080]}} and saved == [1]


@pytest.mark.parametrize("kind", ["gpu", "spice", "qemu", "vnc", "rdp"])
def test_a_lost_picture_memory_is_named_at_every_display(kind):
    """Up to 1.120.1 only Direct Access said it, and the virtual screen stayed black without a word."""
    from virtmenu.picture_memory import GONE
    said = []
    desk = SimpleNamespace(missing=False, card_on=False, draws_virtual=False, picked=kind, no_helper=True, silent=False, reason=GONE, main_aside=False, extra=False,
                           why="", inside_vm="", held="", vnc_why="", say=lambda text, acts=(): said.append((text, [a[0] for a in acts])))
    app = SimpleNamespace(installs_by_hand=frozenset(), drivers_by_hand=frozenset(), virtual_state=lambda *_a: (vs.ON, vs.ON, ""), gpu_plans=lambda: {"u": dict(helper=True)}, panes={},
                          vm=lambda *_a: dict(state="running"), hosts={"h": SimpleNamespace(local=True)}, has_line=lambda *_a: True, cfg=dict(no_line=[]))
    vs.VirtualScreenPages.desk_note(app, "h", "u", desk, kind, [SimpleNamespace(name="Card")], True)
    assert said[-1][0].startswith(GONE) and said[-1][1] == ["Shut down and start again"]


@pytest.mark.parametrize("text, why", [
    ("Class=user\nLockedHint=no\nLIT\n", ""), ("Class=user\nLockedHint=yes\nDARK", "locked"), ("Class=greeter\nLockedHint=no\nLIT", "nobody"),
    ("Class=user\nLockedHint=no\nDARK\nDARK", "dark"), ("Class=user\nLockedHint=no\nDARK\nLIT", ""), ("sh: loginctl: Permission denied", None), ("LockedHint=yes\r\n", "locked")])
def test_whether_somebody_can_see_a_program_in_the_vm(text, why):
    assert vs.read_unseen(text) == why


class CardPage(vs.VirtualScreenPages):
    """Two VMs that take turns with one Radeon, and a person who gives the answers in `says`."""

    def __init__(self, known=None, says=()):
        self.cfg, self.leave_out, self.says, self.asked, self.steps = {"cards_failed": known or {}}, {}, list(says), [], []
        self.save = lambda: None

    def vm(self, _uri, uuid):
        return {"name": f"VM {uuid}", "state": "shut off"}

    def vm_gpus(self, _uri, _uuid):
        return [SimpleNamespace(addr="0000:04:00.0", vendor="1002", name="Radeon")]

    def ask(self, *words, **how):
        self.asked.append((words, how))
        return self.says.pop(0)

    def root_steps(self, _title, steps, _done):
        self.steps += steps


FAILED = vs.explain_linux("CARD 0x1002 failed:-62 0 0")


def test_a_failed_card_is_remembered_for_every_vm_until_the_computer_restarts(monkeypatch):
    boot = ["one"]
    monkeypatch.setattr(vs.card_reset, "boot", lambda: boot[0])
    w = CardPage(says=[False, True, "other"])
    assert w.card_may_start("h", "b", "VM b") and not w.asked
    w.note_cards("h", "a", FAILED)
    assert not w.card_may_start("h", "b", "VM b")                                   # Cancel, in the other VM
    (words, how), = w.asked
    assert "VM a" in words[1] and "-62" in words[1] and vs.card_reset.CRASH in words[1] and "power away" in words[1] and how["danger"]
    assert w.card_may_start("h", "b", "VM b") and w.leave_out == {}                 # start it anyway
    assert w.card_may_start("h", "b", "VM b") and w.leave_out == {"b": ["0000:04:00.0"]}
    assert w.card_may_start("h", "b", "VM b") and len(w.asked) == 3                 # it goes without the card, so there is nothing to ask
    w.leave_out, boot[0] = {}, "two"
    assert w.card_may_start("h", "b", "VM b") and len(w.asked) == 3


def test_an_answer_counts_for_one_start_and_a_card_that_works_is_forgotten():
    w = CardPage(says=[False])
    w.note_cards("h", "a", FAILED)
    w.card_agreed = "a"
    assert w.card_may_start("h", "a", "VM a") and not w.card_may_start("h", "a", "VM a")
    w.note_cards("h", "a", vs.explain_linux("CARD 0x1af4 virtio-pci 1 1"))          # says nothing about the Radeon
    assert w.cfg["cards_failed"]
    w.note_cards("h", "a", vs.explain_linux("CARD 0x1002 amdgpu 4 1"))
    assert not w.cfg["cards_failed"]


@pytest.mark.parametrize("says", [False, True])
def test_a_reset_of_a_failed_card_warns_first_and_stays_possible(monkeypatch, says):
    monkeypatch.setattr(vs.card_reset, "refuse", lambda _addr: "")
    w = CardPage(says=[says])
    w.note_cards("h", "a", FAILED)
    w.reset_card("h", "b", w.vm_gpus("h", "b")[0])
    assert vs.card_reset.CRASH in w.asked[0][0][1] and len(w.asked) == 1 and bool(w.steps) == says


@pytest.mark.parametrize("inside", [False, True])
def test_the_safe_way_names_the_computer_that_has_the_power(monkeypatch, inside):
    monkeypatch.setattr(vs.card_reset.gpu, "in_vm", lambda: inside)
    assert ("the real computer, outside this VM" in vs.card_reset.safe_way()) == inside
