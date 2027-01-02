"""The drives of a MeshCentral computer as folders here: what the helper gives out and what it refuses, and what is asked of it. No other computer and no folder that is mounted is needed."""
import os
import shutil
import socket
import struct
import subprocess
from types import SimpleNamespace

import pytest

pytest.importorskip("gi")

from virtmenu import far, far_drives, lend  # noqa: E402
from virtmenu.far_drives import ANEW, ASK, CHANGE, LOOK, OFF  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OK, END, MISSING, DENIED, FAILED = range(5)
text = lambda s: struct.pack(">I", len(s.encode())) + s.encode()       # noqa: E731
NOTHING = struct.pack(">I", 0)                  # nothing is said about the new file


@pytest.fixture(scope="module")
def program(tmp_path_factory):
    if not shutil.which("cc"):
        pytest.skip("no compiler here")
    out = str(tmp_path_factory.mktemp("c") / "drives_there")
    subprocess.run(["cc", "-std=gnu17", "-Wall", "-Wextra", "-Werror", "-o", out, f"{HERE}/tests/drives_there.c", "-lpthread"], check=True)
    return out


class There:
    """The helper's end, spoken to without sshfs, as somebody could who wants more than sshfs does."""

    def __init__(self, program, home, level):
        self.s, its = socket.socketpair()
        self.s.settimeout(10)
        self.p = subprocess.Popen([program, str(level)], stdin=its, env={"HOME": str(home)})
        its.close()
        assert self.get(8) == b"VMDRIVE%d" % level
        self.s.sendall(struct.pack(">IBI", 5, 1, 3))
        assert self.answer()[0] == 2

    def get(self, n):
        return self.s.recv(n, socket.MSG_WAITALL)

    def answer(self):
        body = self.get(struct.unpack(">I", self.get(4))[0])
        return body[0], body[5:]

    def ask(self, kind, *parts):
        """(kind of answer, its contents), or the number for how it went."""
        body = struct.pack(">BI", kind, 7) + b"".join(parts)
        self.s.sendall(struct.pack(">I", len(body)) + body)
        kind, rest = self.answer()
        return struct.unpack(">I", rest[:4])[0] if kind == 101 else (kind, rest)

    def names(self, path):
        handle = self.ask(11, text(path))[1]
        out = []
        while (got := self.ask(12, handle)) != END:
            data, at = got[1], 4
            for _ in range(struct.unpack(">I", data[:4])[0]):
                n = struct.unpack(">I", data[at:at + 4])[0]
                out.append(data[at + 4:at + 4 + n].decode())
                at += 4 + n
                at += 4 + struct.unpack(">I", data[at:at + 4])[0]
                at += 4 + (28 if struct.unpack(">I", data[at:at + 4])[0] else 0)
        assert self.ask(4, handle) == OK
        return sorted(out)

    def close(self):
        self.s.close()
        return self.p.wait(5)


@pytest.fixture
def home(tmp_path):
    d = tmp_path / "home"
    (d / "sub").mkdir(parents=True)
    (d / "a.txt").write_text("hello")
    (d / "far").symlink_to("/etc/hostname")
    (d / "sub" / "up").symlink_to("../../outside")
    return d


@pytest.fixture
def there(program, home):
    all_ = []

    def start(level):
        all_.append(There(program, home, level))
        return all_[-1]
    yield start
    for t in all_:
        assert t.close() == 0                   # it has not crashed


def test_it_lists_and_reads(there, home):
    t = there(LOOK)
    assert {"Home", "Computer"} <= set(t.names("/")) and t.names("/Home") == ["a.txt", "far", "sub"]
    handle = t.ask(3, text("/Home/a.txt"), struct.pack(">I", 1), NOTHING)[1]
    assert t.ask(5, handle, struct.pack(">QI", 1, 100))[1] == text("ello") and t.ask(5, handle, struct.pack(">QI", 5, 100)) == END
    (home / "many").mkdir()
    for n in range(450):
        (home / "many" / str(n)).touch()
    assert len(t.names("/Home/many")) == 450


