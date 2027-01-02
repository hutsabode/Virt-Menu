"""The backup of all settings: what goes in, what comes back, and that a made-up or damaged one can do no harm."""
import base64
import io
import json
import os
import tarfile
from types import SimpleNamespace

import pytest
from test_gpu import UUID, Conn, intel, k, nvidia, plan  # noqa: F401

libvirt = pytest.importorskip("libvirt")
from virtmenu import gpu, keep_secret, reach, settings_backup as sb, settings_root  # noqa: E402

BOX = f"<domain type='test'><name>box</name><uuid>{UUID}</uuid><memory>1024</memory><os><type>hvm</type></os></domain>"
PASSWORDS = [{"vm": "u", "label": "virtual-virtman: Remote Desktop of box", "password": "pä"}]


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A home folder and a system of its own, with libvirt's own simulated computer in place of the real one."""
    for name, sub in (("HOME", ""), ("XDG_CONFIG_HOME", ".config"), ("XDG_STATE_HOME", ".local/state"), ("XDG_DATA_HOME", ".local/share")):
        monkeypatch.setenv(name, str(tmp_path / "home" / sub))
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path / "root"))
    monkeypatch.setattr(sb.core, "DELETED", str(tmp_path / "deleted"))
    stored = list(PASSWORDS)
    monkeypatch.setattr(keep_secret, "every", lambda: list(stored))
    monkeypatch.setattr(keep_secret, "put_back", stored.extend)
    put(tmp_path / "home/.config/virtmenu/config.json", '{"text_size": 4}')
    put(tmp_path / "home/.config/allshot/settings.json", "{}")
    put(tmp_path / "home/.ssh/id_ed25519", "the person's own key")
    put(tmp_path / "home/.ssh/virtmenu_ed25519", "secret")
    put(tmp_path / "home/.local/share/virtmenu/ai/model", "large")
    put(tmp_path / "root/etc/virtmenu/drivers.json", '{"a": 1}')
    conn = libvirt.open("test:///default")
    monkeypatch.setattr(sb, "connections", lambda: {"system": libvirt.open("test:///default")})
    return tmp_path, conn, stored


