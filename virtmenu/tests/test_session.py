"""The remote session: what the answers of a computer mean, and the list of categories. The scripts themselves need a computer that answers: they were tried against a real MeshCentral server and agent
on Linux, and with stand-ins for Windows' own commands in PowerShell, see NOTES.md."""
import base64
import re
import shutil
import subprocess
import types

import pytest

pytest.importorskip("websocket")
pytest.importorskip("gi")

from virtmenu import session, session_pages, session_scripts  # noqa: E402

LINUX, WINDOWS, MAC = (types.SimpleNamespace(id="node//a", name="pc", kind=k, system=s) for k, s in ((6, "Ubuntu 24.04 LTS"), (4, "Microsoft Windows 11 Pro"), (16, "macOS 14")))


def facts(text):
    return session.Facts([x.split("\t") for x in text.strip().split("\n")], at=1000)


def said(f, what):
    """The line of the health check: (how it is, whether it needs a look)."""
    return next((how, bad) for name, how, bad, _page in f.health() if name == what)


# -- the way there and back

def test_a_linux_gets_the_script_as_it_is_and_answers_in_lines():
    text, kind = session.packed(False, "say a b\n", "VVx")
    assert kind == 3 and "echo VVx" in text and "say a b" in text
    assert session.unpacked(False, "some greeting\nVVx\na\tb c\r\n\nend\n", "VVx") == [["a", "b c"]]


def test_a_windows_gets_one_line_and_answers_packed():
    text, kind = session.packed(True, "say 'ä'", "VVx")
    assert kind == 2 and "\n" not in text and "ä" in base64.b64decode(re.search(r"'([A-Za-z0-9+/=]+)'", text)[1]).decode()
    whole = base64.b64encode("a\tGrößer\nend\n".encode()).decode()
    assert session.unpacked(True, f"PS C:\\> VVx:{whole[:5]}\r\n{whole[5:]}:VVx\r\n", "VVx") == [["a", "Größer"]]       # a narrow console breaks the line


@pytest.mark.parametrize("win, text", [(False, ""), (False, "VVx\na\tb\n"), (True, "VVx:abc"), (True, "error")])
def test_half_an_answer_is_no_answer(win, text):
    with pytest.raises(session.MeshError, match="whole"):
        session.unpacked(win, text, "VVx")


@pytest.mark.parametrize("name", ["it's", "a’b", "$(x)", '"; rm'])
def test_a_name_stays_a_name_in_powershell(name):
    """PowerShell takes the curly quotes for quotes as well."""
    inside = session.quoted(name)[1:-1]
    assert re.sub("(['\u2018\u2019\u201a\u201b])\\1", r"\1", inside) == name and not re.search("(?<!['\u2019])['\u2019](?!['\u2019])", inside)


@pytest.mark.skipif(not shutil.which("sh"), reason="no sh here")
@pytest.mark.parametrize("script", [n for n in dir(session_scripts) if n.startswith("LINUX_") and n not in ("LINUX_START", "LINUX_END")])
def test_sh_understands_the_scripts(script):
    text, _kind = session.packed(False, getattr(session_scripts, script), "VVx")
    done = subprocess.run(["sh", "-n"], input=text, text=True, capture_output=True)
    assert done.returncode == 0, done.stderr


# -- everything about a computer

