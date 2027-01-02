"""Parts of the window are read just before they are used, see virtmenu/ahead.py. Each test that installs that does it in a program of its own, because it can't be taken back."""
import ast
import os
import subprocess
import sys

import pytest

pytest.importorskip("gi")
import virtmenu  # noqa: E402
from virtmenu import ahead  # noqa: E402

FOLDER = os.path.dirname(virtmenu.__file__)
TREES = {f[:-3]: ast.parse(open(os.path.join(FOLDER, f), encoding="utf-8").read()) for f in sorted(os.listdir(FOLDER)) if f.endswith(".py")}


def alone(code):
    """What this prints in a program of its own, in which ahead.install() has run."""
    begin = f"import sys; sys.path.insert(0, {os.path.dirname(FOLDER)!r})\nfrom virtmenu import ahead\nahead.install()\n"
    got = subprocess.run([sys.executable, "-W", "ignore", "-c", begin + code], capture_output=True, text=True, timeout=60)
    assert not got.returncode, got.stderr
    return got.stdout.split()


def test_the_window_reads_much_less_at_its_start():
    pytest.importorskip("libvirt")
    said = alone("import virtmenu.app\nprint(*(n for n in ('numpy', 'OpenGL.GL') if n in sys.modules), sum(ahead.rests(m) for k, m in sys.modules.items() if k.startswith('virtmenu.')))")
    assert len(said) == 1 and int(said[0]) > 60


def test_what_does_something_for_others_is_read_at_once():
    """A file that hangs something into another one, or into Python, does so when it is read. If it were put off, that would be missing until somebody happens to use the file."""
    harmless = {"require_version", "exit"}      # app.py names all versions itself
    for name, tree in TREES.items():
        if name in ahead.AT_ONCE or name in ("ssh_there", "settings_backup", "ui"):     # those two only change what is their own
            continue
        for x in tree.body:
            if isinstance(x, ast.Expr) and isinstance(x.value, ast.Call):
                called = x.value.func
                assert getattr(called, "attr", getattr(called, "id", "")) in harmless, f"{name}.py, line {x.lineno}: does it have to be in ahead.AT_ONCE?"
            if isinstance(x, ast.Assign):
                for t in x.targets:
                    root = t
                    while isinstance(root, (ast.Attribute, ast.Subscript)):
                        root = root.value
                    if root is not t and isinstance(root, ast.Name):
                        own = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))} | {y.id for n in tree.body if isinstance(n, ast.Assign) for y in n.targets if isinstance(y, ast.Name)}
                        assert root.id in own, f"{name}.py, line {x.lineno}: does it have to be in ahead.AT_ONCE?"


def test_every_version_is_named_by_the_window():
    """Files are read in any order now. The first one that uses a library without having said which version would get the newest."""
    def versions(tree):
        return {tuple(a.value for a in n.args) for x in tree.body if isinstance(x, ast.Expr) for n in [x.value] if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "require_version" and all(isinstance(a, ast.Constant) for a in n.args)}
    named = {tuple(e.value for e in t.elts) for n in TREES["app"].body if isinstance(n, ast.For) for t in n.iter.elts}
    of_all = set().union(*(versions(t) for t in TREES.values()))
    assert {v for v in of_all if v[0] in {n for n, _v in named}} <= named
    assert {v[0] for v in of_all if v[1] in ("3.0", "2.91", "4")} <= {n for n, _v in named}


def test_the_files_that_need_numbers_are_known():
    use = {name for name, tree in TREES.items() for n in tree.body if isinstance(n, ast.Import) and any(a.name == ahead.NUMBERS for a in n.names)}
    assert use == set(ahead.WITH_NUMBERS)


def test_a_page_brings_what_it_can_need_next_and_never_during_a_film():
    said = alone("""
import types
from gi.repository import GLib
from virtmenu import wire, scancodes, zips
page = types.ModuleType("page"); page.a, page.b = scancodes, wire; sys.modules["page"] = page
busy = [True]; ahead.WAIT = 10
a, loop = ahead.Ahead(lambda: busy[0]), GLib.MainLoop()
def turn():
    GLib.timeout_add(100, loop.quit); loop.run()
a.page("page"); turn(); print(ahead.rests(scancodes), ahead.rests(wire))
busy[0] = False
a.page("page"); print(ahead.rests(scancodes)); turn(); print(ahead.rests(scancodes), ahead.rests(wire), ahead.rests(zips))
""".replace("zips", "wheel_root"))
    assert said == ["True", "True", "True", "False", "False", "True"]


def test_a_setting_counts_in_a_file_that_is_read_later():
    said = alone("""
from virtmenu import tuning, all_off, qemu_screen
tuning.apply({"qemu_screen.DOZE": 33})
print(ahead.rests(all_off), qemu_screen.DOZE)
tuning.apply({}); print(qemu_screen.DOZE, next(s.usual for s in tuning.every() if s.name == "qemu_screen.DOZE"))
""")
    assert said == ["True", "33", "10", "10"]
