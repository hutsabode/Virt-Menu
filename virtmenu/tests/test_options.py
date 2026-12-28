"""The kernel options: worked out for the computer, and explained."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gpu import Kernel  # noqa: E402

from virtmenu import gpu, intent  # noqa: E402

OWN = "amdgpu.cwsr_enable=0 amd_iommu=on iommu=pt vfio_pci.ids=10de:2507,10de:228e,1002:73bf,1002:ab28"
IDLE = ["0000:04:00.0"]


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """An AMD computer with two cards for VMs and built-in graphics for Ubuntu."""
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    k = Kernel(tmp_path)
    k.put("proc/cpuinfo", "vendor_id : AuthenticAMD\nflags : svm")
    k.add("0000:01:00.0", "10de:2507", 0x0300, 12, "vfio-pci", False, "RTX 3050")
    k.add("0000:04:00.0", "1002:73bf", 0x0300, 15, "amdgpu", False, "RX 6800 XT")
    k.add("0000:04:00.1", "1002:ab28", 0x0403, 16, "vfio-pci", None, "RX 6800 XT audio")
    k.add("0000:14:00.0", "1002:164e", 0x0300, 22, "amdgpu", True, "Raphael", display="DP-4")
    k.put("etc/default/grub", 'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash"\n')
    return k


def test_amd_does_not_get_options_for_intel(pc):
    assert gpu.wanted_options(IDLE) == ["iommu=pt"]


def test_what_is_there_already_is_not_added_again(pc):
    pc.put("etc/default/grub", f'GRUB_CMDLINE_LINUX_DEFAULT="quiet splash {OWN}"\n')
    assert gpu.kernel_options() == "quiet splash " + OWN
    assert gpu.wanted_options(IDLE) == []


def test_our_own_file_stays_after_the_restart(pc):
    pc.put(gpu.GRUB_CFG[1:], gpu.grub_text(["iommu=pt"]))
    assert gpu.wanted_options(IDLE) == ["iommu=pt"]                 # in use because of our file, so it is still needed
    pc.put("proc/cpuinfo", "GenuineIntel vmx")
    pc.put(gpu.GRUB_CFG[1:], gpu.GRUB_TEXT)
    assert gpu.iommu_state()[0] and gpu.wanted_options(IDLE) == ["intel_iommu=on", "iommu=pt"]


def test_every_option_is_explained(pc):
    said = gpu.explain_options("quiet " + OWN)
    text = " ".join(t for _l, t in said)
    for words in ("does nothing. The kernel has no such value", "iommu=pt lets", "keeps cards for VMs by model: RTX 3050, RX 6800 XT", "no part in passthrough"):
        assert words in text
    assert not [t for lev, t in said if lev == "warn"]


@pytest.mark.parametrize("line, words", [("amd_iommu=off", "turns the IOMMU off"), ("iommu=soft,off", "turns the IOMMU off"),
                                         ("pcie_acs_override=downstream", "by force"), ("vfio-pci.ids=8086:1234", "not in this computer")])
def test_options_that_get_in_the_way(pc, line, words):
    assert any(words in t for _l, t in gpu.explain_options(line))


def test_nothing_new_is_written_without_asking(pc, monkeypatch):
    monkeypatch.setattr(gpu, "rebuild_boot", lambda changed: None)
    plan = dict(uuid="1", vm="a", mode="boot", devices=["0000:04:00.0"], known={"0000:04:00.0": gpu.identity(gpu.scan()["0000:04:00.0"])})
    gpu._commit({"1": plan}, gpu.scan())
    assert not os.path.exists(gpu.P(gpu.GRUB_CFG)) and not os.path.exists(gpu.P(gpu.UDEV_RULE))
    gpu._commit({"1": plan}, gpu.scan(), gpu.system_files({"1": plan}, gpu.scan()))
    assert os.path.exists(gpu.P(gpu.GRUB_CFG)) and os.path.exists(gpu.P(gpu.UDEV_RULE))
    gpu._commit({}, gpu.scan())
    assert not os.path.exists(gpu.P(gpu.GRUB_CFG)) and not os.path.exists(gpu.P(gpu.UDEV_RULE))


# ---------------------------------------------------------------- whether Ubuntu leaves the cards alone, and driverctl

def left_alone(pc, addr="0000:04:00.0"):
    devs = gpu.scan()
    plan = dict(uuid="1", vm="a", mode="boot", devices=[addr], known={addr: gpu.identity(devs[addr])})
    gpu.put_files({p: f for p, f in gpu.system_files({"1": plan}, devs).items() if p == gpu.UDEV_RULE})
    return {"1": plan}


@pytest.mark.parametrize("driver, started, level, words", [
    ("amdgpu", 0, "warn", "from the next restart"), ("amdgpu", 1 << 40, "fail", "did not work"), ("vfio-pci", 1 << 40, "ok", "any VM can take them")])
def test_the_rule_is_checked_after_the_restart(pc, driver, started, level, words):
    plans = left_alone(pc)
    pc.put("proc/stat", f"cpu 1 2\nbtime {started}\n")
    if driver == "vfio-pci":
        link = gpu.P("/sys/bus/pci/devices/0000:04:00.0/driver")
        os.unlink(link)
        os.makedirs(gpu.P("/sys/bus/pci/drivers/vfio-pci"), exist_ok=True)
        os.symlink(gpu.P("/sys/bus/pci/drivers/vfio-pci"), link)
    (got, _title, text), = gpu.held(plans, gpu.scan())
    assert got == level and words in text and "RX 6800 XT" in text


def test_driverctl_that_would_take_the_card_is_cleared(pc):
    pc.put("etc/driverctl.d/pci-0000:04:00.0", "amdgpu\n")
    pc.put("etc/driverctl.d/pci-0000:01:00.0", "vfio-pci\n")
    plans, path = left_alone(pc), "/etc/driverctl.d/pci-0000:04:00.0"
    files = gpu.system_files(plans, gpu.scan())
    assert files[path][0] is None and not any("01:00.0" in p for p in files)
    was = gpu.fingerprint(gpu.current_text(path))
    assert path not in gpu.take_edits({path: {"was": was, "skip": True}}, "", "", files)[1]
    with pytest.raises(gpu.GpuError):
        gpu.take_edits({path: {"was": was, "text": "x"}}, "", "", files)
    with pytest.raises(gpu.GpuError):
        gpu.take_edits({"/etc/driverctl.d/pci-0000:01:00.0": {"was": "", "skip": True}}, "", "", files)
    assert any(t == "driverctl" and "wrong folder" in d for _l, t, d in gpu.checks())
