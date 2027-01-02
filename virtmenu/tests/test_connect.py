"""Connecting to other computers: the files that are written, and what the program makes of an answer. The way through a real SSH server was tried by hand, see NOTES.md of this change."""
import json
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from virtmenu import connect, connect_pages, core, network_scan, ssh_there

needs_ssh = pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="no ssh-keygen here")


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setattr(ssh_there, "HOME", str(tmp_path / "board"))
    (tmp_path / "board").mkdir()
    return tmp_path


def way(**more):
    return {**dict(names=["nobody.invalid"], address="192.0.2.7", port=22, user="virtmenu", keys=["ssh-ed25519 AAAAhost"], title="tower"), **more}


@needs_ssh
def test_a_key_is_made_once_and_a_damaged_one_is_set_aside(home):
    first, new = ssh_there.make_key()
    assert new and ssh_there.make_key() == (first, False)
    path = home / ".ssh" / ssh_there.KEY
    assert path.stat().st_mode & 0o777 == 0o600
    path.write_text("damaged")
    second, new = ssh_there.make_key()
    assert new and second.split()[1] != first.split()[1]
    assert any(".broken-" in n for n in os.listdir(home / ".ssh"))       # it may be something of the person's


def test_allowing_a_key_keeps_everything_else(home):
    (home / ".ssh").mkdir()
    keys = home / ".ssh" / "authorized_keys"
    keys.write_text("# mine\nssh-rsa AAAAmine me@laptop")                # without a line end, as an editor may leave it
    assert ssh_there.allow(["ssh-ed25519 AAAAnew virtmenu a@b"]) == 1
    assert ssh_there.allow(["ssh-ed25519 AAAAnew virtmenu a@b"]) == 0
    assert keys.read_text().splitlines() == ["# mine", "ssh-rsa AAAAmine me@laptop", "ssh-ed25519 AAAAnew virtmenu a@b"]
    ssh_there.allow([], ["ssh-ed25519 AAAAnew"])
    assert keys.read_text().splitlines() == ["# mine", "ssh-rsa AAAAmine me@laptop"]


def test_the_persons_ssh_settings_get_one_line(home):
    (home / ".ssh").mkdir()
    (home / ".ssh" / "config").write_text("Host work\n    User me\n")
    assert ssh_there.add_ways([way()]) == ["qemu+ssh://virtmenu@192.0.2.7/system"]
    ssh_there.add_ways([way(port=2222, address="192.0.2.8")])
    text = (home / ".ssh" / "config").read_text()
    assert text.count("Include virtmenu_config") == 1 and text.index("Include") < text.index("Host work") and "    User me\n" in text
    assert set(ssh_there.read_ways()) == {("virtmenu", "192.0.2.7"), ("virtmenu", "192.0.2.8")}
    assert "[192.0.2.8]:2222 ssh-ed25519 AAAAhost" in (home / ".ssh" / ssh_there.KNOWN).read_text()
    assert not (home / ".ssh" / "known_hosts").exists()


def test_a_way_from_another_computer_is_only_taken_by_whose_key_it_is(home):
    (home / ".ssh").mkdir()
    (home / ".ssh" / f"{ssh_there.KEY}.pub").write_text("ssh-ed25519 AAAAdesk virtmenu a@b\n")
    board = home / "board"
    (board / "computers.json").write_text(json.dumps([way(), way(user="-oProxyCommand=x"), way(address="a b"), "nonsense"[:0]]) )
    (board / "desk.pub").write_text("ssh-ed25519 AAAAother virtmenu c@d\n")
    assert ssh_there.on_board() == []
    (board / "desk.pub").write_text("ssh-ed25519 AAAAdesk virtmenu a@b\n")
    assert ssh_there.on_board() == [way()]                               # and nothing that ssh could take for an option


def test_the_board_replaces_the_way_to_the_same_computer(home):
    ssh_there.board({"ways": [way(), way(title="attic")]})
    ssh_there.board({"ways": [way(address="192.0.2.99")]})
    got = json.loads((home / "board" / "computers.json").read_text())
    assert sorted((w["title"], w["address"]) for w in got) == [("attic", "192.0.2.7"), ("tower", "192.0.2.99")]


