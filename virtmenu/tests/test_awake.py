import re

from virtmenu import advice, gpu, watch


def test_cards_are_never_read_with_lspci(monkeypatch):
    """lspci wakes sleeping cards, and waits a minute for one that does not wake up."""
    asked = []
    monkeypatch.setattr(gpu, "run", lambda *a, **k: asked.append(a) or (0, ""))
    gpu.scan()
    assert not [a for a in asked if "lspci" in a[0]]


def test_names_come_from_the_list_on_the_disk():
    makers, models = gpu.pci_names((("1002", "73bf"), ("10de", "2507"), ("10de", "ffff")))
    assert "AMD" in makers["1002"] and "Navi 21" in models["1002", "73bf"] and "RTX 3050" in models["10de", "2507"]
    assert ("10de", "ffff") not in models


def test_a_card_that_does_not_wake_up_is_recognised():
    x = watch.match("vfio-pci 0000:04:00.0: not ready 65535ms after resume; giving up", "kernel")[0]
    assert x["id"] == "asleep" and x["addr"] == "0000:04:00.0" and x["fixes"][0]["go"] == "awake"
    assert watch.match("vfio-pci 0000:04:00.0: not ready 1023ms after FLR; waiting", "kernel")[0]["id"] == "reset"


def test_keeping_cards_awake(tmp_path, monkeypatch):
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    built = []
    monkeypatch.setattr(gpu, "rebuild_boot", built.append)

    class Card:
        driver, name, is_gpu = "vfio-pci", "Navi 21", True
    assert gpu.kept_awake() == "" and advice.about_sleep({"a": Card})[0]["go"] == "awake"
    assert gpu.keep_awake(True) and gpu.kept_awake() == "next" and advice.about_sleep({"a": Card}) == []
    assert not gpu.keep_awake(True) and len(built) == 1
    assert gpu.keep_awake(False) and gpu.kept_awake() == ""
    assert re.search(r"disable_idle_d3=1", gpu.AWAKE_TEXT)
