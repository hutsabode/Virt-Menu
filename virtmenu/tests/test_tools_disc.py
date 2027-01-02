"""The Deskflow CD with the packages of Red Hat's guest tools, and how they get into a VM."""
import hashlib
import os
import re
import shutil
import struct
import subprocess
import types

import pytest

from virtmenu import drivers, gpu, guest, tools_disc

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIST = """<BurnManifest xmlns="http://schemas.microsoft.com/wix/2008/Burn">{payloads}<Chain>{chain}</Chain></BurnManifest>"""


def cabinet(folder, files):
    """A cabinet with these files, made by hand: one folder without compression, as the format's description says."""
    data = b"".join(files.values())
    assert len(data) < 32768
    entries, at = b"", 0
    for name, content in files.items():
        entries += struct.pack("<IIHHHH", len(content), at, 0, 0, 0, 0x20) + name.encode() + b"\0"
        at += len(content)
    first = 36 + 8
    block = struct.pack("<IHH", 0, len(data), len(data)) + data
    size = first + len(entries) + len(block)
    return (b"MSCF" + struct.pack("<IIIIIBBHHHHH", 0, size, 0, first, 0, 3, 1, 1, len(files), 0, 0, 0) +
            struct.pack("<IHH", first + len(entries), 1, 0) + entries + block)


def bundle(damaged=False, without=""):
    """A small file that is built like virtio-win-guest-tools.exe."""
    files, payloads, chain = {}, "", ""
    n = 0
    for kind in tools_disc.KINDS:
        for condition in ("VersionNT64", "NOT VersionNT64"):
            if kind == without:
                continue
            content = f"{kind} {condition}".encode()
            files[f"a{n}"] = content
            digest = hashlib.sha1(b"other" if damaged else content).hexdigest().upper()
            payloads += f'<Payload Id="p{n}" Hash="{digest}" SourcePath="a{n}"/>'
            chain += f'<MsiPackage InstallCondition="{condition}"><Provides DisplayName="{kind}"/><PayloadRef Id="p{n}"/></MsiPackage>'
            n += 1
    # The letters in the program part are there by chance and must not be taken for a cabinet
    return b"MZ" + b"MSCF\0\0\0\0\xff\xff\xff\xff" + b"x" * 99 + cabinet(None, {"0": LIST.format(payloads=payloads, chain=chain).encode()}) + cabinet(None, files) + b"end"


def test_only_the_64_bit_packages_are_taken(tmp_path):
    (tmp_path / "b.exe").write_bytes(bundle())
    os.mkdir(tmp_path / "w")
    found = tools_disc.packages(str(tmp_path / "b.exe"), str(tmp_path / "w"))
    assert {k: open(p).read() for k, p in found.items()} == {file: f"{kind} VersionNT64" for kind, file in tools_disc.KINDS.items()}


@pytest.mark.parametrize("how, says", [(dict(damaged=True), "damaged"), (dict(without="spice-guest-agent"), "lack spice.msi")])
def test_a_bad_bundle_is_refused(tmp_path, how, says):
    (tmp_path / "b.exe").write_bytes(bundle(**how))
    os.mkdir(tmp_path / "w")
    with pytest.raises(gpu.GpuError, match=says):
        tools_disc.packages(str(tmp_path / "b.exe"), str(tmp_path / "w"))


@pytest.fixture
def computer(tmp_path, monkeypatch):
    """A root folder with the plain disc and, after drivers(), the driver disc."""
    if not all(map(shutil.which, ("xorriso", "bsdtar"))):
        pytest.skip("needs xorriso and bsdtar")
    for module in (tools_disc, drivers):
        monkeypatch.setattr(module, "P", lambda p: str(tmp_path) + p)
    monkeypatch.setattr(tools_disc, "log", lambda _t: None)

    def disc(path, files, name="VIRTMENU"):
        source = tmp_path / "source"
        shutil.rmtree(source, ignore_errors=True)
        source.mkdir()
        for file, content in files.items():
            (source / file).write_bytes(content)
        os.makedirs(os.path.dirname(f"{tmp_path}{path}"), exist_ok=True)
        subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-J", "-r", "-V", name, "-o", f"{tmp_path}{path}", str(source)], check=True, capture_output=True)
    disc(tools_disc.PLAIN, {"virtmenu-helper.exe": b"helper"})

    def listed():
        return set(subprocess.run(["bsdtar", "-tf", f"{tmp_path}{gpu.HELPER_DISC}"], capture_output=True, text=True, check=True).stdout.split())
    return types.SimpleNamespace(root=tmp_path, disc=disc, listed=listed)


