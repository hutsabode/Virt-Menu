"""The list of hardware on the page of a new VM: a tick takes the whole IOMMU group."""
import os

import pytest

pytest.importorskip("gi")
import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("GtkSource", "4")
from gi.repository import Gtk  # noqa: E402

if not Gtk.init_check()[0]:
    pytest.skip("needs a display", allow_module_level=True)
pytest.importorskip("libvirt")
from test_gpu import Kernel, intel, nvidia  # noqa: E402
from virtmenu import gpu  # noqa: E402
from virtmenu.advice import NOTICED, AdvicePages  # noqa: E402
from virtmenu.pick_hardware import HardwarePicker  # noqa: E402

CARD, NVME, NIC, WIFI = "0000:01:00.0", "0000:02:00.0", "0000:05:00.0", "0000:06:00.0"


@pytest.fixture
def devs(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    k = Kernel(tmp_path)
    intel(k)
    nvidia(k)
    k.add(NVME, "144d:a80a", 0x0108, 9, "nvme", label="Samsung")
    k.add(NIC, "8086:15f3", 0x0200, 9, "igc", label="I225")
    k.add(WIFI, "14c3:0608", 0x0280, 10, "mt7921e", label="Wi-Fi")
    os.makedirs(tmp_path / "sys/block", exist_ok=True)
    return gpu.scan()


def test_one_click_takes_and_gives_back_the_group(devs):
    clicks = []
    p = HardwarePicker(devs, changed=lambda: clicks.append(1))
    assert not p.more.get_expanded() and p.along.get_text() == ""
    p.ticks[NVME].set_active(True)
    assert sorted(p.others()) == [NVME, NIC] and p.cards() == [] and clicks == [1]
    assert "Group 9" in p.along.get_text() and p.more.get_expanded()
    p.ticks[WIFI].set_active(True)
    p.ticks[CARD].set_active(True)
    assert p.cards() == [CARD] and p.names() == "RTX 4090, I225, Wi-Fi, Samsung"
    p.ticks[NIC].set_active(False)              # any of the group takes all of it out, and nothing else
    assert p.chosen() == [CARD, WIFI]


def test_what_was_chosen_before_is_completed(devs):
    p = HardwarePicker(devs, [NIC, "0000:99:00.0"], held={CARD: "win11"})
    assert sorted(p.others()) == [NVME, NIC] and p.more.get_expanded()
    assert "win11 has it now" in p.ticks[CARD].get_label() and all(w.get_sensitive() for w in p.ticks.values())


def test_the_warning_in_the_talk():
    class App(AdvicePages):
        talks, advised = {("draft", "ai"): (("one", "1"), ("two", None))}, None
    a = App()
    a.ai_noticed(("draft", "ai"), "careful")
    assert a.talks["draft", "ai"] == (("one", "1"), (NOTICED, "careful"), ("two", None))        # a question that waits stays the last
    a.ai_noticed(("draft", "ai"), "other")
    assert [x for x in a.talks["draft", "ai"] if x[0] == NOTICED] == [(NOTICED, "other")]
    a.ai_noticed(("draft", "ai"), "")
    assert a.talks["draft", "ai"] == (("one", "1"), ("two", None))
