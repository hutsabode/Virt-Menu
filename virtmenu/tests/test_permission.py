"""The administrator's password is typed once: the root program that stays, see permission.py. A script stands in for pkexec here, and another one for virtmenu-gpu."""
import json
import os
import shutil
import subprocess
import sys
import threading
import time

import pytest

from virtmenu import gpu, permission

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """A keeper that is on, for a person who is not root. The scripts note each start in the file asked. Returns (keeper, asked, the place of the word that pkexec obeys)."""
    asked, word, bin_ = tmp_path / "asked", tmp_path / "word", tmp_path / "bin"
    bin_.mkdir()
    word.write_text("yes")
    # Like the real one: 126 after Cancel, otherwise it becomes the program. "slow" waits as a person does who looks for the password
    (bin_ / "pkexec").write_text(f"""#!/bin/sh
echo "$2" >> {asked}
[ "$(cat {word})" != slow ] || sleep 0.7
[ "$(cat {word})" != no ] || {{ echo "Error: Request dismissed" >&2; exit 126; }}
PKEXEC_UID=1000 exec "$@"
""")
    tool = bin_ / "virtmenu-gpu"
    tool.write_text(f"""#!{sys.executable}
import os, socket, sys, time
sys.path.insert(0, {HERE!r})
if sys.argv[1] == "keep":
    from virtmenu import gpu, permission
    gpu.TOOL = {str(tool)!r}
    permission.serve(socket.socket(fileno=0))
elif sys.argv[1] == "echo":
    print("args", sys.argv[2:], os.environ.get("PKEXEC_UID"), flush=True)
    print("wrong", file=sys.stderr, flush=True)
    for line in sys.stdin:
        print("got", line.strip(), flush=True)
    sys.exit(7)
elif sys.argv[1] == "late":
    time.sleep(1)
    open(sys.argv[2], "w").write("done")
elif sys.argv[1] == "die":
    os.kill(os.getpid(), 9)
""")
    for f in bin_.iterdir():
        f.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_}:{os.environ['PATH']}")
    monkeypatch.setattr(gpu, "TOOL", str(tool))
    monkeypatch.setattr(permission.os, "geteuid", lambda: 1000)
    k = permission.Keeper()
    k.on = True
    monkeypatch.setattr(permission, "keeper", k)
    monkeypatch.setattr(permission, "door", k.door)
    yield k, asked, word
    k.end()


def soon(what):
    end = time.monotonic() + 5
    while not what() and time.monotonic() < end:
        time.sleep(0.02)
    return what()


def test_the_password_is_asked_once_and_the_work_looks_as_before(desk):
    k, asked, _word = desk
    assert not k.has()
    for _ in range(3):
        r = permission.run("echo", "a b", "ü\n", input="x\ny\n", capture_output=True, text=True)
        assert (r.returncode, r.stdout, r.stderr) == (7, "args ['a b', 'ü\\n'] 1000\ngot x\ngot y\n", "wrong\n")
    assert asked.read_text().split() == ["keep"] and k.has()