def put(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def root_part():
    return base64.b64encode(settings_root.collect()).decode()


def made(home, password="", **how):
    path = str(home[0] / "x.backup")
    sb.make(path, password, root_part(), **how)
    return path


def test_the_backup_is_only_for_its_owner_and_has_what_it_should(home):
    path = made(home)
    assert os.stat(path).st_mode & 0o777 == 0o600
    b = sb.Backup(path)
    names = {n for g in sb.GROUPS for n in b.group(g)}
    assert {"config/virtmenu/config.json", "config/allshot/settings.json", "ssh/virtmenu_ed25519"} <= names
    assert not any("id_ed25519" in n or "/ai/" in n for n in names)         # the person's own key is not virtual-virtman's, and the AI can be downloaded again
    assert b.logins == PASSWORDS and b.kept.json("/etc/virtmenu/drivers.json", {}) == {"a": 1}
    assert not [f for f in os.listdir(home[0]) if "unfinished" in f]


def test_with_a_password(home):
    path = made(home, "gehëim")
    with open(path, "rb") as f:
        text = f.read()
    assert sb.is_locked(path) and b"text_size" not in text
    assert sb.Backup(path, "gehëim").about["version"] == 1
    with pytest.raises(sb.HostError, match="wrong"):
        sb.Backup(path, "other")


def everything(locked):
    source, out = sb.Unlocked(io.BytesIO(locked), "p"), b""
    while piece := source.read(50):
        out += piece
    return out


def test_large_things_stay_out_unless_somebody_wants_them(home, monkeypatch):
    disc = home[0] / "home/.local/share/virtmenu/dosbox/m/disc.iso"
    put(disc, "d" * 5000)
    put(home[0] / "home/.config/virtmenu/lost.img", "l" * 9000)
    monkeypatch.setattr(sb, "LARGE", 8000)
    b = sb.Backup(made(home))
    assert not b.group("dosbox") and "config/virtmenu/lost.img" not in b.group("settings") and "config/virtmenu/config.json" in b.group("settings")
    assert any("DOSBox machines were left out" in n for n in sb.not_coming(b))
    assert sb.dosbox_size() == 5000
    said = []
    b = sb.Backup(made(home, "p", dosbox=True, tell=said.append), "p")
    assert list(b.group("dosbox")) == ["data/virtmenu/dosbox/m/disc.iso"] and not any("left out" in n for n in sb.not_coming(b))
    assert any(t.startswith("Copying") and "disc.iso" in t for t in said) and any(t.startswith("Checking") for t in said) and "keyring" in " ".join(said)
    os.unlink(disc)
    sb.bring(b, ["dosbox"], {})
    assert disc.read_text() == "d" * 5000


def test_a_backup_that_is_damaged_on_its_way_to_the_drive_is_not_kept(home, monkeypatch):
    real = sb.check

    def damaged(path, *how):
        with open(path, "r+b") as f:
            f.seek(-6, 2)
            f.write(b"\xff\0")
        real(path, *how)
    monkeypatch.setattr(sb, "check", damaged)
    for password in ("", "p"):
        with pytest.raises(sb.HostError):
            made(home, password)
    assert not [n for n in os.listdir(home[0]) if "x.backup" in n]


def test_a_locked_file_that_was_changed_or_cut_off_is_refused(home, monkeypatch):
    monkeypatch.setattr(sb, "PIECE", 64)
    source, locked = io.BytesIO(b"x" * 200), io.BytesIO()
    out = sb.Locked(locked, "p")
    for size in (10, 54, 100, 36):              # the pieces do not depend on how it is written
        out.write(source.read(size))
    out.close()
    whole, start = locked.getvalue()[len(sb.MAGIC):], 16
    piece = 4 + 64 + 16
    assert everything(whole) == b"x" * 200
    swapped = whole[:start] + whole[start + piece:start + 2 * piece] + whole[start:start + piece] + whole[start + 2 * piece:]
    for bad in (whole[:start + piece], whole[:-1], whole[:start + 2 * piece], swapped, whole + b"\0"):
        with pytest.raises(sb.HostError):
            everything(bad)


@pytest.mark.parametrize("text", [b"", b"hello", sb.MAGIC, sb.MAGIC + b"x" * 10])
def test_another_file_is_no_backup(tmp_path, text):
    (tmp_path / "f").write_bytes(text)
    with pytest.raises(sb.HostError):
        sb.Backup(str(tmp_path / "f"), "p")


def states(b, conn):
    return {i.key: i.state for i in sb.look(b, {"system": conn})}


def test_there_and_back(home):
    top, conn, stored = home
    vm = next(iter(sb.definitions(conn)["vms"]))
    b = sb.Backup(made(home))
    assert set(states(b, conn).values()) == {"same"}
    config = top / "home/.config/virtmenu/config.json"
    config.write_text('{"text_size": 1}')
    (config.parent / "new.json").write_text("mine")
    (top / "home/.ssh/virtmenu_ed25519").unlink()
    stored.clear()
    dom = conn.lookupByUUIDString(vm)
    dom.destroy()
    dom.undefine()
    now = states(b, conn)
    assert (now["settings"], now["ssh"], now["logins"], now[f"vms|system|{vm}"]) == ("differs", "missing", "missing", "missing")
    done, notes = sb.bring(b, ["settings", "ssh", "logins", f"vms|system|{vm}"], {"system": conn})
    assert len(done) == 4
    assert json.loads(config.read_text()) == {"text_size": 4} and stored == PASSWORDS
    assert (config.parent / "new.json").read_text() == "mine"               # only here, so it stays
    assert os.stat(top / "home/.ssh/virtmenu_ed25519").st_mode & 0o777 == 0o600
    assert conn.lookupByUUIDString(vm)
    aside = next(n for n in notes if "replaced" in n).split(" are in ")[1].rstrip(".")
    with open(os.path.join(aside, "config/virtmenu/config.json")) as f:
        assert json.load(f) == {"text_size": 1}
    assert set(states(b, conn).values()) == {"same"}


def test_leftovers_do_not_hide_that_the_settings_are_gone(home):
    """The settings were deleted, but another file of the same group is still here and as in the backup: the settings are missing, and nothing differs."""
    top, conn, _stored = home
    left = os.path.join(sb.real("state/virtmenu/deleted"), "old.xml")
    os.makedirs(os.path.dirname(left), exist_ok=True)
    with open(left, "w") as f:
        f.write("<domain/>")
    b = sb.Backup(made(home))
    config = top / "home/.config/virtmenu/config.json"
    was = config.read_text()
    config.unlink()
    item = next(i for i in sb.look(b, {"system": conn}) if i.key == "settings")
    assert item.state == "missing" and "config.json" in item.there and "old.xml" not in item.there
    sb.bring(b, ["settings"], {"system": conn})
    assert config.read_text() == was


def test_a_network_with_other_settings_keeps_its_uuid(home):
    _top, conn, _stored = home
    b = sb.Backup(made(home))
    net = conn.listAllNetworks()[0]
    uuid = net.UUIDString()
    net.destroy()
    conn.networkDefineXML(net.XMLDesc(0).replace("192.168.122.", "192.168.99."))
    key = f"networks|system|{net.name()}"
    item = next(i for i in sb.look(b, {"system": conn}) if i.key == key)
    assert item.state == "differs" and "-" in sb.difference(item) and "192.168.99.1" in sb.difference(item)
    sb.bring(b, [key], {"system": conn})
    assert states(b, conn)[key] == "same" and conn.networkLookupByName(net.name()).UUIDString() == uuid


def test_a_running_vm_is_not_touched(home):
    _top, conn, _stored = home
    b = sb.Backup(made(home))
    dom = conn.listAllDomains()[0]
    dom.setAutostart(1)
    key = f"vms|system|{dom.UUIDString()}"
    item = next(i for i in sb.look(b, {"system": conn}) if i.key == key)
    assert item.state == "differs" and not item.take and "Shut it down" in item.note
    done, notes = sb.bring(b, [key], {"system": conn})
    assert not done and "runs now" in notes[0]


def test_a_keyring_that_does_not_answer_holds_nothing_else_up(home, monkeypatch):
    """The passwords come last, so everything else is back by then, and a refusal is told and not a crash."""
    _top, conn, _stored = home
    b = sb.Backup(made(home))
    dom = conn.listAllDomains()[0]
    vm = dom.UUIDString()
    dom.destroy()
    dom.undefine()

    def refuse(_items):
        assert conn.lookupByUUIDString(vm)      # raises when the VM is not back yet
        raise OSError("locked")
    monkeypatch.setattr(keep_secret, "put_back", refuse)
    done, notes = sb.bring(b, ["logins", f"vms|system|{vm}"], {"system": conn})
    assert done == [f"vms|system|{vm}"] and "Saved passwords did not come back: locked" in notes


def test_names_that_lead_out_of_the_folders_are_ignored(home):
    b = sb.Backup(made(home))
    for bad in ("home/config/virtmenu/../../.bashrc", "home/ssh/authorized_keys", "home/config/virtmenu2/x", "home/config/autostart/other.desktop"):
        b.info[bad] = b.info["about.json"]
        assert not any(bad[5:] in b.group(g) for g in sb.GROUPS)


# ------------------------------------------------ root's part

def tar_with(files):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as t:
        for name, data in {"about.json": json.dumps(dict(board="b1", flags={})), **files}.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data.encode()))
    return out.getvalue()


