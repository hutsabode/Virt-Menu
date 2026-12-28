"""The list of Windows updates that broke Hyper-V, and what the page says about the version in a VM."""
import copy
import datetime
import io
import json
import os
import sys
import xml.etree.ElementTree as ET

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from virtmenu import guest, hyperv_updates as hu  # noqa: E402

DAY = datetime.date(2026, 12, 28)


def vm(machine="pc-q35-10.2"):
    return ET.fromstring(f"<domain><os><type arch='x86_64' machine='{machine}'>hvm</type></os></domain>")


def ids(build, patch, server=False, machine="pc-q35-10.2"):
    return {e["id"] for e in hu.matching(json.load(open(hu.HERE)), dict(build=build, patch=patch), server, vm(machine))}


@pytest.fixture(autouse=True)
def computer(monkeypatch, tmp_path):
    monkeypatch.setattr(hu, "processor", lambda: "AMD")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))


def test_the_list_that_comes_with_the_program_is_valid():
    data = json.load(open(hu.HERE))
    assert hu.valid(data) and hu.load() == data
    assert len({e["id"] for e in data["entries"]}) == len(data["entries"])
    assert all(e["sources"] for e in data["entries"])


def test_the_first_and_last_version_with_a_fault(monkeypatch):
    assert "plan9-shares-2026-09" not in ids(26200, 9444) and "plan9-shares-2026-09" in ids(26200, 9445) and "plan9-shares-2026-09" not in ids(26200, 9448)
    # Windows 11 24H2 and Windows Server 2025 have the same build number, but not the same updates
    assert ids(26100, 32230, server=True) == {"amd-hidden-2026-01"} and "amd-hidden-2026-01" not in ids(26100, 32230)
    # The fault with the real processor of AMD is only in QEMU's machines up to 10.0. One whose version isn't in its name could have it.
    for machine, has in (("pc-q35-10.0", True), ("pc-q35-9.2", True), ("pc-q35-10.1", False), ("pc-q35-noble", True)):
        assert ("amd-unsupported-processor-2025" in ids(26100, 4349, machine=machine)) == has, machine
    monkeypatch.setattr(hu, "processor", lambda: "Intel")
    assert ids(26200, 9711) == set() and ids(26200, 9445) == {"plan9-shares-2026-09"}


def test_what_the_page_says():
    data = json.load(open(hu.HERE))
    version = dict(build=26200, patch=9711, restart=True, read="2026-12-28")
    said = hu.lines(data, version, False, vm(), DAY)
    assert [level for level, _t in said] == ["caution", "bad", "caution", "note", "note"]
    text = " ".join(t for _l, t in said)
    assert "waits for a restart" in text and "26200.9711" in text and "Microsoft has not confirmed" in text and "from 2026-12-28." in text
    assert "no promise" in hu.lines(data, dict(version, patch=1), False, vm(), DAY)[1][1]
    for nothing in ({}, None):                                          # never read: that is said, and not taken for a good sign
        said = hu.lines(data, nothing, False, vm(), DAY + datetime.timedelta(days=60))
        assert [level for level, _t in said] == ["caution", "caution"] and "is not known" in said[0][1] and "60 days ago" in said[1][1]


def test_a_newer_list(monkeypatch):
    own = json.load(open(hu.HERE))
    newer = dict(copy.deepcopy(own), looked="2027-02-01")

    def answer(data):
        monkeypatch.setattr(hu.urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(json.dumps(data).encode()))
    answer(own)
    assert hu.get() is False and not os.path.exists(hu.newest_file())
    answer(newer)
    assert hu.get() is True and hu.load()["looked"] == "2027-02-01"
    for path, wrong in ((("format",), 2), (("looked",), "soon"), (("entries", 0, "builds"), {"26100": ["a", None]}), (("entries", 0, "sources"), ["file:///etc/passwd"]), (("entries",), [])):
        damaged = copy.deepcopy(newer)
        at = damaged
        for step in path[:-1]:
            at = at[step]
        at[path[-1]] = wrong
        answer(damaged)
        with pytest.raises(hu.GpuError):
            hu.get()
        assert hu.load()["looked"] == "2027-02-01"                      # the good one stays


def test_the_version_from_the_guest_agent():
    class Agent(guest.Agent):
        waits = 0

        def run(self, path, *args, wait=120):
            assert path == guest.REG and args[0] == "query" and args[1].startswith("HKLM\\SOFTWARE\\Microsoft\\")
            if "/v" not in args:
                return (0 if self.waits else 1), ""
            return 0, "\r\nHKEY_LOCAL_MACHINE\\...\r\n    " + {"UBR": "UBR    REG_DWORD    0x25ef", "CurrentBuildNumber": "CurrentBuildNumber    REG_SZ    26200"}[args[-1]] + "\r\n"
    agent = Agent(None)
    got = agent.windows_version()
    assert (got["build"], got["patch"], got["restart"]) == (26200, 9711, False)
    agent.waits = 1
    assert agent.windows_version()["restart"] is True
    agent.run = lambda *_a, **_k: (1, "Access is denied.")
    assert agent.windows_version() == {}


def test_the_version_from_the_disk():
    tree = {"Microsoft": {"Windows NT": {"CurrentVersion": {"UBR": (9711).to_bytes(4, "little"), "CurrentBuildNumber": "26200"}}}}

    class G:
        closed = 0
        hivex_root = lambda self: tree  # noqa: E731
        hivex_node_get_child = lambda self, node, name: node[name]  # noqa: E731
        hivex_node_get_value = hivex_node_get_child
        hivex_value_value = hivex_value_utf8 = lambda self, value: value  # noqa: E731
        inspect_get_windows_systemroot = lambda self, _root: "/Windows"  # noqa: E731
        case_sensitive_path = lambda self, path: path  # noqa: E731

        def hivex_open(self, path):
            assert path == "/Windows/System32/config/SOFTWARE"

        def hivex_close(self):
            self.closed += 1
    disk = guest.Disk.__new__(guest.Disk)
    disk.g, disk.root = G(), "/dev/sda3"
    got = disk.windows_version()
    assert (got["build"], got["patch"], got["restart"]) == (26200, 9711, False) and disk.g.closed == 1
