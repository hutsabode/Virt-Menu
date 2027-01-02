"""A VM whose helper came from the Deskflow CD had no card on the private network. Move Programs refused it in one line of text, and that looked like a program that hangs."""
import ast
import types

import pytest

from virtmenu import gpu, programs_pages, programs_report, share_pages


class Window(share_pages.SharePages):
    """Only what connect_vm() asks of the program's window."""
    def __init__(self, yes=(True, True), out="READY\n"):
        self.answers, self.out, self.ran, self.said, self.off, self.wall_addresses = list(yes), out, [], [], [], {"u": (5, "")}
        self.hosts = {gpu.URI: types.SimpleNamespace(xml=lambda _u: "<domain/>")}

    vm = lambda self, _uri, _uuid: {"name": "box", "state": "running"}              # noqa: E731
    ask = lambda self, *_a: self.answers.pop(0)                                     # noqa: E731
    message = lambda self, text, *_a: self.said.append(text)                        # noqa: E731
    finish_picture = lambda self, _uri, uuid, helper, _then: self.off.append((uuid, helper))        # noqa: E731

    def root_steps(self, _title, steps, done):
        self.ran += [args for args, _data in steps]
        done(self.out)


@pytest.mark.parametrize("yes, out, came, ran, off, said", [
    ((True,), "READY\n", [True], 1, [], []),
    ((False,), "READY\n", [False], 0, [], []),                          # nothing is made without the person's yes
    ((True, True), "x\nRESTART\n", [], 1, [("u", False)], []),          # the helper is there, so only the restart is left
    ((True, False), "RESTART\n", [], 1, [], ["Not finished yet"])])
def test_the_card_is_made_alone_and_the_helper_stays(yes, out, came, ran, off, said):
    w, got = Window(yes, out), []
    w.connect_vm(gpu.URI, "u", got.append)
    assert got == came and w.ran == [["share", "u"]] * ran and w.off == off and w.said == said
    assert ("u" in w.wall_addresses) == (not ran), "the old answer must not count on"


@pytest.mark.parametrize("state, number, known, lacks", [
    ("running", None, (1, ""), True), ("running", None, (1, "10.213.77.5"), False), ("running", 0, (1, ""), False), ("running", None, None, False), ("shut off", None, (1, ""), False)])
def test_only_a_missing_card_is_offered(state, number, known, lacks):
    app = types.SimpleNamespace(vm=lambda *_a: {"state": state}, wall_addresses={"u": known} if known else {})
    assert programs_pages.ProgramsPages.programs_unlinked(app, types.SimpleNamespace(owner="u", number=number)) == lacks
    assert not programs_pages.ProgramsPages.programs_unlinked(app, types.SimpleNamespace(owner=None, number=None)), "this computer's own monitor"


def carry_out(app, state, found):
    """carry_out() of the page alone, with what it uses, because the page itself needs a display."""
    tree = ast.parse(open(programs_pages.__file__, encoding="utf-8").read())
    page = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "page_programs")
    page.body = [n for n in page.body if isinstance(n, ast.FunctionDef) and n.name in ("connect_first", "carry_out")] + ast.parse("return carry_out").body
    page.decorator_list, page.args.args = [], [ast.arg(a) for a in ("self", "state", "tell", "look", "name_of", "opened")]
    page.args.defaults = []
    space = dict(vars(programs_pages))
    exec(compile(ast.fix_missing_locations(ast.Module([page], [])), "page", "exec"), space)
    state.update(found=found, windows=[], busy=False, gone=False, joining=False, fresh=set(state["goals"]))
    return space["page_programs"](app, state, app.told.append, lambda: None, str, app.is_open)


class App:
    def __init__(self, answer):
        self.answer, self.told, self.boxes, self.offered, self.lent, self.lent_over = answer, [], [], [], {}, {}

    vm = lambda self, *_a: {"name": "fedora", "state": "running"}                   # noqa: E731
    programs_unlinked = lambda self, m: m.number is None                            # noqa: E731
    programs_monitor = lambda self, m, told: "fedora isn't on the private network." if m.number is None else ""     # noqa: E731
    on = True
    is_open = lambda self: self.on                                                 # noqa: E731
    programs_around = lambda self: ""                                               # noqa: E731
    programs_lack = lambda self, _m: []                                             # noqa: E731
    message = lambda self, *words: self.boxes.append(words)                         # noqa: E731
    desk_extras = lambda self: {}                                                   # noqa: E731

    def connect_vm(self, _uri, uuid, then, _more):
        self.offered.append(uuid)
        then(self.answer)


