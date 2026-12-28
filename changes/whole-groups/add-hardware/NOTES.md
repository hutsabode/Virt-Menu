# Whole groups in Add hardware, for VMs that exist already

`add-hardware-groups.patch` goes **on top of** `../whole-groups.patch`. It was made on the 1.55.0 source with that patch applied. The version number is unchanged. No new package, no helper change, and nothing new runs as root.

What it does
- *Add hardware*, *Host PCI device* shows the same list as the page of a new VM (`HardwarePicker` with `every=True`). One tick takes the whole IOMMU group. The vital warnings stand on the page and in the AI's advice, and "Do it anyway?" comes before anything grave.
- The change is a normal passthrough setup: `add_pci.with_more()` adds the picks to the VM's plan and keeps its window, BIOS file and other choices. It goes through `GpuPages.approve_setup()`, which was taken out of the passthrough page unchanged, so the person sees every change first.
- A single device that is no graphics card and not vital is still plugged into a running VM at once. If libvirt refuses, the setup for the next start follows.
- On another computer the group comes from libvirt there (`Host.node_group`). It always asks first, because that computer's own needs can't be seen from here. `Host.add_devices` adds all or none.

Tested on Ubuntu 24.04
- All unit tests: 1542 pass, 25 are skipped, 1 fails (test_identify.py, corner label, off by one pixel, it fails without this patch too). New: tests/test_add_pci.py.
- The real window with libvirt and simulated PCI devices.

Not tested: real hardware, a real second computer, plugging a real device into a running VM, Ubuntu 26.04. In the window test the step as root and the live plug-in were replaced by stand-ins.
