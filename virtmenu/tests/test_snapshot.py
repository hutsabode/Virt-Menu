"""The list for the menu tree, while things come and go."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
core = pytest.importorskip("virtmenu.core")


class Thing:
    def __init__(self, name, on):
        self.on, self.name = on, lambda: name

    def isActive(self):
        if self.on is None:
            raise core.libvirt.libvirtError("gone")
        return self.on

    def XMLDesc(self, _flags):
        return "<network/>"


class Conn:
    def isAlive(self):
        return True

    def listAllDomains(self):
        return []

    def listAllNetworks(self):
        return [Thing("br0", 1), Thing("gone", None)]

    def listAllStoragePools(self):
        return [Thing("off", 0), Thing("gone", None)]


def test_what_goes_away_meanwhile_is_left_out():
    h = core.Host("qemu:///system")
    h.conn = Conn()
    got = h.snapshot()
    assert got["nets"] == [dict(name="br0", active=True, bridge="")] and got["pools"] == [dict(name="off", active=False)]
