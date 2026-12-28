import os
import shutil
import struct
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from virtmenu import assistant, discs  # noqa: E402

FACTS = dict(memory=32, threads=16, disk=400, names=["vm", "games"], isos=["/x/Win11_25H2.iso", "/x/ubuntu-26.04-desktop-amd64.iso"],
             networks=["bridge=br0"], cards=[dict(addr="0000:01:00.0", name="Card A", host=False), dict(addr="0000:03:00.0", name="Card B", host=True)])


def answer(**vm):
    base = dict(name="games", system="windows11", memory_gib=16, processors=8, disk_gib=200, graphics_card="card1", internet=True)
    return dict(only_question=False, vm={**base, **vm}, reply="")


def test_windows_11_gets_what_it_needs():
    s, notes = assistant.plan(answer(memory_gib=2, processors=1, disk_gib=20), FACTS, ["win11", "win10"])
    assert (s["memory"], s["vcpus"], s["size"]) == (4096, 2, 64)
    assert s["firmware"] == "secure" and s["tpm"] and s["os"] == "win11" and s["source"] == ""
    assert s["name"] == "games-2" and s["card"] == "0000:01:00.0" and s["network"] == "bridge=br0"
    assert sum("raised" in n for n in notes) == 3


def test_never_more_than_the_computer_has():
    s, notes = assistant.plan(answer(memory_gib=512, processors=128), FACTS)
    assert s["memory"] == 28 * 1024 and s["vcpus"] == 16
    assert sum("lowered" in n for n in notes) == 2


def test_nonsense_from_the_model_is_harmless():
    s, _ = assistant.plan(answer(name="../../x y;rm", system="amiga", graphics_card="card9", internet=False), FACTS)
    assert s["name"] == "x-y-rm" and s["card"] == "" and s["network"] == "none" and s["source"] == ""


def test_newest_known_name_of_a_system():
    known = ["debian9", "debian12", "debian13", "debiantesting", "ubuntu24.04"]
    assert assistant.plan(answer(system="debian"), FACTS, known)[0]["os"] == "debian13"
    assert assistant.plan(answer(system="ubuntu26.04"), FACTS, known)[0]["os"] == ""


def test_a_chosen_disc_decides_the_system():
    s, notes = assistant.plan(answer(system="mint", disk_gib=30), FACTS, ["win11"], ("/d/a.iso", "windows11", "Windows 11"))
    assert (s["system"], s["source"], s["os"], s["size"], s["tpm"]) == ("windows11", "/d/a.iso", "win11", 64, True)
    assert "holds Windows 11" in notes[0]


def test_only_a_file_that_is_named_is_used():
    isos = ["/d/winux-11.24-amd64.iso", "/d/Windows11_Client_x64_en-us_26300_9457.iso"]
    assert discs.named_in("a win 11 vm from windows11_client_x64_en-us_26300_9457.iso please", isos) == [(isos[1], "windows11_client_x64_en-us_26300_9457.iso")]
    assert discs.named_in("a win 11 vm", isos) == [] and discs.named_in("use nothere.iso", isos) == [("", "nothere.iso")]


@pytest.mark.skipif(not shutil.which("7z") or not shutil.which("genisoimage"), reason="needs 7z and genisoimage")
def test_systems_are_read_from_the_disc(tmp_path):
    def disc(name, files, *args):
        d = tmp_path / name
        for f, data in files.items():
            (d / f).parent.mkdir(parents=True, exist_ok=True)
            (d / f).write_bytes(data)
        subprocess.run(["genisoimage", "-quiet", "-o", f"{d}.iso", *args, str(d)], check=True, capture_output=True)
        return discs.identify(f"{d}.iso")
    xml = "<WIM><IMAGE INDEX='1'><NAME>Windows 11 Home</NAME></IMAGE></WIM>".encode("utf-16")
    head = bytearray(208)
    head[:8] = b"MSWIM\0\0\0"
    struct.pack_into("<QQ", head, 72, len(xml), 208)
    win = {"sources/install.wim": bytes(head) + xml, "sources/boot.wim": b"x"}
    # Microsoft's discs show their files only to those who read UDF
    assert disc("winux-11", win, "-udf", "-allow-limited-size", "-hide", "sources", "-V", "CCCOMA") == ("windows11", "Windows 11")
    assert disc("Windows11", {".disk/info": b'Winux 11.24 "Noble" - Release amd64 (20260101)'}, "-J", "-r", "-V", "WINUX") == ("other", "Winux 11.24")
    assert disc("u", {".disk/info": b'Ubuntu-Studio 26.04 LTS "Resolute Raccoon" - Release amd64 (20260423)'}, "-J", "-r") == ("ubuntu26.04", "Ubuntu-Studio 26.04 LTS")
    (tmp_path / "text.iso").write_text("no")
    assert discs.identify(str(tmp_path / "text.iso"))[0] == ""