def test_passthrough_comes_back_after_an_undo(k):  # noqa: F811
    """What an uninstall does, and then a restore: the setup, the udev rule and the kernel options are there again."""
    intel(k)
    nvidia(k)
    c = Conn()
    gpu.apply(plan(["0000:01:00.0"]), c)
    before, rule, grub = gpu.load_plans(), gpu.read(gpu.UDEV_RULE), gpu.read(gpu.GRUB_CFG)
    kept = settings_root.Kept(settings_root.collect())
    gpu.undo("all", c)
    assert gpu.load_plans() == {} and not gpu.read(gpu.UDEV_RULE)
    assert settings_root.bring_passthrough(kept, [UUID], c)                 # the boot files changed, so a restart is due
    assert gpu.load_plans() == before and rule and (gpu.read(gpu.UDEV_RULE), gpu.read(gpu.GRUB_CFG)) == (rule, grub)
    assert not settings_root.bring_passthrough(kept, [UUID], c)             # a second time changes nothing


def test_passthrough_of_another_computer(k, capsys):  # noqa: F811
    """The card is not here. Nothing else at its address may be reserved in its place."""
    intel(k)
    nvidia(k)
    gpu.apply(plan(["0000:01:00.0"]), Conn())
    kept = settings_root.Kept(settings_root.collect())
    gpu.undo("all", Conn())
    for f in ("vendor", "device"):
        k.put(f"sys/bus/pci/devices/0000:01:00.0/{f}", "0x1af4")
    settings_root.bring_passthrough(kept, [UUID], Conn())
    assert "does not have the hardware" in capsys.readouterr().out
    assert "0000:01:00.0\"" not in gpu.read(gpu.UDEV_RULE)


