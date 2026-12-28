"""What the settings want compared with what is in effect. The computer is the one that this was first seen on."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_options import OWN, pc  # noqa: E402, F401

from virtmenu import explain, gpu, intent  # noqa: E402

RADEON, SOUND, RAPHAEL = "0000:04:00.0", "0000:04:00.1", "0000:14:00.0"
SOFTDEP = "softdep amdgpu pre: vfio-pci"
LIST = f"# List of modules\nraid1\nvfio\nvfio_iommu_type1\nvfio_pci\n{SOFTDEP}\n"
HOOK = """#!/bin/bash
#systemctl stop gdm3.service
echo 0 > /sys/class/vtconsole/vtcon0/bind
modprobe -r amdgpu
virsh nodedev-detach pci_0000_04_00_0
virsh nodedev-detach pci_0000_04_00_1
"""


@pytest.fixture
def before(pc, monkeypatch):  # noqa: F811
    """As it was before the person did anything about it."""
    monkeypatch.setattr(gpu, "rebuild_boot", lambda changed: os.utime(gpu.P("/boot/initrd.img-7.0.0-48-generic")))
    pc.put("proc/cmdline", "BOOT_IMAGE=/vmlinuz ro quiet splash " + OWN)
    pc.put("proc/stat", "btime 1000\n")
    pc.put("etc/default/grub", f'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash {OWN}"\n')
    pc.put("usr/bin/dracut", "")
    pc.put("etc/initramfs-tools/modules", LIST)
    pc.put("etc/driverctl.d/pci-" + RADEON, "vfio-pci\n")
    pc.put("boot/vmlinuz-7.0.0-48-generic", "")
    pc.put("boot/initrd.img-7.0.0-48-generic", "")
    return pc


def given(pc, *addrs):  # noqa: F811
    """What it takes to give these cards to a VM: (its setup, the files that change)."""
    plan = dict(uuid="1", vm="a", mode="switch", devices=list(addrs or (RADEON, SOUND)))
    return plan, gpu.system_files({"1": plan}, gpu.scan())


def age(path, when):
    os.utime(gpu.P(path), (when, when))


def test_it_is_found_and_explained(before):
    (level, text, page, more), = intent.notes()
    assert (level, page) == ("warn", "gpu-home") and "RX 6800 XT is meant for VMs, but Ubuntu's driver amdgpu takes it at every start" in text
    why = " ".join(intent.stuck(gpu.scan())[0][2])
    for words in ("dracut, which does not read that file", SOFTDEP, "wrong folder", "amdgpu starts before that"):
        assert words in why


def test_giving_it_to_a_vm_is_the_fix(before):
    plan, files = given(before)
    rule = files[gpu.UDEV_RULE][0]
    assert RADEON in rule and SOUND in rule and RAPHAEL not in rule
    gpu._commit({"1": plan}, gpu.scan(), files)
    assert intent.notes() == []                 # held() looks after it now
    assert any(t == "Cards for VMs" and "RX 6800 XT" in d for _l, t, d in gpu.checks())


def test_cards_that_an_older_version_kept_can_be_given_back(before):
    """Version 1.37 and older could reserve a card without a VM. That stays in effect until the person gives it back, with all that was tidied for it."""
    before.put(gpu.RESERVED[1:], json.dumps(dict(mode="boot", devices=[RADEON, SOUND], known={a: gpu.identity(gpu.scan()[a]) for a in (RADEON, SOUND)},
                                                 tidied={intent.MODULES: dict(was=LIST, now="raid1\n")})))
    before.put(intent.MODULES[1:], "raid1\n")
    gpu.put_files({gpu.UDEV_RULE: gpu.system_files({}, gpu.scan())[gpu.UDEV_RULE]})
    assert RADEON in gpu.read(gpu.UDEV_RULE)                                  # setting up or undoing a VM does not lose it
    assert intent.release() is True
    assert not os.path.exists(gpu.P(gpu.UDEV_RULE)) and gpu.read(intent.MODULES) == LIST.strip() and not gpu.load_reserved()


def own_files(k):
    k.put("etc/modprobe.d/vfio-radeon.conf", SOFTDEP + "\n")
    k.put("etc/dracut.conf.d/vfio-radeon.conf", 'force_drivers+=" vfio vfio_iommu_type1 vfio_pci "\n')
    return "/etc/modprobe.d/vfio-radeon.conf", "/etc/dracut.conf.d/vfio-radeon.conf"


def test_own_files_wait_for_the_restart(before):
    for f in own_files(before):
        age(f, 2000)
    age("/boot/initrd.img-7.0.0-48-generic", 3000)
    (_l, text, addr, _m), = intent.notes()
    assert "restart this computer" in text and addr is None
    age("/boot/initrd.img-7.0.0-48-generic", 1500)                                            # update-initramfs was forgotten
    (_l, text, addr, _m), = intent.notes()
    assert "7.0.0-48-generic was made, so a restart is not enough" in text and addr == "images"


def test_own_files_that_work_are_left_in_peace(before):
    for f in own_files(before):
        age(f, 500)
    link = gpu.P(f"/sys/bus/pci/devices/{RADEON}/driver")
    os.unlink(link)
    os.makedirs(gpu.P("/sys/bus/pci/drivers/vfio-pci"), exist_ok=True)
    os.symlink(gpu.P("/sys/bus/pci/drivers/vfio-pci"), link)
    assert intent.notes() == []
    files = given(before)[1]
    assert not any("vfio-radeon" in p for p in files)


def test_own_hook_is_explained_and_left_alone(before):
    before.put("etc/libvirt/hooks/qemu.d/win11/prepare/begin/start.sh", HOOK)
    before.put(gpu.LIBVIRT_HOOK[1:], "vfio ours")
    (_l, text, _a, _m), = [n for n in intent.notes() if n[0] == "note"]
    assert "start.sh hands over RX 6800 XT, RX 6800 XT audio" in text and "cannot work while Raphael runs Ubuntu's screen" in text and "calls virsh" in text
    assert gpu.read("/etc/libvirt/hooks/qemu.d/win11/prepare/begin/start.sh") == HOOK.strip()


def test_which_file_is_read_here(before):
    os.makedirs(gpu.P("/etc/modules-load.d"), exist_ok=True)
    before.put("etc/modules", "vfio_pci\n")
    os.symlink("../modules", gpu.P("/etc/modules-load.d/modules.conf"))
    own_files(before)
    got = {files: (yes, [x for _p, rows in found for x in rows]) for files, _w, _t, yes, _y, found in explain.table()}
    assert [f for f, (yes, _r) in got.items() if not yes] == ["/etc/initramfs-tools/modules", "/etc/driverctl.d/*"]
    assert ("softdep amdgpu pre: vfio-pci", "Before the driver amdgpu loads, vfio-pci loads. So vfio-pci can take its hardware first.") in got["/etc/modprobe.d/*.conf"][1]
    assert any(a == SOFTDEP and "does nothing here" in b for a, b in got["/etc/initramfs-tools/modules"][1])
    os.unlink(gpu.P("/usr/bin/dracut"))                                      # an older Ubuntu
    assert {f: yes for f, _w, _t, yes, *_ in explain.table()}["/etc/initramfs-tools/modules"] is True


def test_every_file_of_the_fix_has_its_story(before):
    before.put("etc/default/grub", 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"\n')
    before.put("proc/cmdline", "quiet vfio_pci.ids=1002:73bf")
    for path, (text, _m) in given(before)[1].items():
        if text is not None:
            story = explain.story(path, text)
            assert "What it is for" in story and "When it is read" in story, path
            assert "Line by line" in story or path == intent.MODULES, path


def test_every_kernel_is_looked_at(before, monkeypatch):
    for f in own_files(before):
        age(f, 2000)
    for k in ("7.0.0-40-generic", "7.0.0-56-generic"):
        before.put("boot/vmlinuz-" + k, "")
    before.put("boot/initrd.img-7.0.0-40-generic", "")
    age("/boot/initrd.img-7.0.0-48-generic", 3000)
    age("/boot/initrd.img-7.0.0-40-generic", 1500)
    assert intent.other_kernels(gpu.scan()) == ["7.0.0-40-generic", "7.0.0-56-generic"]          # too old, and without one
    assert [where for _l, _t, where, _m in intent.notes()] == ["images"]
    ran = []
    monkeypatch.setattr(gpu, "run", lambda *a, **k: (ran.append(a[1:]), (0, ""))[1])
    intent.refresh()
    assert ran == [("-u", "-k", "7.0.0-40-generic"), ("-u", "-k", "7.0.0-48-generic"), ("-c", "-k", "7.0.0-56-generic")]


# ---------------------------------------------------------------- handing over, and one's own hooks

START = "/etc/libvirt/hooks/qemu.d/win11/prepare/begin/start.sh"


@pytest.fixture
def setup(before, monkeypatch):
    from test_gpu import Conn, plan
    monkeypatch.setattr(gpu, "link_network", lambda conn, plans: None)
    before.put(START[1:], HOOK)
    os.chmod(gpu.P(START), 0o755)
    return Conn(), plan([RADEON])


def test_own_hook_is_set_aside_and_comes_back(setup):
    from test_gpu import UUID
    conn, p = setup
    gpu.apply(p, conn, {})
    assert not os.path.exists(gpu.P(START)) and gpu.load_plans()[UUID]["own_hook"] is False
    gpu.apply(p, conn, {})                                                   # setting up again does not lose it
    gpu.undo(UUID, conn)
    assert gpu.read(START) == HOOK.strip() and os.stat(gpu.P(START)).st_mode & 0o777 == 0o755


def test_own_hook_can_stay_and_then_does_it_alone(setup, monkeypatch):
    from test_gpu import DOM
    conn, p = setup
    gpu.apply(p, conn, {START: {"was": gpu.fingerprint(gpu.current_text(START)), "skip": True}})
    assert gpu.read(START) == HOOK.strip()
    monkeypatch.setattr(gpu, "detach", lambda plan: pytest.fail("both would hand it over"))
    gpu.hook(["win11", "prepare", "begin", "-"], DOM)


def test_one_script_for_all_vms_is_not_touched(setup, before):
    conn, p = setup
    before.put("etc/libvirt/hooks/qemu", 'if [ "$1" = "win11" ]; then\n  modprobe -r amdgpu\nfi\n')
    risks = [w for w in gpu.review({**p, "vm": "win11"})[2] if isinstance(w, gpu.Risk)]
    assert any("one script for all VMs" in w for w in risks)                 # the person is told, and may go on
    script = gpu.read("/etc/libvirt/hooks/qemu")
    gpu.apply(p, conn, {})
    assert gpu.read("/etc/libvirt/hooks/qemu") == script
    before.put("etc/libvirt/hooks/qemu", 'if [ "$1" = "win11-old" ]; then\n  virsh nodedev-detach pci_0000_04_00_0\nfi\n')
    gpu.apply(p, conn, {})                                                   # that one is for another VM


@pytest.mark.parametrize("busy, words", [({}, ""), ({7: "gnome-shell"}, "gnome-shell")])
def test_the_desktop_closes_only_when_it_uses_the_card(before, monkeypatch, busy, words):
    seen = []
    monkeypatch.setattr(gpu, "holders", lambda nodes: seen.append(nodes) or busy)
    before.put(f"sys/bus/pci/devices/{SOUND}/sound/card1/id", "")
    why = gpu.desktop_uses(gpu.scan(), [RADEON, SOUND])
    assert (words in why) if words else why == ""
    assert not any(n.startswith("/dev/snd/") for n in seen[0])
    assert "text screen" in gpu.desktop_uses(gpu.scan(), [RAPHAEL])          # the card that the computer starts with


def driver(addr, name):
    link = gpu.P(f"/sys/bus/pci/devices/{addr}/driver")
    os.unlink(link)
    os.makedirs(gpu.P("/sys/bus/pci/drivers/" + name), exist_ok=True)
    os.symlink(gpu.P("/sys/bus/pci/drivers/" + name), link)


def test_without_any_trace_of_a_setting(pc):  # noqa: F811
    """The person took every hand-made setting away. The VM's definition and the cards themselves still tell enough."""
    driver("0000:01:00.0", "nouveau")
    devs = gpu.scan()
    assert intent.notes(devs) == []
    host, cards = intent.spare(devs)
    assert host.addr == RAPHAEL and [d.addr for d in cards] == ["0000:01:00.0", RADEON]
    assert [d.addr for d in intent.not_set_up(devs, "win11", ["0000:01:00.0"])] == ["0000:01:00.0"]
    pc.put("etc/libvirt/hooks/qemu.d/win11/prepare/begin/start.sh", HOOK.replace("04_00", "01_00"))
    assert intent.not_set_up(devs, "win11", ["0000:01:00.0"]) == []          # the person's own hand-over does it
    os.unlink(gpu.P("/etc/libvirt/hooks/qemu.d/win11/prepare/begin/start.sh"))
    gpu.put_files({gpu.RESERVED: ('{"mode": "boot", "devices": ["0000:01:00.0"], "known": {}}', 0o644)})
    assert intent.not_set_up(devs, "win11", ["0000:01:00.0"]) == [] and [d.addr for d in intent.spare(devs)[1]] == [RADEON]


def test_a_laptop_uses_both_cards(pc):  # noqa: F811
    pc.put("sys/class/dmi/id/chassis_type", "10")
    assert intent.spare(gpu.scan())[1] == []
