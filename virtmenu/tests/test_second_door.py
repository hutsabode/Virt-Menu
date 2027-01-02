"""Installing Deskflow over a Linux VM's text console. The VM's side says what a real Fedora 45 said. See virtmenu/second_door.py."""
import base64
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from types import SimpleNamespace as N

import pytest

from virtmenu import bootlog, core, second_door


class Vm:
    """The far end of the console: answers what is typed, as agetty, login and a shell do."""
    sudo = disc = True
    code, said = 0, ""

    def __init__(self, signed_in=False, lang="Password: "):
        self.out, self.state, self.lang, self.typed = b"", "shell" if signed_in else "off", lang, []

    def read(self, _seconds):
        got, self.out = self.out, b""
        return got

    def say(self, text):
        self.out += text.encode()

    def write(self, data):
        self.typed.append(data)
        line = data.rstrip(b"\r").decode()
        if self.state == "off" or "\x04" in line:
            self.state = "name"
            self.say("\r\n\x1b[1mFedora Linux 45\x1b[0m\r\n\r\nlocalhost login: ")
        elif self.state == "shell" and not line:
            self.say("\r\n[t@localhost ~]$ ")
        elif self.state == "name" and not line:
            self.say("\r\nlocalhost login: ")
        elif self.state == "name":
            self.state = "secret"
            self.say(f"{line}\r\n{self.lang}")
        elif self.state == "secret":
            self.state = "shell" if line == "right one" else "name"
            self.say("\r\nLast login: Fri Jan  1 00:10:01 on hvc0\r\n\x1b]0;t@localhost\x07[t@localhost ~]$ " if line == "right one" else "\r\nLogin incorrect\r\n\r\nlocalhost login: ")
        elif self.state == "shell":
            assert line.startswith('exec sh -c "$(echo ')
            self.state = "asks"
            self.say(line + "\r\n@@secret@@\r\n" if self.sudo else line + "\r\n@@nosudo@@\r\n")
        elif self.state == "asks":
            assert line == "right one"
            self.say("@@begin@@\r\nInstalling\r\n" + self.said + f"@@ended {self.code}@@\r\n" if self.disc else "@@nodisc@@\r\n")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(second_door, "SIGN_IN", 0.3)
    monkeypatch.setattr(second_door, "BOOT", 0.3)


def install(vm, password="right one"):
    lines = []
    return second_door.Talk(vm, lines.append).install("t", password), lines


@pytest.mark.parametrize("lang", ["Password: ", "Passwort: ", "密码："])
def test_all_goes_well(lang):
    assert install(Vm(lang=lang)) == ("", ["Installing"])


def test_a_sign_in_that_was_left_open():
    assert install(Vm(signed_in=True))[0] == ""


def test_without_the_internet_the_helper_counts():
    vm = Vm()
    vm.code, vm.said = 1, "Not installed: qemu-guest-agent spice-vdagent. The reason is above.\r\n"
    assert install(vm)[0] == "qemu-guest-agent spice-vdagent"


@pytest.mark.parametrize("change, words", [(dict(sudo=False), "may not install"), (dict(disc=False), "CD is not in the VM"), (dict(code=1), "was not installed"),
                                           (dict(code=1, said="Not installed: spice-vdagent helper. The reason is above.\r\n"), "was not installed")])
def test_what_can_go_wrong(change, words):
    vm = Vm()
    vars(vm).update(change)
    with pytest.raises(second_door.DoorError, match=words):
        install(vm)


def test_a_wrong_password():
    vm = Vm()
    with pytest.raises(second_door.DoorError, match="name and password"):
        install(vm, "wrong")
    assert not any(b"exec" in x for x in vm.typed)


def test_a_silent_vm_and_giving_up(monkeypatch):
    real = second_door.Talk._until
    monkeypatch.setattr(second_door.Talk, "_until", lambda self, fits, _seconds, nudge=None: real(self, fits, 0.1, nudge))
    with pytest.raises(second_door.DoorError, match="doesn't ask for a name"):
        second_door.Talk(N(read=lambda _s: time.sleep(0.01) or b"", write=lambda _d: None)).install("t", "x")
    with pytest.raises(second_door.DoorError, match="Stopped"):
        second_door.Talk(Vm(), ended=lambda: True).install("t", "x")


def test_the_scripts():
    assert "'" not in second_door.ROOT                      # it stands between these
    for text in (second_door.ROOT, second_door.PERSON, f"ROOT='{second_door.ROOT}'\n{second_door.PERSON}"):
        assert subprocess.run(["sh", "-n"], input=text, text=True).returncode == 0
    vm = Vm()
    install(vm)
    sent = next(x for x in vm.typed if b"exec" in x)
    assert len(sent) < 4000 and b"@@" not in sent           # a console takes lines of 4095 letters, and the marks must not come back as an echo
    assert b"install.sh" in base64.b64decode(re.search(rb"echo (\S+)", sent)[1])


# ---- the definition

def consoles(root):
    return [c.find("target").get("type") for c in root.findall("devices/console")]