def test_a_made_up_setup_is_not_trusted(k):  # noqa: F811
    good = plan([], usb=[dict(vendor="046d", product="c52b")])
    evil = {**good, "hooks": {gpu.OWN_HOOKS + "x": dict(text="#!/bin/sh\nrm", mode=0o755)}, "more": 1}
    out = settings_root.clean_plan(evil, None)
    assert out["hooks"] == {} and "more" not in out
    mine = {"/etc/libvirt/hooks/qemu.d/me": dict(text="a", mode=0o755)}
    assert settings_root.clean_plan(evil, {"hooks": mine})["hooks"] == mine
    for bad in ({**good, "devices": ["../../x"]}, {**good, "rom": {"0000:01:00.0": "/etc/shadow"}}, {**good, "uuid": "../x"}, []):
        with pytest.raises(gpu.GpuError):
            settings_root.clean_plan(bad, None)


def test_firmware_memory_only_goes_to_its_own_folder(k):  # noqa: F811
    nvram = settings_root.NVRAM
    kept = settings_root.Kept(tar_with({nvram[1:] + "/a_VARS.fd": "new", "etc/passwd": "bad", f"{settings_root.SWTPM[1:]}/{UUID}/tpm2/x": "t"}))
    k.put(nvram[1:] + "/a_VARS.fd", "old")
    settings_root.bring_vm_memory(kept, [UUID], [nvram + "/a_VARS.fd", "/etc/passwd", nvram + "/../../../../../etc/passwd"])
    assert gpu.read(nvram + "/a_VARS.fd") == "new" and gpu.read(nvram + "/a_VARS.fd.before-restore") == "old"
    assert gpu.read(f"{settings_root.SWTPM}/{UUID}/tpm2/x") == "t" and not os.path.exists(gpu.P("/etc/passwd"))


def test_root_never_writes_through_a_link(k):  # noqa: F811
    k.put("etc/victim", "safe")
    os.makedirs(gpu.P("/etc/virtmenu"))
    os.symlink(gpu.P("/etc/victim"), gpu.P("/etc/virtmenu/drivers.json"))
    kept = settings_root.Kept(tar_with({"etc/virtmenu/drivers.json": "{}"}))
    with pytest.raises(gpu.GpuError, match="link"):
        kept.put("/etc/virtmenu/drivers.json")
    assert gpu.read("/etc/victim") == "safe"


def test_the_certificate_only_comes_back_to_the_same_computer(k, monkeypatch):  # noqa: F811
    files = {p[1:]: "backup" for p in (reach.SETTINGS, reach.SECRET, reach.CERT, reach.KEY)}
    monkeypatch.setattr(reach, "certificate", lambda cert, key: (gpu.write(cert, "own"), gpu.write(key, "own")))
    monkeypatch.setattr(reach, "resume", lambda: None)
    for board, wanted in (("b2", "own"), ("b1", "backup")):
        k.put(settings_root.BOARD[1:], board)
        kept = settings_root.Kept(tar_with(files))
        kept.flags["vnc"] = True
        settings_root.bring_screen(kept)
        assert gpu.read(reach.KEY) == wanted and gpu.read(reach.SECRET) == "backup"


def test_a_running_vm_stops_root_before_anything_changes(k, monkeypatch):  # noqa: F811
    c = Conn()
    c.dom.on = True
    monkeypatch.setattr(gpu, "connect", lambda: c)
    ask = dict(system=base64.b64encode(tar_with({})).decode(), vms=[UUID], nvram=[], extras=True)
    with pytest.raises(gpu.GpuError, match="Shut down win11"):
        settings_root.bring(ask)


def test_a_damaged_setup_does_not_keep_the_package_from_being_removed(k):  # noqa: F811
    k.put(gpu.PLANS[1:], json.dumps({UUID: {}}))
    gpu.undo("all", None)
    assert gpu.load_plans() == {}


def test_every_line_of_the_list_says_where():
    for what, where, _inside, after in sb.places():
        assert what and where and after


@pytest.mark.parametrize("near, started", [(True, True), (False, False)])
def test_the_screen_for_connect_comes_back_as_it_was(tmp_path, monkeypatch, near, started):
    """It has no login, so its settings are all there is. One that a person closed must not open again."""
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    (tmp_path / "etc/virtmenu").mkdir(parents=True)
    gpu.write(reach.SETTINGS, json.dumps({"near": near}))
    flags = settings_root.flags()
    assert flags["screen"] and not flags["vnc"]
    began = []
    monkeypatch.setattr(reach, "start", began.append)
    kept = SimpleNamespace(flags=flags, about={}, data={reach.SETTINGS[1:]: b""}, text=lambda _p: "", put=lambda p: gpu.write(p, json.dumps({"near": near})))
    os.unlink(gpu.P(reach.SETTINGS))
    settings_root.bring_screen(kept)
    assert reach.settings() == {"near": near} and bool(began) is started


