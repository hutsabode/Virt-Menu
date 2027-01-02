"""The setup of a MeshCentral server: what it writes, and what it refuses. Running it for real was tried in an Ubuntu 26.04, see NOTES.md."""
import hashlib
import json
import os
import pwd

import pytest

from virtmenu import mesh_setup


def test_the_server_can_be_run_as_a_file_of_its_own():
    """People get this file alone, too, so it must not need the rest of virtual-virtman."""
    with open(mesh_setup.__file__) as f:
        assert "from ." not in f.read()


def test_only_names_of_servers_are_taken():
    """The name goes into nginx's configuration, so nothing else may get through."""
    for good in ("mesh.example.com", "a-b.c1.example.org"):
        assert mesh_setup.NAME.fullmatch(good)
    for bad in ("", "example", "mesh.example.com; }", "-a.example.com", "a b.example.com", "mesh.example.com\n", "../x.com"):
        assert not mesh_setup.NAME.fullmatch(bad)


def test_the_site_has_no_https_until_there_is_a_certificate():
    first = mesh_setup.site("mesh.example.com", 4430)
    assert "acme-challenge" in first and "ssl" not in first
    whole = mesh_setup.site("mesh.example.com", 4430, "/c.pem", "/k.pem")
    assert "proxy_pass http://127.0.0.1:4430" in whole and "ssl_certificate /c.pem;" in whole and "330s" in whole
    assert whole.count("{") == whole.count("}") and whole.startswith(mesh_setup.MARK)


def test_the_server_is_closed_to_strangers():
    s = mesh_setup.settings("mesh.example.com", 4431)
    s = json.loads(s) if isinstance(s, str) else s
    assert s["settings"]["portBind"] == "127.0.0.1" and s["settings"]["port"] == 4431
    here = s["domains"][""]
    assert here["newAccounts"] is False and here["passwordRequirements"]["force2factor"] is True


def test_a_wildcard_certificate_covers_one_level():
    assert mesh_setup.covers("*.example.com", "mesh.example.com") and not mesh_setup.covers("*.example.com", "a.b.example.com") and not mesh_setup.covers("*.example.com", "example.com")


def test_nothing_happens_without_root(monkeypatch, capsys):
    monkeypatch.setattr(mesh_setup.os, "geteuid", lambda: 1000)
    assert mesh_setup.main(["install", "mesh.example.com"]) == 1 and "sudo" in capsys.readouterr().out


def test_the_folder_is_not_one_that_the_web_server_may_read(monkeypatch, tmp_path):
    """It stands beside the web sites and has keys and accounts in it."""
    monkeypatch.setattr(mesh_setup, "HOME", str(tmp_path / "meshcentral"))
    monkeypatch.setattr(mesh_setup, "DATA", str(tmp_path / "meshcentral" / "meshcentral-data"))
    monkeypatch.setattr(mesh_setup, "UNIT", str(tmp_path / "unit"))
    monkeypatch.setattr(mesh_setup, "run", lambda *a, **k: None)
    monkeypatch.setattr(mesh_setup, "as_user", lambda *a, **k: None)
    monkeypatch.setattr(mesh_setup.os, "chown", lambda *a: None)
    monkeypatch.setattr(mesh_setup.os, "fchown", lambda *a: None)
    monkeypatch.setattr(mesh_setup.pwd, "getpwnam", lambda _n: type("P", (), {"pw_uid": 1, "pw_gid": 1}))
    (tmp_path / "meshcentral").mkdir(mode=0o755)                                # the person may have made it already
    mesh_setup.server("mesh.example.com", 4430)
    assert (tmp_path / "meshcentral").stat().st_mode & 0o777 == 0o700
    assert (tmp_path / "meshcentral" / "meshcentral-data" / "config.json").stat().st_mode & 0o777 == 0o600