def test_a_disk_that_fails_is_found_in_what_smartctl_says():
    f = facts("""disk\tNAME="sda" SIZE="1000204886016" ROTA="1" TYPE="disk" TRAN="sata" MODEL="WDC WD10" SERIAL="WD1"
disk\tNAME="sdb" SIZE="500107862016" ROTA="0" TYPE="disk" TRAN="sata" MODEL="Samsung" SERIAL="S1"
disk\tNAME="nvme0n1" SIZE="500107862016" ROTA="0" TYPE="disk" TRAN="nvme" MODEL="980" SERIAL="N1"
disk\tNAME="loop0" SIZE="4096" ROTA="0" TYPE="loop" TRAN="" MODEL="" SERIAL=""
smart\tsda\tSMART overall-health self-assessment test result: PASSED
smart\tsda\t  5 Reallocated_Sector_Ct   0x0033   100   100   010    Pre-fail  Always       -       24
smart\tsda\t194 Temperature_Celsius     0x0022   064   050   000    Old_age   Always       -       36 (Min/Max 20/50)
smart\tsdb\tDevice is in STANDBY mode, exit(2)
smart\tnvme0n1\tSMART overall-health self-assessment test result: PASSED
smart\tnvme0n1\tTemperature:                        41 Celsius
smart\tnvme0n1\tPower On Hours:                     1,234
smart\tnvme0n1\tPercentage Used:                    3%""")
    a, b, c = f.drives
    assert (a["kind"], a["wrong"], a["heat"], a["notes"]) == ("HDD SATA", True, 36, ["Reallocated Sector Ct: 24"])
    assert not b["wrong"] and "asleep" in b["state"]
    assert (c["kind"], c["wrong"], c["heat"], c["hours"], c["notes"]) == ("NVMe", False, 41, 1234, ["3 % worn"])
    how, bad = said(f, "Disks")
    assert bad and "sda" in how and "nvme" not in how


def test_a_raid_without_one_of_its_disks_needs_a_look():
    f = facts("raid\tmd0 : active raid1 sda1[0]\nraid\t      1000 blocks super 1.2 [2/1] [U_]\nraid\tmd1 : active raid1 sda2[0] sdb2[1]\nraid\t      1000 blocks [2/2] [UU]\nzpool\ttank ONLINE")
    assert f.raids == [("md0", "1 disk of 2 missing"), ("md1", ""), ("tank", "")]
    assert said(f, "Disks") == ("md0: 1 disk of 2 missing", True)


def test_a_full_disk_needs_a_look():
    f = facts("volume\t/dev/sda1 ext4 1000000 950000 20000 98% /\nvolume\t/dev/sdb1 ext4 1000000 1000 900000 1% /srv/my files")
    assert [v[0] for v in f.volumes] == ["/", "/srv/my files"]
    how, bad = said(f, "Disk space")
    assert bad and how.startswith("/ has only") and "my files" not in how


@pytest.mark.parametrize("line, update", [
    ("apt\tInst libc6 [2.39-0] (2.39-1 Ubuntu:24.04/noble-updates, Ubuntu:24.04/noble-security [amd64])", ("libc6", "2.39-0", "2.39-1", True)),
    ("apt\tInst new-one (1.0 Ubuntu:24.04/noble-updates [amd64])", ("new-one", "new", "1.0", False)),
    ("dnf\tkernel.x86_64    6.12.1-200.fc41    updates", ("kernel", "", "6.12.1-200.fc41", False)),
    ("zypper\tv | repo-oss | bash | 5.2-1 | 5.2-2 | x86_64", ("bash", "5.2-1", "5.2-2", False)),
    ("pacman\tlinux 6.1-1 -> 6.2-1", ("linux", "6.1-1", "6.2-1", False)),
    ("update\t2026-12 Cumulative Update\t\tKB5072033\t1", ("2026-12 Cumulative Update", "", "KB5072033", True))])
def test_updates_of_every_system_read_the_same(line, update):
    assert facts(line).updates == [update]


def test_what_dnf_replaces_is_no_update():
    assert len(facts("dnf\ta.x86_64 1 updates\ndnf\tObsoleting Packages\ndnf\tb.x86_64 2 updates").updates) == 1


def test_the_network_with_its_addresses():
    f = facts("""link\t1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 link/loopback 00:00:00:00:00:00
link\t2: eth0: <BROADCAST,UP,LOWER_UP> mtu 1500 link/ether 00:11:22:33:44:55 brd ff:ff:ff:ff:ff:ff
link\t3: wlan0: <BROADCAST> mtu 1500 link/ether 00:11:22:33:44:56 brd ff:ff:ff:ff:ff:ff
addr\t2: eth0    inet 192.0.2.20/24 scope global eth0
addr\t2: eth0    inet6 fe80::1/64 scope link
route\tdefault via 192.0.2.1 dev eth0 proto dhcp
speed\teth0\t1000
speed\twlan0\t-1
dns\tLink 2 (eth0): 192.0.2.1 2001:db8::1""")
    assert f.nets == [("eth0", "", "00:11:22:33:44:55", "connected", "1000 Mbit/s", "192.0.2.20", "192.0.2.1"), ("wlan0", "", "00:11:22:33:44:56", "not connected", "", "", "")]
    assert f.dns == ["192.0.2.1", "2001:db8::1"]