# ------------------------------------------------ started by root

class Account:
    def __init__(self, name, uid, shell="/bin/bash"):
        self.pw_name, self.pw_uid, self.pw_gid, self.pw_dir = name, uid, uid, f"/home/{name}"
        self.pw_shell = shell


@pytest.fixture
def accounts(monkeypatch):
    """A computer with these accounts, and nobody behind the terminal."""
    there = [Account("root", 0), Account("daemon", 1), Account("ann", 1000), Account("bob", 1001), Account("robot", 1002, "/usr/sbin/nologin")]
    monkeypatch.setattr(sb.pwd, "getpwall", lambda: there)
    monkeypatch.setattr(sb.pwd, "getpwuid", lambda uid: next(p for p in there if p.pw_uid == uid))
    monkeypatch.setattr(sb.pwd, "getpwnam", lambda name: {p.pw_name: p for p in there}[name])
    for name in ("SUDO_UID", "PKEXEC_UID"):
        monkeypatch.delenv(name, raising=False)
    login = ["4294967295"]                      # nobody logged in, such as in a service
    real = open
    monkeypatch.setattr("builtins.open", lambda path, *a, **k: io.StringIO(login[0]) if path == "/proc/self/loginuid" else real(path, *a, **k))
    return there, login


def test_root_means_the_person_who_opened_the_terminal(accounts, monkeypatch):
    there, login = accounts
    with pytest.raises(sb.HostError, match="--user=NAME.*ann, bob"):
        sb.person()                             # it does not guess between two
    login[0] = "1001"
    assert sb.person().pw_name == "bob"         # su leaves only this
    monkeypatch.setenv("SUDO_UID", "1000")
    assert sb.person().pw_name == "ann" and sb.person("root").pw_uid == 0 and sb.person("bob").pw_uid == 1001
    with pytest.raises(sb.HostError, match="no account carl"):
        sb.person("carl")
    monkeypatch.delenv("SUDO_UID")
    login[0] = "0"
    del there[3]
    assert sb.person().pw_name == "ann"         # the only one
    del there[2]
    assert sb.person().pw_uid == 0


def test_a_command_started_by_root_goes_to_that_person(accounts, monkeypatch, capsys, tmp_path):
    went = []
    monkeypatch.setattr(sb.os, "geteuid", lambda: 0)
    monkeypatch.setattr(sb, "as_person", lambda who, *what: went.append((who.pw_name, *what)) or 0)
    monkeypatch.setenv("SUDO_UID", "1000")
    assert sb.main(["backup", str(tmp_path), "--password"]) == 0
    assert went == [("ann", "backup", str(tmp_path / sb.usual_name()), ["--password"])]
    assert "The settings of ann, in /home/ann" in capsys.readouterr().out


def test_what_a_cut_off_backup_left_is_cleaned_up(home):
    top = home[0]
    put(top / "a.backup.999999999.unfinished", "")
    (top / "a.backup.999999999.unfinished").write_bytes(b"\x1f\x8b...")
    (top / f"b.backup.{os.getppid()}.unfinished").write_bytes(b"\x1f\x8b...")           # its program still runs
    put(top / "mine.999999999.unfinished", "a text of somebody else's")
    made(home)
    assert sorted(n for n in os.listdir(top) if "unfinished" in n) == [f"b.backup.{os.getppid()}.unfinished", "mine.999999999.unfinished"]


def test_a_vm_whose_passthrough_an_uninstall_undid_comes_back_without_replace(home, monkeypatch, capsys):
    """An uninstall leaves the VM but takes its passthrough, so the VM differs and is not missing. Without --replace it stayed as it was."""
    _top, conn, _stored = home
    dom = conn.listAllDomains()[0]
    vm = dom.UUIDString()
    dom.destroy()
    path, there = made(home), {"mode": "switch", "devices": ["0000:01:00.0"], "known": {}}
    monkeypatch.setattr(settings_root.Kept, "json", lambda self, name, other: {vm: there} if name == gpu.PLANS else other)
    monkeypatch.setattr(gpu, "in_place", lambda plan, devs: plan["devices"])
    b = sb.Backup(path)
    item = next(i for i in sb.look(b, {"system": conn}) if vm in i.key)
    assert item.state == "differs" and item.undone and item.take
    monkeypatch.setattr(gpu, "load_plans", lambda: {vm: {**there, "devices": ["0000:02:00.0"]}})
    item = next(i for i in sb.look(b, {"system": conn}) if vm in i.key)
    assert item.state == "differs" and not item.undone          # another setup was made on purpose
