"""This computer's driver lets go of a USB device before a VM gets it, and comes back afterwards."""
import os

import pytest

pytest.importorskip("libvirt")
from virtmenu import gpu, usb, usb_driver  # noqa: E402

INTEL = "8087:0032"


@pytest.fixture
def pc(tmp_path, monkeypatch):
    """A made-up /sys with devices whose drivers come and go as the kernel's do. pc.calls has what was run."""
    class Pc:
        calls = []

        def plug(self, port, ids, driver, dev=3):
            base = tmp_path / "sys/bus/usb/devices" / port
            base.mkdir(parents=True)
            for name, text in zip(("idVendor", "idProduct", "busnum", "devnum"), (*ids.split(":"), "1", str(dev))):
                (base / name).write_text(text)
            for i in (0, 1):
                (base / f"{port}:1.{i}").mkdir()
                os.symlink(base / f"{port}:1.{i}", base.parent / f"{port}:1.{i}")       # the kernel lists the parts beside the devices as well
            self.give(port, driver)

        def give(self, port, driver):
            """The driver takes a whole device, or with "" it is let go of."""
            for part in (tmp_path / "sys/bus/usb/devices" / port).glob("*:*"):
                if os.path.lexists(part / "driver"):
                    os.unlink(tmp_path / "sys/bus/usb/drivers" / os.path.basename(os.readlink(part / "driver")) / part.name)
                    os.unlink(part / "driver")
                if driver:
                    folder = tmp_path / "sys/bus/usb/drivers" / driver
                    folder.mkdir(parents=True, exist_ok=True)
                    os.symlink(folder, part / "driver")
                    os.symlink(part, folder / part.name)

        def run(self, *cmd, **_k):
            if cmd[0] == "sh":                  # sh -c SCRIPT sh PART FILE
                self.calls.append((cmd[4], os.path.relpath(cmd[5], tmp_path / "sys/bus/usb")))
                if cmd[5].endswith("unbind"):
                    self.give(cmd[4].partition(":")[0], "")
            else:
                self.calls.append(cmd)
                for port in [p.name for p in (tmp_path / "sys/bus/usb/devices").iterdir() if ":" not in p.name] if "-r" in cmd else ():
                    if cmd[-1] in usb_driver.ours(port).values():
                        self.give(port, "")
            return 0, ""
    got = Pc()
    got.calls = []
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    monkeypatch.setattr(gpu, "run", got.run)
    monkeypatch.setattr(gpu, "log", lambda _t: None)
    monkeypatch.setattr(usb_driver, "SETTLE", 0)
    got.path = tmp_path
    return got


def test_only_the_one_device_loses_its_driver(pc):
    pc.plug("1-9", INTEL, "btusb")
    pc.plug("1-2", "0a12:0001", "btusb")
    usb_driver.take(["1-9"])
    assert pc.calls == [("1-9:1.0", "drivers/btusb/unbind")]        # which freed the other part, too
    assert not usb_driver.ours("1-9") and usb_driver.ours("1-2") and usb_driver.waits("1-9") and not usb_driver.waits("1-2")
    pc.calls.clear()
    usb_driver.give_back()
    assert pc.calls == [("1-9:1.0", "drivers_probe"), ("1-9:1.1", "drivers_probe")] and not usb_driver.waits("1-9")


def test_a_driver_that_the_person_turned_off_stays_off(pc):
    pc.plug("1-9", INTEL, "")
    usb_driver.take(["1-9"])
    usb_driver.give_back()
    assert not pc.calls


def test_nothing_comes_back_while_a_vm_has_the_device(pc):
    """That also holds for a VM that is still booting: no system in it has set the device up, so only QEMU's open file tells."""
    pc.plug("1-9", INTEL, "btusb")
    usb_driver.take(["1-9"])
    pc.calls.clear()
    pc.give("1-9", "usbfs")
    usb_driver.give_back()
    pc.give("1-9", "")
    qemu = pc.path / "proc/77"
    (qemu / "fd").mkdir(parents=True)
    (qemu / "comm").write_text("qemu-system-x86\n")
    os.symlink("/dev/bus/usb/001/003", qemu / "fd/9")
    usb_driver.give_back()
    assert not pc.calls and usb_driver.waits("1-9")
    os.unlink(qemu / "fd/9")
    usb_driver.give_back()
    assert pc.calls and not usb_driver.taken()


def test_the_whole_driver_goes_only_when_nothing_else_needs_it(pc):
    pc.plug("1-9", INTEL, "btusb")
    usb_driver.whole(INTEL)
    usb_driver.take(["1-9"])
    assert pc.calls == [("modprobe", "-r", "btusb")]
    pc.calls.clear()
    usb_driver.give_back()
    assert pc.calls[0] == ("modprobe", "btusb")
    pc.calls.clear()
    pc.give("1-9", "btusb")
    pc.plug("1-2", "0a12:0001", "btusb")
    usb_driver.take(["1-9"])
    assert pc.calls == [("1-9:1.0", "drivers/btusb/unbind")]


HOST = type("Host", (), dict(local=True))()
ADAPTER = dict(vendor="8087", product="0032", name="Adapter", port="1-9", kinds=["Bluetooth"], on=True)


def test_without_the_password_only_bluetooth_stays_here(pc, monkeypatch):
    pc.plug("1-9", INTEL, "btusb")

    def cancelled(*_a):
        raise usb.UsbError("The password was not entered.")
    monkeypatch.setattr(usb, "as_root", cancelled)
    with pytest.raises(usb.UsbError, match="does not work in the VM. The password"):
        usb.free_driver(HOST, ADAPTER)
    assert "was not taken off" in usb.free_driver(HOST, dict(ADAPTER, kinds=["sound"]))
    assert usb.driver_back(HOST, ADAPTER) == ""         # the driver is where it was, so nobody is asked


def test_only_an_adapter_that_was_just_added_is_asked_about(pc):
    ask = lambda **k: usb.second_try(HOST, [dict(ADAPTER, **k)], ["Adapter"])
    assert ask() and not ask(kinds=["sound"]) and not ask(on=False)
    assert not usb.second_try(HOST, [ADAPTER], []) and not usb.second_try(HOST, [ADAPTER], ["Adapter"], [INTEL])
    usb_driver.whole(INTEL)
    assert not ask()
