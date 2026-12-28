# Virtual IOMMU: On or Off for every VM

`virtual-iommu.patch` goes on 1.66.0 (next-source.tar.gz, sha256 4a60a182…) with `patch -p1` inside `virtmenu/`. The version number is unchanged. The helper is unchanged.

- **Fault:** the page "VMs inside …" had no button for VMs with i440FX, for Windows on SATA, and for VMs that were on. Now every VM has On and Off there. Risks are said after the choice and asked about, never refused.
- **i440FX:** `to_q35()` changes the chipset, `from_q35()` puts it back. What the VM had is kept in its definition, as before.
- libvirt adds an iTCO watchdog and a SATA controller to Q35 by itself. With i440FX it refuses that watchdog, so Off takes it out.
- **An IOMMU that Virt Menu did not add** can be taken out.
- **Add hardware** has "Virtual IOMMU", which leads to the page.
- Texts in gpu.py and firmware.py no longer say that a chipset can never change.

Tested with Ubuntu 26.04's libvirt 12.0.0, QEMU 10.2.1 and kernel 7.0, simulated without KVM: five VMs (i440FX and Q35, disks moved or left on SATA) started with the virtual IOMMU
and IOMMU groups, without a kernel option. Off gave back the same definition each time. The page was clicked through in the real window. Unit tests: 1736 passed, 37 skipped.
Not tested: a real Windows, a real graphics card in a VM with a changed chipset, and the change on a VM that runs.
