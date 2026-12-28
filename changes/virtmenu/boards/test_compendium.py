import json
import os
import re

import pytest

try:
    from virtmenu import boards, compendium as C
except ImportError:
    import boards
    import compendium as C

DATA = C.load()
AMD = "vendor_id : AuthenticAMD\ncpu family : 25\nmodel : 97\nmodel name : AMD Ryzen 9 7950X\nflags : lm avx2 sse4_2 popcnt"
CHIP = ("0000:00:02.1", "1022:14db", 0x0604, "")


@pytest.fixture
def pc(tmp_path, monkeypatch):
    monkeypatch.setattr(boards, "ROOT", str(tmp_path))

    def make(vendor, name, devs, bios=("1", "01/01/2024"), cpu=AMD, regions=""):
        """devs: address, vendor:device, class, group, then the bridges above it"""
        def put(path, text):
            p = tmp_path / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text + "\n")
        for k, v in dict(board_vendor=vendor, board_name=name, bios_version=bios[0], bios_date=bios[1]).items():
            put(f"sys/class/dmi/id/{k}", v)
        put("proc/cpuinfo", re.sub(" : ", "\t: ", cpu))
        for addr, ids, cls, group, *up in devs:
            real = "/".join(["sys/devices/pci0000:00", *up, addr])
            for f, v in zip(("vendor", "device", "class"), (*ids.split(":"), f"{cls:04x}00")):
                put(f"{real}/{f}", "0x" + v)
            link = tmp_path / "sys/bus/pci/devices" / addr
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(tmp_path / real)
            if group:
                put(f"sys/kernel/iommu_groups/{group}/devices/{addr}", "")
                put(f"sys/kernel/iommu_groups/{group}/reserved_regions", regions or "0xfee00000 0xfeefffff msi")
    return make


def ids(rs):
    return [r["id"] for r in rs]


GPU, SND = "0000:03:00.0", "0000:03:00.1"


def x670e(shared=False, card="1002:73bf"):
    return [("0000:00:00.0", "1022:14d8", 0x0600, "0"), ("0000:00:01.1", "1022:14db", 0x0604, "1"),
            (GPU, card, 0x0300, "12", "0000:00:01.1"), (SND, "1002:ab28", 0x0403, "12", "0000:00:01.1"),
            ("0000:04:00.0", "144d:a80a", 0x0108, "12" if shared else "13", "0000:00:01.1")]


def test_every_record_is_complete():
    seen = set()
    for part in ("boards", "cards", "guests"):
        for p in DATA[part]["problems"]:
            assert p["id"] not in seen, p["id"]
            seen.add(p["id"])
            assert p["try"] and p["sources"] and p["sure"] in boards.SURE_TEXT
            assert all(DATA["sources"][s]["url"].startswith("https://") for s in p["sources"])
            for log in p.get("log", []):
                re.compile(log)
    fams = {f["id"] for f in DATA["cards"]["families"]}
    assert all(set(p.get("where", [])) <= fams for p in DATA["cards"]["problems"])


@pytest.mark.parametrize("ids_, want", [("10de:2584", "rtx30"), ("10de:2507", "rtx30"), ("1002:73bf", "navi21"), ("10de:2b85", "rtx50"),
                                        ("1002:731f", "navi1"), ("10de:21c4", "gtx16"), ("10de:1b80", "pascal"), ("1002:164e", None)])
def test_card_families(ids_, want):
    v, d = ids_.split(":")
    assert (C.family(dict(vendor=v, device=d), DATA) or {}).get("id") == want


def test_separate_card_has_no_group_warning(pc):
    pc("ASUSTeK COMPUTER INC.", "ROG STRIX X670E-E GAMING WIFI", x670e())
    got = ids(C.advise([GPU, SND], "windows11"))
    assert "group-shared" not in got and "rx6800-good" in got and "win-tpm" in got


def test_shared_group_is_found_and_compared(pc):
    pc("ASUSTeK COMPUTER INC.", "ROG STRIX X670E-E GAMING WIFI", x670e(shared=True))
    r = C.advise([GPU, SND])[0]
    assert r["id"] == "group-shared" and r["fit"] == "found here" and "NVMe SSD" in r["why"] and "12 had a group" in r["why"]


def test_unknown_board_still_gets_help(pc):
    pc("Nobody Ltd", "ZX-1", x670e(shared=True, card="10de:2584"))
    got = ids(C.advise([GPU]))
    assert got[0] == "group-shared" and "nv-ok" in got


def test_bios_version_history(pc):
    pc("Gigabyte Technology Co., Ltd.", "X570 GAMING X", x670e(shared=True), bios=("F11", "12/06/2019"))
    assert "bios-groups" in ids(C.advise([GPU]))


def test_bios_month_for_a_board_without_record(pc):
    pc("Gigabyte Technology Co., Ltd.", "B450 UNHEARD OF", x670e(shared=True), bios=("F50", "11/27/2019"))
    r = next(r for r in C.advise([GPU]) if r["id"] == "bios-months")
    assert r["fit"] == "similar boards"