def test_the_same_error_again_and_again_is_one_kind():
    f = facts("\n".join(f"log\t{1700000000 + i}.5 pc kernel: I/O error, dev sda, sector {i}" for i in range(5)) + "\nlog\t1700000009.1 pc cupsd[3]: no socket")
    assert f.errors[0][1] == "cupsd" and said(f, "Errors in the log") == ("6 in the last 24 hours, 2 kinds. 5 may mean trouble with a disk, the hardware or a crash", True)


def test_defender_may_be_off_when_another_scanner_runs():
    assert said(facts("guard\tMicrosoft Defender\toff"), "Protection")[1]
    assert not said(facts("guard\tMicrosoft Defender\toff\nguard\tVirus scanner\tOther one"), "Protection")[1]


def test_what_was_not_found_out_says_so():
    """A computer that answered nothing isn't a healthy one. The lines stay the same, whatever is known."""
    empty, some = session.Facts([["nosystemd"], ["noupdates"], ["nosmart"]]), facts("os\tUbuntu\t6\tx86_64\ntime\t1700000000\t90061\t0.1")
    assert [h[0] for h in empty.health()] == [h[0] for h in some.health()] and empty.troubles() == 0
    for what in ("Disk space", "Memory", "Updates", "Services", "Errors in the log", "Protection", "Running since"):
        assert said(empty, what)[0] == "could not be found out"
    assert said(some, "Running since")[0].startswith("1 day 1 hour")
    for key, *_x in session_pages.CATEGORIES:
        assert isinstance(empty.short(key), list)


# -- tasks and services

def test_how_busy_a_task_is_comes_from_two_looks():
    """50 of 100 ticks in a second, on two threads, are a quarter of the processor."""
    lines = [x.split("\t") for x in """hertz\t100\t2
before\t10\t100
before\t11\t5
after\t10\t150
after\t11\t5
name\t10\tWeb Content
name\t11\tbash
ps\t10 ann 2000 60 /usr/lib/firefox -x y
ps\t11 root 1000 99 -bash
ps\t12 root 10 0 ps""".split("\n")]
    a, b = session.linux_tasks(lines)           # 12 was gone when its name was looked up
    assert (a["name"], a["busy"], a["memory"], a["command"]) == ("Web Content", 25, 2000 * 1024, "/usr/lib/firefox -x y") and b["busy"] == 0


def test_services_say_the_same_on_both_systems():
    linux = session.read_services([["unit", "nginx.service loaded failed failed Web server"], ["unit", "a.service loaded active exited Does one thing"], ["unit", "gone.service not-found inactive dead gone"],
                                   ["file", "nginx.service enabled"], ["file", "rsync.service disabled"], ["file", "getty@.service enabled"]])
    assert [(s["name"], s["state"], s["start"]) for s in linux] == [("nginx.service", "failed", "automatic"), ("a.service", "done", ""), ("rsync.service", "stopped", "by hand")]
    windows = session.read_services([["service", "Spooler", "Print Spooler", "Stopped", "Auto", "1067"], ["service", "edge", "Edge Update", "Stopped", "Auto", "0"], ["service", "x", "X", "Running", "Manual", "0"]])
    assert [(s["state"], s["start"]) for s in windows] == [("failed", "automatic"), ("stopped", "automatic"), ("running", "by hand")]


def test_a_linux_without_systemd_says_so():
    with pytest.raises(session.MeshError, match="systemd"):
        session.read_services([["nosystemd"]])


