"""Faults that a check of the whole program found once. Each test keeps one of them from coming back."""
import ipaddress
import shutil
import subprocess
import types

import pytest

from virtmenu import core, gpu, later, vm_pages


def test_disks_are_looked_at_only_when_somebody_asks(monkeypatch):
    """Working out what Ubuntu needs reads every mounted disk. Listing the devices must not do that for each of them."""
    asked = []
    monkeypatch.setattr(gpu, "why_critical", lambda d: asked.append(d.addr) or "in use")
    d = gpu.Dev.__new__(gpu.Dev)
    d.addr = "0000:01:00.0"
    assert asked == []
    assert (d.critical, d.critical, asked) == ("in use", "in use", ["0000:01:00.0"])     # and only once


def kept(*names):
    """The part of the program that knows the kept VMs, with these names."""
    p = types.SimpleNamespace(saved={str(i): dict(name=n, uuid=str(i), uri="u", when=1_790_000_000 + i * 90) for i, n in enumerate(names)})
    p.drafts_kept = lambda uri=None: later.LaterPages.drafts_kept(p, uri)
    return p, [later.LaterPages.kept_state(p, s) for s in p.saved.values()]


def test_kept_vms_with_one_name_can_be_told_apart():
    _p, said = kept("win11", "win11", "mint")
    assert said[0] != said[1] and said[0].startswith("not built yet, ") and said[2] == "not built yet"


def test_a_new_snapshot_never_gets_a_name_that_is_taken():
    assert vm_pages.free_name([]) == "snapshot1"
    assert vm_pages.free_name(["snapshot2", "before update"]) == "snapshot1"
    assert vm_pages.free_name(["snapshot1", "snapshot3"]) == "snapshot2"


def test_addresses_to_hand_out_lie_inside_the_network():
    for net in ("fd00::/64", "fd00::/120", "fd00::/118", "192.168.5.0/24"):
        inside = ipaddress.ip_network(net)
        assert all(ipaddress.ip_address(a) in inside for a in core.dhcp_range(net))


def test_a_card_that_another_vm_has_is_named_in_plain_words(monkeypatch):
    """The person got libvirt's own words with a PCI address, and not which VM to shut down."""
    from virtmenu import core
    card = type("Card", (), dict(name="Radeon RX 6800", is_gpu=True))
    monkeypatch.setattr(core.gpu, "scan", lambda: {"0000:04:00.0": card})
    said = "Requested operation is not valid: PCI device 0000:04:00.0 is in use by driver QEMU, domain win11 AMD"
    words = core.device_taken(said)
    assert words.startswith("win11 AMD is running and has the graphics card Radeon RX 6800.") and "Shut win11 AMD down" in words
    assert core.device_taken("Requested operation is not valid: domain is already running") == ""

    def start():
        raise core.libvirt.libvirtError(said)
    monkeypatch.setattr(core.Host, "local", True)
    h = core.Host.__new__(core.Host)
    try:
        h.begin(start)
    except core.HostError as e:
        assert "Shut" in str(e)
    else:
        raise AssertionError("the error was lost")


def test_a_disc_is_called_damaged_only_when_7z_finds_nothing_either(monkeypatch, tmp_path):
    """A large install.wim can lie on the disc in pieces. Then the description is not where the header of the first piece says."""
    from virtmenu import discs
    iso, pro = tmp_path / "a.iso", dict(n=1, name="Windows 11 Pro", id="Professional", language="en-US", build=26300, kind="Client")
    monkeypatch.setattr(discs, "_images_in_file", lambda _iso: ([], [], "hole"))
    monkeypatch.setattr(discs, "_listing", lambda _iso: [])
    for n, (through_7z, editions, damaged) in enumerate(((([pro], []), 1, False), (([], [], "hole"), 0, True), (([], []), 0, True))):
        iso.write_bytes(bytes(n + 1))           # another size, so it is read afresh
        monkeypatch.setattr(discs, "_images_through_7z", lambda _iso, _names, found=through_7z: found)
        assert len(discs.windows_images(str(iso))) == editions and discs.damaged(str(iso)) == damaged


@pytest.mark.skipif(not shutil.which("7z") or not shutil.which("genisoimage"), reason="needs 7z and genisoimage")
def test_a_windows_disc_with_a_broken_start_file_is_noticed(tmp_path):
    """A VM was built from a disc whose Boot Configuration Data was empty, and Windows stopped with an error that does not name the disc."""
    from virtmenu import discs
    tree = tmp_path / "tree"
    for name, begins in discs.STARTS[:4]:
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_bytes(begins + bytes(5000))

    def disc(name):
        iso = str(tmp_path / name)
        subprocess.run(["genisoimage", "-quiet", "-udf", "-allow-limited-size", "-o", iso, str(tree)], check=True, capture_output=True)
        return iso
    assert discs.broken_files(disc("good.iso")) == []
    (tree / "efi/microsoft/boot/bcd").write_bytes(bytes(5000))
    bad = disc("bad.iso")
    assert discs.broken_files(bad) == ["efi/microsoft/boot/bcd"] and discs.damaged(bad)


def test_no_two_parts_of_the_window_have_a_method_with_the_same_name():
    """The window is put together from many classes. Two of them had an open_page(), so the button for Microsoft's download page called the
    wrong one and failed. Python says nothing about that by itself."""
    from virtmenu.app import App
    seen, twice = {}, []
    for c in App.__mro__:
        if c.__module__.startswith("virtmenu."):
            for name, what in vars(c).items():
                if isinstance(what, types.FunctionType) and name != "__init__" and seen.setdefault(name, c) is not c:
                    twice.append((name, seen[name].__name__, c.__name__))
    assert twice == []


def test_message_of_our_hook_comes_without_the_command_line():
    """libvirt puts the whole command and unrelated notes in front."""
    raw = ("Hook script execution failed: internal error: Child process (LC_ALL=C /etc/libvirt/hooks/qemu.d/virtmenu win11-2 prepare begin -) unexpected exit "
           "status 1: This VM's sound goes to the PipeWire of account 1000.\nvirtmenu: Ubuntu still uses RTX 3050. Restart this computer first.\n")
    assert core.hook_says(raw) == "Ubuntu still uses RTX 3050. Restart this computer first."
    assert core.hook_says("some other error, virtmenu: x") == ""


def test_advice_about_sound_opens_the_sound_page():
    """The button led to the overview, because the pages of devices are called sound-1 and so on."""
    import xml.etree.ElementTree as ET

    from virtmenu.vm_hardware import place

    def vm(inside):
        return ET.fromstring(f"<domain><devices><disk device='disk'><target dev='vda' bus='virtio'/></disk>{inside}</devices></domain>")
    assert place(vm("<audio type='pipewire'/><sound model='ich9'/>"), "sound") == "sound-1"
    assert place(vm("<audio type='pipewire'/>"), "sound") == "audio-1"
    assert place(vm("<audio type='none'/>"), "sound") == place(vm(""), "disk-gone") == ""
