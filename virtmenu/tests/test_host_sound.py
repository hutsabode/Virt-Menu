"""The sound of this computer itself."""
import os
import types

import pytest

from virtmenu import gpu, host_sound

ALL = ("pipewire", "wireplumber", "pipewire-pulse")


@pytest.fixture
def pc(monkeypatch, tmp_path):
    """A computer whose sound can be set: running programs, installed packages, outputs, devices."""
    s = types.SimpleNamespace(run=ALL, have=ALL, out=["Speakers"], cards=" 0 [Generic        ]: HDA-Intel - HD-Audio Generic\n      at 0xfc500000 irq 100\n", files={})
    monkeypatch.setattr(os, "getuid", lambda: 1000)
    monkeypatch.setattr(host_sound, "mine", lambda names: {n: [1] if n in s.run else [] for n in names})
    monkeypatch.setattr(host_sound, "installed", lambda p: p in s.have)
    monkeypatch.setattr(host_sound, "outputs", lambda: s.out)
    monkeypatch.setattr(host_sound, "read", lambda p, default="": s.cards if p == "/proc/asound/cards" else s.files.get(p, default))
    s.vm = False
    monkeypatch.setattr(host_sound, "in_vm", lambda: s.vm)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(host_sound, "libjack", lambda: "pipewire")
    monkeypatch.setattr(host_sound.shutil, "which", lambda _n: "/usr/bin/apt-get")
    return s


def test_sound_that_works_is_left_alone(pc):
    for extra in ((), ("jackd",)):
        pc.run = (*ALL, *extra)
        got = host_sound.look()
        assert got["fix"] == "" and not any(level == "warn" for level, *_ in got["rows"])


@pytest.mark.parametrize("run, have, out, fix", [
    (("pulseaudio",), (), [], "switch"), (("pulseaudio", "pipewire", "wireplumber"), ALL, [], "switch"), (("pipewire",), ("pipewire",), None, "switch"),
    ((), ALL, None, "start"), (ALL, ALL, [], "again"), (ALL, ALL, None, "")])
def test_what_has_to_be_done(pc, run, have, out, fix):
    pc.run, pc.have, pc.out = run, have, out
    assert host_sound.look()["fix"] == fix


def test_no_device_is_no_fault(pc):
    pc.cards, pc.out = "", []
    got = host_sound.look()
    assert got["fix"] == "" and "reserved for a VM" in got["rows"][-1][2]


def apt(monkeypatch, text, code=0):
    calls = []

    def run(cmd, **_o):
        calls.append(cmd)
        return types.SimpleNamespace(returncode=code, stdout=text, stderr="E: no")
    monkeypatch.setattr(host_sound.subprocess, "run", run)
    return calls


def test_only_pulseaudio_may_go(monkeypatch):
    apt(monkeypatch, "Remv pulseaudio-utils [17]\nRemv pulseaudio [17]\nInst pipewire-alsa (1.6)\nInst pipewire-audio (1.6)\n")
    assert host_sound.switch_plan() == dict(add=["pipewire-alsa", "pipewire-audio"], remove=["pulseaudio-utils", "pulseaudio"])
    apt(monkeypatch, "Remv pulseaudio [17]\nRemv ubuntu-desktop [1]\nInst pipewire-audio (1.6)\n")
    with pytest.raises(gpu.GpuError, match="ubuntu-desktop"):
        host_sound.switch_plan()
    apt(monkeypatch, "", 100)
    with pytest.raises(gpu.GpuError, match="apt update"):
        host_sound.switch_plan()


def test_switch_and_back(monkeypatch, tmp_path):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    with pytest.raises(gpu.GpuError):
        host_sound.change("off")
    apt(monkeypatch, "Remv pulseaudio [17]\nInst pipewire-audio (1.6)\n")
    host_sound.change("on")
    assert host_sound.before() == dict(add=["pipewire-audio"], remove=["pulseaudio"])
    calls = apt(monkeypatch, "")
    host_sound.change("on")                     # a second time must not forget what was there
    assert host_sound.before()["remove"] == ["pulseaudio"]
    calls = apt(monkeypatch, "Remv pipewire-audio [1.6]\nInst pulseaudio (17)\n")
    host_sound.change("off")
    assert calls[-1] == ["apt-get", "install", "-y", "-q", "pulseaudio", "pipewire-audio-"] and host_sound.before() == {}


def test_commands_of_the_session(monkeypatch):
    monkeypatch.setattr(host_sound, "mine", lambda names: {})
    calls = apt(monkeypatch, "", 1)
    host_sound.in_session(["systemctl --user stop pulseaudio.socket"])
    with pytest.raises(gpu.GpuError):
        host_sound.in_session(host_sound.AGAIN)
    assert len(calls) == 2


def test_jack_is_offered_only_when_pipewire_runs(pc, monkeypatch):
    assert not host_sound.look()["jack"]
    monkeypatch.setattr(host_sound, "libjack", lambda: "")
    got = host_sound.look()
    assert got["jack"] and got["fix"] == "" and not any(r[0] == "warn" for r in got["rows"])
    pc.run = ("pulseaudio",)
    assert not host_sound.look()["jack"]


def test_changed_settings_are_named(monkeypatch, tmp_path):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "etc/pulse").mkdir(parents=True)
    (tmp_path / "etc/pulse/default.pa").write_text("load-module mine\n")
    (tmp_path / "etc/pulse/daemon.conf").write_text("")
    apt(monkeypatch, " /etc/pulse/default.pa d41d8cd98f00b204e9800998ecf8427e\n /etc/pulse/daemon.conf d41d8cd98f00b204e9800998ecf8427e\n")
    assert host_sound.own_settings() == ["/etc/pulse/default.pa"]


def test_inside_a_vm(pc):
    assert host_sound.look()["quick"] == ""
    pc.vm = True
    assert host_sound.look()["quick"] == "on"
    host_sound.set_quick(True)
    assert host_sound.look()["quick"] == "off" and host_sound.is_quick()
    host_sound.set_quick(False)
    assert not host_sound.is_quick()
    pc.cards = ""
    got = host_sound.look()
    assert got["quick"] == "" and "ICH9" in got["rows"][-1][2]
