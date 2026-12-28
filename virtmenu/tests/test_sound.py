import types
import xml.etree.ElementTree as ET

import pytest

from virtmenu import gpu, sound, virtual_screen

VM = ("<domain type='kvm'><name>studio</name><devices><sound model='ich9'><audio id='1'/></sound><audio id='1' type='spice'/>"
      "<graphics type='spice'/><video><model type='virtio'/></video></devices></domain>")


@pytest.mark.parametrize("kind", ["pipewire", "jack", "none", "spice"])
def test_every_way_can_be_chosen_and_taken_back(kind):
    root = sound.change(ET.fromstring(VM), kind, 1000)
    assert sound.current(root) == kind and len(root.findall("devices/audio")) == 1
    assert sound.who_hears(ET.tostring(root, encoding="unicode")) == (1000 if kind in ("pipewire", "jack") else None)
    back = ET.tostring(sound.change(root, "spice", 1000), encoding="unicode")
    assert "PIPEWIRE" not in back and "/run/virtmenu" not in back


def test_pipewire_gets_the_values_that_cured_a_real_vm():
    """win11-2 rattled with 10000 and with 20000 while QEMU's mixer was off. With the mixer on and 46440 it was clean."""
    root = sound.change(ET.fromstring(VM), "pipewire", 1000)
    new = sound.install_options("pipewire", "studio", 1000)
    for way in ("input", "output"):
        e = root.find(f"devices/audio/{way}")
        assert (e.get("mixingEngine"), e.get("latency")) == ("yes", "46440")
        assert f"./devices/audio/{way}/@mixingEngine=yes" in new and f"./devices/audio/{way}/@latency=46440" in new      # a new VM gets the same


def test_a_vm_with_the_old_reserve_is_found_and_repaired(monkeypatch):
    monkeypatch.setattr(sound, "exists", lambda uid: uid == 1000)
    root = sound.change(ET.fromstring(VM), "pipewire", 1000)
    assert not sound.faults(root)
    for way in ("input", "output"):
        root.find(f"devices/audio/{way}").set("latency", "20000")
    before = ET.tostring(root)
    assert sound.faults(root) == ["crackle"] and ET.tostring(root) == before         # looking changes nothing
    assert sound.faults(root) and not sound.faults(sound.change(root, "pipewire", 1000))
    by_hand = ET.fromstring('<domain><name>win11</name><devices><audio id="1" type="pipewire"/></devices></domain>')
    assert not sound.faults(by_hand) and not sound.faults(ET.fromstring(VM))     # QEMU's own reserve, and SPICE


def imported(audio, env=""):
    """A VM that came from somewhere else."""
    more = f'<q:commandline xmlns:q="http://libvirt.org/schemas/domain/qemu/1.0"><q:env name="PIPEWIRE_RUNTIME_DIR" value="{env}"/></q:commandline>' if env else ""
    return ET.fromstring(f"<domain><name>theirs</name><devices>{audio}</devices>{more}</domain>")


def test_a_vm_from_another_computer_gets_a_folder_that_is_here(monkeypatch):
    monkeypatch.setattr(sound, "exists", lambda uid: uid in (1000, 1001))
    folder = "/run/virtmenu/sound/1000"
    theirs = imported('<audio id="1" type="pipewire" runtimeDir="/run/virtmenu/sound/1007"><output name="speaker" latency="60000"/></audio>')
    assert sound.faults(theirs) == ["account"]
    sound.mend(theirs, 1000)
    out = theirs.find("devices/audio/output")
    assert theirs.find("devices/audio").get("runtimeDir") == folder and (out.get("name"), out.get("latency")) == ("speaker", "60000")      # the rest stays
    by_hand = imported('<audio id="1" type="pipewire"/>', "/run/user/1007")
    assert sound.faults(by_hand) == ["account"] and sound.who_hears(ET.tostring(sound.mend(by_hand, 1000), encoding="unicode")) == 1000 and not sound.faults(by_hand)
    twice = imported('<audio id="1" type="pipewire" runtimeDir="/run/user/1007"/>', "/run/user/1008")
    assert not sound.faults(sound.mend(twice, 1000)) and "/1008" not in ET.tostring(twice, encoding="unicode")
    pulse = imported('<audio id="1" type="pulseaudio" serverName="/run/user/1007/pulse/native"/>')
    assert sound.faults(pulse) == ["account"] and sound.current(sound.mend(pulse, 1000)) == "pipewire" and not sound.faults(pulse)
    session = sound.mend(imported('<audio id="1" type="pipewire" runtimeDir="/run/user/1007"/>'), 1000, system=False)
    assert session.find("devices/audio").get("runtimeDir") == "/run/user/1000"


