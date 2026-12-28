"""The disk type that is recommended, and the driver disc."""
import xml.etree.ElementTree as ET

import pytest

from virtmenu import builder, core, drivers, possible


def best(*a, **k):
    return next(v for v, _t, _w, r in possible.disk_types(*a, **k) if r)


@pytest.mark.parametrize("system,name,hardware,disc,want", [
    ("ubuntu26.04", "", "current", True, "virtio"), ("ubuntu26.04", "", "current", False, "virtio"),
    ("windows11", "", "current", True, "virtio"), ("windows11", "", "current", False, "nvme"),
    ("other", "FreeBSD 14.0", "current", True, "virtio"), ("other", "netbsd9.0", "current", True, "virtio"),
    ("other", "Microsoft Windows 10", "current", True, "virtio"), ("other", "win10", "current", False, "nvme"),
    ("other", "", "current", True, "sata"), ("other", "Haiku", "current", True, "sata"),
    ("dos", "", "dos", True, "ide"), ("older", "", "older", True, "ide"), ("ubuntu26.04", "", "older", True, "ide")])
def test_the_fastest_disk_that_the_system_can_use(system, name, hardware, disc, want):
    assert best(system, name, hardware, disc) == want


def vm(bus, machine="pc-q35-10.2", os_id="", hyperv=False):
    return ET.fromstring(f"""<domain><metadata><l:libosinfo xmlns:l="http://libosinfo.org/xmlns/libvirt/domain/1.0"><l:os id="{os_id}"/></l:libosinfo></metadata>
        <os><type machine="{machine}">hvm</type></os><features>{'<hyperv/>' if hyperv else ''}</features>
        <devices><disk type="file" device="cdrom"><target dev="sdb" bus="sata"/></disk><disk type="file" device="disk"><target dev="x" bus="{bus}"/></disk></devices></domain>""")


def test_one_more_disk_for_a_vm_that_exists():
    linux, windows = "http://ubuntu.com/ubuntu/24.04", "http://microsoft.com/win/11"
    assert possible.disk_type_for(vm("virtio")) == "virtio"
    assert possible.disk_type_for(vm("sata", os_id=linux)) == "virtio"
    assert possible.disk_type_for(vm("sata", os_id=windows)) == "sata"
    assert possible.disk_type_for(vm("sata", hyperv=True), {"have": {"viostor": "0.1.302"}}) == "virtio"
    assert possible.disk_type_for(vm("sata")) == "sata"
    assert possible.disk_type_for(vm("ide", machine="pc-i440fx-10.2", os_id=windows)) == "ide"


def test_an_nvme_disk_has_a_number():
    assert core.disk_type({"bus": "nvme"})["serial"] and not core.disk_type({"bus": "virtio"})["serial"]
    assert core.disk_type({"hardware": "dos"})["bus"] == "ide"


def test_the_driver_disc_is_used_without_a_download(tmp_path, monkeypatch):
    monkeypatch.setattr(drivers, "P", lambda p: str(tmp_path) + p)
    monkeypatch.setattr(drivers, "latest", lambda: pytest.fail("asked Fedora"))
    assert drivers.disc() == "" and drivers.on_disc() == ""
    (tmp_path / "var/lib/virtmenu").mkdir(parents=True)
    (tmp_path / "var/lib/virtmenu/virtmenu-drivers.iso").write_text("x")
    (tmp_path / "var/lib/virtmenu/virtmenu-drivers.version").write_text("0.1.302\n")
    seen = []

    def unpack(disc, to):
        seen.append(disc)
        (tmp_path / to.lstrip("/") if not to.startswith(str(tmp_path)) else __import__("pathlib").Path(to)).joinpath("w11/NetKVM").mkdir(parents=True)
    monkeypatch.setattr(drivers, "unpack", unpack)
    assert drivers.disc() == drivers.DISC and drivers.get() == "0.1.302" and drivers.get("0.1.302") == "0.1.302" and drivers.get() == "0.1.302"
    assert len(seen) == 1


def test_the_driver_disc_stays_after_the_installation(monkeypatch):
    disc = "/var/lib/virtmenu/virtmenu-drivers.iso"
    monkeypatch.setattr(drivers, "disc", lambda: disc)
    root = ET.fromstring("<domain><os><boot dev='hd'/><boot dev='cdrom'/></os><devices>" + "".join(
        f"<disk device='cdrom'><source file='{f}'/></disk>" for f in ("/w.iso", disc, "/seed.iso")) + "</devices></domain>")

    class Host:
        def xml(self, _uuid):
            return root

        def define(self, _root):
            pass
    b = builder.Build.__new__(builder.Build)
    b.host, b.spec = Host(), dict(uuid="u", settings=dict(name="w"))
    b._drop_volume = lambda _n: None
    b.do_clean()
    assert [s.get("file") for s in root.iter("source")] == [disc]