def certbot(tmp_path, monkeypatch, name, **notes):
    """A folder like certbot's, with its notes about one certificate."""
    monkeypatch.setattr(mesh_setup, "CERTBOT", str(tmp_path))
    (tmp_path / "live" / name).mkdir(parents=True)
    (tmp_path / "renewal").mkdir(exist_ok=True)
    (tmp_path / "renewal" / f"{name}.conf").write_text("[renewalparams]\n" + "".join(f"{k} = {v}\n" for k, v in notes.items() if k != "map") + notes.get("map", ""))
    return f"{tmp_path}/live/{name}/fullchain.pem"


def test_certbot_finds_its_proof_where_it_has_always_put_it(tmp_path, monkeypatch):
    """Or the certificate would run out three months after the setup."""
    crt = certbot(tmp_path, monkeypatch, "mesh.example.com", authenticator="webroot", webroot_path="/var/www/html,", map="[[webroot_map]]\nmesh.example.com = /var/www/old\n")
    assert mesh_setup.proof_for(crt, "mesh.example.com") == "/var/www/old"
    assert "root /var/www/old;" in mesh_setup.site("mesh.example.com", 4430, proof="/var/www/old")
    crt = certbot(tmp_path, monkeypatch, "b.example.com", authenticator="webroot", webroot_path="/var/www/html,")
    assert mesh_setup.proof_for(crt, "b.example.com") == "/var/www/html"
    crt = certbot(tmp_path, monkeypatch, "c.example.com", authenticator="nginx", installer="nginx")
    assert mesh_setup.proof_for(crt, "c.example.com") == mesh_setup.proof_for("/etc/ssl/own.pem", "c.example.com") == mesh_setup.PROOF


def test_the_certificate_with_the_name_comes_first(tmp_path, monkeypatch):
    certbot(tmp_path, monkeypatch, "a.example.com")
    own = certbot(tmp_path, monkeypatch, "mesh.example.com")
    assert mesh_setup.certbot_has("mesh.example.com")[0][0] == own


def test_an_old_certificate_is_renewed_and_not_asked_for_anew(tmp_path, monkeypatch):
    """Asking anew would change how certbot renews it. The certbot of a snap is used, too."""
    certbot(tmp_path, monkeypatch, "mesh.example.com", authenticator="nginx")
    said = []
    monkeypatch.setattr(mesh_setup.shutil, "which", lambda _n: None)
    monkeypatch.setattr(mesh_setup.os, "access", lambda p, _m: p == "/snap/bin/certbot")
    monkeypatch.setattr(mesh_setup, "run", lambda *a, **_k: said.append(a) or type("R", (), {"returncode": 0}))
    mesh_setup.certificate("mesh.example.com")
    assert [a[:4] for a in said] == [("/snap/bin/certbot", "renew", "--cert-name", "mesh.example.com")]


def test_a_site_that_makes_room_comes_back_as_it_was(tmp_path, monkeypatch):
    monkeypatch.setattr(mesh_setup, "REPLACED", str(tmp_path / "note"))
    monkeypatch.setattr(mesh_setup, "SITE", str(tmp_path / "meshcentral"))
    (tmp_path / "mesh").write_text("mine")
    (tmp_path / "link").symlink_to("mesh")
    note = mesh_setup.set_aside(str(tmp_path / "link"))
    assert not (tmp_path / "link").is_symlink() and (tmp_path / "mesh").read_text() == "mine"
    assert json.loads((tmp_path / "note").read_text()) == note
    mesh_setup.put_back(note)
    assert (tmp_path / "link").read_text() == "mine" and not (tmp_path / "note").exists()


def test_two_step_sign_in_is_required_until_the_person_decides_otherwise():
    def rule(s):
        return s["domains"][""]["passwordRequirements"]["force2factor"]
    first = mesh_setup.settings("mesh.example.com", 4430)
    off = mesh_setup.settings("mesh.example.com", 4430, first, False)
    assert rule(first) is True and rule(off) is False
    assert rule(mesh_setup.settings("mesh.example.com", 4430, off)) is False    # running it again leaves the choice alone
    assert rule(mesh_setup.settings("mesh.example.com", 4430, off, True)) is True


