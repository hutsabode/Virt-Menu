"""The back arrow goes to the screen before this one, as it was."""
from virtmenu.trail import Trail

A, B = "vm-a", "vm-b"


class Window(Trail):
    """The part of the window that the arrow needs."""

    def __init__(self):
        self.start_trail()
        self.vms, self.current, self.detail_xml, self.desks, self.hosts = {A, B}, "vms|u", False, {}, {"u": 1}
        self.drafts, self.builds, self.nodes, self.cfg = {}, {}, {}, {"remotes": []}

        self.live, self.listing = False, "vms"

    def show_list(self, which):
        self.listing = which

    def on_main(self):
        return self.current.startswith("vms|")

    def vm(self, uri, uuid):
        return {"name": uuid, "state": "running"} if uuid in self.vms else None

    def title_of(self, node, desk):
        return node

    def may_leave(self):
        return True

    def show_tab(self):
        pass

    def up_from(self, node):
        return "vms|u"

    def go(self, node):
        before = None if self.moving else self.place()
        self.current = f"screen|u|{node.split('|')[2]}" if node.startswith("vm|") else node      # as for a VM that runs
        if not self.moving:
            self.went_from(before, False)


def walk(*nodes):
    w = Window()
    for n in nodes:
        w.go(n)
    return w


def back(w, times):
    seen = []
    for _ in range(times):
        w.go_back()
        seen.append(w.current)
    return seen


def test_step_by_step_to_the_start():
    w = walk(f"screen|u|{A}", f"hardware|u|{A}|memory", "nets|u", f"hardware|u|{B}|cpu")
    assert back(w, 5) == ["nets|u", f"hardware|u|{A}|memory", f"screen|u|{A}", "vms|u", "vms|u"]


def test_the_same_page_again_is_no_step():
    w = walk(f"hardware|u|{A}|memory", f"hardware|u|{A}|memory", f"hardware|u|{A}|memory")
    assert back(w, 1) == ["vms|u"]


def test_the_tab_is_remembered():
    w = walk(f"hardware|u|{A}|memory")
    w.detail_xml = True
    w.go("nets|u")
    w.detail_xml = False
    w.go_back()
    assert w.detail_xml


def test_a_deleted_vm_is_passed_over():
    w = walk(f"screen|u|{A}", f"screen|u|{B}", f"hardware|u|{B}|cpu", f"screen|u|{A}")
    w.vms.remove(B)
    assert w.last_place().node == "vms|u"       # not to where we are
    assert back(w, 1) == ["vms|u"]


def test_a_page_that_leads_here_again_is_passed_over():
    """The page of a VM that was off shows its screen once it runs."""
    w = walk("nets|u")
    w.go(f"screen|u|{A}")
    w.trail.append(w.place()._replace(node=f"vm|u|{A}"))
    assert back(w, 1) == ["nets|u"]


def test_without_a_trail_it_leads_to_all_vms():
    w = walk()
    w.current = "prefs"
    assert back(w, 1) == ["vms|u"]


def computer(w):
    """The button Settings, as Menu.open_area() does it."""
    if w.current.startswith(("host|", "tune|", "prefs", "soundgraph", "pool|")):
        w.leave_computer()
    else:
        w.go("tune|running")


def test_computer_let_go_brings_back_what_was_there():
    w = Window()
    w.on_main, w.main_page = lambda: False, lambda: "screen|u|vm-b"
    w.live = True
    w.go(f"screen|u|{A}")
    computer(w)
    w.go("prefs")                                   # however many pages of Computer were open
    w.go("soundgraph")
    computer(w)
    assert w.current == f"screen|u|{A}"
    w.go_back()
    assert w.current == "soundgraph", "the arrow leads to the page of Computer that was left"
    computer(w)
    assert w.current == f"screen|u|{A}"
    w.go("nets|u")
    computer(w)
    computer(w)
    assert w.current == "nets|u", "not only a VM's screen"
    # also when an arrow has led into Computer from somewhere else
    w.go("prefs")
    w.go("nets|u")
    w.go("create|u")
    w.trail = [p for p in w.trail if p.node == "prefs"]
    w.go_back()
    assert w.current == "prefs"
    computer(w)
    assert w.current == "create|u"


def test_the_information_comes_back_as_such():
    """This VM was pressed. The page must not turn it off."""
    w = Window()
    w.live, w.listing = False, "mesh"
    computer(w)
    w.live, w.listing = True, "vms"
    computer(w)
    assert w.current == "vms|u" and not w.live and w.listing == "mesh"


def test_a_vm_that_is_gone_does_not_come_back():
    w = Window()
    w.on_main, w.main_page = lambda: False, lambda: f"screen|u|{B}"
    w.go(f"screen|u|{A}")
    computer(w)
    w.vms.discard(A)
    computer(w)
    assert w.current == f"screen|u|{B}"


def test_a_page_with_changes_stays():
    w = walk(f"screen|u|{A}", "prefs")
    w.may_leave = lambda: False
    computer(w)
    assert w.current == "prefs"


def test_a_pool_that_was_removed_is_not_opened_again():
    w = Window()
    w.data = {"u": {"pools": [{"name": "images"}]}}
    assert w.still_there("pool|u|images") and w.still_there("prefs") and w.still_there("tune|running") and w.still_there("host|u")
    assert not w.still_there("pool|u|gone") and not w.still_there("pool|v|images") and not w.still_there("host|v")
