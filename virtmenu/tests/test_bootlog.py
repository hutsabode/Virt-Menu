"""What a VM writes while it starts: where it is kept, and what is made of it."""
import os
import shutil
import types
import xml.etree.ElementTree as ET

import pytest

from virtmenu import bootlog, gpu, guest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
U = "11111111-2222-3333-4444-555555555555"
PORT = "<serial type='pty'><target type='isa-serial' port='0'><model name='isa-serial'/></target></serial>"
CONSOLE = "<console type='pty'><target type='serial' port='0'/></console>"


def vm(devices, uuid=U):
    return ET.fromstring(f"<domain><name>v</name><uuid>{uuid}</uuid><devices>{devices}</devices></domain>")


@pytest.mark.parametrize("devices", [PORT + CONSOLE, PORT, "", "<serial type='tcp'><source mode='bind' host='127.0.0.1' service='1'/><target port='0'/></serial>",
                                     "<console type='pty'><target type='virtio' port='0'/></console>"])
def test_every_vm_can_keep_its_messages(devices):
    root = vm(devices)
    assert not bootlog.is_kept(root)
    bootlog.keep(root)
    bootlog.keep(root)
    assert bootlog.is_kept(root) and len(root.findall(".//log")) == 1
    assert len(root.findall("devices/serial")) == 1
    assert ("virtio" in devices) == (root.find("devices/console") is not None)     # a console of another kind stays


def test_the_first_port_counts():
    root = vm("<serial type='pty'><target port='1'/></serial>" + PORT)
    bootlog.keep(root)
    assert [s.find("log") is not None for s in root.findall("devices/serial")] == [False, True]


def test_a_copy_gets_a_file_of_its_own():
    root = vm(PORT)
    assert not bootlog.moved(root)
    bootlog.keep(root)
    assert not bootlog.moved(root)
    root.find("uuid").text = U.replace("1", "9")
    assert bootlog.moved(root) and bootlog.is_kept(root)
    root = vm(PORT.replace("<target", "<log file='/home/me/own.log'/><target"))
    assert not bootlog.moved(root) and root.find(".//log").get("file") == "/home/me/own.log"


@pytest.fixture
def here(tmp_path, monkeypatch):
    for folder in ("var/log/libvirt", "etc/libvirt/qemu", "run/libvirt/qemu"):
        (tmp_path / folder).mkdir(parents=True)
    monkeypatch.setattr(bootlog, "P", lambda p: str(tmp_path) + p)
    return tmp_path


def test_each_start_begins_a_new_file(here):
    root, other, gone = vm(PORT), U.replace("1", "8"), U.replace("1", "9")
    path = here / bootlog.path_for(U)[1:]
    bootlog.ready(root)
    assert not path.exists()                    # this VM does not keep them
    bootlog.keep(root)
    for x in (other, gone):
        (here / bootlog.path_for(x)[1:]).write_text("old")
    (here / "etc/libvirt/qemu/o.xml").write_text(f"<uuid>{other}</uuid>")
    (here / "var/log/libvirt/libvirtd.log").write_text("not ours")
    bootlog.ready(root)
    assert path.stat().st_mode & 0o777 == 0o640 and bootlog.read(U) == (b"", 0)
    assert sorted(p.name[-8:-4] for p in path.parent.glob("virtmenu*")) == ["5555", "5555"] and not (here / bootlog.path_for(gone)[1:]).exists()
    assert (here / "var/log/libvirt/libvirtd.log").exists()
    path.write_bytes(b"one")
    first = bootlog.which(U)
    assert bootlog.read(U, 1) == (b"ne", 3) and bootlog.read(U, 9) == (b"one", 3)
    keep = path.open()                          # libvirt has it open, so its number cannot be used again
    bootlog.ready(root)
    keep.close()
    assert bootlog.which(U)[0] != first[0]


def test_a_link_in_the_way_is_not_followed(here):
    root = vm(PORT)
    bootlog.keep(root)
    (here / "secret").write_text("keep me")
    (here / bootlog.path_for(U)[1:]).symlink_to(here / "secret")
    bootlog.ready(root)
    assert (here / "secret").read_text() == "keep me"


