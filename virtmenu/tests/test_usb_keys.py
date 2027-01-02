"""The newest pairing of a Bluetooth device goes along with the adapter."""
import json
import os
import re

import pytest

from virtmenu import gpu, usb_door, usb_keys

OLD, NEW, NEWER = "0123456789abcdef" * 2, "fedcba9876543210" * 2, "00112233445566778899aabbccddeeff"
PAIR = "a0b1c2d3e4f5 112233445566"
INFO = """[General]
Name=Headset
Key=not this one

[LinkKey]
Key={}
Type=4
PINLength=0

[LongTermKey]
Key=AAAABBBBCCCCDDDDAAAABBBBCCCCDDDD
"""


@pytest.fixture
def linux(tmp_path, monkeypatch):
    """This computer, with one paired headset. Calls real shells. linux(): the whole file."""
    monkeypatch.setattr(gpu, "ROOT", str(tmp_path))
    usb_keys.allow(True)
    f = tmp_path / "var/lib/bluetooth/A0:B1:C2:D3:E4:F5/11:22:33:44:55:66/info"
    f.parent.mkdir(parents=True)
    f.write_text(INFO.format(OLD.upper()))
    f.chmod(0o600)
    return f


class Windows:
    """What reg.exe says and does."""
    def __init__(self, key):
        self.key, self.calls = key, []

    def __call__(self, program, args, text):
        self.calls.append((program, *args))
        for k in re.findall(r"/v 112233445566 /t REG_BINARY /d (\w+) /f", text):
            self.key = k
        base = "HKEY_LOCAL_MACHINE\\" + usb_keys.WINDOWS[5:]
        return f"\r\n{base}\r\n\r\n{base}\\a0b1c2d3e4f5\r\n    112233445566    REG_BINARY    {self.key.upper()}\r\n    MasterIRK    REG_BINARY    {NEWER}\r\n\r\n{base}\\a0b1c2d3e4f5\\c0ffee000001\r\n    LTK    REG_BINARY    {NEWER}\r\n"


def test_only_the_classic_key_is_read_and_changed(linux):
    assert usb_keys.read(usb_keys.here) == {PAIR: OLD}
    usb_keys.write(usb_keys.here, {PAIR: NEW, "a0b1c2d3e4f5 999999999999": NEW})
    assert linux.read_text() == INFO.format(NEW.upper()) and linux.stat().st_mode & 0o777 == 0o600
    assert not (linux.parent.parent / "99:99:99:99:99:99").exists()     # nobody is paired with something that they never saw


def test_windows(linux):
    w = Windows(OLD)
    assert usb_keys.read(w, "windows") == {PAIR: OLD}           # and neither the adapter's own key nor those of Low Energy
    usb_keys.write(w, {PAIR: NEW}, "windows")
    assert w.key == NEW and not any(NEW in part for call in w.calls for part in call)


def test_the_newest_pairing_goes_along(linux):
    """This computer, then Windows, where the headset is paired again, and back. Then the other way round."""
    w = Windows(NEW)
    usb_keys.leaves("here", usb_keys.here)
    w.key = OLD[::-1]                           # an older pairing of Windows
    assert usb_keys.comes("win", w, "windows") == 1 and w.key == OLD
    w.key = NEW                                 # the person forgets the headset there and pairs it again
    usb_keys.leaves("win", w, "windows")
    assert usb_keys.comes("here", usb_keys.here) == 1 and NEW.upper() in linux.read_text()
    usb_keys.leaves("here", usb_keys.here)
    assert usb_keys.comes("win", w, "windows") == 0 and w.key == NEW


def test_a_pairing_that_nobody_saw_is_not_overwritten(linux):
    """Paired in Windows, which was then shut down, so that nobody could ask it."""
    w = Windows(OLD)
    usb_keys.leaves("win", w, "windows")
    w.key = NEW
    assert usb_keys.comes("win", w, "windows") == 0 and w.key == NEW
    assert usb_keys.comes("here", usb_keys.here) == 1 and NEW.upper() in linux.read_text()


def test_the_keys_stay_with_root(linux, caplog):
    caplog.set_level("DEBUG")
    usb_keys.quietly(usb_keys.leaves, usb_keys.HERE)
    path = gpu.P(usb_keys.STORE)
    assert OLD in open(path).read() and os.stat(path).st_mode & 0o777 == 0o600 and os.stat(os.path.dirname(path)).st_mode & 0o777 == 0o700
    assert caplog.text and OLD not in caplog.text.lower()

    def bad(*_a):
        raise ValueError(OLD)
    usb_keys.quietly(bad, usb_keys.HERE)
    assert OLD not in caplog.text.lower()


def test_a_vm_through_its_agent(linux, monkeypatch):
    asked = []

    class Fake(usb_keys.Inside):
        def call(self, what, **args):
            asked.append((what, args))
            return {"guest-get-osinfo": dict(id="ubuntu"), "guest-exec": dict(pid=1), "guest-exec-status": {"exited": True, "out-data": usb_keys.base64.b64encode(f"KEY /var/lib/bluetooth/A0:B1:C2:D3:E4:F5/11:22:33:44:55:66/info {NEW}\n".encode()).decode()}}[what]
    monkeypatch.setattr(usb_keys, "Inside", Fake)
    usb_keys.quietly(usb_keys.leaves, "vm-1", None)
    assert json.load(open(gpu.P(usb_keys.STORE)))[PAIR]["key"] == NEW and "usb_keys" in usb_door.PARTS

    def off(*_a, **_k):
        raise usb_keys.Quiet("no agent")
    monkeypatch.setattr(Fake, "call", off)
    assert usb_keys.quietly(usb_keys.comes, "vm-1", None) is None


def test_a_vm_that_started_with_the_adapter_does_not_make_its_old_key_the_newest(linux):
    w = Windows(NEW)
    usb_keys.leaves("here", usb_keys.here)
    usb_keys.has("win", w, "windows")           # it was never asked, and only has the adapter since its start
    assert usb_keys.comes("here", usb_keys.here) == 0
    w.key = NEWER                               # paired again there
    usb_keys.has("win", w, "windows")
    assert usb_keys.comes("here", usb_keys.here) == 1 and NEWER.upper() in linux.read_text()


def test_nothing_is_read_without_a_yes(linux):
    """It is the person's decision, and a no also takes away what was noted."""
    usb_keys.quietly(usb_keys.leaves, usb_keys.HERE)
    store, asked = gpu.P(usb_keys.STORE), []
    assert os.path.exists(store)
    usb_keys.allow(False)
    assert not os.path.exists(store) and not usb_keys.allowed()
    assert usb_keys.quietly(lambda *_a: asked.append(1), usb_keys.HERE) == 0 and not asked and not os.path.exists(store)
    usb_keys.allow(False)                       # once more does no harm
