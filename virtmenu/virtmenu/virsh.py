"""The few things of Python's libvirt that usb.py needs, done with the command virsh. For computers that lend USB devices without having virtual-virtman: libvirt may run VMs there,
but Python's part of it mostly is not installed, and it should not have to be. The names are libvirt's own, so usb.py does not notice."""
import shutil
import subprocess
import tempfile

URI = "qemu:///system"
VIR_DOMAIN_AFFECT_LIVE, VIR_DOMAIN_AFFECT_CONFIG, VIR_DOMAIN_XML_INACTIVE = 1, 2, 2
VIR_CONNECT_LIST_DOMAINS_ACTIVE = 1
VIR_CONNECT_LIST_NODE_DEVICES_CAP_USB_DEV = VIR_CONNECT_LIST_NODE_DEVICES_CAP_USB_INTERFACE = 0      # only for other computers, which this never asks


class libvirtError(Exception):
    """virsh said no, or is not there. The text is its own."""


def virsh(*args):
    try:
        p = subprocess.run(["virsh", "-q", "-c", URI, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise libvirtError(str(e)) from e
    if p.returncode:
        raise libvirtError(p.stderr.strip().removeprefix("error: "))
    return p.stdout


class Domain:
    """One VM."""

    def __init__(self, uuid):
        self.uuid = uuid

    def UUIDString(self):
        return self.uuid

    def name(self):
        return virsh("domname", self.uuid).strip()

    def isActive(self):
        return self.uuid in virsh("list", "--uuid").split()

    def XMLDesc(self, flags=0):
        return virsh("dumpxml", *(["--inactive"] if flags & VIR_DOMAIN_XML_INACTIVE else []), self.uuid)

    def _device(self, order, xml, flags):
        with tempfile.NamedTemporaryFile("w", suffix=".xml") as f:      # virsh only reads devices from files
            f.write(xml)
            f.flush()
            virsh(order, self.uuid, f.name, *(["--live"] if flags & VIR_DOMAIN_AFFECT_LIVE else []), *(["--config"] if flags & VIR_DOMAIN_AFFECT_CONFIG else []))

    def attachDeviceFlags(self, xml, flags):
        self._device("attach-device", xml, flags)

    def detachDeviceFlags(self, xml, flags):
        self._device("detach-device", xml, flags)


class Host:
    """This computer, as far as usb.py asks a core.Host."""
    local = True

    def open(self):
        return self

    def close(self):
        """There is no lasting connection."""

    def listAllDomains(self, flags=0):
        if not shutil.which("virsh"):           # no VMs that anybody could ask about. usb_door.Service.rows() still notices when QEMU itself has a device
            return []
        return [Domain(u) for u in virsh("list", "--uuid", *([] if flags & VIR_CONNECT_LIST_DOMAINS_ACTIVE else ["--all"])).split()]

    def dom(self, uuid):
        return Domain(uuid)