@pytest.mark.parametrize("computer, name, there", [(LINUX, "a'b; reboot", "'a'\"'\"'b; reboot'"), (WINDOWS, "a'b; reboot", "'a''b; reboot'")])
def test_an_action_names_exactly_the_service(monkeypatch, computer, name, there):
    sent = []
    monkeypatch.setattr(session, "run", lambda _s, _c, script, wait=0: sent.append(script) or [["ok"]])
    session.act(None, computer, name, "restart")
    session.end_task(None, computer, {"pid": 5, "name": name}, True)
    assert there in sent[0] and there in sent[1] and not re.search(r"\{(name|pid|what|signal|n)\}", "".join(sent))


def test_what_did_not_work_says_why(monkeypatch):
    monkeypatch.setattr(session, "run", lambda *_a: [["no", "Job failed"], ["why", "no socket"]])
    with pytest.raises(session.MeshError, match="(?s)Job failed.*no socket"):
        session.act(None, LINUX, "cups", "start")


def test_an_answer_to_an_older_question_is_left_out():
    import threading
    server = types.SimpleNamespace(lock=threading.Lock(), asked={})

    def send(m):
        out = server.asked["msg:runcommands"]
        server.asked["runcommands"].append({"result": "OK"})
        out.append({"responseid": "old", "result": "wrong"})
        threading.Timer(.15, lambda: server.asked["msg:runcommands"].append({"responseid": m["responseid"], "result": "right"})).start()
        return True
    server.send = send
    assert session._told(server, "n", "x", 3, 5) == "right"


def test_the_lock_is_free_again_after_a_failure(monkeypatch):
    def broken(*_a):
        raise session.MeshError("no")
    monkeypatch.setattr(session, "_told", broken)
    with pytest.raises(session.MeshError):
        session.run(None, LINUX, "x")
    assert session.far_mesh.ONE.acquire(timeout=0)
    session.far_mesh.ONE.release()


# -- the list of categories

class Window(session_pages.SessionPages):
    def mesh_computer(self, _sid, node):
        return {"l": LINUX, "w": WINDOWS}.get(node)


def test_windows_and_linux_have_the_same_list():
    w = Window()
    l_rows, w_rows = ([(i.split("|")[0], t.split("\n")[0]) for i, t, _icon in w.session_rows("s", n, "pc")] for n in "lw")
    assert l_rows == w_rows and l_rows[0] == ("mesh", "pc") and "Drives" not in [t for _i, t in l_rows]


def test_the_drives_have_a_row_as_soon_as_they_exist():
    class More(Window):
        page_meshdrives = None

        def mesh_drives_line(self, _sid, _node):
            return "Only reading"
    assert ("meshdrives|s|l", "Drives\nOnly reading") in [r[:2] for r in More().session_rows("s", "l", "pc")]


def test_every_category_has_its_page():
    for key, *_x in session_pages.CATEGORIES:
        assert key in session_pages.OWN or hasattr(session_pages.SessionPages, f"see_{key}"), key


def test_a_mac_is_not_asked():
    assert session.known(LINUX) and session.known(WINDOWS) and not session.known(MAC)


# -- below the large window

def test_the_way_to_meshcentrals_own_page():
    w = Window()
    w.mesh_settings = lambda _sid: {"url": "https://mesh.example.com/"}
    assert w.session_link("s", "node/office/ab@c$", 13) == "https://mesh.example.com/?viewmode=13&gotonode=ab@c$"


def test_every_page_about_a_computer_has_the_buttons():
    from virtmenu import menu
    assert set(menu.SESSION_PAGES) <= set(menu.MESH_PAGES)
    seen = []
    w = Window()
    w.session_bar, w.session_bar_away = lambda *at: seen.append(at), lambda: seen.append(None)
    for page in ("mesh|s|n", "meshsee|s|n|tasks", "meshterm|s|n|1", "meshnotes|s|n", "meshdrives|s|n", "meshes"):
        w.session_place(page)
    assert seen == [("s", "n")] * 5 + [None]


# -- changing to another computer

def session_window(current, computers=(LINUX, WINDOWS)):
    w = Window()
    w.current, w.went, w.cfg = current, [], {"mesh": [{"id": "s"}]}
    w.mesh_servers = {"s": types.SimpleNamespace(computers=[types.SimpleNamespace(id=i, name=c.name + i, kind=c.kind, system=c.system, on=i != "l") for i, c in zip("lw", computers, strict=False)])}
    w.mesh_computer = lambda _sid, node: next((c for c in w.mesh_servers["s"].computers if c.id == node), None)
    w.mesh_links = lambda: iter([("mesh-links", "MeshCentral", "")])
    w.go, w.session_list = w.went.append, lambda: w.went.append("the list")
    return w


