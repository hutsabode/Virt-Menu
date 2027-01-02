"""The address of a VM on the private network, asked by a timer: libvirt can be busy for seconds, and the window must not wait for it."""
from virtmenu import share_others_pages, wall_pages


class Window(share_others_pages.ShareOthersPages):
    """Only what link_known() asks for. The background work waits until the test lets it run."""
    def __init__(self):
        self.links_asked, self.links_known, self.work = set(), {}, []

    def link_address(self, _uuid):
        return "10.213.77.5"

    def bg(self, fn, done=None, _doing=None, failed=None):
        self.work.append(lambda: done(fn()))


def test_the_answer_comes_at_once_and_is_fetched_only_once_at_a_time():
    w = Window()
    assert w.link_known("u") is None and w.link_known("u") is None and len(w.work) == 1
    w.work.pop()()
    assert w.link_known("u") == "10.213.77.5" and len(w.work) == 1, "the last answer stays while a new one is fetched"


def test_the_timer_never_asks_libvirt_itself():
    import inspect
    assert "link_address" not in inspect.getsource(wall_pages.WallPages.mouse_said)
