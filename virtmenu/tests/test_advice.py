"""The page of the warnings: what it says and in which order."""
import os
import sys
import types

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
pytest.importorskip("gi")
try:
    from virtmenu import advice
except (ImportError, ValueError):
    pytest.skip("needs GTK", allow_module_level=True)

VM = """<domain><name>w</name><uuid>1</uuid>
<metadata><l:libosinfo xmlns:l="http://libosinfo.org/xmlns/libvirt/domain/1.0"><l:os id="http://microsoft.com/win/11"/></l:libosinfo></metadata>
<memory unit="GiB">3</memory><vcpu>8</vcpu><os firmware="efi"><type machine="q35">hvm</type></os><devices>
<disk type="file" device="disk"><source file="%s"/><target dev="vda"/></disk></devices></domain>"""


class Host:
    uri, ended = "test:///default", [5, 1]

    def __init__(self, disk):
        self.disk = disk

    def xml(self, _uuid):
        return advice.core.ET.fromstring(VM % self.disk)

    def dom(self, _uuid):
        return types.SimpleNamespace(state=lambda: self.ended)


def test_a_crash_is_told():
    h = Host("/nowhere/a.qcow2")
    assert not any("crashed" in t["text"] for t in advice.about_vm(h, "1", True, 64, 8))
    h.ended = [5, 3]
    assert any("crashed at its last run" in t["text"] and t["go"].startswith("vmdebug|") for t in advice.about_vm(h, "1", True, 64, 8))


def test_most_important_first_and_nothing_twice():
    t = [advice.tip("good", "a"), advice.tip("bad", "b"), advice.tip("caution", "c"), advice.tip("caution", "c")]
    assert [x["text"] for x in advice.sorted_tips(t)] == ["b", "c", "a"]
    assert advice.counted(advice.sorted_tips(t)) == "1 problem, 1 warning, 1 check passed"
    assert "nothing" in advice.counted([])


def test_what_is_wrong_with_a_vm(tmp_path):
    texts = [x["text"] for x in advice.about_vm(Host(tmp_path / "gone.qcow2"), "1", True, 4, 4)]
    for words in ("is not there", "takes 3 GiB", "more processor threads", "TPM", "Secure Boot", "needs 4 GiB"):
        assert sum(words in t for t in texts) == 1, words
    (tmp_path / "here.qcow2").write_text("")
    texts = [x["text"] for x in advice.about_vm(Host(tmp_path / "here.qcow2"), "1", True, 64, 16)]
    assert not any("not there" in t or "more processor" in t or "takes" in t for t in texts)
    assert advice.about_vm(Host(tmp_path / "gone.qcow2"), "1", False, 4, 4) == []        # nothing is known about another computer


def test_a_vm_whose_sound_crackles_is_told_where_the_repair_is(monkeypatch):
    """VMs made before the reserve was right keep the old value until somebody chooses PipeWire once more."""
    sounds = '<audio id="1" type="pipewire"><output latency="%s"/></audio></devices>'
    monkeypatch.setattr(Host, "uri", advice.gpu.URI)
    monkeypatch.setattr(advice.sound, "look", lambda kind: ("", ""))        # as where PipeWire runs
    monkeypatch.setattr(advice.gpu, "scan", dict)
    for reserve, told in (("10000", True), (str(advice.sound.RESERVE), False)):
        monkeypatch.setattr(Host, "xml", lambda _s, _u, r=reserve: advice.core.ET.fromstring(VM.replace("</devices>", sounds % r) % "/nowhere"))
        tips = [t for t in advice.about_vm(Host(""), "1", True, 64, 8) if "may crackle" in t["text"]]
        assert bool(tips) == told and all(t["go"].endswith("|sound") for t in tips)


def test_a_card_that_was_added_elsewhere_counts(monkeypatch):
    """virtual-virtman's plan had no card, but the VM's definition did. The advice said "No graphics card is ticked" beside a list that named the card."""
    class Enough(Exception):
        """What was asked for is known, and the rest of the advice needs a real computer."""
    def review(plan, _devs):
        raise Enough(plan["devices"])
    have, card = advice.made.have, types.SimpleNamespace(is_gpu=True, name="RTX 3050", addr="0000:01:00.0")
    monkeypatch.setattr(advice.made, "have", lambda root: {**have(root), "cards": ["0000:01:00.0"]})
    monkeypatch.setattr(advice.compat, "check", lambda *_a: ([], []))
    monkeypatch.setattr(advice.gpu, "scan", lambda: {"0000:01:00.0": card})
    monkeypatch.setattr(advice.gpu, "load_plans", lambda: {"1": {"devices": [], "window": True}})
    monkeypatch.setattr(advice.gpu, "review", review)
    here = Host("")
    here.uri = advice.gpu.URI
    with pytest.raises(Enough) as e:
        advice.about_vm(here, "1", True, 64, 8)
    assert e.value.args[0] == ["0000:01:00.0"]
