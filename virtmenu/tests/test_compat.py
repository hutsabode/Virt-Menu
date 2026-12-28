"""The hardware check against the list of what runs on what."""
import os
import re
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from virtmenu import compat, gpu  # noqa: E402

INTEL = ("12th Gen Intel(R) Core(TM) i7-12700K", {"vmx", "lm", "sse4_2", "popcnt", "avx2"})
OLD = ("Intel(R) Core(TM) i7-4770 CPU @ 3.40GHz", {"vmx", "lm", "sse4_2", "popcnt", "avx2"})
RYZEN = ("AMD Ryzen 9 5900X 12-Core Processor", {"svm", "lm", "sse4_2", "popcnt", "avx2"})


def card(ids, name="card"):
    v, d = ids.split(":")
    return types.SimpleNamespace(vendor=v, device=d, name=name)


def verdict(monkeypatch, cpu, system, *cards, memory=32, disk=500):
    monkeypatch.setattr(compat, "processor", lambda: cpu)
    monkeypatch.setattr(compat, "LISTS", compat.LISTS[-1:])
    return compat.check(system, [card(c) for c in cards], memory, 12, disk)[0]


@pytest.mark.parametrize("cpu, system, ids, expected", [
    (INTEL, "windows11", ["10de:2507"], "yes"),                     # RTX 3050
    (OLD, "windows11", ["10de:2507"], "limited"),
    (RYZEN, "windows11", ["1002:73bf"], "yes"),
    (INTEL, "windows11", ["10de:1b80"], "limited"),                 # GTX 1080
    (INTEL, "windows11", ["10de:0fff"], "unknown"),
    (INTEL, "ubuntu26.04", [], "yes"),
    (INTEL, "macos26", ["1002:73bf"], "yes"),                       # RX 6800 XT
    (INTEL, "macos26", ["10de:2507"], "limited"),                   # it runs, but not with that card
    (RYZEN, "macos15", ["1002:73bf"], "limited"),
    (INTEL, "macos14", ["1002:73df"], "limited"),                   # RX 6700 XT
    (("Something else", {"vmx", "lm", "sse4_2", "popcnt", "avx2"}), "windows11", [], "unknown"),
    (("Intel(R) Core(TM)2 Duo", {"vmx", "lm"}), "windows11", [], "no"),
    ((INTEL[0], INTEL[1] - {"vmx"}), "ubuntu26.04", [], "no"),
])
def test_verdicts(monkeypatch, cpu, system, ids, expected):
    assert verdict(monkeypatch, cpu, system, *ids) == expected


def test_too_little_memory_and_disk(monkeypatch):
    assert verdict(monkeypatch, INTEL, "windows11", memory=5) == "no"
    assert verdict(monkeypatch, INTEL, "windows11", disk=20) == "limited"


def test_every_entry_has_a_source_and_a_reason():
    data = compat.load()
    for key, s in data["systems"].items():
        assert s["source"].startswith("https://")
        for kind in ("cpu", "gpu"):
            for r in compat._rules(data, key, kind):
                assert r["verdict"] in (compat.YES, compat.LIMITED, compat.NO) and r["why"].endswith(".") and r["source"].startswith("https://")
                assert re.compile(r.get("cpu", "")) and all(re.fullmatch(r"[0-9a-f]{4}(-[0-9a-f]{4})?", x) for x in r.get("ids", []))


def test_a_split_card_is_explained():
    def dev(slot, driver, kind):
        return types.SimpleNamespace(slot=slot, driver=driver, kind=kind, vendor="1002", name="Radeon")
    picture, sound = dev("0000:04:00", "amdgpu", "Graphics"), dev("0000:04:00", "vfio-pci", "Sound")
    assert "sound is free for VMs, and graphics is with Ubuntu" in gpu.split_state({"a": picture, "b": sound}, picture)
    sound.driver = "snd_hda_intel"
    assert gpu.split_state({"a": picture, "b": sound}, picture) == ""


def test_the_motherboard_is_named(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    assert compat.board() == ("", "")
    d = tmp_path / "sys/class/dmi/id"
    d.mkdir(parents=True)
    for k, v in dict(board_vendor="ASUSTeK COMPUTER INC.", board_name="ROG STRIX X670E-E GAMING WIFI", bios_version="3067", bios_date="10/17/2025").items():
        (d / k).write_text(v + "\n")
    assert compat.board() == ("ASUS ROG STRIX X670E-E GAMING WIFI", "3067, from 2025-10-17")


def test_what_the_board_wires_together_is_said_in_words(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from test_gpu import Kernel
    k = Kernel(str(tmp_path))
    k.add("0000:01:00.0", "10de:2684", 0x0300, 1, "nvidia", False, "Card A")
    k.add("0000:01:00.1", "10de:22ba", 0x0403, 1, "snd_hda_intel", label="Card A sound")
    k.add("0000:05:00.0", "8086:15f3", 0x0200, 1, "igc", label="Network card")
    words, errors = gpu.along(gpu.scan(), ["0000:01:00.0"])
    assert "Card A sound" in words and "Network card" in words and not errors
