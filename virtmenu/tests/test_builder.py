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
from types import SimpleNamespace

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


def test_an_interrupted_installation_is_repaired_first(tmp_path):
    """Ubuntu's package system refuses everything after an interruption, so its repair has to come before the first installation."""
    script = builder.setup_script(dict(spec(), desktop="ubuntu"))
    assert -1 < script.index("--configure -a") < script.index("--fix-broken install") < script.index("$apt install")
    assert "@FAILED@" not in script and "@DONE@" not in script and "@STATUS@" not in script
    assert subprocess.run(["bash", "-n"], input=script, text=True).returncode == 0


def test_another_try_gets_the_setup_of_this_version(monkeypatch):
    wrote, ran = [], []
    monkeypatch.setattr(builder.guest, "Agent", lambda _d: SimpleNamespace(write=lambda data, path: wrote.append((path, data)), run=lambda *a, **_k: ran.append(a) or (0, "")))
    b = SimpleNamespace(spec=dict(spec(), desktop="ubuntu"))
    builder.Build._renew(b, None)
    path = "/usr/local/sbin/virtmenu-setup"
    assert wrote == [(path + ".new", builder.setup_script(b.spec).encode())]        # never into the one that may run
    assert ran[0][-1] == path and ran[0][2].endswith("&& sync")                     # a reset follows at once

    def no(*_a):
        raise builder.libvirt.libvirtError("no agent")
    monkeypatch.setattr(builder.guest, "Agent", lambda _d: SimpleNamespace(write=no))
    builder.Build._renew(b, None)               # it goes on with its own


@pytest.mark.parametrize("state, ends", [("installed", False), ("half-configured", True), ("", True)])
def test_without_its_desktop_it_is_never_done(state, ends):
    """The line of the setup itself, with a stand-in for dpkg-query."""
    line = next(x for x in builder.SETUP.splitlines() if "dpkg-query" in x)
    got = subprocess.run(["bash", "-c", f'dpkg-query() {{ echo -n "{state}"; }}; stop() {{ echo "stopped: $1"; exit 1; }}; desktop=ubuntu-desktop\n{line}\necho went on'.replace("\\n", "\n")],
                         capture_output=True, text=True).stdout
    assert ("stopped" in got) == ends and ("went on" in got) != ends


def install(monkeypatch, states, **more):
    """do_install() of a VM that says these states one after the other, and then is off. Returns what was done to it."""
    did, left = [], list(states)
    dom = SimpleNamespace(isActive=lambda: bool(left) and "begin" in did, create=None, reset=lambda _n: did.append("reset"), shutdown=lambda: None)
    s = dict(spec(), desktop="ubuntu", done=["image", "disk", "vm"], **more)
    host = SimpleNamespace(dom=lambda _u: dom, begin=lambda *_a: did.append("begin"))
    monkeypatch.setattr(builder.time, "sleep", lambda _s: None)
    b = builder.Build(s, host)
    b._status, b._renew = lambda _d: left.pop(0), lambda _d: did.append("renew")
    try:
        b.do_install()
    except builder.BuildError as e:
        did.append(str(e))
    return did


def test_an_old_setup_gets_one_more_try_by_itself(monkeypatch):
    bad = builder.FAILED + "The desktop could not be installed."
    assert install(monkeypatch, [bad, "Installing", builder.DONE], installing=True) == ["begin", "renew", "reset"]
    did = install(monkeypatch, [bad, bad, "x"], installing=True)
    assert did[:3] == ["begin", "renew", "reset"] and "could not be installed" in did[3]
    did = install(monkeypatch, [bad, "x"])      # a new one has this version's setup already
    assert did[0] == "begin" and "could not be installed" in did[1] and len(did) == 2


def test_which_vm_is_half_installed():
    s = dict(spec(), desktop="ubuntu", done=["image", "disk", "vm"])
    assert not builder.half_installed(s)        # it never ran
    s["installing"] = True
    assert builder.half_installed(s) and builder.without_desktop(s) and not builder.without_desktop(dict(s, desktop="server")) and not builder.without_desktop(dict(s, system="windows11"))
    s["done"].append("install")
    assert not builder.half_installed(s) and not builder.without_desktop(s)


def card_script(tmp_path, **how):
    """The service for NVIDIA's driver, with stand-ins for Ubuntu's programs. Returns (what it ran, what it says)."""
    text = builder.setup_script(dict(spec(), desktop="ubuntu", card="0000:02:00.0"))
    text = text[text.index("virtmenu-card-driver <<'CARD'\n"):].split("\n", 1)[1].split("\nCARD\n")[0].replace("/var/", f"{tmp_path}/var/")
    (tmp_path / "var/lib").mkdir(parents=True)
    (tmp_path / "var/log").mkdir()
    how = dict(card="0300: 10de:1b80", module="yes", audit="", drivers="0", **{}) | how
    fakes = f"""
note() {{ echo "$*" >> {tmp_path}/ran; }}
lspci() {{ echo '01:00.0 {how['card']}'; }}
sleep() {{ :; }}; sync() {{ :; }}
dpkg() {{ case "$*" in *--audit*) echo -n "{how['audit']}";; *) note dpkg "$@";; esac; }}
apt-get() {{ note apt-get fix; }}; systemctl() {{ note systemctl "$1"; }}
modinfo() {{ [ "{how['module']}" = yes ] || [ -e {tmp_path}/driver ]; }}
ubuntu-drivers() {{ note drivers; [ {how['drivers']} = 0 ] && touch {tmp_path}/driver; }}
"""
    subprocess.run(["bash", "-c", fakes + text], capture_output=True)
    read = lambda p: p.read_text().splitlines() if p.exists() else []       # noqa: E731
    return [x.split(" --")[0] for x in read(tmp_path / "ran")], " ".join(read(tmp_path / builder.STATUS[1:]))


def test_the_driver_is_mended_before_it_counts_as_there(tmp_path):
    """Cut off once, its module was there and the packages half done. Until 1.121.1 that counted as done."""
    assert card_script(tmp_path) == (["dpkg", "apt-get fix", "systemctl disable"], builder.DONE)


def test_a_new_driver_needs_a_restart(tmp_path):
    assert card_script(tmp_path, module="no") == (["dpkg", "apt-get fix", "drivers", "systemctl disable", "systemctl reboot"], builder.DONE)


@pytest.mark.parametrize("how", [dict(module="no", drivers="1"), dict(audit="half configured")])
def test_a_driver_that_fails_is_tried_again(tmp_path, how):
    ran, says = card_script(tmp_path, **how)
    assert says.startswith(builder.FAILED) and "systemctl disable" not in ran


def test_another_card_needs_none_of_it(tmp_path):
    assert card_script(tmp_path, card="0300: 1002:67df") == ([], "")


def test_while_it_may_install_the_driver_a_stop_asks(monkeypatch):
    s = dict(spec(), card="0000:02:00.0", done=["image", "disk", "vm", "install", "clean"])
    monkeypatch.setattr(builder, "unfinished", lambda: [s])
    assert not builder.gets_driver(s["uuid"])
    s["done"].append("card")
    assert builder.gets_driver(s["uuid"]) and not builder.gets_driver("other")
