"""The debug report has to work when something else does not."""
import re
from pathlib import Path

from virtmenu import debug, glass, link

HERE = Path(debug.__file__).parent


def test_a_part_that_fails_does_not_stop_the_report():
    def broken():
        raise AttributeError("no such thing")
    assert debug.part(lambda: "fine") == "fine"
    assert "AttributeError: no such thing" in debug.part(broken)


def test_what_the_report_asks_of_the_picture_is_there():
    asked = set(re.findall(r"p\.area\.(\w+)", (HERE / "gpu_pages.py").read_text()))
    assert "renderer" in asked
    code = Path(glass.__file__).read_text()
    assert all(re.search(rf"self\.{name}\b", code) for name in asked)


def test_a_picture_over_the_network_can_be_described():
    m = link.LinkMemory(1, first=False)
    assert "over the private network" in debug.picture_state("", 0, m)