def test_a_vm_of_somebody_else_here_is_left_alone(monkeypatch):
    monkeypatch.setattr(sound, "exists", lambda uid: uid in (1000, 1001))
    assert not sound.faults(imported('<audio id="1" type="pipewire" runtimeDir="/run/user/1001"/>'))
    assert not sound.faults(imported('<audio id="1" type="spice"/>')) and not sound.faults(imported(""))


def test_a_short_reserve_is_mended_and_nothing_else():
    root = imported('<audio id="1" type="pipewire"><input name="mic"/><output name="speaker" latency="10000" mixingEngine="no"/></audio>')
    sound.mend(root, 1000)
    assert root.find("devices/audio/input").attrib == {"name": "mic"}
    assert root.find("devices/audio/output").attrib == {"name": "speaker", "latency": "46440", "mixingEngine": "yes"}


@pytest.fixture
def asked(monkeypatch):
    """The part of the window that asks, with one VM that crackles. asked.answer is what the person says, asked.questions what was shown."""
    pages = pytest.importorskip("virtmenu.sound_pages")
    host = types.SimpleNamespace(root=imported('<audio id="1" type="pipewire"><output latency="10000"/></audio>'), sound_faults={"u": ["crackle"]}, saved=[])
    host.xml, host.define = lambda _u: host.root, host.saved.append
    a = type("Window", (pages.SoundPages,), {})()
    a.__dict__.update(hosts={"x": host}, host=host, cfg={}, jobs=0, full=None, editor=None, questions=[], answer=False, told=[])
    a.vm, a.save, a.poll, a.message = lambda *_: {"name": "theirs"}, lambda: None, lambda: None, lambda *t: a.told.append(t)

    def bg(fn, done=None, doing=None, failed=None):
        try:
            got = fn()
        except Exception as e:
            failed(e)
        else:
            done(got)
    a.bg = bg
    monkeypatch.setattr(pages.compare, "review", lambda _w, title, *_a, **_k: a.questions.append(title) or a.answer)
    monkeypatch.setattr(pages.SoundPages, "busy_for_sound", lambda _s: a.jobs > 0)
    return a


def test_a_no_leaves_the_vm_alone_and_is_asked_once(asked):
    for _ in range(3):
        asked.ask_about_sound("x")
    assert len(asked.questions) == 1 and not asked.host.saved and asked.cfg["sound_asked"] == {"u": ["crackle"]}
    asked.host.sound_faults["u"] = ["account"]      # something else is wrong now
    asked.host.root = imported('<audio id="1" type="pipewire" runtimeDir="/run/user/99999999"/>')
    asked.ask_about_sound("x")
    assert len(asked.questions) == 2


def test_a_yes_saves_the_change(asked):
    asked.answer = True
    asked.ask_about_sound("x")
    assert len(asked.host.saved) == 1 and not sound.faults(asked.host.saved[0]) and not asked.asking_sound


def test_the_question_waits_and_never_writes_over_a_newer_change(asked, monkeypatch):
    asked.jobs = 1
    asked.ask_about_sound("x")
    assert not asked.questions
    asked.jobs, asked.answer = 0, True
    from virtmenu import sound_pages

    def meanwhile(*_a, **_k):
        asked.host.root = ET.fromstring("<domain><name>theirs</name><title>new</title><devices/></domain>")
        return True
    monkeypatch.setattr(sound_pages.compare, "review", meanwhile)
    asked.ask_about_sound("x")
    assert not asked.host.saved and asked.told and not asked.asking_sound


def with_card(audio="", graphics="spice"):
    return ET.fromstring(f"<domain><name>v</name><devices><sound model='ich9'/>{audio}<graphics type='{graphics}'/></devices></domain>")