def test_all_cards():
    assert assistant.plan(answer(graphics_card="all"), FACTS)[0]["cards"] == ["0000:01:00.0", "0000:03:00.0"]


@pytest.mark.parametrize("text, board", [
    ("which bios settings do I need for passthrough?", True), ("why are my pcie slots in one group", True), ("does my motherboard have ACS", True),
    ("known problems of this motherboard", True), ("what does bios 4003 change?", True), ("can I pass the built-in graphics to a vm?", True),
    ("a windows 11 vm for games with gpu passthrough", False), ("create an ubuntu vm and pass through my nvidia card", False),
    ("give it more memory", False), ("can you make a windows 11 vm with pcie passthrough?", False), ("how much memory is good for windows 11?", False)])
def test_board_questions_are_told_apart(text, board):
    assert assistant.about_board(text) is board


def test_only_records_that_exist_count(monkeypatch):
    e, text = assistant.Engine(), "[1] A. b.\n[2] C. d."
    said = {}
    monkeypatch.setattr(e, "_ask", lambda size, m, shape: said.update(m=m, shape=shape) or dict(records=[2, 2, 9], answer=" yes "))
    assert e.ask_board("normal", "q", text, "Board") == ("yes", [2])
    assert said["shape"]["properties"]["records"]["items"]["enum"] == [1, 2] and text in said["m"][0]["content"]
    monkeypatch.setattr(e, "_ask", lambda *a: dict(records=[], answer="I think it is fine."))
    assert e.ask_board("normal", "q", text) == ("", [])          # an answer without a record is not shown


def image(name="", build=0, kind="", key=""):
    return dict(n=1, name=name, id=key, language="", build=build, kind=kind)


def test_the_windows_version_is_read_in_several_ways():
    v = discs.windows_version
    pe = [image("Microsoft Windows PE (amd64)", 26300, "WindowsPE")]
    file = "Windows11_Client_x64_en-us_26300_9457.iso CCCOMA_X64FRE_EN-US_DV9"
    assert v([image("Windows 11 Home", 26300)], pe) == ("windows11", "Windows 11")
    assert v([image("Core", 26300, "Client")], pe)[0] == "windows11"            # names that say nothing, but a build number
    assert v([image("Windows"), image("Windows 11 Pro")], [])[0] == "windows11"  # any of the names
    assert v([image("Windows 10 Pro", 19045)], [])[0] == "windows10" and v([image("Pro", 19045)], [])[0] == "windows10"
    assert v([image("Windows 7 HOMEBASIC", 7601)], [])[0] == "other"
    assert v([image("Windows Server 2025 SERVERSTANDARD", 26100, "Server")], pe) == ("other", "Windows Server 2025")
    assert v([image("SERVERSTANDARD", 26100, "Server")], pe)[0] == "other"
    assert v([], pe, file) == ("windows11", "Windows 11") and v([], [], file)[0] == "windows11"
    assert v([], pe, "disc.iso") == ("windows", "Windows")                      # could be a server, so it is not claimed
    assert v([], [image("Windows Setup", 19041)], file)[0] == "windows"         # the file's name does not fit what is on it


