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
    w = walk(f"screen|u|{A}", f"hw|u|{A}|memory", "nets|u", f"hw|u|{B}|cpu")
    assert back(w, 5) == ["nets|u", f"hw|u|{A}|memory", f"screen|u|{A}", "vms|u", "vms|u"]


def test_the_same_page_again_is_no_step():
    w = walk(f"hw|u|{A}|memory", f"hw|u|{A}|memory", f"hw|u|{A}|memory")
    assert back(w, 1) == ["vms|u"]


def test_the_tab_is_remembered():
    w = walk(f"hw|u|{A}|memory")
    w.detail_xml = True
    w.go("nets|u")
    w.detail_xml = False
    w.go_back()
    assert w.detail_xml


def test_a_deleted_vm_is_passed_over():
    w = walk(f"screen|u|{A}", f"screen|u|{B}", f"hw|u|{B}|cpu", f"screen|u|{A}")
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
