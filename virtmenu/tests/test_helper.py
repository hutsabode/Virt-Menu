"""The helper is shared with All Shot: whoever brings the newest one wins, and nothing is installed twice."""
import inspect
import os
import re
import socket
import struct
import threading
import types
import xml.etree.ElementTree as ET

import pytest

from virtmenu import core, gpu, gpu_pages, guest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = [f"{HERE}/helper/bin/windows/virtmenu-helper.exe", f"{HERE}/helper/bin/linux/virtmenu-helper"]


def test_packaged_helpers_have_the_version_of_the_source():
    with open(f"{HERE}/helper/version.h") as f:
        versions = [tuple(map(int, m)) for m in re.findall(r'HELPER_VERSION "(\d+)\.(\d+)\.(\d+)"', f.read())]
    assert len(versions) == 2                   # Windows, then Linux
    for path, version in zip(FILES, versions):
        with open(path, "rb") as f:
            assert guest.version_in(f.read()) == version


def test_old_helpers_count_as_older():
    assert guest.version_in(b"no mark") == (0, 0, 0) < guest.version_in(b"xVM-PICTURE-HELPER 2.0.0\0") < (2, 0, 1)


@pytest.mark.parametrize("reply, expected", [(b"VM-PICTURE-HELPER 2.0.0", (2, 0, 0)), (b"something else", None), (None, None)])
def test_asking_a_running_vm(monkeypatch, reply, expected):
    real = socket.create_server
    doors = []
    monkeypatch.setattr(guest.socket, "create_server", lambda _at: doors.append(real(("127.0.0.1", 0))) or doors[-1])
    monkeypatch.setattr(guest, "NETS", {"61:73": "127.0.0", "76:6d": "127.0.0"})

    def vm():
        while not doors:
            pass
        with socket.create_connection(doors[0].getsockname(), source_address=("127.0.0.1", 0)) as s:
            s.sendall(b"ALLSHOT1")
            assert s.recv(8) == b"ABOUT..1"
            if reply is not None:
                s.sendall(struct.pack("<4I2i2I64s", 2, 0, 0, 0, 0, 0, len(reply), 0, b"") + reply)
    t = threading.Thread(target=vm)
    t.start()
    dom = types.SimpleNamespace(XMLDesc=lambda _f: "<mac address='52:54:00:61:73:01'/>")
    assert guest.answers(dom, 5) == expected
    t.join()


def test_a_vm_without_the_card_is_not_asked():
    assert guest.answers(types.SimpleNamespace(XMLDesc=lambda _f: "<mac address='52:54:00:12:34:56'/>")) is None


def test_monitors_are_checked(tmp_path):
    from virtmenu.picture_memory import GUEST, Memory
    path = tmp_path / "memory"
    path.write_bytes(b"\0" * (1 << 20))
    m = Memory(str(path))
    for told, want in (((2, 1), (2, 1)), ((0, 0), (0, 0)), ((2, 2), (0, 0)), ((4000000000, 1), (0, 0))):
        struct.pack_into("<2I", m.map, GUEST + 40, *told)
        assert m.monitors() == want


def test_versions_are_compared_for_the_right_system():
    def vm(text):
        return types.SimpleNamespace(XMLDesc=lambda _flags: text)
    assert guest.likely_system(vm('<libosinfo:os id="http://microsoft.com/win/11"/>')) == "windows"
    assert guest.likely_system(vm("<features><hyperv mode='custom'/></features>")) == "windows"
    assert guest.likely_system(vm('<libosinfo:os id="http://ubuntu.com/ubuntu/26.04"/>')) == "linux"


def test_the_helper_disc_is_put_in_afresh():
    """The driver disc can hold an older helper, and a running VM keeps an old helper disc open after an update."""
    source = inspect.getsource(gpu_pages)
    assert "insert_disc(uuid, gpu.HELPER_DISC)" in source and "drivers.disc() or gpu.HELPER_DISC" not in source
    xml = ('<domain><devices><disk type="file" device="cdrom"><source file="/drivers.iso"/><target dev="sda"/></disk>'
           f'<disk type="file" device="cdrom"><source file="{gpu.HELPER_DISC}"/><target dev="sdb"/></disk></devices></domain>')
    done = []
    host = types.SimpleNamespace(xml=lambda _u: ET.fromstring(xml), change_media=lambda *a: done.append(a[1:]))
    core.Host.insert_disc(host, "u", gpu.HELPER_DISC)
    assert done == [("sdb", ""), ("sdb", gpu.HELPER_DISC)]
    core.Host.insert_disc(host, "u", "/drivers.iso")
    assert len(done) == 2