def test_a_no_is_asked_once_and_the_refusal_stands_in_a_window():
    app, state = App(False), {"goals": {1: types.SimpleNamespace(key="k")}}
    carry_out(app, state, [types.SimpleNamespace(key="k", owner="u", number=None, mine="")])()
    assert app.offered == ["u"] and app.boxes == [("Nothing was moved", "fedora isn't on the private network.")] and not state["busy"]


def test_after_a_yes_the_move_goes_on_by_itself(monkeypatch):
    app, state, m = App(True), {"goals": {1: types.SimpleNamespace(key="k")}}, types.SimpleNamespace(key="k", owner="u", number=None, mine="")
    later = []
    app.lent = {("u", 0): (programs_pages.DESK, None)}                              # its loan is on the way
    monkeypatch.setattr(programs_pages, "GLib", types.SimpleNamespace(timeout_add=lambda _ms, fn: later.append(fn)))
    go = carry_out(app, state, [m])
    go()
    assert state["joining"] and len(later) == 1 and not app.boxes
    go()
    assert app.offered == ["u"], "a second press while it waits starts nothing"
    m.number = 0                                # the helper has called
    later.pop()()
    assert not state["joining"] and state["busy"], "the move has begun"


def test_turned_off_while_a_vm_is_awaited_nothing_moves(monkeypatch):
    app, state, later = App(True), {"goals": {1: types.SimpleNamespace(key="k")}}, []
    monkeypatch.setattr(programs_pages, "GLib", types.SimpleNamespace(timeout_add=lambda _ms, fn: later.append(fn)))
    m = types.SimpleNamespace(key="k", owner="u", number=None, mine="")
    go = carry_out(app, state, [m])
    go()
    app.on, m.number = False, 0                 # Move was pressed again, and then the helper calls
    later.pop()()
    go()
    assert not state["joining"] and not state["busy"] and not later and not app.boxes


def test_what_would_not_go_is_not_tried_again_by_the_next_drop():
    """While Move is on, each drop starts a move. One that failed would otherwise open its window with the reason each time."""
    app, state = App(False), {"goals": {1: types.SimpleNamespace(key="k")}}
    go = carry_out(app, state, [types.SimpleNamespace(key="k", owner="u", number=None, mine="")])
    go()
    go()
    assert len(app.boxes) == 1 and 1 in state["goals"]


def test_an_error_nobody_thought_of_frees_the_page():
    """The page stayed busy for good then, and every further drag was ignored without a word."""
    app, state = App(False), {"goals": {1: types.SimpleNamespace(key="k")}}
    app.desk_extras = lambda: 1 / 0
    carry_out(app, state, [types.SimpleNamespace(key="k", owner="u", number=0, mine="")])()
    assert not state["busy"] and app.boxes and "division" in app.boxes[0][1]


def test_a_log_that_selinux_hides_is_explained(monkeypatch):
    agent = types.SimpleNamespace(system=lambda: ("linux", "Fedora"), run=lambda *_a, **_k: (127, "/bin/sh: line 1: journalctl: command not found", ""))
    monkeypatch.setattr(programs_report.guest, "Agent", lambda _dom: agent)
    monkeypatch.setattr(programs_report.debug, "part", lambda _fn: "card")
    assert "security doesn't let" in programs_report.inside(None)


def test_after_a_move_the_vm_is_asked_whether_the_programs_can_be_seen(monkeypatch):
    """The log said that there was no trouble, while the programs were on a screen that showed nothing of them."""
    said = {"a": "locked", "b": "", "c": None}

    def unseen(dom):
        if dom == "d":
            raise RuntimeError("no agent")
        return said[dom]
    monkeypatch.setattr(programs_pages.virtual_screen, "unseen", unseen)
    app = types.SimpleNamespace(vm=lambda _uri, u: {"name": u.upper()} if u != "gone" else None, hosts={gpu.URI: types.SimpleNamespace(dom=lambda u: u)}, bg=lambda fn, done, failed=None: done(fn()))
    told = []
    programs_pages.ProgramsPages.programs_seen(app, ["a", "b", "c", "d", "gone"], told.append)
    assert len(told) == 1 and told[0].startswith("A: the screen is locked") and "B:" not in told[0] and "C:" not in told[0]
    programs_pages.ProgramsPages.programs_seen(app, ["b"], told.append)
    assert len(told) == 1
