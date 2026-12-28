"""Whatever one file of the program takes from another one has to be there.

Python only notices a missing name when that very line runs. A line in a message about a failure runs so rarely that nobody sees it before a person
does. This happened when one change took a function away that another file still used."""
import ast
import glob
import os

HERE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "virtmenu")


def names_in(tree):
    """Every name that a file defines, wherever that is. Too many are no harm here: only one that is nowhere is a fault for sure."""
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.add(n.id)
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            out |= {(a.asname or a.name).split(".")[0] for a in n.names}
    return out


def test_nothing_uses_a_name_that_another_file_does_not_have():
    trees = {}
    for path in glob.glob(os.path.join(HERE, "*.py")):
        with open(path, encoding="utf-8") as f:
            trees[os.path.basename(path)[:-3]] = ast.parse(f.read())
    has, wrong = {m: names_in(t) for m, t in trees.items()}, []
    for m, tree in trees.items():
        known = {}                              # how this file calls our other files
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and n.level == 1:
                for a in n.names:
                    if n.module is None and a.name in trees:
                        known[a.asname or a.name] = a.name
                    elif n.module in trees and a.name not in has[n.module]:
                        wrong.append(f"{m}.py:{n.lineno} imports {a.name} from {n.module}")
        # A variable with the same name as a file is something else, so nothing can be said about it
        for n in ast.walk(tree):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) or isinstance(n, ast.arg):
                known.pop(n.id if isinstance(n, ast.Name) else n.arg, None)
        wrong += [f"{m}.py:{n.lineno} uses {n.value.id}.{n.attr}" for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                  and n.value.id in known and not n.attr.startswith("__") and n.attr not in has[known[n.value.id]]]
    assert not wrong
