"""A device that restarts goes back to whoever had it, and no driver of this computer gets it in between."""
import threading
import types

import pytest

pytest.importorskip("libvirt")
from virtmenu import gpu, usb, usb_driver, usb_ip, usb_watch  # noqa: E402

PORT, INTEL, VM = "1-9", "8087:0032", "vm-1"


@pytest.fixture
def w(tmp_path, monkeypatch):
    """The watcher with a made-up adapter in port 1-9. w.did: what it did."""
    did, dev = [], dict(n="3", here=True)
    base = tmp_path / "sys/bus/usb/devices"
    (base / PORT).mkdir(parents=True)
    (base / PORT / "devnum").write_text("3")
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(usb_watch, "put", lambda path, value: did.append((path.rsplit("/", 1)[1], value)) or True)
    monkeypatch.setattr(usb_driver, "bluetooth", lambda _p: True)
    monkeypatch.setattr(usb_driver, "model", lambda _p: INTEL if dev["here"] else ":")
    monkeypatch.setattr(usb_driver, "take", lambda ports, settle=True: did.append(("take", *ports)))
    monkeypatch.setattr(usb_driver, "give_back", lambda: did.append(("give_back",)))
    monkeypatch.setattr(usb_driver, "shut", lambda port, yes=True: did.append(("shut", port, yes)))
    monkeypatch.setattr(usb_driver, "is_shut", lambda _p: False)
    monkeypatch.setattr(usb_driver, "has_driver", lambda _n: False)
    monkeypatch.setattr(usb_driver, "ours", lambda _p: {})
    monkeypatch.setattr(usb_driver, "SETTLE", 0)
    monkeypatch.setattr(gpu, "run", lambda *_c, **_k: (0, ""))
    monkeypatch.setattr(usb_ip, "from_outside", lambda _p: False)
    monkeypatch.setattr(usb, "plugged", lambda: [])
    service = types.SimpleNamespace(lent={}, into_vm=lambda port, uuid, still: did.append(("into", port, uuid)) or True)
    got = usb_watch.Watch(service)
    monkeypatch.setattr(got, "listen", lambda: None)
    monkeypatch.setattr(got, "refresh", lambda: None)
    monkeypatch.setattr(got, "soon", lambda: None)
    got.did, got.dev, got.service_ = did, dev, service
    did.clear()
    yield got
    got.calm = 0.0


def settle():
    """Wait for the threads of the watcher, and not for those that other tests have left behind."""
    for t in threading.enumerate():
        if "Watch." in getattr(getattr(t, "_target", None), "__qualname__", ""):
            t.join(2)


def restart(w):
    w.heard("remove", "usb_interface", PORT + ":1.0")
    w.heard("remove", "usb_device", PORT)
    w.heard("add", "usb_device", PORT)
    w.heard("add", "usb_interface", PORT + ":1.0")
    settle()


def test_it_goes_back_into_its_vm(w):
    w.given(PORT, VM, INTEL, 3)
    restart(w)
    assert w.did[0] == ("drivers_autoprobe", "0")               # before it is back, or a driver here would begin with it
    assert ("into", PORT, VM) in w.did and w.did.count(("drivers_autoprobe", "1")) == 1


def test_after_remove_it_stays_out(w):
    w.given(PORT, VM, INTEL, 3)
    w.leave(PORT)
    assert ("shut", PORT, True) in w.did and PORT in usb_driver.resting()
    restart(w)
    assert not [d for d in w.did if d[0] == "into"] and ("take", PORT) in w.did


def test_another_model_in_the_port_belongs_to_nobody(w):
    w.given(PORT, VM, INTEL, 3)
    w.heard("remove", "usb_device", PORT)
    w.did.clear()
    usb_driver.model = lambda _p: "046d:c52b"                   # monkeypatch of the fixture puts it back
    w.heard("add", "usb_device", PORT)
    settle()
    assert not [d for d in w.did if d[0] == "into"] and PORT not in w.has


def test_what_restarts_without_end_is_left_alone(w):
    w.given(PORT, VM, INTEL, 3)
    for _ in range(usb_watch.ENOUGH + 1):
        restart(w)
    assert len([d for d in w.did if d[0] == "into"]) == usb_watch.ENOUGH and PORT not in w.has


def test_other_devices_get_their_drivers_meanwhile(w):
    w.given(PORT, VM, INTEL, 3)
    w.heard("remove", "usb_device", PORT)
    w.heard("add", "usb_device", "1-2")
    w.heard("add", "usb_interface", "1-2:1.0")
    assert w.did[-2:] == [("drivers_probe", "1-2"), ("drivers_probe", "1-2:1.0")]
    w.did.clear()
    w.loud()                                    # and once more at the end, for a driver that had to be loaded first
    assert w.did == [("drivers_autoprobe", "1"), ("drivers_probe", "1-2"), ("drivers_probe", "1-2:1.0")]


def test_a_message_of_the_kernel():
    assert usb_watch.told(b"add@/devices/x\0ACTION=add\0DEVPATH=/devices/x\0SUBSYSTEM=usb\0")["SUBSYSTEM"] == "usb"
