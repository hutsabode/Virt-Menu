"""Every choice must be found in the finished VM."""
import xml.etree.ElementTree as ET

import pytest

pytest.importorskip("gi")
from virtmenu import made  # noqa: E402

WANT = dict(name="a", memory=4096, vcpus=3, size=20, network="bridge=br0", firmware="secure", machine="q35", tpm=True, graphics="spice", folder="/p", pool="",
            cards=[], usb=[dict(vendor="046d", product="c52b")])
VM = """<domain><name>a</name><memory unit='KiB'>4194304</memory><vcpu>3</vcpu><os firmware='efi'><type machine='pc-q35-10.2'>hvm</type><loader secure='yes'/></os>
<devices><disk device='disk'><source file='/p/a.qcow2'/><target dev='vda'/></disk><disk device='cdrom'><source file='/p/w.iso'/><target dev='sda'/></disk>
<interface type='bridge'><source bridge='br0'/></interface><graphics type='spice'/><tpm/>
<hostdev type='usb'><source><vendor id='0x046d'/><product id='0xc52b'/></source></hostdev></devices></domain>"""


def wrong(want, xml=VM, full=20 << 30):
    return [w for w, _t, ok, _p in made.compare(want, ET.fromstring(xml), [dict(path="/p/a.qcow2", full=full)]) if not ok]


def test_a_vm_that_has_everything():
    assert wrong(WANT) == []


@pytest.mark.parametrize("change,what", [
    (dict(name="b"), ["Name", "Disk"]), (dict(memory=8192), ["Memory"]), (dict(vcpus=4), ["Processor"]), (dict(size=30), ["Disk"]), (dict(folder="/q"), ["Disk"]),
    (dict(network="network=default"), ["Network"]), (dict(network="none"), ["Network"]), (dict(firmware="uefi"), ["Firmware"]), (dict(machine="pc"), ["Chipset"]),
    (dict(tpm=False), ["TPM 2.0"]), (dict(graphics="vnc"), ["Screen"]), (dict(cards=["0000:01:00.0"]), ["Passed-through hardware"]), (dict(usb=[]), ["USB devices"])])
def test_a_choice_that_got_lost_is_named(change, what):
    assert wrong(dict(WANT, **change)) == what