def wim(*images):
    xml = ("<WIM>" + "".join(f"<IMAGE INDEX='{i}'><NAME>{n}</NAME><WINDOWS><INSTALLATIONTYPE>{k}</INSTALLATIONTYPE><VERSION><BUILD>{b}</BUILD></VERSION></WINDOWS></IMAGE>"
                             for i, (n, k, b) in enumerate(images, 1)) + "</WIM>").encode("utf-16")
    head = bytearray(208)
    head[:8] = b"MSWIM\0\0\0"
    struct.pack_into("<QQ", head, 72, len(xml), 5000)
    return bytes(head) + b"MSWIM\0\0\0" * 599 + xml


@pytest.mark.skipif(not shutil.which("7z") or not shutil.which("genisoimage"), reason="needs 7z and genisoimage")
def test_editions_are_found_with_and_without_7z(tmp_path, monkeypatch):
    d = tmp_path / "d/x64/sources"
    d.mkdir(parents=True)
    (d / "boot.wim").write_bytes(wim(("Microsoft Windows PE (amd64)", "WindowsPE", 26300), ("Microsoft Windows Setup (amd64)", "WindowsPE", 26300)))
    (d / "install.wim").write_bytes(wim(("Home", "Client", 26300), ("Pro", "Client", 26300)))
    iso = str(tmp_path / "a.iso")
    subprocess.run(["genisoimage", "-quiet", "-udf", "-allow-limited-size", "-o", iso, str(tmp_path / "d")], check=True, capture_output=True)
    assert discs.identify(iso) == ("windows11", "Windows 11") and discs.windows_editions(iso) == [(1, "Home"), (2, "Pro")]
    todo, setup = discs._images_through_7z(iso, discs._listing(iso))
    assert [i["name"] for i in todo] == ["Home", "Pro"] and len(setup) == 2


def test_a_description_with_a_mistake_is_still_read():
    text = ("\ufeff<?xml version='1.0'?><WIM><IMAGE INDEX=\"1\"><NAME>A & B</NAME><WINDOWS><EDITIONID>Core</EDITIONID><VERSION><BUILD>26300</BUILD></VERSION></WINDOWS></IMAGE>"
            "<IMAGE INDEX=\"2\"><DISPLAYNAME>Windows 11 Pro</DISPLAYNAME></IMAGE></WIM>\0\0")
    out = discs._images_of(text.encode("utf-16-le"))
    assert [(i["n"], i["name"], i["id"], i["build"]) for i in out] == [(1, "A & B", "Core", 26300), (2, "Windows 11 Pro", "", 0)]
    assert discs._images_of(b"\0\1" * 40) == []


def test_a_disc_whose_list_of_editions_is_empty_is_called_damaged(tmp_path):
    good, bad = wim(("Windows 11 Pro", "Client", 26300)), bytearray(wim(("Windows 11 Pro", "Client", 26300)))
    begin = bad.index("<WIM".encode("utf-16-le"))
    bad[begin - 2:] = bytes(len(bad) - begin + 2)
    a, b = tmp_path / "good.iso", tmp_path / "bad.iso"
    a.write_bytes(bytes(4096) + good)
    b.write_bytes(bytes(4096) + bytes(bad))
    assert discs.windows_images(str(a)) and not discs.damaged(str(a))
    assert discs.windows_images(str(b)) == [] and discs.damaged(str(b))


def test_a_windows_11_disc_that_is_not_recognized_still_gets_secure_boot(tmp_path, monkeypatch):
    """A VM for such a disc once got a TPM without Secure Boot, and Setup refused it. A disc that is surely something else gets neither."""
    monkeypatch.setattr(discs, "osinfo", lambda p: "win11" if "marked" in p else "")
    monkeypatch.setattr(discs, "label_of", lambda _p: "")
    monkeypatch.setattr(discs, "_listing", lambda p: [] if "unreadable" in p else ["README.TXT"])
    for name, maybe in (("Windows11_Client.iso", True), ("win-11.iso", True), ("marked.iso", True), ("unreadable.iso", True), ("syllable.iso", False), ("win110.iso", False)):
        assert discs.maybe_windows11(f"/d/{name}") == maybe, name
