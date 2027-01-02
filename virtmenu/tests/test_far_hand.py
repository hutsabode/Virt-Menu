"""Adding a computer to Move Programs without MeshCentral: the folder, its scripts, and what is believed of the answer."""
import base64
import os
import subprocess
import types

import pytest

pytest.importorskip("gi")

from virtmenu import connect, far, far_hand, far_hand_pages, far_lines  # noqa: E402

KIT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "far-kit")
VM = "4c4c4544-0042-3510-8051-b4c04f4a4d32"
HELPER = b"""#!/bin/sh
[ "$1 $2" = "far off" ] && { echo "DONE removed" > "$3"; exit; }
cp settings "$SEEN"; cat "$SAYS" > "$4"
"""


@pytest.fixture
def cert(tmp_path):
    return far.Keys(str(tmp_path / "its")).make().der()


def answer(cert, *more):
    return "\n".join(("VERSION 2.34.0", f"CERT {base64.b64encode(cert).decode()}", "DONE", "SYSTEM NetBSD 9.2", "NAME nb", *more))


def kit():
    return far_hand.files(b"name=Ann\nreplace=0\n", (VM,), KIT, {"linux": HELPER, "windows": b"MZ"})


def test_the_answer_is_read(cert):
    got = far_hand.understood("noise\n" + answer(cert).replace("\n", "\r\n"))
    assert got == {"cert": cert, "version": "2.34.0", "system": "NetBSD 9.2", "name": "nb"}


@pytest.mark.parametrize("text", ["", "DONE", "CERT !!!", "CERT " + base64.b64encode(b"x" * 300).decode(), "PROBLEM Run this as root."])
def test_an_answer_without_a_certificate_is_refused(text):
    with pytest.raises(connect.Trouble):
        far_hand.understood(text)


def test_it_belongs_to_somebody_else():
    with pytest.raises(far_hand.Taken) as e:
        far_hand.understood("TAKEN Bob")
    assert e.value.name == "Bob"


def test_the_folder_is_saved_and_keeps_answers(tmp_path):
    at = far_hand.save(str(tmp_path), kit())
    (tmp_path / far_hand.FOLDER / "answer-nb").write_text("x")
    assert far_hand.save(str(tmp_path), kit()) == at
    assert {"install.sh", "netbsd.sh", "install.cmd", "remove.cmd", "virtmenu-helper", "virtmenu-helper.exe", "settings", "not-these", "answer-nb"} == set(os.listdir(at))
    assert f"vm={VM}\n" in (tmp_path / far_hand.FOLDER / "not-these").read_text()
    assert open(os.path.join(at, "install.cmd"), "rb").read().count(b"\r\n") > 10         # cmd wants them


@pytest.mark.skipif(os.geteuid() != 0 or os.uname().machine != "x86_64", reason="the script is for root")
def test_ssh_sends_everything_and_brings_the_answer(tmp_path, cert, monkeypatch):
    """The real scripts in a real shell. Only ssh itself and the helper are stand-ins."""
    (tmp_path / "says").write_text("\n".join(answer(cert).split("\n")[:3]) + "\n")
    sent = []

    def ssh_run(host, account, command, put, password, port, timeout):
        sent.append((command, password))
        return subprocess.run(["sh", "-c", command], input=put, text=True, capture_output=True, env={**os.environ, "SEEN": str(tmp_path / "seen"), "SAYS": str(tmp_path / "says")})
    monkeypatch.setattr(connect, "ssh_run", ssh_run)
    boxed = kit()
    boxed["not-these"] = (b"boot=another\n", False)
    try:
        got = far_hand.over_ssh("nb", "root", "sec'ret", 22, boxed)
        assert got["cert"] == cert and got["version"] == "2.34.0" and got["system"] and got["name"]
        assert "\n" not in sent[0][0] and "sec'ret" not in sent[0][0]                      # csh wants one line, and nobody there shall read the password
        assert "replace=0" in (tmp_path / "seen").read_text()
        far_hand.over_ssh("nb", "root", "", 22, boxed, replace=True)
        assert "replace=1" in (tmp_path / "seen").read_text()
        (tmp_path / "says").write_text("TAKEN Bob\n")
        with pytest.raises(far_hand.Taken):
            far_hand.over_ssh("nb", "root", "", 22, boxed)
        with pytest.raises(connect.Trouble, match="on which virtual-virtman runs"):
            far_hand.over_ssh("nb", "root", "", 22, kit())                                 # this very computer
    finally:
        for f in ("virtual-virtman-helper",):
            if os.path.exists(p := f"/usr/local/sbin/{f}"):
                os.remove(p)
    assert not [d for d in os.listdir("/var/tmp") if d.startswith("virtual-virtman.")]     # nothing stays behind


def window(rows):
    w = types.SimpleNamespace(cfg={"far": rows}, far_lines=None, far_said="", save=lambda: None, start_lending=lambda: None, start_far=lambda: None)
    w.far_hand_added = types.MethodType(far_hand_pages.FarHandPages.far_hand_added, w)
    return w


def test_an_added_computer_gets_a_row_that_far_lets_in(cert):
    w = window({})
    n = w.far_hand_added(far_hand.understood(answer(cert)), "", {}, ["10.0.0.1"], "Ann")
    r = w.cfg["far"][n]
    assert n == far.mark(cert) and r["name"] == "nb" and far_hand.is_by_hand(r) and base64.b64decode(r["cert"]) == cert and not r["windows"]
    other = far_hand.understood(answer(cert[:-1] + bytes([cert[-1] ^ 1])))                 # it was installed anew and has another key
    m = w.far_hand_added(other, "", {}, [], "Ann", n)
    assert list(w.cfg["far"]) == [m] != [n] and w.cfg["far"][m]["name"] == "nb"


def test_one_of_meshcentral_keeps_its_server(cert):
    w = window({far.mark(cert): {"name": "nas", "sid": "s", "node": "node//1", "system": "", "version": "2.33.0"}})
    n = w.far_hand_added(far_hand.understood(answer(cert)), "x", {}, [], "Ann")
    assert w.cfg["far"][n]["sid"] == "s" and w.cfg["far"][n]["name"] == "nas" and w.cfg["far"][n]["version"] == "2.34.0"


def test_nobody_looks_for_its_meshcentral_server():
    st = far_lines.State()
    lines = types.SimpleNamespace(of=lambda _n: st, itself=lambda *_: False, door=types.SimpleNamespace(port=47790), find=lambda _r: pytest.fail("it has none"))
    far_lines.Lines.look(lines, "1", {"node": far_hand.NODE + "1", "name": "nb"}, 0)
    assert "47790" in st.trouble and "MeshCentral" not in st.trouble


@pytest.mark.parametrize("said", ["ssh: connect to host nb port 22: Connection refused", "root@nb: Permission denied (publickey,password).", "root@nb: Permission denied (publickey)."])
def test_without_ssh_the_folder_is_named_and_no_ubuntu_command(monkeypatch, said):
    monkeypatch.setattr(connect, "ssh_run", lambda *_a: subprocess.CompletedProcess([], 255, "", said))
    with pytest.raises(connect.Trouble, match="Save the folder") as e:
        far_hand.over_ssh("nb", "root", "pw", 22, kit())
    assert "apt" not in str(e.value) and "{" not in str(e.value)
