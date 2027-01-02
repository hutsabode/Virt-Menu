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


def test_boot_messages_keep_the_cards_driver_and_the_end(tmp_path, monkeypatch):
    """The report has what the VM's own driver said about the card, only from the last start, however much came after it."""
    from virtmenu import bootlog, debug
    old = ["BdsDxe: loading Boot0001", "[    1.0] amdgpu: from the start before"]
    new = ["BdsDxe: loading Boot0001", "[    2.0] amdgpu 0000:09:00.0: probe failed with error -22", *[f"[    3.0] amdgpu: line {i}" for i in range(1000)],
           "[    4.0] usb 1-1: new device", *[f"end {i}" for i in range(60)]]
    monkeypatch.setattr(bootlog, "read", lambda uuid, start=0: ("\r\n".join(old + new).encode(), 0))
    text = debug.boot_messages("u")
    assert "probe failed with error -22" in text and "end 0\n" in text and "end 59" in text
    assert "the start before" not in text and "usb 1-1" not in text and len(text.splitlines()) < 470


def test_boot_messages_that_are_not_there(monkeypatch):
    from virtmenu import bootlog, debug

    def none(uuid, start=0):
        raise FileNotFoundError(2, "No such file or directory")
    monkeypatch.setattr(bootlog, "read", none)
    assert debug.boot_messages("u") == "(No such file or directory)"