FIRMWARE = (b'\x1b[2J\x1b[01;01H\x1b[=3h\x1b[2J\x1b[01;01HBdsDxe: failed to load Boot0001 "UEFI QEMU DVD-ROM QM00001 " from PciRoot(0x0): Not Found\r\n'
            b'BdsDxe: starting Boot0002 "UEFI Misc Device" from PciRoot(0x0)/Pci(0x3,0x0)\r\n')


def test_text_without_its_colours():
    assert bootlog.plain(FIRMWARE)[0].startswith("BdsDxe: failed to load Boot0001")
    assert bootlog.plain(b"[\x1b[0;1;31mFAILED\x1b[0m] Failed to start \x1b[0;1;39mx.service\x1b[0m - X.\r\n") == ["[FAILED] Failed to start x.service - X."]
    assert bootlog.plain(b"\x1bP+q6E616D65\x1b\\a\x1b]0;title\x07b") == ["ab"]


def titles(text):
    return [x["title"] for x in bootlog.found(bootlog.plain(text))[0]]


def test_a_good_start_has_no_problem():
    text = FIRMWARE + b"[    0.000000] Linux version 7.0\r\n[    1.0] EXT4-fs (vda1): mounted. Opts: errors=remount-ro\r\n[Virt Menu helper] The system is up after 9 seconds. Nothing failed.\r\n"
    assert bootlog.found(bootlog.plain(text)) == ([], [])
    assert bootlog.how_it_went(bootlog.plain(text)) == "The system is up after 9 seconds. Nothing failed."


@pytest.mark.parametrize("line, part", [
    ('BdsDxe: starting Boot0001 "EFI Internal Shell" from Fv(7CB8BDC9)', "nothing to start"), ("BdsDxe: No bootable option or device was found.", "nothing to start"), ("BdsDxe: No bootable option was found.", "nothing to start"),
    ('BdsDxe: failed to load Boot0001 "x" from PciRoot(0x0): Access Denied', "Secure Boot"),
    ("error: no such device: 1234.", "GRUB"), ("grub rescue> ", "GRUB"),
    ("[    3.1] Kernel panic - not syncing: VFS: Unable to mount root fs on unknown-block(0,0)", "own disk"),
    ("ALERT!  UUID=1 does not exist.  Dropping to a shell!", "own disk"),
    ("[    3.1] Kernel panic - not syncing: Attempted to kill init!", "kernel stopped"),
    ("[ TIME ] Timed out waiting for device dev-x.device - /dev/disk/by-uuid/x.", "disk that the start needs"),
    ("You are in emergency mode. After logging in, type", "waits for somebody"),
    ("[    9.1] I/O error, dev vda, sector 1 op 0x0", "disk of the VM"),
    ("[    9.1] amdgpu 0000:04:00.0: [drm] *ERROR* ring gfx timeout", "graphics card"),
    ("[   20.1] systemd[1]: Failed to start foo.service - Foo.", "did not start")])
def test_known_problems(line, part):
    assert len(t := titles(line)) == 1 and part in t[0]


def test_the_same_problem_is_said_once_and_only_for_the_last_start():
    twice = "[FAILED] Failed to start foo.service - Foo.\n[   20.1] systemd[1]: Failed to start foo.service - Foo.\n"
    assert len(titles(twice)) == 1
    assert len(titles(twice + "[FAILED] Failed to start bar.service - Bar.\n")) == 2
    assert titles("[    0.0] Linux version 7\n" + twice + "[    0.0] Linux version 7\nall good\n") == []
    again = FIRMWARE.decode()                   # a restart, with a kernel that says nothing
    assert titles(again + twice + again) == [] and bootlog.how_it_went(bootlog.plain(again + "[Virt Menu helper] up\n" + again)) == ""
    assert bootlog.found(["[    1.1] foo: probe failed", "[    2.1] foo: probe failed"])[1] == ["[    1.1] foo: probe failed"]


