"""The command line inside a VM: the prompt's line editing, and what is asked of the guest agent."""
import base64
import subprocess
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("gi")
from virtmenu import terminal  # noqa: E402
from virtmenu.gpu import GpuError  # noqa: E402


def typed(*keys):
    shown, out = [], []
    lines = terminal.Lines(shown.append)
    for k in keys:
        out += list(lines.type(k))
    return out, lines


def test_a_line_can_be_edited():
    assert typed("dirx\x7f\r")[0] == ["dir"]
    assert typed("ac\x1b[Db\r")[0] == ["abc"]
    assert typed("bc\x1b[Ha\x1b[Fd\r")[0] == ["abcd"]
    assert typed("xabc\x1b[1~\x1b[3~\r")[0] == ["abc"]
    assert typed("junk\x03")[0] == ["\x03"]


def test_history_and_pasted_lines():
    out, lines = typed("one\r", "two\r", "\x1b[A\x1b[A\r", "\x1b[A\x1b[A\x1b[B\r")
    assert out[:3] == ["one", "two", "one"]
    lines = terminal.Lines(lambda _t: None)
    assert next(lines.type("a\rb\r")) == "a" and lines.rest == "b\r"


def test_the_folder_is_kept_apart_from_the_output():
    assert terminal.split("a\nb\n@@virtmenu@@/tmp\n", "/root") == ("a\nb", "/tmp")
    assert terminal.split("cut off", "/root") == ("cut off", "/root")


@pytest.mark.parametrize("cwd,cmd,out,where", [("/", "cd usr; echo 'a  \"b\"'", 'a  "b"', "/usr"), ("/usr", "false; ls /nothere-x", "nothere-x", "/usr"),
                                               ("/usr", "printf no-newline", "no-newline", "/usr")])
def test_a_linux_line(cwd, cmd, out, where):
    got = subprocess.run(["/bin/sh", "-c", terminal.LINE, "sh", cwd, cmd], capture_output=True, text=True).stdout
    text, folder = terminal.split(got, cwd)
    assert out in text and folder == where


class Agent:
    def __init__(self, out):
        self.out, self.files, self.calls = out, {}, []

    def run(self, *args, wait=0):
        self.calls.append(args)
        return 0, ""

    def write(self, data, path):
        self.files[path] = data.decode()

    def call(self, cmd, **a):
        self.calls.append((cmd, a))
        return dict(pid=7) if cmd == "guest-exec" else {"exited": True, "exitcode": 0, "out-data": base64.b64encode(self.out).decode()}


def test_a_windows_line_goes_through_a_file_as_it_was_typed():
    p = terminal.LinePane.__new__(terminal.LinePane)
    p.agent, p.win, p.cwd, p.file, p.ended, p.pid = Agent(b"hi\r\n\r\n@@virtmenu@@C:\\Users\r\n"), True, "C:\\", "F.cmd", False, None
    out = p.run('dir "C:\\Program Files" | find "x"')
    assert terminal.split(out, "C:\\") == ("hi", "C:\\Users")
    assert '\r\ndir "C:\\Program Files" | find "x"\r\n' in p.agent.files["F.cmd"] and 'cd /d "C:\\"' in p.agent.files["F.cmd"]


def test_which_port_the_console_is():
    vm = lambda t: ET.fromstring(f"<domain><devices>{t}</devices></domain>")
    assert terminal.port_of(vm('<console type="pty"><target type="serial" port="0"/></console>')) == "/dev/ttyS0"
    assert terminal.port_of(vm('<console type="pty"><target type="virtio" port="0"/></console>')) == "/dev/hvc0"
    assert terminal.port_of(vm("")) == ""
    root = vm("")
    terminal.add_channel(root)
    assert terminal.has_channel(root)


def test_dos_gets_the_right_keys():
    sent = []

    class Dom:
        def sendKey(self, _set, _ms, keys, _n, _flags):
            sent.append(keys)
    terminal.type_into(Dom(), "\nctty com1\n")
    assert sent[0] == [28] and sent[1:5] == [[46], [20], [20], [21]] and sent[9] == [2] and sent[-1] == [28]


def test_the_key_of_the_vm_is_taken_from_its_answer():
    from virtmenu import winssh
    key = "ssh-ed25519 " + "A" * 68
    assert winssh.host_key(f"warning\r\nHOSTKEY {key} nt authority\\system@PC\r\n") == key
    with pytest.raises(GpuError):
        winssh.host_key("something else")


@pytest.mark.parametrize("line,seen,young,console,shows", [
    ("connected", False, False, True, "wait"),          # it is there and only slow
    ("disconnected", True, False, False, "wait"),       # it answered before, so it is not missing
    ("disconnected", False, True, False, "wait"),       # the VM is just starting
    ("disconnected", False, False, True, "console"),    # none, but one can sign in on the serial port
    ("disconnected", False, False, False, "help"), ("", True, True, False, "help"), ("", False, False, True, "console")])
def test_the_warning_comes_only_when_something_is_missing(line, seen, young, console, shows):
    assert terminal.without_agent(line, seen, young, console) == shows


def test_an_agent_that_is_slow_or_old_is_still_found(monkeypatch):
    import libvirt

    from virtmenu import guest
    dom = type("Dom", (), {"XMLDesc": lambda _s, _f: f"<domain><devices><channel><target name='{terminal.CHANNEL}' state='{state}'/></channel></devices></domain>"})()
    answers = []

    def call(_self, cmd, *_a, **_k):
        got = answers.pop(0) if answers else None
        if got != cmd:
            raise libvirt.libvirtError("no answer")
        return {"id": "ubuntu", "pretty-name": "Ubuntu"} if cmd == "guest-get-osinfo" else {}
    monkeypatch.setattr(guest.Agent, "call", call)
    monkeypatch.setattr(guest.time, "sleep", lambda _s: None)
    state = "connected"
    answers[:] = ["", "", "guest-get-osinfo"]
    assert guest.patient_system(dom) == ("linux", "Ubuntu")
    answers[:] = ["", "guest-ping", ""]
    assert guest.patient_system(dom) == ("linux", "Linux")
    assert guest.patient_system(dom, 0) is None
    state = "disconnected"
    answers[:] = ["", "", "guest-get-osinfo"]
    assert guest.patient_system(dom) is None and len(answers) == 2       # asked once, and no waiting
