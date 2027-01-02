"""Browse… on a Move screen: which window belongs to a program that was just started, and what counts as a program."""
import pytest

pytest.importorskip("gi")

from virtmenu import start_program  # noqa: E402
from virtmenu.programs import Window  # noqa: E402


def window(n, app="Calculator", key="calc", own=False):
    return Window(n, app, "", (0, 0, 9, 9), False, False, own, key)


def test_the_new_window_of_the_program_goes_and_only_once():
    a = start_program.Awaited("Calculator", "calc", [1], 100)
    assert a.find([window(1)], 101) is None             # it was open before
    assert a.find([window(1), window(3, "Mail", "mail"), window(2)], 102) == 2
    assert a.find([window(1), window(2), window(4)], 103) is None       # a second window of it, such as a question, comes by itself


def test_after_the_picture_at_the_start_comes_the_real_window():
    a = start_program.Awaited("Writer", "writer", [], 0)
    assert a.find([window(5, "Writer", "writer")], 1) == 5
    assert a.find([], 2) is None
    assert a.find([window(6, "Writer", "writer")], 3) == 6


def test_a_program_that_only_came_forward():
    """Some have one window for everything. It is taken when no new one came in time."""
    a = start_program.Awaited("Calculator", "calc", [1], 0)
    assert a.find([window(1)], start_program.HANDED - 1) is None
    assert a.find([window(1)], start_program.HANDED + 1) == 1


def test_a_program_that_nobody_knows_is_the_next_new_window():
    a = start_program.Awaited("", "", [1], 0)
    assert a.find([window(1), window(8, own=True)], 1) is None          # one of virtual-virtman itself is never meant
    assert a.find([window(1), window(2, "thing", "")], 2) == 2


def test_a_window_with_another_name_than_its_program_waits_a_moment():
    a = start_program.Awaited("Tool", "org.tool", [], 0)
    assert a.find([window(2, "python3", "python3")], 1) is None
    assert a.find([window(2, "python3", "python3")], start_program.HANDED - 1) == 2
    assert not a.over(10) and a.over(start_program.PATIENT + 1)


@pytest.mark.parametrize("data, mark, program", [(b"#!/bin/sh\n", 0o755, True), (b"\x7fELF\2", 0o755, True), (b"#!/bin/sh\n", 0o644, False), (b"\x89PNG", 0o755, False), (b"", 0o755, False)])
def test_what_is_a_program(tmp_path, data, mark, program):
    """On a Windows disk every file has the mark of a program."""
    f = tmp_path / "x"
    f.write_bytes(data)
    f.chmod(mark)
    assert start_program.runs(str(f)) == program