def test_look_only_is_kept_at_the_other_computer(there, home):
    """Whatever somebody sends, not only what sshfs would."""
    t = there(LOOK)
    for flags in (2, 3, 8, 16, 1 | 8, 1 | 16, 1 | 4):
        assert t.ask(3, text("/Home/a.txt"), struct.pack(">I", flags), NOTHING) == DENIED
    handle = t.ask(3, text("/Home/a.txt"), struct.pack(">I", 1), NOTHING)[1]
    size = struct.pack(">IQ", 1, 0)
    assert t.ask(6, handle, struct.pack(">Q", 0), text("X")) == DENIED and t.ask(10, handle, size) == DENIED
    two = text("/Home/a.txt"), text("/Home/b")
    assert [t.ask(*one) for one in ((9, two[0], size), (13, two[0]), (14, two[1], NOTHING), (15, text("/Home/sub")), (18, *two), (20, text("x"), two[1]),
                                    (200, text("posix-rename@openssh.com"), *two))] == [DENIED] * 7
    assert (home / "a.txt").read_text() == "hello" and sorted(os.listdir(home)) == ["a.txt", "far", "sub"]


def test_changing(there, home):
    t = there(CHANGE)
    handle = t.ask(3, text("/Home/new"), struct.pack(">I", 2 | 8 | 16), NOTHING)[1]
    assert t.ask(6, handle, struct.pack(">Q", 2), text("xy")) == OK and t.ask(4, handle) == OK
    assert (home / "new").read_bytes() == b"\0\0xy"
    assert t.ask(18, text("/Home/new"), text("/Home/a.txt")) == FAILED and t.ask(200, text("posix-rename@openssh.com"), text("/Home/new"), text("/Home/a.txt")) == OK
    assert (home / "a.txt").read_bytes() == b"\0\0xy"
    for path in "/", "/Home", "/Computer", "/new":              # the places themselves
        assert t.ask(15, text(path)) in (DENIED, MISSING) and t.ask(14, text(path), NOTHING) in (DENIED, MISSING)


def test_no_way_around_the_places(there):
    t = there(CHANGE)
    for path in "/Home/../x", "/..", "/Home/./a.txt", "/Home//a.txt", "/Nope", "/etc/passwd", "/Home/a.txt/":
        assert t.ask(7, text(path)) == MISSING, path


def test_links_stay_links_and_lead_to_the_other_computer(there, home):
    """Taken for a folder, a link would make deleting a folder delete what it leads to. And /etc would be this computer's."""
    t = there(CHANGE)
    assert struct.unpack(">I", t.ask(7, text("/Home/far"))[1][20:24])[0] & 0o170000 == 0o120000
    link = lambda path: t.ask(19, text(path))[1][8:].split(b"\0")[0].decode()          # noqa: E731
    assert link("/Home/far") == "../Computer/etc/hostname"
    assert link("/Home/sub/up") == f"../../Computer{home}/sub/../../outside"
    assert t.ask(13, text("/Home/far")) == OK and os.path.exists("/etc")


def test_only_files_are_opened(there, home):
    """A pipe would hold up everything, and some devices do something when they are opened."""
    os.mkfifo(home / "pipe")
    assert there(CHANGE).ask(3, text("/Home/pipe"), struct.pack(">I", 1), NOTHING) == FAILED


@pytest.mark.parametrize("bad", [struct.pack(">BI", 3, 1) + struct.pack(">I", 0xffffffff), struct.pack(">BI", 5, 1) + text("longer"), struct.pack(">BI", 6, 1) + text("\0\0\0\0") + struct.pack(">QI", 0, 1 << 31),
                                 struct.pack(">BI", 10, 1) + text("\0\0\0\0") + struct.pack(">II", 0x80000000, 0xffffffff), struct.pack(">BI", 7, 1) + text("/Home/a\0b"), struct.pack(">BI", 99, 1)])
def test_what_makes_no_sense_does_no_harm(there, bad):
    t = there(CHANGE)
    t.s.sendall(struct.pack(">I", len(bad)) + bad)
    assert t.answer()[0] == 101 and "Home" in t.names("/")


# ---- this computer's end ----