@pytest.mark.parametrize("said, by_key, kind", [
    ("ssh: connect to host x port 22: Connection refused", False, "refused"), ("ssh: connect to host x port 22: Connection timed out", False, "off"),
    ("ssh: Could not resolve hostname x: Name or service not known", False, "name"), ("me@x: Permission denied (publickey,password).", False, "login"),
    ("me@x: Permission denied (publickey).", False, "nopassword"), ("me@x: Permission denied (publickey).", True, "login"),
    ("@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nPermission denied (publickey,password).", False, "changed"), ("sh: 1: python3: not found", True, "python"), ("something new", True, "other")])
def test_what_ssh_says_is_understood(said, by_key, kind):
    assert connect.in_words(said, "x", "me", 255, by_key).kind == kind


def test_a_login_as_root_that_is_refused_says_what_to_do():
    assert "normal account" in str(connect.in_words("root@x: Permission denied (publickey,password).", "x", "root"))
    assert "password" not in str(connect.in_words("me@x: Permission denied (publickey).", "x", "me", 255, True))


def test_the_password_is_on_no_command_line(monkeypatch):
    seen = {}

    def pour(cmd, _timeout, _put, env, *_more):
        seen.update(cmd=cmd, env=env)
        return 0, ssh_there.MARK + '{"host": "tower"}', ""
    monkeypatch.setattr(connect.ssh_there, "pour", pour)
    assert connect.ssh("x", "me", {}, "Secret7") == {"host": "tower"}
    assert "Secret7" not in " ".join(seen["cmd"]) and seen["env"]["VIRTMENU_SSH_PASSWORD"] == "Secret7" and connect.ASKPASS == seen["env"]["SSH_ASKPASS"]


def test_what_a_person_types():
    assert connect.typed("tower", "me", "virtmenu") == ("tower", "tower", "me", "virtmenu", 22)
    assert connect.typed("ann@tower:2222", "me", "me") == ("tower", "tower", "ann", "ann", 2222)
    for bad in ("-oProxyCommand=x", "a/b", "tower:x", ""):
        with pytest.raises(core.HostError):
            connect.typed(bad, "me", "virtmenu")


def test_a_connection_never_waits_for_a_password():
    assert core.quiet("qemu+ssh://a@b/system") == "qemu+ssh://a@b/system?no_tty=1" and core.quiet("qemu:///system") == "qemu:///system"


def test_only_the_local_network_is_searched():
    link = lambda name, ip, n, flags=(): dict(ifname=name, flags=flags, addr_info=[dict(local=ip, prefixlen=n)])
    got = network_scan.networks([link("lo", "127.0.0.1", 8), link("virbr0", "192.168.122.1", 24), link("br0", "192.168.1.5", 24), link("wg0", "10.9.0.2", 24, ("POINTOPOINT",)), link("eth1", "10.20.3.4", 8)])
    assert [own for own, _some in got] == ["192.168.1.5", "10.20.3.4"]
    assert len(got[1][1]) == 254 and "10.20.3.77" in got[1][1]           # 16 million addresses would take days