def test_linux_computers_get_the_agent_with_wayland_until_the_person_decides_otherwise():
    def listed(s):
        return s["settings"]["agentDownloads"]["manifest"]
    first = mesh_setup.settings("mesh.example.com", 4430)
    off = mesh_setup.settings("mesh.example.com", 4430, first, wayland="off")
    assert listed(first) == mesh_setup.PROJECT and listed(off) == ""         # a new server gets the agent that nobody changed
    assert listed(mesh_setup.settings("mesh.example.com", 4430, off)) == ""     # running it again leaves the choice alone
    ours = {"settings": {"agentDownloads": {"manifest": mesh_setup.WAYLAND}}}
    assert listed(mesh_setup.settings("mesh.example.com", 4430, ours)) == mesh_setup.WAYLAND        # a server with our agent keeps it until the person decides
    mine = {"settings": {"agentDownloads": {"manifest": "mine.json", "keepReleases": 1}}}
    assert mesh_setup.settings("mesh.example.com", 4430, mine)["settings"]["agentDownloads"] == mine["settings"]["agentDownloads"]


def test_our_agents_never_hold_back_newer_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(mesh_setup, "HOME", str(tmp_path))
    agents = tmp_path / "node_modules/meshcentral/agents"
    agents.mkdir(parents=True)
    assert not mesh_setup.old_agents()          # no list: nothing that ours could be laid over
    for tag, old in ((mesh_setup.OLD_AGENT, True), ("1.4.0", False)):
        (agents / "agent-defaults.json").write_text(json.dumps({"releases": [{"tag": tag, "files": [{"filename": "meshagent_x86-64"}]}]}))
        assert mesh_setup.old_agents() is old


# ------------------------------------------------ the database

def test_the_database_is_found_however_it_is_written():
    """MeshCentral takes the names in any case, a block or one line, and the built-in one when there is nothing."""
    look = mesh_setup.database_in
    assert look({}) == ("", {}) and look({"settings": {"mySQL": None}}) == ("", {})
    assert look({"settings": {"MySQL": {"Host": "db", "user": "m"}}}) == ("mysql", {"host": "db", "user": "m"})
    assert look({"settings": {"mariadb": "mariadb://m:pw@db:3307/mc"}}) == ("mariadb", {"user": "m", "password": "pw", "host": "db", "port": "3307", "database": "mc"})
    assert look({"settings": {"mongoDb": "mongodb://127.0.0.1"}})[0] == "mongodb"
    assert look({"settings": {"mySQL": {"host": "a"}, "mariaDB": {"host": "b"}}}) == ("mariadb", {"host": "b"})      # the one that MeshCentral takes


def test_only_the_database_changes_in_the_settings():
    before = {"settings": {"MySQL": {"host": "a"}, "port": 1}, "domains": {"": {"title": "Mine"}}}
    after = mesh_setup.with_database(before, "mariadb", {"host": "b"})
    assert after == {"settings": {"mariaDB": {"host": "b"}, "port": 1}, "domains": {"": {"title": "Mine"}}}
    assert mesh_setup.with_database(after)["settings"] == {"port": 1} and "MySQL" in before["settings"]


class Server:
    """A server whose commands are only written down. mine: its accounts. there: what the chosen database says about itself."""

    def __init__(self, monkeypatch, tmp_path, config=None, mine=(), there=None):
        self.ran, self.said, self.data = [], "", tmp_path / "meshcentral-data"
        self.data.mkdir()
        (self.data / "config.json").write_text(json.dumps(config or {"settings": {"port": 1}}))
        self.there = {"version": "8.4.13", "there": True, "tables": [], "ours": False, "count": {}, **(there or {})}
        for name, value in (("HOME", str(tmp_path)), ("DATA", str(self.data)), ("NEW_DB", str(self.data / "new.json")), ("USER", None), ("driver", lambda _n: None),
                            ("dump_tool", lambda _k, c: c), ("look_into", lambda _w: self.there), ("accounts", lambda: list(mine)), ("run", self.run), ("mesh_command", self.command)):
            monkeypatch.setattr(mesh_setup, name, value)

    def run(self, *args, **_k):
        self.ran.append(args)
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    def command(self, *args):
        self.ran.append(args)
        return self.said

    def kind(self):
        return mesh_setup.database_in(json.loads((self.data / "config.json").read_text()))[0]