def test_both_ways_of_installing_write_the_same_unit():
    with open(f"{HERE}/helper/linux.c") as f:
        text = f.read()
    code = text[text.index('fprintf(f, "[Unit]'):]
    code = code[:code.index(");\n")].replace('" EXE "', guest.LINUX_EXE)
    unit = "".join(code.split('"')[1::2]).replace("\\n", "\n")
    assert unit == guest.UNIT_TEXT


def test_asking_the_system():
    calls = []

    def agent(kind):
        return types.SimpleNamespace(system=lambda: kind, run=lambda *a, **k: calls.append(a) or (0, "x"), helper_version=lambda _s: bootlog.NEEDS)
    assert bootlog.ask_system(agent(("windows", "Windows 11"))) == "Windows 11\nx" and calls[-1][0] == bootlog.POWERSHELL
    assert bootlog.ask_system(agent(("linux", "Ubuntu"))) == "Ubuntu\nx" and calls[-1][0] == "/bin/sh"
    with pytest.raises(gpu.GpuError, match="does not answer"):
        bootlog.ask_system(agent(None))
    count = len(calls)
    assert "nothing to set up" in bootlog.set_up_inside(agent(("windows", "Windows 11"))) and len(calls) == count
    assert "Done" in bootlog.set_up_inside(agent(("linux", "Ubuntu"))) and calls[-1] == (guest.LINUX_EXE, "bootlog", "on")


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a shell")
def test_the_scripts_can_be_read_by_their_shells():
    import subprocess
    assert subprocess.run(["sh", "-n", "-c", bootlog.LINUX]).returncode == 0


def test_the_bios_setup():
    assert bootlog.has_setup(ET.fromstring("<domain><os firmware='efi'/></domain>"))
    assert bootlog.has_setup(ET.fromstring("<domain><os><loader type='pflash'>x</loader></os></domain>"))
    assert not bootlog.has_setup(ET.fromstring("<domain><os><type>hvm</type></os></domain>"))
    assert bootlog.in_setup(b"\x1b[1;1H\x1b[7mDevice Manager\x1b[0m\x1b[2;1Hx") and not bootlog.in_setup(FIRMWARE)


def test_the_setup_in_the_list_of_boot_devices():
    menu = "┌───┐\r\n│ Please select boot device: │\r\n│ UEFI Misc Device │\r\n│ EFI Firmware Setup │\r\n│ EFI Internal Shell │\r\n│ ↑ and ↓ to move selection │\r\n".encode()
    assert bootlog.setup_in_menu(FIRMWARE + menu) == 1 and bootlog.setup_in_menu(menu.replace(b"UEFI Misc Device", b" ")) == 0
    assert bootlog.setup_in_menu(FIRMWARE) is None and bootlog.setup_in_menu(menu[:70]) is None


def test_what_counts_as_a_console():
    bios, linux = FIRMWARE, b"[    0.000000] Linux version 7.0.0-48-generic (x)\r\n"
    assert not bootlog.speaks(bios) and bootlog.speaks(bios + linux) and bootlog.speaks(b"more text", True)
    assert bootlog.speaks(b"[\x1b[0;32m  OK  \x1b[0m] Started foo") and bootlog.speaks(b"\r\nt1 login: ")
    assert not bootlog.speaks(b"[Virt Menu helper] Watching the start of Ubuntu.\n[   20.1] foo: probe failed\n")      # only the helper
    assert not bootlog.speaks(linux + b"BdsDxe: loading Boot0003", True)        # started again, perhaps another system


def test_a_start_can_keep_the_console():
    from virtmenu import core
    h, defined = core.Host("qemu:///system"), []
    h.xml, h.define = lambda _u: vm(""), defined.append
    dom = types.SimpleNamespace(isActive=lambda: False, hasManagedSaveImage=lambda _f: False, UUIDString=lambda: U, name=lambda: "v")
    h.keep_boot(dom)
    assert len(defined) == 1 and bootlog.is_kept(defined[0])
    h.xml = lambda _u: defined[0]
    h.keep_boot(dom)                            # there already
    dom.isActive, h.xml = (lambda: True), lambda _u: vm("")
    h.keep_boot(dom)                            # it runs
    assert len(defined) == 1