def test_which_vms_are_offered_pipewire():
    ways = {"": "spice", "<audio id='1' type='spice'/>": "spice", "<audio id='1' type='none'/>": "none", "<audio id='1' type='pulseaudio'/>": "pulseaudio",
            "<audio id='1' type='pipewire'/>": "", "<audio id='1' type='jack'/>": "", "<audio id='1' type='file'/>": "", "<audio id='1' type='spice'/><audio id='2' type='none'/>": ""}
    assert {a: sound.elsewhere(with_card(a)) for a in ways} == ways
    assert sound.elsewhere(with_card(graphics="vnc")) == "none"         # as when SPICE was turned off
    assert sound.elsewhere(imported("<audio id='1' type='spice'/>")) == ""      # no sound card
    assert all(sound.elsewhere(sound.change(with_card(a), "pipewire", 1000)) == "" for a in ways)


def test_a_new_vm_has_pipewire_before_anything_was_tried(monkeypatch):
    """The form said SPICE until the test VMs were through, and a VM that was created before that kept it."""
    monkeypatch.setattr(sound, "found", {})
    for trouble, want in (("", "pipewire"), ("It is not running.", "spice")):
        monkeypatch.setattr(sound, "look", lambda *_a, t=trouble: (t, ""))
        assert [r[0] for r in sound.rows() if r[3]] == [want]


def test_a_vm_without_a_word_about_sound_gets_pipewire_here(monkeypatch):
    from virtmenu import core
    monkeypatch.setattr(sound, "look", lambda *_a: ("", ""))
    monkeypatch.setattr(core.Host, "virtio_display", lambda *_a: False)
    monkeypatch.setattr(core.Host, "offers_line", lambda *_a: False)
    nobody = types.SimpleNamespace(listAllDomains=lambda *_a: [], getDomainCapabilities=lambda *_a: "<domainCapabilities/>")      # a computer without VMs, so that no libvirt has to run
    monkeypatch.setattr(core.Host, "open", lambda _s: nobody)
    asked = dict(name="n", memory=1024, vcpus=1, cpu="host-passthrough", firmware="uefi", machine="q35", tpm=False, network="none", graphics="both", virt="qemu", os="")
    args = {(uri, way): core.Host(uri)._settings(dict(asked, **({"sound": way} if way else {}))) for uri, way in ((gpu.URI, ""), (gpu.URI, "spice"), ("qemu+ssh://far/system", ""))}
    kinds = [[a for a in x if a.startswith("id=1,type=")] for x in args.values()]
    assert kinds == [["id=1,type=pipewire"], ["id=1,type=spice"], ["id=1,type=spice"]]


@pytest.fixture
def offered(asked, monkeypatch):
    """The window with three VMs: one through SPICE, one silent, one through PipeWire already. offered.untick: whose tick the person takes away."""
    from virtmenu import sound_pages
    roots = {"a": with_card(), "b": with_card("<audio id='1' type='none'/>"), "c": with_card("<audio id='1' type='pipewire'/>")}
    for u, r in roots.items():
        r.find("name").text = u
    h = asked.host
    h.roots, h.sound_faults, h.sound_ways, h.xml = roots, {}, {u: sound.elsewhere(r) for u, r in roots.items()}, lambda u: roots[u]
    asked.hosts, asked.builds, asked.untick = {gpu.URI: h}, {}, ()
    monkeypatch.setattr(sound_pages, "found", {"pipewire": (True, "", "")})

    def review(_w, title, _intro, changes, *_a, **_k):
        asked.questions.append((title, [c.title for c in changes]))
        for c in changes:
            c.skipped = c.title in asked.untick
        return asked.answer
    monkeypatch.setattr(sound_pages.compare, "review", review)
    return asked


def test_pipewire_is_offered_for_all_at_once(offered):
    offered.answer, offered.untick = True, ("b",)
    for _ in range(3):
        offered.ask_about_sound(gpu.URI)
    assert [names for _t, names in offered.questions] == [["a", "b"]]
    assert [(r.findtext("name"), sound.current(r)) for r in offered.host.saved] == [("a", "pipewire")] and not offered.asking_sound