def test_a_talk_with_a_program_that_stays_open(desk):
    p = permission.popen("echo", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    assert p.stdout.readline().startswith("args")
    p.stdin.write("one\n")
    p.stdin.flush()
    assert p.stdout.readline() == "got one\n"
    p.stdin.close()
    assert p.stdout.read() == "" and p.wait(5) == 7


def test_two_at_once_wait_for_one_password_and_the_window_does_not_wait(desk):
    _k, asked, word = desk
    word.write_text("slow")
    began = time.monotonic()
    both = [permission.popen("echo", str(n), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for n in range(2)]
    assert time.monotonic() - began < 0.5
    assert [p.communicate(timeout=10)[0] for p in both] == ["args ['0'] 1000\n", "args ['1'] 1000\n"]
    assert asked.read_text().split() == ["keep"]


def test_cancel_is_126_and_the_next_one_asks_again(desk):
    k, asked, word = desk
    word.write_text("no")
    r = permission.run("echo", capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert r.returncode == 126 and not r.stdout and "dismissed" in r.stderr and not k.has()
    word.write_text("yes")
    assert permission.run("echo", capture_output=True, stdin=subprocess.DEVNULL).returncode == 7
    assert asked.read_text().split() == ["keep", "keep"]


def test_the_root_program_ends_with_the_window_but_not_in_the_middle_of_its_work(desk, tmp_path):
    k, asked, _word = desk
    p = permission.popen("late", str(tmp_path / "f"), stdin=subprocess.DEVNULL)
    assert soon(k.has)
    time.sleep(0.3)
    child = k.child
    k.end()
    assert not k.has() and p.wait(5) == 0 and (tmp_path / "f").read_text() == "done"
    assert soon(lambda: child.returncode is not None)
    permission.run("echo", capture_output=True, stdin=subprocess.DEVNULL)
    assert asked.read_text().split() == ["keep", "keep"]


def test_a_root_program_that_was_killed_is_started_again(desk):
    k, _asked, _word = desk
    assert permission.run("die").returncode == 128 + 9
    k.child.kill()
    k.child.wait()
    assert permission.run("echo", capture_output=True, stdin=subprocess.DEVNULL).returncode == 7


def test_many_at_once_get_their_own_answers(desk):
    out = {}

    def one(n):
        out[n] = permission.run("echo", str(n), capture_output=True, text=True, input=f"{n}\n").stdout
    threads = [threading.Thread(target=one, args=(n,)) for n in range(12)]
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    assert out == {n: f"args ['{n}'] 1000\ngot {n}\n" for n in range(12)}


def test_the_longest_argument_that_linux_allows(desk):
    assert "args" in permission.run("echo", "x" * 131000, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout


def test_each_time_and_as_root_are_as_they_were(desk, monkeypatch):
    k, _asked, _word = desk
    k.on = False
    with permission.door("a") as got:
        assert got == (["pkexec", gpu.TOOL, "a"], ())
    k.on = True
    monkeypatch.setattr(permission.os, "geteuid", lambda: 0)
    with permission.door("a") as got:
        assert got == ([gpu.TOOL, "a"], ())


def test_keep_needs_the_window(capsys):
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {HERE!r}); from virtmenu import gpu; gpu.ROOT = '/nowhere'; sys.exit(gpu.main(['keep']))"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20)
    assert r.returncode == 1 and "Only virtual-virtman's window" in r.stdout + r.stderr


def test_never_writes_a_rule_for_this_action_only_and_ask_takes_it_away(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setenv("PKEXEC_UID", str(os.getuid()))
    me = permission.asker() if os.getuid() else "root"
    monkeypatch.setattr(permission, "asker", lambda: me)
    assert not permission.never()
    assert gpu.main(["password", "never"]) == 0 and permission.never()
    permission.let(True, 'o"dd')
    rule = tmp_path / permission.RULE[1:]
    assert f"var names = {json.dumps([me, 'o' + chr(34) + 'dd'])};" in rule.read_text() and rule.stat().st_mode & 0o777 == 0o644
    if node := shutil.which("node"):            # polkit's rules are JavaScript, so the rule can be asked itself
        ask = "const r=[]; const polkit={addRule:f=>r.push(f),Result:{YES:'yes'}};" + rule.read_text() + """
            const me=%s, at=(id,user,local,active)=>String(r[0]({id},{user,local,active}));
            console.log([at('org.virtmenu.gpu',me,true,true),at('org.virtmenu.gpu.bin',me,true,true),at('org.freedesktop.policykit.exec',me,true,true),
                         at('org.virtmenu.gpu','other',true,true),at('org.virtmenu.gpu',me,false,true),at('org.virtmenu.gpu',me,true,false)].join())""" % json.dumps(me)
        assert subprocess.run([node, "-e", ask], capture_output=True, text=True).stdout.strip() == "yes,yes,undefined,undefined,undefined,undefined"
    assert gpu.main(["password", "ask"]) == 0 and not permission.never() and permission.names() == ['o"dd']
    assert gpu.main(["password", "ask", "all"]) == 0 and not rule.exists() and permission.names() == []
