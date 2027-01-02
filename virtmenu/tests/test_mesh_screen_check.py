"""The check and the restart rule for a computer with MeshCentral's agent."""
import subprocess

from virtmenu import mesh_agent, mesh_screen_check as check


def test_an_updated_nvidia_driver_is_named_in_plain_words(tmp_path):
    loaded = tmp_path / "version"
    look = lambda: check.old_driver(str(loaded), (str(tmp_path),))
    assert look() == ""                         # no such card
    loaded.write_text("580.126.09\n")
    (tmp_path / "libEGL_nvidia.so.0").touch()    # the link says nothing about the version
    assert look() == ""
    (tmp_path / "libEGL_nvidia.so.580.196").touch()
    assert "Restart this computer" in look() and "580.126.09" in look() and "580.196" in look()
    loaded.write_text("580.196\n")
    assert look() == ""


def test_the_rule_stands_beside_the_service_and_goes_again(tmp_path, monkeypatch):
    path = tmp_path / "{unit}.d" / "ours.conf"
    monkeypatch.setattr(check, "RULE", str(path))
    monkeypatch.setattr(check, "agent_unit", lambda: ("meshagent.service", "/x"))
    monkeypatch.setattr(check, "run", lambda *a, **_k: "always" if "Restart" in a else "")
    there = tmp_path / "meshagent.service.d" / "ours.conf"
    assert check.rule(True) == 0 and "Restart=always" in there.read_text()
    other = there.with_name("somebody.conf")
    other.touch()
    assert check.rule(False) == 0 and not there.exists() and other.exists()
    monkeypatch.setattr(check, "agent_unit", lambda: ("", ""))
    assert check.rule(True) == 1


def test_connect_puts_the_same_rule_beside_the_agent():
    assert check.RULE_TEXT + "RULE\n" in mesh_agent.SCRIPT
    assert subprocess.run(["sh", "-n"], input=mesh_agent.SCRIPT, text=True, check=False).returncode == 0