def test_good_groups_hide_bios_history(pc):
    pc("Gigabyte Technology Co., Ltd.", "X570 GAMING X", x670e(), bios=("F11", "12/06/2019"))
    assert not {"bios-groups", "bios-months"} & set(ids(C.advise([GPU])))


def test_check(pc):
    pc("ASUSTeK COMPUTER INC.", "X", x670e())
    assert [r["level"] for r in C.check([GPU], "windows11")] == ["ok", "ok"]
    assert [r["level"] for r in C.check([GPU], "macos15")] == ["warn", "ok"]
    assert C.check([GPU], "debian") == []


def test_check_fails_only_with_a_source(pc):
    pc("ASUSTeK COMPUTER INC.", "X", x670e(card="10de:2584"), regions="0x0 0xffff direct")
    got = C.check([GPU], "macos15")
    assert [r["level"] for r in got] == ["warn", "fail", "fail"] and all(r["sources"] for r in got)


def test_questions(pc):
    pc("ASUSTeK COMPUTER INC.", "ROG STRIX X670E-E GAMING WIFI", x670e())
    f = C.facts_for("Will my card reset when I start the VM twice?", [GPU], "windows11")
    assert not f["nothing"] and len(f["text"]) < 6000 and "resets well" in f["text"]
    assert f["records"][0]["fit"] in ("this card", "this board", "found here")
    assert C.facts_for("What do you know about my motherboard?", [GPU])["records"]
    f = C.facts_for("Is the B450M DS3H good?", [GPU])
    assert "B450M DS3H" in f["records"][0]["title"]


def test_a_card_named_in_the_question_comes_first(pc):
    pc("Nobody Ltd", "ZX-1", x670e())
    assert "NVIDIA" in C.facts_for("Will the 3050 work?", [GPU])["records"][0]["title"]
    assert "twice" in C.facts_for("Will an RX 7800 restart?", [GPU])["records"][0]["title"]


def test_a_bios_warning_is_known_before_it_happens(pc):
    pc("ASUSTeK COMPUTER INC.", "ROG STRIX X670E-E GAMING WIFI", x670e())
    f = C.facts_for("Which BIOS update should I avoid?", [GPU])
    assert "blocks passthrough of any card (not seen on this computer now)" in f["text"]


def test_says_when_nothing_is_on_record(pc):
    pc("Nobody Ltd", "ZX-1", x670e())
    f = C.facts_for("What is the best pizza topping?", [GPU])
    assert f == dict(text="", records=[], nothing=True)


@pytest.mark.parametrize("line, want", [
    ("qemu: vfio 0000:03:00.0: group 12 is not viable", "group-not-viable"),
    ("vfio-pci 0000:03:00.0: Firmware has requested this device have a 1:1 IOMMU mapping, rejecting configuring", "one-to-one"),
    ("vfio-pci 0000:03:00.0: BAR 1: can't reserve [mem 0x4020000000-0x402fffffff 64bit pref]", "bar-reserve"),
    ("vfio: Unable to power on device, stuck in D3", "stuck-d3"),
    ("vfio-pci 0000:03:00.0: not ready 65535ms after FLR; giving up", "stuck-d3"),
    ("AMD-Vi: Unknown option - 'on'", "iommu-on"),
    ("internal error: Unable to reset PCI device 0000:03:00.0: no FLR, PM reset or bus reset available", "no-reset")])
def test_logs(pc, line, want):
    pc("Nobody Ltd", "ZX-1", x670e())
    got = C.match_log("all fine\n" + line + "\nmore", [GPU])
    assert want in ids(got) and all(r["line"] == line for r in got)


def test_quiet_log(pc):
    pc("Nobody Ltd", "ZX-1", x670e())
    assert C.match_log("vfio-pci 0000:03:00.0: resetting\nvfio-pci 0000:03:00.0: reset done", [GPU]) == []


def test_empty_computer(pc):
    pc("", "", [])
    assert C.check([], "windows11") and isinstance(C.advise(), list)


def test_measured_data_is_sound():
    for key, b in DATA["seen"]["boards"].items():
        assert "|" in key and b["n"] > 0 and all(0 <= a <= n and k in C.NAMES for k, _, _, a, n in b["ports"])
    assert os.path.getsize(os.path.join(C.FOLDER, "seen.json")) < 600000 and json.dumps(DATA["seen"]["am4_months"])


PROBLEMS = json.load(open(os.path.join(C.FOLDER, "problems.json"), encoding="utf-8"))["problems"]


@pytest.mark.parametrize("p", PROBLEMS, ids=lambda p: p["id"])
def test_log_patterns(p):
    m = re.search(p["pattern"], p["sample"], re.I)
    assert m and p["fixes"] and p["sources"] and set(p["log"]) <= {"kernel", "qemu", "libvirt", "guest"}
    if "0000:03:00.0" in p["sample"]:
        assert m["addr"] == "0000:03:00.0"