def drives(level=LOOK, ask=False):
    row = {"name": "office", "cert": "", "sid": "s", "node": "n", "drives": level}
    guest = SimpleNamespace(can=lend.CAN_DRIVES, drives=None, drives_wish=0, drives_told=None, said=[])
    guest.say = lambda *a: guest.said.append(a)
    d = object.__new__(far_drives.Drives)
    d.rows, d.find, d.lender = lambda: {"1": row}, lambda _r: (None, None), lambda: SimpleNamespace(guests={far.PREFIX + "1": guest})
    d.way, d.ask, d.pictures, d.changed = lambda _n: "straight", lambda: ask, lambda level, ask: b"p" * (1 + ask), lambda: None
    d.over = lambda number, _text: row.update(drives=OFF)
    d.mounts, d.trouble, d.anew, d.relaying, d.again, d.closed = {}, {}, set(), set(), {}, False
    return d, row, guest


def test_a_wish_is_said_once_and_again_when_it_changes():
    d, row, g = drives()
    d.look("1", row)
    d.look("1", row)
    assert g.said == [(lend.DRIVES, 0, LOOK, 1 << 8, b"p")]
    row["drives"] = CHANGE
    d.press("1")
    d.look("1", row)
    assert g.said[1:] == [(lend.DRIVES, 0, CHANGE, 2 << 8 | ANEW, b"p")]
    d.ask = lambda: True
    d.look("1", row)
    assert g.said[2:] == [(lend.DRIVES, 0, CHANGE, 3 << 8 | ASK, b"pp")]


@pytest.mark.parametrize("state", [far_drives.REFUSED, far_drives.UNANSWERED, far_drives.STOPPED])
def test_only_a_yes_is_a_yes(state):
    """It is off then, also after a restart, and nobody is asked again until the person here presses a button."""
    d, row, g = drives(CHANGE, True)
    d.look("1", row)
    g.drives = state, 0 << 8 | CHANGE           # about an older wish
    d.look("1", row)
    assert row["drives"] == CHANGE
    g.drives = state, 1 << 8 | CHANGE
    d.look("1", row)
    assert row["drives"] == OFF and "office" in d.text("1")[0]


def test_an_older_helper_is_told_nothing():
    d, row, g = drives()
    g.can = 0
    d.look("1", row)
    assert not g.said and "Update" in d.text("1")[0]


@pytest.mark.parametrize("level, word", [(OFF, b"VMDRIVE2"), (LOOK, b"VMDRIVE2"), (CHANGE, b"VMDRIVE1"), (LOOK, b"VMSHOW1\0")])
def test_a_line_that_nobody_wants_is_closed(level, word):
    d, _row, _g = drives(level)
    a, b = socket.socketpair()
    b.sendall(word)
    d.came("1", a, "straight")
    assert not d.mounts and b.recv(1) == b""


def test_the_command():
    c = far_drives.Mount("bed,allow_other", "/x", LOOK, "").command()
    assert ",ro," in c[-1] and "allow_other" not in c[-1].split(",") and ",rw," in far_drives.Mount("a", "/x", CHANGE, "").command()[-1]


def test_the_name_of_the_folder():
    f = far_drives.folder_name
    assert f("office") == "office" and f("../a/b") == "a b" and f("..") == "computer" and f("a", {"a", "a (2)"}) == "a (3)"


def test_the_pictures_are_what_the_helper_takes():
    from virtmenu import far_drives_pages as pages
    for whose in "Ann", "W" * 60:
        for level in LOOK, CHANGE:
            for data, buttons in ((pages.bar(whose, level), 1), (pages.question(whose, level), 2)):
                w, h, *places = struct.unpack("<10I", data[:40])
                assert w <= 1400 and h <= 900 and len(data) == 40 + 4 * w * h
                for x, y, bw, bh in (places[:4], places[4:])[:buttons]:
                    assert bw and bh and x + bw <= w and y + bh <= h


def test_lines_for_files_are_told_from_those_for_windows():
    from virtmenu import far_lines
    for word, is_ in ((b"VMDRIVE1", True), (b"VMSHOW1\0", False)):
        a, b = socket.socketpair()
        b.sendall(word)
        assert far_lines.Lines.for_files(a) is is_ and a.recv(8) == word