def test_the_disc_follows_the_driver_package(computer):
    """Without it, the disc is the plain one. With it, the tools are on it. When it goes again, so do they."""
    assert not tools_disc.make() and not tools_disc.on_disc() and "tools" not in computer.listed()
    computer.disc(drivers.DISC, {tools_disc.BUNDLE: bundle(), "virtio-win_license.txt": b"BSD"})
    for _again in range(2):
        assert tools_disc.make() and tools_disc.on_disc()
        assert {"virtmenu-helper.exe", "tools/drivers.msi", "tools/display.msi", "tools/agent.msi", "tools/spice.msi", "tools/LICENSE.txt"} <= computer.listed()
    assert not [f for f in os.listdir(computer.root / "var/lib/virtmenu") if f.startswith(".tools") or f.endswith(".old")]
    os.unlink(f"{computer.root}{drivers.DISC}")
    assert not tools_disc.make() and not tools_disc.on_disc() and "tools/drivers.msi" not in computer.listed()


@pytest.mark.parametrize("with_drivers", [False, True])
def test_usbshare_comes_with_or_without_the_drivers(computer, with_drivers):
    """It belongs on the disc only. Add Drivers must not carry it into a VM, because it opens ports there."""
    if with_drivers:
        computer.disc(drivers.DISC, {tools_disc.BUNDLE: bundle()})
    os.makedirs(computer.root / "var/lib/virtmenu", exist_ok=True)
    (computer.root / tools_disc.USBSHARE.lstrip("/")).write_bytes(b"usbshare for Windows")
    assert tools_disc.make() is with_drivers and tools_disc.on_disc() is with_drivers and tools_disc.has_usbshare()
    assert {"virtmenu-helper.exe", "tools/usbshare.msi", "tools/README.txt"} <= computer.listed() and ("tools/agent.msi" in computer.listed()) is with_drivers
    out = subprocess.run(["bsdtar", "-xOf", f"{computer.root}{gpu.HELPER_DISC}", "tools/README.txt"], capture_output=True, text=True).stdout
    assert "usbshare.msi" in out and ("agent.msi" in out) is with_drivers
    assert not any("usbshare" in n for running in (True, False) for n in tools_disc.for_vm(running))
    os.unlink(computer.root / tools_disc.USBSHARE.lstrip("/"))
    tools_disc.make()
    assert "tools/usbshare.msi" not in computer.listed() and ("tools/agent.msi" in computer.listed()) is with_drivers


def test_the_file_for_a_windows_pc_is_complete_or_not_there(computer, tmp_path):
    tools_disc.make()
    (tmp_path / "to").mkdir()
    target = tmp_path / "to/virtual-virtman for Windows.iso"
    tools_disc.copy_for_pc(str(target))
    assert target.read_bytes() == (computer.root / gpu.HELPER_DISC.lstrip("/")).read_bytes()
    with pytest.raises(gpu.GpuError, match="could not be saved"):
        tools_disc.copy_for_pc(str(tmp_path / "nowhere/x.iso"))
    os.unlink(computer.root / gpu.HELPER_DISC.lstrip("/"))
    with pytest.raises(gpu.GpuError):
        tools_disc.copy_for_pc(str(tmp_path / "to/y.iso"))
    assert os.listdir(tmp_path / "to") == [target.name]


@pytest.mark.parametrize("there", [False, True])
def test_the_menu_saves_the_file_or_says_which_package_is_missing(computer, tmp_path, monkeypatch, there):
    """The entry is never greyed out. Without the package it says what to install."""
    usb_panel = pytest.importorskip("virtmenu.usb_panel")
    said = []

    class App:
        def message(self, *words, **_kw):
            said.append(words[0])

        def bg(self, work, done, _what, failed=None):
            done(work())

    target = tmp_path / "virtual-virtman for Windows.iso"
    monkeypatch.setattr(usb_panel, "choose_path", lambda *_a, **_kw: str(target))
    if there:
        os.makedirs(computer.root / "var/lib/virtmenu", exist_ok=True)
        (computer.root / tools_disc.USBSHARE.lstrip("/")).write_bytes(b"usbshare for Windows")
    tools_disc.make()
    next(c for c in vars(usb_panel).values() if hasattr(c, "windows_pc")).windows_pc(type("Panel", (), {"app": App()})())
    assert target.exists() is there and len(said) == 1 and ("ready" in said[0]) is there


def test_every_package_that_the_disc_is_made_of_calls_for_a_new_one():
    """For Ubuntu and for Fedora: installing, updating or removing one of them makes the disc anew."""
    with open(f"{HERE}/debian/triggers") as f:
        deb = f.read()
    with open(f"{HERE}/rpm/virtmenu.spec") as f:
        rpm = f.read()
    assert drivers.DISC in deb and tools_disc.USBSHARE in deb
    assert all(f"%{when} -- virtmenu-drivers, virtmenu-usbshare" in rpm for when in ("triggerin", "triggerpostun"))


def test_a_failure_leaves_the_plain_disc(computer):
    computer.disc(drivers.DISC, {tools_disc.BUNDLE: bundle(damaged=True)})
    with pytest.raises(gpu.GpuError):
        tools_disc.make()
    assert "virtmenu-helper.exe" in computer.listed() and "tools/agent.msi" not in computer.listed()