WAY = {"host": "db", "port": "3306", "user": "m", "password": "pw", "database": "mc"}
FULL = {"tables": ["main"], "ours": True, "count": {"user": 1, "node": 5}}


def test_nobody_is_asked_about_the_database_unless_they_choose(monkeypatch, tmp_path):
    s = Server(monkeypatch, tmp_path, mine=["user//a"])
    assert mesh_setup.database("") is False and mesh_setup.database("builtin") is False and not s.ran


def test_two_servers_with_accounts_are_never_mixed(monkeypatch, tmp_path):
    s = Server(monkeypatch, tmp_path, mine=["user//a"], there=FULL)
    with pytest.raises(mesh_setup.Stop, match="can't be joined"):
        mesh_setup.database("existing", WAY)
    assert s.kind() == "" and not s.ran
    assert mesh_setup.database("existing", WAY, take=True) and s.kind() == "mysql"
    assert ("--nedbtodb",) not in s.ran                                         # theirs is used as it is, and nothing is put into it


def test_a_new_server_goes_on_with_what_the_database_has(monkeypatch, tmp_path):
    s = Server(monkeypatch, tmp_path, there={**FULL, "version": "11.8.6-MariaDB-5"})
    assert mesh_setup.database("existing", WAY) and s.kind() == "mariadb"


def test_the_database_of_another_program_is_left_alone(monkeypatch, tmp_path):
    s = Server(monkeypatch, tmp_path, there={"tables": ["main", "posts"]})
    with pytest.raises(mesh_setup.Stop, match="another program"):
        mesh_setup.database("existing", WAY, take=True)
    assert s.kind() == "" and not s.ran


def test_a_move_that_loses_something_is_taken_back(monkeypatch, tmp_path):
    """MeshCentral says "Done" also when the database refused, so the numbers decide."""
    s = Server(monkeypatch, tmp_path, mine=["user//a"], there={"tables": ["main"], "ours": True})
    s.said = "Done. 2 record(s), 0 event(s), 0 power change(s), 0 stat(s)."
    (s.data / "meshcentral.db").write_text('{"_id":"user//a","type":"user"}\n{"_id":"node//1","type":"node"}\n{"_id":"node//1","$$deleted":true}\nnot json\n')
    before = (s.data / "config.json").read_text()
    with pytest.raises(mesh_setup.Stop, match="Not everything"):
        mesh_setup.database("existing", WAY)
    assert (s.data / "config.json").read_text() == before and s.ran[-1] == ("systemctl", "start", "meshcentral")
    assert any(r[0] == "cp" for r in s.ran)                                     # the copy was made before anything else
    s.there["count"] = {}
    s.said = "Done. 1 record(s), 0 event(s), 0 power change(s), 0 stat(s)."
    looks = iter([{**s.there}, {**s.there, "count": {"user": 1}, "events": 0, "power": 0}])
    monkeypatch.setattr(mesh_setup, "look_into", lambda _w: next(looks))
    assert mesh_setup.database("existing", WAY) and s.kind() == "mysql"


def test_a_new_password_keeps_what_the_person_added(monkeypatch, tmp_path):
    s = Server(monkeypatch, tmp_path, {"settings": {"mySQL": {"host": "db", "port": 3306, "user": "m", "password": "old", "database": "mc", "ssl": {"x": 1}}}}, ["user//a"], FULL)
    assert mesh_setup.database("existing", WAY)
    way = mesh_setup.database_in(json.loads((s.data / "config.json").read_text()))[1]
    assert way["password"] == "pw" and way["ssl"] == {"x": 1}


def test_a_name_that_would_be_a_command_is_refused(monkeypatch, tmp_path):
    s = Server(monkeypatch, tmp_path)
    for bad in ("a;drop", "a b", "a`", "é"):
        with pytest.raises(mesh_setup.Stop):
            mesh_setup.database("existing", {**WAY, "database": bad})
        with pytest.raises(mesh_setup.Stop):
            mesh_setup.database("new", {"database": bad})
    assert not s.ran


