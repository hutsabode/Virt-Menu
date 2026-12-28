"""Why a VM's disk shows no system. The person has to do something different for each reason, so it must not be a guess."""
from types import SimpleNamespace

import pytest

from virtmenu import guest


class Fake:
    """As much of libguestfs as why_nothing() uses. parts: {partition: (its first bytes, its kind, what mounting it says)}"""
    def __init__(self, parts):
        self.parts = parts
        self.list_partitions = lambda: list(parts)
        self.list_devices = lambda: ["/dev/sda"]
        self.umount_all = lambda: None

    def pread_device(self, part, _size, _at):
        return self.parts.get(part, (bytes(512), "", ""))[0]

    def vfs_type(self, part):
        return self.parts.get(part, (b"", "", ""))[1]

    def mount_ro(self, part, _at):
        if self.parts[part][2]:
            raise RuntimeError(self.parts[part][2])


EFI = {"/dev/sda1": (bytes(512), "vfat", "")}


@pytest.mark.parametrize("parts, words", [
    ({**EFI, "/dev/sda3": (b"\xeb\x58\x90-FVE-FS-" + bytes(501), "", "")}, "encrypted this VM's disk with BitLocker"),
    ({**EFI, "/dev/sda3": (bytes(512), "crypto_LUKS", "")}, "is encrypted"),
    ({**EFI, "/dev/sda3": (bytes(512), "ntfs", "NTFS is damaged")}, "can't be read: NTFS is damaged"),
    ({**EFI, "/dev/sda3": (bytes(512), "ntfs", "")}, "no Windows or Linux was found"),
    ({}, "is empty")])
def test_the_reason_is_what_is_on_the_disk(monkeypatch, parts, words):
    monkeypatch.setattr(guest, "log", lambda _text: None)
    assert words in guest.Disk.why_nothing(SimpleNamespace(g=Fake(parts)))


@pytest.mark.parametrize("trouble, conclusive, stops", [(guest.NeedsDisc, True, True), (guest.NeedsDisc, False, False), (guest.GpuError, False, False)])
def test_a_running_vm_is_only_given_up_when_its_disk_is_encrypted(monkeypatch, trouble, conclusive, stops):
    """A disk that is in use can look damaged, which proves nothing."""
    class Disk:
        def __init__(self, _dom, live=False):
            self.conclusive = conclusive
            raise trouble("x")
    monkeypatch.setattr(guest, "Disk", Disk)
    monkeypatch.setattr(guest, "log", lambda _text: None)
    if stops:
        with pytest.raises(guest.NeedsDisc):
            guest.reachable(None)
    else:
        guest.reachable(None)