def test_a_running_vm_keeps_its_guest_agent(computer):
    """The files go in through that agent. Replacing it in the middle would cut the line."""
    assert tools_disc.for_vm(True) == {}
    computer.disc(drivers.DISC, {tools_disc.BUNDLE: bundle()})
    tools_disc.make()
    assert set(tools_disc.for_vm(True)) == {"tools/spice.msi"} and set(tools_disc.for_vm(False)) == {"tools/spice.msi", "tools/agent.msi"}


@pytest.mark.parametrize("on", [True, False])
def test_add_drivers_brings_the_agents(monkeypatch, on):
    put = []
    dom = types.SimpleNamespace(isActive=lambda: on, UUIDString=lambda: "u")
    monkeypatch.setattr(guest, "look", lambda _d: ("windows", "Windows 11", {}))
    monkeypatch.setattr(guest, "driver_files", lambda *_a: {"drivers/NetKVM/a.inf": "/a"})
    monkeypatch.setattr(guest, "log", lambda _t: None)
    monkeypatch.setattr(tools_disc, "for_vm", lambda running: {"tools/spice.msi": "/s", **({} if running else {"tools/agent.msi": "/g"})})
    monkeypatch.setattr(drivers, "remember", lambda *_a, **_k: None)
    monkeypatch.setattr(drivers, "seen", dict)
    monkeypatch.setattr(guest, "Agent", lambda _d: types.SimpleNamespace(has_helper=lambda: True))
    monkeypatch.setattr(guest, "agent_put", lambda _a, _s, files, _n: put.append(files))
    monkeypatch.setattr(guest, "Disk", lambda _d, write: types.SimpleNamespace(has_helper=lambda: True, put_windows=lambda files, _n: put.append(files), close=lambda: None))
    guest.put_drivers(dom, "0.1.302")
    assert set(put[0]) == {"drivers/NetKVM/a.inf", "tools/spice.msi"} | (set() if on else {"tools/agent.msi"})


def test_both_sides_use_the_same_names():
    """tools.c looks for the files that tools_disc.py makes, and uninstalling takes the logs of all of them along."""
    with open(f"{HERE}/helper/tools.c") as f:
        there = set(re.findall(r'\{PART_\w+, L"(\w+)", L"', f.read()))
    assert {n + ".msi" for n in there} == {*tools_disc.KINDS.values(), "usbshare.msi"}
    with open(f"{HERE}/helper/main.c") as f:
        text = f.read()
    assert all(f'L"tools-{n}.log"' in text for n in there)


def test_linux_gets_the_same_parts(tmp_path):
    """install.sh from the disc, with stand-ins for the system's own commands. One part that fails does not keep the others out."""
    shutil.copy(f"{HERE}/helper/install.sh", tmp_path)
    ran = tmp_path / "ran"
    (tmp_path / "bin").mkdir()

    def stand_in(path, body):
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
    for name in ("sh", "dirname", "mktemp", "cp", "chmod", "rm"):       # only these, because the computer that tests can have the agents itself
        os.symlink(shutil.which(name), tmp_path / "bin" / name)
    stand_in(tmp_path / "bin/id", "echo 0")
    stand_in(tmp_path / "bin/uname", "echo x86_64")
    stand_in(tmp_path / "bin/systemctl", f'echo "systemctl $*" >> {ran}; exit 1')
    stand_in(tmp_path / "bin/apt-get", f'echo "apt-get $*" >> {ran}; [ ! -e {tmp_path}/offline ]')
    stand_in(tmp_path / "virtmenu-helper-linux", f'echo "helper $*" >> {ran}')

    def install(*parts):
        ran.write_text("")
        r = subprocess.run(["sh", str(tmp_path / "install.sh"), *parts], env={"PATH": f"{tmp_path}/bin"}, capture_output=True, text=True)
        return r.returncode, ran.read_text(), r.stdout
    code, did, _out = install()
    assert code == 0 and "install -y qemu-guest-agent spice-vdagent" in did and "helper install" in did
    code, did, _out = install("helper")
    assert code == 0 and did == "helper install\n"
    assert install("spice")[1].endswith("install -y spice-vdagent\n") and install("everything")[0] == 2
    (tmp_path / "offline").write_text("")
    code, did, out = install()
    assert code == 1 and "helper install" in did and "Not installed: qemu-guest-agent spice-vdagent" in out
    # Fedora brings both agents, so the helper goes in without the internet, and nothing is said to be missing
    stand_in(tmp_path / "bin/qemu-ga", "")
    stand_in(tmp_path / "bin/spice-vdagent", "")
    code, did, out = install()
    assert code == 0 and "apt-get" not in did and "systemctl start qemu-guest-agent" in did and "helper install" in did and "Not installed" not in out