def test_the_password_of_the_database_is_in_no_draft():
    from virtmenu import later
    assert "db_password" in later.SECRET


def test_what_nobody_chose_stays_as_it_is_on_a_server_that_is_here():
    """Someone who only wants another database must not get two-step sign-in back by accident."""
    here = mesh_setup.settings("mesh.example.com", 4431, two_step=False, wayland="off")
    again = mesh_setup.settings("mesh.example.com", 4431, here)
    assert again["domains"][""]["passwordRequirements"]["force2factor"] is False and again["settings"]["agentDownloads"]["manifest"] == ""


def test_a_server_keeps_the_agent_that_it_has_until_the_person_chooses(tmp_path, monkeypatch):
    """Until 1.125.0, virtual-virtman brought an agent that it had changed. Now it doesn't, and a server with it must not lose it by an update or by another change of its settings."""
    monkeypatch.setattr(mesh_setup, "DATA", str(tmp_path))
    monkeypatch.setattr(mesh_setup, "USER", pwd.getpwuid(os.getuid()).pw_name)
    (tmp_path / "agents").mkdir()
    file, note = tmp_path / "agents/meshagent_x86-64", tmp_path / "agents/.virtmenu"
    for newer in (False, True):
        monkeypatch.setattr(mesh_setup, "old_agents", lambda newer=newer: not newer)
        file.write_bytes(b"ours")
        note.write_text(hashlib.sha384(b"ours").hexdigest() + "\n")
        mesh_setup.hand_out(mesh_setup.WAYLAND)
        assert file.read_bytes() == b"ours" and note.exists()
        assert mesh_setup.hand_out(mesh_setup.WAYLAND) is False  # so the server isn't even restarted
        for other in (mesh_setup.PROJECT, ""):
            file.write_bytes(b"ours")
            note.write_text(hashlib.sha384(b"ours").hexdigest() + "\n")
            assert mesh_setup.hand_out(other) is True and not file.exists() and not note.exists()
            file.write_bytes(b"mine")                           # one that the person put there stays in any case
            mesh_setup.hand_out(other)
            assert file.read_bytes() == b"mine"


def test_the_program_brings_no_agent_of_its_own():
    here = os.path.dirname(os.path.dirname(os.path.abspath(mesh_setup.__file__)))
    assert not [f for _d, _s, names in os.walk(here) for f in names if f.startswith("meshagent")]


def test_updates_can_be_turned_off_and_on_again():
    new = mesh_setup.settings("mesh.example.com", 4430)
    assert new["settings"]["selfUpdate"] is False and "myServer" not in new["domains"][""]
    new["settings"]["SelfUpdate"] = new["settings"].pop("selfUpdate") or True       # a person's own spelling
    off = mesh_setup.settings("mesh.example.com", 4430, new, updates="off")
    assert off["settings"]["selfUpdate"] is False and "SelfUpdate" not in off["settings"]
    assert off["domains"][""]["myServer"] == {"Backup": True, "Restore": True, "Upgrade": False, "ErrorLog": True, "Console": True, "Trace": True, "Config": True}
    assert mesh_setup.settings("mesh.example.com", 4430, off) == off                 # without a choice it stays
    again = mesh_setup.settings("mesh.example.com", 4430, off, updates="auto")
    assert again["settings"]["selfUpdate"] is True and "myServer" not in again["domains"][""]


def test_what_the_person_hid_on_the_servers_page_stays_hidden():
    own = {"domains": {"": {"myserver": {"backup": True, "upgrade": True}}}}
    d = mesh_setup.settings("mesh.example.com", 4430, own, updates="off")["domains"][""]
    assert d["myserver"] == {"Backup": True, "Restore": False, "Upgrade": False, "ErrorLog": False, "Console": False, "Trace": False, "Config": False}
    hidden = {"domains": {"": {"myServer": False}}}
    assert mesh_setup.settings("mesh.example.com", 4430, hidden, updates="button")["domains"][""]["myServer"] is False
