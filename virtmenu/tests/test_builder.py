"""Building whole VMs: the discs with the answers, the steps, and the part that runs as root."""
import base64
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from virtmenu import builder, discs, drivers, gpu  # noqa: E402

U = "{urn:schemas-microsoft-com:unattend}"
PLAN = dict(uuid="4b1e8f66-bf4a-47a4-b8af-d04a6f7a26d8", vm="vm", mode="boot", devices=["0000:02:00.0"], usb=[], no_video=False, hide_kvm=False)


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "FOLDER", str(tmp_path / "builds"))
    helper = tmp_path / "helper"
    helper.write_bytes(b"x")
    monkeypatch.setattr(builder.guest, "helper_files", lambda system: {"virtmenu-helper": str(helper), builder.guest.WIN_EXE: str(helper)})
    monkeypatch.setattr(drivers, "installed", lambda: None)
    return tmp_path


def spec(system="ubuntu26.04", password="a <b>& 'c\" ü", **more):
    s = dict(name="my-vm", memory=4096, vcpus=2, size=40, format="qcow2")
    return dict(builder.new_spec(s, system, "someone", password, **{k: v for k, v in more.items() if k in ("card", "picture", "desktop")}),
                **{k: v for k, v in more.items() if k not in ("card", "picture", "desktop")})


def test_windows_answers():
    root = ET.fromstring(builder.answers_windows(spec("windows11", edition="6", product_key="")))
    assert root.findtext(f".//{U}ComputerName") == "my-vm" and root.findtext(f".//{U}MetaData/{U}Value") == "6"
    values = [base64.b64decode(v.text).decode("utf-16-le") for p in ("Password", "AdministratorPassword") for v in root.iterfind(f".//{U}{p}/{U}Value")]
    assert values and all(v.startswith("a <b>& 'c\" ü") for v in values)


@pytest.mark.parametrize("desktop", list(builder.DESKTOPS))
def test_ubuntu_seed(folder, desktop):
    s = spec(desktop=desktop, picture=True, card="0000:02:00.0")
    assert "password" not in s                  # only its hash is kept
    out = folder / "seed"
    out.mkdir()
    builder.seed_ubuntu(s, str(out))
    text = (out / "user-data").read_text()
    config = json.loads(text.split("\n", 1)[1])
    script = base64.b64decode(config["write_files"][0]["content"]).decode()
    assert text.startswith("#cloud-config\n") and "@DESKTOP@" not in script and "@HELPER@" not in script and "ü" not in text
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0
    assert subprocess.run(["sh", "-n", str(out / "install.sh")]).returncode == 0


@pytest.mark.skipif(not shutil.which("bsdtar") or not shutil.which("xorriso"), reason="needs bsdtar and xorriso")
def test_editions(folder):
    xml = ("<WIM><IMAGE INDEX='1'><NAME>H</NAME><DISPLAYNAME>Windows 11 Home</DISPLAYNAME></IMAGE>"
           "<IMAGE INDEX='6'><NAME>Windows 11 Pro</NAME><WINDOWS><EDITIONID>Professional</EDITIONID>"
           "<LANGUAGES><LANGUAGE>de-DE</LANGUAGE><DEFAULT>de-DE</DEFAULT></LANGUAGES></WINDOWS></IMAGE></WIM>").encode("utf-16")
    head = bytearray(208)
    head[:8] = b"MSWIM\0\0\0"
    struct.pack_into("<QQ", head, 72, len(xml) | 2 << 56, 208 + 9 << 20)
    (folder / "d/sources").mkdir(parents=True)
    (folder / "d/sources/install.wim").write_bytes(bytes(head) + bytes((208 + 9 << 20) - 208) + xml)
    (folder / "d/sources/product.ini").write_text("[cmi]\r\nProfessionalN=22222-22222-22222-22222-22222\r\nProfessional=AAAAA-11111-BBBBB-22222-CCCCC\r\n")
    iso = str(folder / "w.iso")
    subprocess.run(["xorriso", "-as", "mkisofs", "-quiet", "-J", "-r", "-o", iso, str(folder / "d")], check=True, capture_output=True)
    assert discs.windows_editions(iso) == [(1, "Windows 11 Home"), (6, "Windows 11 Pro")]
    assert discs.windows_images(iso)[1] == dict(n=6, name="Windows 11 Pro", id="Professional", language="de-DE", build=0, kind="")
    assert discs.setup_key(iso, "Professional") == "AAAAA-11111-BBBBB-22222-CCCCC" and discs.setup_key(iso, "Core") == ""
    other = folder / "other.iso"
    other.write_bytes(b"nothing")
    assert discs.windows_editions(str(other)) == []


