import json
import types

import pytest

from virtmenu import assistant, gpu, possible, watch

HEALTHY = """vfio-pci 0000:01:00.0: vgaarb: VGA decodes changed: olddecodes=io+mem,decodes=io+mem:owns=none
vfio-pci 0000:01:00.0: enabling device (0000 -> 0003)
vfio-pci 0000:01:00.0: resetting
vfio-pci 0000:01:00.0: reset done
amdgpu 0000:14:00.0: ring gfx_0.0.0 uses VM inv eng 0 on hub 0
amdgpu 0000:14:00.0: [drm] Failed to setup vendor infoframe on connector HDMI-A-2: -22
amdgpu 0000:14:00.0: Runtime PM not available
AMD-Vi: Interrupt remapping enabled
pci 0000:00:00.2: AMD-Vi: IOMMU performance counters supported
pcieport 0000:00:01.1: AER: enabled with IRQ 28
br0: port 2(vnet3) entered forwarding state
kvm: SMP vm created on host with unstable TSC; guest TSC will not be reliable"""


@pytest.mark.parametrize("p", watch.known(), ids=lambda p: p["id"])
def test_every_pattern_finds_its_own_line_only(p):
    found = watch.match(p["sample"], p["log"][0])
    assert [x["id"] for x in found] == [p["id"]]
    assert p["title"] and p["why"] and p["fixes"] and all(x["text"] for x in p["fixes"])
    assert watch.fixes_text(p["sample"]).startswith(p["title"])


def test_a_healthy_start_is_no_problem():
    assert watch.match(HEALTHY) == []


def test_one_problem_per_card():
    line = "vfio-pci 0000:04:00.0: not ready 1023ms after FLR; waiting"
    found = watch.match(line + "\n" + line + "\n" + line.replace("04:", "05:"))
    assert [x["addr"] for x in found] == ["0000:04:00.0", "0000:05:00.0"]


def test_the_journal_is_read_once(monkeypatch):
    calls = []

    def run(cmd, **_k):
        calls.append(cmd)
        out = "\n".join(json.dumps(x) for x in (
            {"__CURSOR": "c1", "_TRANSPORT": "kernel", "MESSAGE": "Out of memory: Killed process 1 (qemu-system-x86)"},
            {"__CURSOR": "c2", "_TRANSPORT": "syslog", "MESSAGE": "error: something odd"}, {"__CURSOR": "c3", "MESSAGE": [1, 2]}))
        return types.SimpleNamespace(returncode=0, stderr="", stdout=out if len(calls) == 1 else "")
    monkeypatch.setattr(watch.subprocess, "run", run)
    w = watch.Watcher()
    found, loose = w.problems()
    assert [p["id"] for p in found] == ["oom"] and "error: something odd" in loose
    assert w.problems() == ([], []) and "--after-cursor=c3" in calls[1]


F = dict(memory=64, threads=24, disk=900, names=["win11"], isos=[], networks=["bridge=br0"],
         cards=[dict(addr="0000:14:00.0", name="Built-in", host=True), dict(addr="0000:01:00.0", name="RTX", host=False)])
NETS = [("bridge=br0", "Bridge: br0"), ("network=default", "Virtual network: default"), ("none", "No network")]


@pytest.mark.parametrize("system", assistant.SYSTEMS)
@pytest.mark.parametrize("cards", [[], ["0000:01:00.0"]])
@pytest.mark.parametrize("f", [F, dict(F, memory=8, threads=2, disk=30, cards=[])], ids=["big", "small"])
def test_every_step_has_possibilities_and_one_best(system, cards, f):
    s = dict(system=system, title="", source="", cards=cards, memory=8192, vcpus=2, size=80)
    got = {k: rows for k, _t, rows, _unit in possible.choices(s, f, NETS)}
    assert set(got) == {"memory", "vcpus", "size", "network"}
    for k, rows in got.items():
        assert sum(r[3] for r in rows) == 1, k
    assert 80 in [r[0] for r in got["size"]] and got["memory"][0][0] == assistant.SYSTEMS[system][2] * 1024


def test_the_model_never_gets_names_or_addresses():
    text = watch.for_ai("ok\nerror: /home/someone/a.iso from 192.168.7.9 mac 52:54:00:aa:bb:cc failed\n" * 40)
    assert "someone" not in text and "192.168" not in text and "52:54" not in text and len(text.splitlines()) == 15


def test_bios_settings_come_first_for_bios_questions(monkeypatch):
    monkeypatch.setattr(gpu, "in_vm", lambda: False)                         # the test itself may run in a VM
    pytest.importorskip("gi")
    from virtmenu.ai_pages import with_settings
    g = dict(fit="series", settings=[dict(path="Advanced", name="SVM Mode", value="Enabled", purpose="VMs need it.", source=dict(title="M", url="u"))])
    facts = dict(text="[1] A. b\n[2] C. d", records=[dict(n=1, title="A"), dict(n=2, title="C")], nothing=False)
    got = with_settings(facts, g, "Which BIOS settings do I need?")
    assert [x["n"] for x in got["records"]] == [1, 2, 3] and "\n[2] A. b\n[3] C. d" in got["text"] and "Advanced > SVM Mode: Enabled" in got["text"]
    assert with_settings(facts, g, "Why does my card hang?") is facts
    assert not with_settings(dict(text="", records=[], nothing=True), g, "bios?")["nothing"]


def test_other_hardware_is_left_out_unless_it_is_asked_for():
    pytest.importorskip("gi")
    from virtmenu.ai_pages import closest
    facts = dict(text="[1] A\n[2] B", records=[dict(n=1, fit="other hardware"), dict(n=2, fit="this card")], nothing=False)
    assert closest(facts, "why does it hang?")["text"] == "[2] B" and closest(facts, "and a 7900 XTX?") is facts
