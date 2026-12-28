import json
import os
import re

import pytest

try:
    from virtmenu import boards         # once it is part of the package
except ImportError:
    import boards

DATA = boards.load()


def computer(root, vendor, name, cpu=("AuthenticAMD", 25, 97), bios=("2007", "04/12/2024"), pci=(), regions=None):
    def put(path, text):
        p = root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text + "\n")
    for k, v in dict(board_vendor=vendor, board_name=name, bios_version=bios[0], bios_date=bios[1]).items():
        put(f"sys/class/dmi/id/{k}", v)
    put("proc/cpuinfo", f"vendor_id\t: {cpu[0]}\ncpu family\t: {cpu[1]}\nmodel\t\t: {cpu[2]}\nmodel name\t: Test CPU")
    for i, (addr, ids) in enumerate(pci):
        v, d = ids.split(":")
        put(f"sys/bus/pci/devices/{addr}/vendor", "0x" + v)
        put(f"sys/bus/pci/devices/{addr}/device", "0x" + d)
        put(f"sys/kernel/iommu_groups/{i}/devices/{addr}", "")
        put(f"sys/kernel/iommu_groups/{i}/reserved_regions", regions or "0x00000000fee00000 0x00000000feefffff msi")


@pytest.fixture
def pc(tmp_path, monkeypatch):
    monkeypatch.setattr(boards, "ROOT", str(tmp_path))
    return lambda *a, **k: computer(tmp_path, *a, **k)


def ids(g, fit=None):
    return [p["id"] for p in g["problems"] if fit in (None, p["fit"])]


@pytest.mark.parametrize("name,chipset", [
    ("ROG STRIX X670E-E GAMING WIFI", "X670E"), ("MAG B550 TOMAHAWK (MS-7C91)", "B550"), ("P8Z77-V LX", "Z77"),
    ("B450M DS3H-CF", "B450"), ("PRO B650M-A WIFI (MS-7D77)", "B650"), ("B650E Taichi", "B650E"), ("H61M-S1", "H61"),
    ("H610M-A D4", "H610"), ("AX370-Gaming 5", "X370"), ("970A-DS3P", "970"), ("990FXA-UD3", "990FX"), ("PRO X870-P WIFI (MS-7E47)", "X870"),
    ("ROG CROSSHAIR VIII HERO", ""), ("MS-7C02", ""), ("Default string", ""), ("", "")])
def test_chipset_from_name(name, chipset):
    assert boards.chipset_of(name, DATA) == chipset


def test_own_board(pc):
    pc("ASUSTeK COMPUTER INC.", "ROG STRIX X670E-E GAMING WIFI", pci=[("0000:12:00.0", "1002:164e")])
    g = boards.guide()
    assert g["fit"] == "series" and g["board"]["family"] == "am5"
    assert [(s["path"], s["name"]) for s in g["settings"]][:2] == [
        ("Advanced > CPU Configuration", "SVM Mode"), ("Advanced > AMD CBS", "IOMMU")]
    assert "double-chipset" in ids(g, "this board") and "am5-built-in" in ids(g)
    assert "firmware-mapping" not in ids(g) and not g["blocked"]


def test_firmware_that_blocks_is_found_on_any_board(pc):
    pc("Unknown Maker", "Something", pci=[("0000:01:00.0", "10de:2507")], regions="0x83cb7000 0x83cb7fff direct")
    g = boards.guide(["0000:01:00.0"])
    assert ids(g, "found here") == ["firmware-mapping"] and g["blocked"] == ["0000:01:00.0"]
    assert boards.guide(["0000:02:00.0"])["blocked"] == []


def test_relaxable_regions_are_fine(pc):
    pc("ASRock", "Z790 Taichi", ("GenuineIntel", 6, 183), pci=[("0000:00:02.0", "8086:a780")], regions="0x8b000000 0x8f7fffff direct-relaxable")
    assert boards.guide()["blocked"] == []


def test_old_bios_only(pc):
    pc("ASUSTeK COMPUTER INC.", "PRIME X470-PRO", ("AuthenticAMD", 23, 8), ("5204", "07/29/2019"))
    assert "agesa-2019" in ids(boards.guide(), "this board")
    pc("ASUSTeK COMPUTER INC.", "PRIME X470-PRO", ("AuthenticAMD", 23, 8), ("6202", "03/01/2024"))
    assert "agesa-2019" not in ids(boards.guide())


def test_board_without_chipset_in_its_name_uses_the_processor(pc):
    pc("ASUSTeK COMPUTER INC.", "ROG CROSSHAIR VIII HERO", ("AuthenticAMD", 25, 33))
    g = boards.guide()
    assert (g["board"]["chipset"], g["board"]["family"], g["fit"]) == ("", "am4", "similar")


@pytest.mark.parametrize("cpu,word", [(("AuthenticAMD", 23, 1), "IOMMU"), (("GenuineIntel", 6, 42), "VT-d"), (("Other", 1, 1), "VT-d")])
def test_unknown_board_gets_general_steps(pc, cpu, word):
    pc("", "", cpu)
    g = boards.guide()
    assert g["fit"] == "general" and word in [s["name"] for s in g["settings"]]
    assert boards.as_text(g)


def test_nothing_readable(pc):
    assert boards.guide()["fit"] == "general"


def test_data_is_complete():
    families = {c["family"] for c in DATA["chipsets"].values()}
    for p in DATA["problems"]:
        assert p["sources"] and p["try"] and p["sure"] in boards.SURE_TEXT
        assert p["where"] or p.get("similar")
        for r in p["where"] + p.get("similar", []):
            assert set(r) <= {"maker", "model", "bios", "chipsets", "families"} and r
            assert r.get("maker", "asus") in DATA["makers"]
            assert set(r.get("chipsets", [])) <= set(DATA["chipsets"]) and set(r.get("families", [])) <= families
            re.compile(r.get("model", ""))
        assert all(s in DATA["sources"] for s in p["sources"])
    for b in DATA["bios"]:
        assert set(b["families"]) <= families and b["fit"] in boards.FIT_TEXT
        assert {"iommu"} <= {s["do"] for s in b["settings"]} and all(s["source"] in DATA["sources"] for s in b["settings"])
    assert all(s["url"].startswith("https://") for s in DATA["sources"].values())