def test_the_serial_port_stays_first():
    root = ET.fromstring("<domain><uuid>u</uuid><devices><serial type='pty'><target port='0'/></serial></devices></domain>")
    assert second_door.port(root) is None and second_door.add(root) and consoles(root) == ["serial", "virtio"]
    assert not second_door.add(root) and second_door.port(root) == ""
    bootlog.keep(root)                                      # takes the entry for the serial port out and has to put it back
    assert consoles(root) == ["serial", "virtio"] and bootlog.is_kept(root)


def test_a_running_vm_names_it():
    root = ET.fromstring("<domain><devices><console type='pty'><target type='serial'/><alias name='serial0'/></console>"
                         "<console type='pty'><target type='virtio'/><alias name='console1'/></console></devices></domain>")
    assert second_door.port(root) == "console1"


@pytest.mark.parametrize("answers, yes", [(dict(os="fedora45"), True), (dict(hardware="current"), True), (dict(os="win11"), False), (dict(hardware="dos"), False)])
def test_which_new_vms_get_it(answers, yes):
    assert core.has_door(answers) == yes
    assert ("pty,target.type=virtio" in bootlog.options("u", core.has_door(answers))) == yes


# ---- the page

@pytest.fixture
def app(monkeypatch):
    pages = pytest.importorskip("virtmenu.second_door_pages")
    from virtmenu import guest
    log = []

    class App(pages.SecondDoorPages):
        desks, cfg, state, live, cards, plans, current = {}, {}, "running", "<console type='pty'><target type='virtio'/><alias name='console1'/></console>", [], {}, None
        saved = "<domain><devices/></domain>"

        def __init__(self):
            h = N(local=True, xml=lambda _u: ET.fromstring(self.saved), define=lambda r: log.append(("define", consoles(r))), bring_ours=lambda *_a: "cd", cds=lambda _u: {"sda": "cd"},
                  dom=lambda _u: N(XMLDesc=lambda _f: f"<domain><devices>{self.live}</devices></domain>"))
            self.hosts = {"here": h}

        def __getattr__(self, name):            # everything else only notes that it was called
            return lambda *a, **_k: log.append((name, *a))

        def vm(self, _uri, _uuid):
            return {"name": "fed", "state": self.state}

        def vm_gpus(self, *_a):
            return self.cards

        def report_buttons(self, *_a):
            return ()

        def gpu_plans(self):
            return self.plans

        def do(self, _title, fn, then):
            then(fn())

        def bg(self, fn, done, _doing=None, failed=None):
            try:
                done(fn())
            except second_door.DoorError as e:
                failed(e)

        def when_off(self, _uri, _uuid, then, _words):
            log.append(("off",))
            then()

        def launch(self, _uri, _uuid, then):
            log.append(("launch",))
            self.live = type(self).live
            then()

        def root_steps(self, _title, steps, done):
            log.append(("root", steps[0][0]))
            done("")

        def confirm_hand_over(self, *_a):
            return True

        def ask(self, *_a):
            log.append(("ask",))
            return True

    monkeypatch.setattr(pages.second_door, "Wire", lambda *_a: N(close=lambda: log.append(("closed",))))
    monkeypatch.setattr(pages.second_door, "Talk", lambda *_a: N(install=lambda u, p: log.append(("install", u, p)) or ""))
    monkeypatch.setattr(pages.gpu, "needs_link", lambda _x: "")
    monkeypatch.setattr(guest, "likely_system", lambda _d: "linux")
    return App(), log


def names(log):
    return [x[0] for x in log]


def test_a_vm_with_the_console_is_done_at_once(app):
    a, log = app
    a.page_fromhere("here", "u")
    a.from_here("here", "u", "t", "secret")
    assert [x for x in names(log) if x in ("ask", "off", "install", "closed", "prove_helper")] == ["install", "closed", "prove_helper"] and a.door_jobs["u"]["state"] == "done"
    a.page_fromhere("here", "u")


def test_a_vm_without_it_is_off_once_for_all(app):
    a, log = app
    a.live, a.cards = "", ["card"]
    a.from_here("here", "u", "t", "secret")
    assert [x for x in names(log) if x in ("ask", "define", "root", "off", "launch", "install")] == ["ask", "define", "root", "off", "launch", "install"]
    assert ("define", ["virtio"]) in log and ("root", ["picture", "u", "2560x1440", "direct"]) in log


def test_without_a_name_nothing_happens(app):
    a, log = app
    a.from_here("here", "u", "", "")
    assert names(log) == ["message"]


def test_a_failure_stays_on_the_page(app, monkeypatch):
    a, log = app

    def no(*_a):
        raise second_door.DoorError("wrong password")
    monkeypatch.setattr(second_door, "Talk", lambda *_a: N(install=no))
    a.from_here("here", "u", "t", "secret")
    assert a.door_jobs["u"]["state"] == "failed" and a.door_jobs["u"]["says"] == "wrong password" and ("closed",) in log
    a.page_fromhere("here", "u")


def test_the_connection_ends_although_virsh_does_not(monkeypatch):
    """virsh didn't end when it was asked to, and the page then waited forever."""
    real = second_door.subprocess.Popen
    monkeypatch.setattr(second_door.subprocess, "Popen", lambda _args, **k: real(["/bin/sh", "-c", "trap '' TERM; echo on; while :; do sleep 0.1; done"], **k))
    wire = second_door.Wire("qemu:///system", "u", "console1")
    assert b"on" in wire.read(5)
    wire.close()
    assert wire.proc.returncode == -9