def test_another_programs_change_to_the_settings_is_noticed_once(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG", str(tmp_path / "config.json"))
    cfg = core.load_config()
    core.save_config(cfg)
    assert core.changed_outside("connections") is None
    now = json.loads((tmp_path / "config.json").read_text())
    now["connections"].append("qemu+ssh://x@y/system")
    (tmp_path / "config.json").write_text(json.dumps(now))
    assert core.changed_outside("connections")[-1] == "qemu+ssh://x@y/system" and core.changed_outside("connections") is None


def test_the_account_has_a_folder_of_its_own():
    """/var/lib/virtmenu has the driver discs and belongs to root. An account there could not write its files, and deleting it could take the discs along."""
    import re
    with open(ssh_there.__file__, encoding="utf-8") as f:
        home = re.search(r'^HOME = "(.+)"', f.read(), re.M)[1]
    from virtmenu import drivers, tools_disc
    assert home != "/var/lib/virtmenu" and not any(x.startswith(home + "/") for x in (drivers.DISC, drivers.FOLDER, tools_disc.FOLDER))


def test_stop_sharing_ends_the_logins_first(monkeypatch, tmp_path):
    """userdel refuses an account with running programs, and the other computers are mostly connected at that moment."""
    (tmp_path / ".ssh").mkdir()
    monkeypatch.setattr(ssh_there, "HOME", str(tmp_path))
    monkeypatch.setattr(ssh_there.time, "sleep", lambda _s: None)
    ran, codes = [], [8, 0]

    def run(cmd, *_more, **_other):
        ran.append(cmd[0])
        return (codes.pop(0) if cmd[0] == "userdel" else 0), "", ""
    monkeypatch.setattr(ssh_there, "run", run)
    ssh_there.drop_account()
    assert ran == ["pkill", "userdel"] * 2 and not (tmp_path / ".ssh").exists()


def test_a_server_that_hangs_up_after_wrong_logins_is_waited_for(monkeypatch):
    """OpenSSH from 9.8 on refuses everything from an address for a while, also the right password."""
    answers, waited, told = [connect.Trouble("closed", "x"), connect.Trouble("closed", "x"), {"host": "tower"}], [], []

    def ssh(*_how, **_more):
        got = answers.pop(0)
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(connect, "ssh", ssh)
    monkeypatch.setattr(connect.time, "sleep", waited.append)
    assert connect.patiently(told.append, "tower") == {"host": "tower"}
    assert waited == list(connect.PAUSES[:2]) and len(told) == 2
    answers[:] = [connect.Trouble("login", "x")]                         # a wrong password is no reason to wait
    with pytest.raises(connect.Trouble):
        connect.patiently(told.append, "tower")
    assert len(waited) == 2


def test_refused_keys_are_not_offered_again_with_the_next_password(monkeypatch):
    """Each refused key counts like a wrong password there, so three tries of a person would be nine."""
    tried = []

    def ssh(_address, account, _ask, secret=None, *_more, **_how):
        tried.append((account, secret))
        raise connect.Trouble("login", "no")
    monkeypatch.setattr(connect, "ssh", ssh)
    monkeypatch.setattr(connect.ssh_there, "make_key", lambda: ("ssh-ed25519 AAAA", False))
    monkeypatch.setattr(connect, "keys_refused", {})
    t = connect.Target("192.0.2.7", "tower", "ann", "virtmenu", 22)
    for password in ("bad", "worse", ""):
        with pytest.raises(connect.Trouble):
            connect.one(t, password, set(), lambda _text: None)
    keys = [("virtmenu", None), ("ann", None)]
    assert tried == [*keys, ("ann", "bad"), ("ann", "worse"), *keys]     # without a password, the keys are all there is


# ---------------------------------------------------------------- the steps in the terminal

def test_steps_are_told_while_a_program_runs_and_are_not_part_of_its_output():
    seen = []
    say = f"import sys; print({ssh_there.STEP!r} + '[\"cmd\", \"useradd x\"]'); print({ssh_there.STEP!r} + 'broken'); print('hello'); print(sys.stdin.read()); sys.exit(3)"
    code, out, err = ssh_there.pour([sys.executable, "-c", say], 20, "typed", None, lambda *step: seen.append(step))
    assert (code, out.split(), err) == (3, ["hello", "typed"], "") and seen == [("cmd", "useradd x")]
    seen.clear()
    ssh_there.pour([sys.executable, "-c", "print('Unpacking')"], 20, None, None, lambda *step: seen.append(step), live=True)
    assert seen == [("out", "Unpacking")]


def test_a_command_that_never_ends_is_given_up():
    with pytest.raises(subprocess.TimeoutExpired):
        ssh_there.pour([sys.executable, "-c", "import time; time.sleep(30)"], 0.5)
    assert ssh_there.run([sys.executable, "-c", "import time; time.sleep(30)"], 0.5)[0] == 124 and ssh_there.run(["no-such-program"])[0] == 127


def test_a_command_and_why_it_failed_are_told(monkeypatch):
    seen = []
    monkeypatch.setattr(ssh_there, "SEE", lambda *step: seen.append(step))
    ssh_there.run(["sh", "-c", "echo why >&2; exit 2"])
    ssh_there.run(["sh", "-c", "exit 2"], show="")                      # what only looks something up is not told
    assert seen == [("cmd", "sh -c 'echo why >&2; exit 2'"), ("out", "why")]


def test_no_password_is_told_even_when_a_program_repeats_it(monkeypatch):
    seen = []

    def ssh(*_how, see=None, **_more):
        see("out", "sudo: Secret7 is wrong")
        raise connect.Trouble("sudo", "no")
    monkeypatch.setattr(connect, "ssh", ssh)
    monkeypatch.setattr(connect.ssh_there, "make_key", lambda: ("ssh-ed25519 AAAA", False))
    monkeypatch.setattr(connect.ssh_there, "there", lambda _name: "/usr/bin/x")
    with pytest.raises(connect.Trouble):
        connect.one(connect.Target("192.0.2.7", "tower", "ann", "virtmenu", 22), "Secret7", set(), lambda _t: None, lambda *step: seen.append(step))
    assert ("out", "sudo: ••• is wrong") in seen and "Secret7" not in str(seen)


def test_after_exit_it_only_looks(monkeypatch):
    """The person has ended the work there, so nothing is changed any more: no key is let in and nothing is installed."""
    asked = []

    def ssh(_address, account, ask, password, *_more, **_how):
        asked.append((account, ask, password))
        return {"host": "tower", "keys": [], "manager": {"libvirt": "stopped", "words": "no"}}
    monkeypatch.setattr(connect, "ssh", ssh)
    with pytest.raises(connect.Trouble):
        connect.is_set_up(connect.Target("192.0.2.7", "tower", "ann", "virtmenu", 22), lambda _t: None, lambda *_step: None)
    assert asked == [("virtmenu", {"as": "virtmenu", "manager": {"libvirt": True}, "desk": {}}, None)]


def test_the_terminal_takes_no_orders_from_another_computer():
    fed = []
    t = SimpleNamespace(last="", who="", feed=fed.append)
    step = lambda *what: connect_pages.StepsTerminal.step(t, *what)
    step("out", "a\x1b]0;title\x07b\x9bc")
    assert fed[-1] == "  \x1b[0ma]0;titlebc\x1b[0m\r\n".encode()
    step("note", "Logged in as root on tower")
    step("cmd", "id")
    assert b"root@tower" in fed[-1] and b"# id" in fed[-1]
    step("note", "It refused you")
    n = len(fed)
    step("bad", "It refused you")                                       # the same reason once
    assert len(fed) == n


def test_after_root_was_refused_another_account_is_suggested(monkeypatch):
    """Ubuntu refuses root's password, also the right one. With root in the field again, the same question came back for ever."""
    fields = {}

    def ask_form(title, fill, _yes):
        fields["title"] = title
        fill(SimpleNamespace(attach=lambda *_a: None, entry=lambda key, _name, value, *_a, **_k: fields.update({key: value}) or SimpleNamespace(connect=lambda *_c: None)))
        return {"account": fields["account"], "password": "x"}
    monkeypatch.setattr(connect_pages, "label", lambda *_a: None)
    monkeypatch.setattr(connect_pages.getpass, "getuser", lambda: "ann")
    window = SimpleNamespace(cfg={"connect_account": "root"}, ask_form=ask_form)
    job = (connect.Target("192.0.2.7", "tower", "root", "root", 22), "bad", frozenset())
    (target, password, _may), = connect_pages.ConnectPages.ask_for_more(window, [(job, connect.Trouble("login", "no"))])
    assert (target.account, target.manager, password) == ("ann", "root", "x") and "normal account" in fields["title"]


class Round(connect_pages.ConnectPages):
    """The order of a round, without a window: each work is done at once."""

    def __init__(self, monkeypatch, outcomes):
        self.outcomes, self.told, self.current, self.cfg, self.shared = outcomes, [], "connsteps", {"connections": []}, []
        monkeypatch.setattr(connect_pages, "StepsTerminal", lambda left: SimpleNamespace(at_prompt=False, left=left, step=lambda *_s: None, stop=lambda: None, hide=lambda: None, destroy=lambda: None, prompt=self.prompt))
        monkeypatch.setattr(connect_pages.GLib, "idle_add", lambda fn: fn())
        monkeypatch.setattr(connect_pages.GLib, "timeout_add", lambda _ms, fn: fn())
        monkeypatch.setattr(connect_pages.connect, "connect_all", self.connect_all)
        monkeypatch.setattr(connect_pages.connect, "is_set_up", self.is_set_up)

    def outcome(self, t):
        got = self.outcomes[t.address].pop(0)
        self.told.append((t.address, got))
        return connect.Made(t, f"qemu+ssh://x@{t.address}/system", t.address, 1, [], {}, "") if got == "works" else connect.Trouble("stopped", got)

    def connect_all(self, jobs, _tell, finished, _see):
        finished(jobs[0][0], self.outcome(jobs[0][0]))

    def is_set_up(self, t, _tell, _see):
        got = self.outcome(t)
        if isinstance(got, Exception):
            raise got
        return got

    def prompt(self, target, *_more):
        self.told.append((target.address, "prompt"))
        self.net_term.at_prompt = True

    def bg(self, work, done, _doing, failed):
        try:
            got = work()
        except connect.Trouble as e:
            failed(e)
        else:
            done(got)
    go = say = net_add = net_show = lambda self, *_a: None
    ask_for_more = lambda self, _failed: []
    net_known_as = lambda self, made, _instead: made.uri
    first_page = lambda self: "home"
    net_share = lambda self, made: self.shared.append([m.name for m in made])


def test_one_computer_after_the_other(monkeypatch):
    r = Round(monkeypatch, {"a": ["works"], "b": ["fails", "still fails", "works"], "c": ["works"]})
    r.net_run([(connect.Target(x, x, "ann", "virtmenu", 22), "pw", frozenset()) for x in "abc"], True)
    assert r.told == [("a", "works"), ("b", "fails"), ("b", "prompt")]   # c waits for the person
    r.net_term.left()                                                    # exit, but it is not configured
    assert r.told[3:] == [("b", "still fails"), ("c", "works")] and list(r.net_failed) == ["b"] and r.shared == [["a", "c"]]
    r.net_busy = False
    r.net_button()                                                       # the button Connect tries again what failed
    assert r.told[-1] == ("b", "works") and not r.net_failed and r.shared[-1] == ["b"]


def test_exit_after_a_repair_by_hand_counts_as_done(monkeypatch):
    r = Round(monkeypatch, {"b": ["fails", "works"]})
    r.net_run([(connect.Target("b", "b", "ann", "virtmenu", 22), "pw", frozenset())], True)
    r.net_term.left()
    assert not r.net_failed and r.shared == [["b"]]


# ---------------------------------------------------------------- a computer that takes no passwords

def test_no_password_is_asked_for_where_none_is_taken(monkeypatch):
    """The keys come first, and then no other login is asked for: it could not get in either. After the person has let the key in there by hand, it is tried again at once."""
    tried = []

    def ssh(_address, account, _ask, secret=None, *_more, **_how):
        tried.append((account, secret))
        raise connect.in_words("Permission denied (publickey).", "x", account, 255, secret is None)
    monkeypatch.setattr(connect, "ssh", ssh)
    monkeypatch.setattr(connect.ssh_there, "make_key", lambda: ("ssh-ed25519 AAAA", False))
    monkeypatch.setattr(connect, "keys_refused", {})
    t = connect.Target("192.0.2.7", "tower", "ann", "virtmenu", 22)
    for _ in range(2):
        with pytest.raises(connect.Trouble) as e:
            connect.one(t, "pw", set(), lambda _text: None)
        assert e.value.kind == "nopassword" and e.value.kind not in connect_pages.ASKS_LOGIN
    assert tried == [("virtmenu", None), ("ann", None), ("ann", "pw")] * 2


@pytest.mark.parametrize("manager", ["virtmenu", "root", "ann"])
def test_the_command_for_the_other_computer(manager):
    key = "ssh-ed25519 AAAAC3+/x= virtmenu o'neil@tower;reboot"
    command = connect.by_hand(connect.Target("x", "x", "ann", manager, 22), key)
    assert subprocess.run(["sh", "-n", "-c", command], capture_output=True, check=False).returncode == 0
    assert command.count("'") == 2 and "\n" not in command and ";reboot" not in command and "ssh-ed25519 AAAAC3+/x= " in command
    assert ("useradd" in command) == (manager == "virtmenu") and ("libvirt root" not in command)


def test_a_changed_key_is_said_in_plain_words_with_the_way_out():
    """libvirt passes on ssh's whole warning. The page of that computer has to say what it means, and offer what net_trust() asks about."""
    import types

    from virtmenu import host_pages
    uri = "qemu+ssh://root@pc.local/system"
    err = "Cannot recv data: @@@@@@@@\n@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed.: Connection reset by peer"
    w = types.SimpleNamespace(data={uri: err}, hosts={uri: types.SimpleNamespace(label="pc.local")}, poll_now=lambda: None, net_trust=lambda _u: None, go=lambda _n: None)

    def texts(x):
        out = [x.get_text()] if hasattr(x, "get_text") else []
        return out + [t for c in (x.get_children() if hasattr(x, "get_children") else ()) for t in texts(c)]
    said = " ".join(texts(host_pages.HostPages.page_hosterr(w, uri)))
    assert "new installation" in said and "Trust its new key" in said and "@@@" not in said
    w.data[uri] = "Connection refused"
    assert "Trust" not in " ".join(texts(host_pages.HostPages.page_hosterr(w, uri)))