def test_windows_shows_on_its_screen_after_the_bios_also_after_a_visit_to_the_setup(monkeypatch):
    pages = pytest.importorskip("virtmenu.bootlog_pages")
    setup = b'BdsDxe: starting Boot0000 "UiApp" from Fv(1)\r\n\x1b[1;1HDevice Manager\x1b[2;1HContinue'
    windows = b'\x1b[2JBdsDxe: loading Boot0004 "Windows Boot Manager"\r\nBdsDxe: starting Boot0004 "Windows Boot Manager"\r\n'

    def shows_text(tail, quiet):
        monkeypatch.setattr(bootlog, "silent_for", lambda _u: quiet)
        return pages.Messages.is_console(types.SimpleNamespace(speaks=bootlog.speaks(tail), tail=tail, uuid=U))
    assert shows_text(windows, 1) and not shows_text(windows, 5)
    assert shows_text(setup, 5) and not shows_text(setup + windows, 5)
    assert not shows_text(b"", 1)               # its start is not kept: the picture at once


# From the start of a real VM with Ubuntu 26.04, which had come up without a fault but for the network
UBUNTU_2604 = """[    0.000000] Linux version 7.0.0-56-generic (x)
Booting initrd of Ubuntu 26.04.1 LTS dracut-110-11ubuntu0.1 (Initramfs).
[DEPEND] Dependency failed for sssd-nss.soc… SSSD NSS Service responder socket.
[DEPEND] Dependency failed for sssd-sudo.so…SSSD Sudo Service responder socket.
""".splitlines()


def test_a_healthy_start_with_dracut_and_sssd_is_no_fault():
    """The advice for a missing disk would have the person change a VM that works."""
    assert bootlog.found(UBUNTU_2604) == ([], [])


@pytest.mark.parametrize("line", ["(initramfs) ", "ALERT!  UUID=1 does not exist.  Dropping to a shell!", "Gave up waiting for root file system device."])
def test_a_missing_disk_is_still_found(line):
    assert [x["title"] for x in bootlog.found([*UBUNTU_2604, line])[0]] == ["Linux cannot find its own disk"]


def test_waiting_for_the_network_is_explained_once():
    lines = ["[FAILED] Failed to start NetworkManager-wai…vice - Network Manager Wait Online.",
             "[   67.027835] systemd[1]: Failed to start NetworkManager-wait-online.service - Network Manager Wait Online."]
    known = bootlog.found([*UBUNTU_2604, *lines])[0]
    assert [x["title"] for x in known] == ["The start waited for the network until it gave up"]
    assert "Something did not start" in [x["title"] for x in bootlog.found(["[FAILED] Failed to start sssd.service - System Security Services Daemon."])[0]]


def test_messages_from_another_computer(tmp_path, monkeypatch):
    """The program that runs there, without SSH: a shell stands in for it."""
    import time
    log = tmp_path / "boot.log"
    monkeypatch.setattr(bootlog, "path_for", lambda _u: str(log))
    ssh = tmp_path / "ssh"
    ssh.write_text('#!/bin/sh\nfor last; do :; done\nexec sh -c "exec $last"\n')
    ssh.chmod(0o755)

    def until(what):
        end = time.monotonic() + 10
        while not what():
            assert time.monotonic() < end, far.problem
            time.sleep(0.05)
    far = bootlog.There(U, [str(ssh), "host"], {})
    try:
        until(lambda: far.problem == bootlog.NOT_YET)
        with pytest.raises(OSError) as e:
            far.read()
        assert e.value.strerror == bootlog.NOT_YET
        log.write_bytes(b"first\n")
        until(lambda: far.which())
        until(lambda: far.read()[0] == b"first\n")
        with open(log, "ab") as f:
            f.write(b"second\n")
        until(lambda: far.read(6) == (b"second\n", 13))
        was = far.which()
        (tmp_path / "new").write_bytes(b"again\n")
        os.replace(tmp_path / "new", log)       # the VM starts again, and the hook makes a new file
        until(lambda: far.which() != was and far.read(13) == (b"again\n", 6))
        far.child.kill()
        until(lambda: "ended" in far.problem)
        assert far.read()[0] == b"again\n"      # what came stays
    finally:
        far.close()
