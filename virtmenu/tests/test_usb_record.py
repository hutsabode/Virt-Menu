"""The record of what happened to the USB devices."""
import types

import pytest

pytest.importorskip("libvirt")
from virtmenu import debug, usb_door, usb_far, usb_record  # noqa: E402

ROW = dict(vendor="8087", product="0032", port="1-9", dev=5, name="AX210", has=True, later=True, on=True, here=True, other="", disk="")


def test_the_kernels_lines_are_only_those_about_usb(monkeypatch):
    lines = ["Dec 30 10:00:01.000001 pc kernel: usb 1-9: new full-speed USB device number 5", "Dec 30 10:00:01.100000 pc kernel: EXT4-fs mounted",
             "Dec 30 10:00:01.200000 pc virtmenu-gpu[1]: USB: 1-9 has restarted, and its VM has it again", "Dec 30 10:00:02.000000 pc kernel: Bluetooth: hci0: Reading Intel version command failed (-110)"]
    monkeypatch.setattr(debug, "sh", lambda *_a, **_k: "\n".join(lines))
    assert debug.usb_record().splitlines() == [lines[0], lines[2], lines[3]]


def test_half_a_message_about_a_disk_is_not_among_them(monkeypatch):
    lines = ["Dec 31 23:07:26.000001 pc systemd-sysv-generator[7]: SysV service lacks a unit file", " " * 50 + "res 40/00:01:00:00:00/00:00:00:00:00/00 Emask 0x4 (timeout)"]
    monkeypatch.setattr(debug, "sh", lambda *_a, **_k: "\n".join(lines))
    assert debug.usb_record() == "(nothing yet)"


def test_every_side_is_in_it_and_one_that_fails_does_not_hide_the_others(monkeypatch):
    asked = []

    def ask(order, _wait=0):
        asked.append(order)
        if order["do"] == "at":
            raise usb_door.Said("trouble", "The service there does not know that order.")
        return dict(text="serial=ABCDEF123 at 192.168.1.7")
    monkeypatch.setattr(usb_door, "ask", ask)
    monkeypatch.setattr(usb_record, "inside", lambda _dom: 1 / 0)
    host = types.SimpleNamespace(local=True, name="desk", dom=lambda _u: None)
    text = usb_record.whole(host, "vm-1", [ROW, dict(ROW, port="1-2", far=dict(kind="ssh", title="tower"))])
    assert "8087:0032  port 1-9  number 5  AX210: in this VM" in text and "(on tower)" in text
    assert "is older and keeps no record" in text and "ZeroDivisionError" in text
    assert "ABCDEF123" not in text and "192.168.1.7" not in text
    assert asked[1]["way"]["title"] == "tower" and usb_far.HERE


def test_the_vm_is_asked_in_its_own_way(monkeypatch):
    from virtmenu import guest
    ran = []

    class Agent:
        def __init__(self, dom):
            self.kind = dom.kind

        def system(self):
            return self.kind

        def run(self, *args, **_k):
            ran.append(args)
            return 0, "Code 10  Intel Wireless Bluetooth"
    monkeypatch.setattr(guest, "Agent", Agent)
    dom = lambda kind, on=True: types.SimpleNamespace(isActive=lambda: on, kind=kind)
    assert "Code 10" in usb_record.inside(dom(("windows", "Windows 11"))) and "powershell" in ran[0][0]
    assert usb_record.inside(dom(("linux", "Ubuntu"))).startswith("Ubuntu") and ran[1][0] == "/bin/sh"
    assert "agent" in usb_record.inside(dom(None)) and "off" in usb_record.inside(dom(None, on=False))