def test_a_no_to_pipewire_counts_until_the_sound_goes_another_way(offered):
    for _ in range(3):
        offered.ask_about_sound(gpu.URI)
    assert len(offered.questions) == 1 and not offered.host.saved
    offered.host.roots["a"] = with_card(graphics="vnc")         # SPICE was turned off, so the VM is silent now
    offered.host.roots["a"].find("name").text = "a"
    offered.host.sound_ways["a"] = "none"
    offered.ask_about_sound(gpu.URI)
    assert offered.questions[1][1] == ["a"]


def test_pipewire_is_not_offered_where_it_does_not_work_or_was_decided(offered, monkeypatch):
    from virtmenu import sound_pages
    monkeypatch.setattr(sound_pages, "found", {"pipewire": (False, "It is not running.", "start")})
    offered.ask_about_sound(gpu.URI)
    monkeypatch.setattr(sound_pages, "found", {"pipewire": (True, "", "")})
    offered.sound_way_chosen("a", "spice")          # on the Sound page or in the form
    offered.builds["b"] = dict(running=True)        # its system is being installed
    offered.ask_about_sound(gpu.URI)
    assert not offered.questions


def test_one_vm_that_fails_does_not_hold_up_the_others(offered):
    offered.answer = True

    def define(root):
        if root.findtext("name") == "a":
            raise sound_core().HostError("no")
        offered.host.saved.append(root)
    offered.host.define = define
    offered.ask_about_sound(gpu.URI)
    assert [r.findtext("name") for r in offered.host.saved] == ["b"] and "a: no" in offered.told[0][1] and not offered.asking_sound


def sound_core():
    from virtmenu import core
    return core


def test_other_qemu_options_stay():
    root = ET.fromstring(VM)
    extra = ET.SubElement(root, sound.QEMU + "commandline")
    ET.SubElement(extra, sound.QEMU + "env", name="MINE", value="1")
    sound.change(sound.change(root, "jack", 1), "pipewire", 1)
    assert [e.get("name") for e in root.iter(sound.QEMU + "env")] == ["MINE"]


def test_vms_that_do_not_ask_for_pipewire_are_left_alone():
    assert sound.ready(VM, run=None) is None


def test_least_lag_is_the_first_that_works(monkeypatch):
    assert sound.least_lag({"pipewire": (False, "x", ""), "jack": (True, "", ""), "spice": (True, "", "")}) == "jack"
    monkeypatch.setattr(sound, "found", {"pipewire": (False, "It is not running.", "start"), "spice": (True, "", "")})
    rows = {r[0]: r for r in sound.rows()}
    assert "It is not running." in rows["pipewire"][2] and rows["spice"][3] and not rows["pipewire"][3]


def test_reason_of_a_failed_start_is_short():
    assert sound.short("internal error: Hook script failed: virtmenu: PipeWire does not run for admin.") == "PipeWire does not run for admin."
    assert sound.short("internal error: x\n2026-12-23T11:00:00Z qemu-system-x86_64: -audiodev jack: no server") == "-audiodev jack: no server"


def test_picture_memory_goes_when_the_vm_is_off(tmp_path, monkeypatch):
    left = tmp_path / "virtmenu-lg-0000aaaa"
    left.write_bytes(b"x" * 100)
    import os
    os.utime(left, (1, 1))
    fresh = tmp_path / "virtmenu-lg-0000bbbb"
    fresh.write_bytes(b"x")
    monkeypatch.setattr(gpu, "P", lambda p: p.replace("/dev/shm", str(tmp_path)))
    monkeypatch.setattr(gpu, "load_plans", dict)
    gpu.free_window()
    assert not left.exists() and fresh.exists()


def test_turning_one_server_off_keeps_the_other():
    root = ET.fromstring(VM)
    virtual_screen.set_server(root, "vnc", True, 5901)
    assert {g.get("type") for g in root.iter("graphics")} == {"spice", "vnc"}
    virtual_screen.set_server(root, "spice", False)
    assert [(g.get("type"), g.get("port")) for g in root.iter("graphics")] == [("vnc", "5901")]


def test_memory_of_running_vms_in_words():
    from virtmenu.vm_pages import memory_held
    assert memory_held(dict(vms=[], memory=0, free=9)) == ""
    assert memory_held(dict(vms=["a"], memory=32, free=20)).startswith("The running VM holds 32.0 GiB of this computer's memory and gives it back when it is shut down.")
