import os
import subprocess

import pytest

from virtmenu import card_reset, gpu

CARD, SOUND, UP = "0000:01:00.0", "0000:01:00.1", "0000:00:01.1"


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A card with two functions behind a bridge, as the kernel shows it."""
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    real, flat = tmp_path / "sys/devices/pci0000:00" / UP, tmp_path / "sys/bus/pci/devices"
    drv = tmp_path / "sys/bus/pci/drivers/vfio-pci"
    for d in (flat, drv, tmp_path / "sys/kernel/iommu_groups/12"):
        d.mkdir(parents=True)
    for a, where in ((UP, real), (CARD, real / CARD), (SOUND, real / SOUND)):
        (where / "power").mkdir(parents=True)
        for k, v in dict(vendor="0x10de", device="0x2507", power="").items():
            if v:
                (where / k).write_text(v)
        (where / "class").write_text({CARD: "0x030000", SOUND: "0x040300", UP: "0x060400"}[a])
        (where / "power/control").write_text("auto\n")
        (where / "config").write_bytes(b"\xde\x10\x07\x25")
        (flat / a).symlink_to(where)
        if a != UP:
            (where / "driver").symlink_to(drv)
            (where / "reset").write_text("")
            (where / "iommu_group").symlink_to(tmp_path / "sys/kernel/iommu_groups/12")
    (real / "reset_subordinate").write_text("")
    done = []
    monkeypatch.setattr(gpu, "sysfs", lambda p, v, timeout=30: (done.append((p.split("devices/")[1], v)), open(gpu.P(p), "w").write(v))[0])
    monkeypatch.setattr(gpu, "holders", lambda nodes: {})
    monkeypatch.setattr(gpu, "log", lambda t: None)
    return real, done


def test_the_whole_card_is_reset_at_its_bridge(pc):
    card_reset.reset(CARD)
    assert pc[1] == [(f"{CARD}/power/control", "on"), (f"{SOUND}/power/control", "on"), (f"{UP}/reset_subordinate", "1")]


def test_an_older_linux_resets_each_function(pc):
    (pc[0] / "reset_subordinate").unlink()
    card_reset.reset(CARD)
    assert pc[1][-2:] == [(f"{CARD}/reset", "1"), (f"{SOUND}/reset", "1")]


def test_a_stuck_card_is_left_alone(pc):
    (pc[0] / CARD / "config").write_bytes(b"\xff" * 4)
    with pytest.raises(gpu.GpuError, match="power supply"):
        card_reset.reset(CARD)
    assert pc[1] == []


def test_a_card_that_blocks_its_reader_counts_as_stuck(pc):
    (pc[0] / CARD / "config").unlink()
    os.mkfifo(pc[0] / CARD / "config")          # nobody writes to it, so a reader waits forever
    assert not card_reset.answers(CARD, 0.3)


def test_nothing_in_use_is_reset(pc, monkeypatch):
    monkeypatch.setattr(gpu, "holders", lambda nodes: {7: "qemu"} if "/dev/vfio/12" in nodes else {})
    with pytest.raises(gpu.GpuError, match="Shut the VM down"):
        card_reset.reset(CARD)
    monkeypatch.setattr(gpu, "holders", lambda nodes: {})
    (pc[0] / SOUND / "driver").unlink()
    with pytest.raises(gpu.GpuError, match="not free for VMs"):
        card_reset.reset(CARD)
    assert pc[1] == [] and "no device" in card_reset.refuse("0000:09:00.0") and "built into" in card_reset.refuse(UP)


def test_cards_are_kept_awake_around_a_vm(pc, monkeypatch):
    xml = ("<domain><uuid>u</uuid><devices><hostdev mode='subsystem' type='pci'><source><address domain='0' bus='1' slot='0' function='0'/></source></hostdev>"
           "</devices></domain>")
    monkeypatch.setattr(gpu, "attach", lambda u: None)
    monkeypatch.setattr(gpu, "free_window", lambda u: None)
    gpu.hook(["w", "release", "end", "-"], xml)
    assert pc[1] == [(f"{CARD}/power/control", "on")]
    gpu.hook(["w", "release", "end", "-"], xml)
    assert len(pc[1]) == 1                      # it is awake already


def test_the_startup_script_parses():
    assert subprocess.run(["sh", "-n", "data/vfio-bind"], cwd=os.path.dirname(os.path.dirname(__file__))).returncode == 0