def test_the_categories_stay_while_the_list_shows_something_else():
    for page in ("mesh|s|l", "meshsee|s|l|tasks", "meshterm|s|l|1"):
        ids = [r[0] for r in session_window(page).session_open()]
        assert ids[:3] == ["mesh|s|l", "session", "meshsee|s|l|health"], page
    assert session_window("meshes").session_open() == [] == session_window(None).session_open() == session_window("mesh|s|gone").session_open()


@pytest.mark.parametrize(("page", "there"), [("mesh|s|l", "mesh|s|w"), ("meshsee|s|l|services", "meshsee|s|w|services"), ("meshterm|s|l|1", "meshterm|s|w|6")])
def test_the_same_page_opens_for_the_other_computer(page, there):
    w = session_window(page)
    other, line, everything = w.session_others("s", "l")
    assert other[0] == "pcw  (on)" and line is None
    other[1]()
    everything[1]()
    assert w.went == [there, "the list"]


def test_the_button_lists_the_computers_unless_one_is_chosen():
    w = session_window("meshes")
    w.listing, w.chosen = "mesh", lambda: "mesh|s|w"
    w.session_button()
    w.current = "mesh|s|w"                      # open already, so another one is wanted
    w.session_button()
    w.listing, w.current = "vms", "vms"
    w.session_button()
    assert w.went == ["mesh|s|w", "the list", "the list"]


def test_choosing_another_client_stands_once_and_at_the_top():
    w = session_window("mesh|s|l")
    w.mesh_links = lambda: iter([("meshes", "MeshCentral", ""), ("session", "Choose a client", ""), ("work", "Work done", "")])
    rows = [r[:2] for r in w.session_open()]
    assert rows[1] == ("session", "Choose another client") and [r[0] for r in rows].count("session") == 1 and rows[-1][0] == "work"


# -- what is usual and no fault

def test_windows_services_that_stop_by_themselves_are_no_fault():
    f = facts("fell\tMapsBroker\tDownloaded Maps Manager\terror 2147500037\nfell\tGoogleUpdaterService130.0\tGoogle Updater\terror 1")
    assert said(f, "Services") == ("none has failed. MapsBroker, GoogleUpdaterService130.0 stopped, as usual", False) and f.short("services") == []
    f = facts("fell\tMapsBroker\tDownloaded Maps Manager\terror 5\nfell\tSpooler\tPrint Spooler\terror 1067")
    assert said(f, "Services") == ("1 service failed: Spooler", True)
    a, b = session.read_services([["service", "MapsBroker", "Downloaded Maps Manager", "Stopped", "Auto", "5"], ["service", "Spooler", "Print Spooler", "Stopped", "Auto", "1067"]])
    assert (a["state"], a["idle"], b["state"], b["idle"]) == ("stopped", True, "failed", False)


def test_ordinary_errors_in_the_log_are_listed_but_not_marked():
    noise = "event\t1700000000\tMicrosoft-Windows-DistributedCOM\tThe server did not register\nevent\t1700000001\tService Control Manager\tA service did not start\nlog\t1700000002.5 pc gdm[3]: no session"
    f = facts(noise)
    assert said(f, "Errors in the log") == ("3 in the last 24 hours, 3 kinds. None about a disk, the hardware or a crash", False) and len(f.errors) == 3
    for bad in ("event\t1700000003\tdisk\tDer Treiber hat einen Fehler gefunden", "event\t1700000003\tMicrosoft-Windows-Kernel-Power\tx", "event\t1700000003\tMicrosoft-Windows-WHEA-Logger\tx",
                "log\t1700000003.5 pc kernel: EXT4-fs error (device sda1): bad block", "log\t1700000003.5 pc kernel: Out of memory: Killed process 5"):
        f = facts(f"{noise}\n{bad}")
        assert said(f, "Errors in the log")[1] and len(f.grave()) == 1, bad