def test_steps():
    def keys(**k):
        return [k for k, _t in builder.steps(spec(**k))]
    assert "card" not in keys() and "drivers" not in keys()
    boot = keys(card="0000:02:00.0", picture=True, plan=dict(PLAN), restart=True)
    assert boot.index("clean") < boot.index("card") < boot.index("restart") < boot.index("start") < boot.index("check")
    # The only graphics card: starting the VM closes this desktop, so that is left to the person.
    assert keys(card="0000:02:00.0", plan=dict(PLAN, mode="switch"), by_hand=True)[-1] == "card"
    assert keys(card="0000:02:00.0", plan=dict(PLAN, mode="switch"), by_hand=False)[-1] == "start"
    assert keys(card="0000:02:00.0", plan=dict(PLAN, mode="switch"))[-1] == "card"        # begun by an older version


def test_unfinished_builds_are_kept_privately():
    s = spec("windows11", edition="6")
    builder.save(s)
    file = next(os.path.join(builder.FOLDER, f) for f in os.listdir(builder.FOLDER))
    assert os.stat(file).st_mode & 0o77 == 0 and [x["uuid"] for x in builder.unfinished()] == [s["uuid"]]
    builder.forget(s)
    assert builder.unfinished() == []


class Conn:
    def lookupByUUIDString(self, _u):
        return None


def serve(monkeypatch, capsys, order, *asks):
    done = []
    monkeypatch.setattr(gpu, "apply", lambda plan, conn, edits: done.append((plan, edits)) or True)
    monkeypatch.setattr(gpu, "remember_helper", lambda *a, **k: None)
    monkeypatch.setattr(builder.guest, "likely_system", lambda d: "linux")
    builder.serve(io.StringIO("\n".join([json.dumps(order), *asks]) + "\n"), Conn)
    return done, capsys.readouterr().out.split("\n")[:-1]


def test_root_does_only_what_was_approved(monkeypatch, capsys):
    done, said = serve(monkeypatch, capsys, dict(plan=PLAN, edits={}), "drivers", "sh", "apply")
    assert len(done) == 1 and done[0][0]["devices"] == PLAN["devices"]
    assert said[0] == "HELLO" and said[1].startswith("ERROR") and said[2].startswith("ERROR") and said[3:] == ["REBOOT", "OK"]
    done, said = serve(monkeypatch, capsys, dict(plan=None, edits={}), "apply", "drivers")
    assert not done and said[1].startswith("ERROR") and said[2].startswith("ERROR")
    with pytest.raises(gpu.GpuError):
        serve(monkeypatch, capsys, dict(plan=PLAN, edits={"xml": {"was": "", "text": "<domain/>"}}), "apply")


class Disc:
    """A VM that shows "Press any key" at its given start."""
    def __init__(self, works_at):
        self.starts, self.at, self.keys, self.off = 1, works_at, 0, False

    def XMLDesc(self, _f):
        return "<domain><devices><disk device='disk'><target dev='sda' bus='sata'/></disk><disk device='cdrom'><target dev='sdb' bus='sata'/></disk></devices></domain>"

    def blockStats(self, dev):
        return 0, (50 << 20 if dev == "sdb" and self.keys and self.starts == self.at else 2 << 20), 0, 0, 0

    def sendKey(self, *_a):
        self.keys += 1

    def reset(self, _f):
        self.starts, self.keys = self.starts + 1, 0

    def destroy(self):
        self.off = True

    def isActive(self):
        return not self.off


def test_the_windows_disc_is_started_again_when_the_moment_was_missed(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(builder.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    monkeypatch.setattr(builder.time, "monotonic", lambda: now[0])
    b = builder.Build.__new__(builder.Build)
    b.spec, b.stop, b.say = spec("windows11", edition="6"), False, lambda t: None
    d = Disc(2)
    b._start_disc(d)
    assert d.starts == 2 and not d.off
    d = Disc(9)
    with pytest.raises(builder.BuildError, match="did not start from the Windows disc"):
        b._start_disc(d)
    assert d.off and b.spec["installing"] is False
    builder.forget(b.spec)


def test_windows_gets_the_time_zone_and_the_language_of_its_disc():
    s = spec("windows11", edition="6", disc_language="de-DE")
    s["habits"] = dict(s["habits"], zone="America/Chicago")
    text = builder.answers_windows(s)
    ET.fromstring(text)
    assert "<TimeZone>Central Standard Time</TimeZone>" in text and text.count("<UILanguage>de-DE</UILanguage>") == 3
    s["habits"]["zone"] = "Antarctica/Troll"
    assert "TimeZone" not in builder.answers_windows(s)
