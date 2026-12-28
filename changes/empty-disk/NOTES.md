# Empty disks, and a CD drive that kept a VM from starting

`empty-disk.patch` goes on 1.35.0 (`patch -p1`). The version number is unchanged. No change to the helper in the VM.

1. **Fault in 1.35.0:** after a CD was taken out of a USB CD drive, the VM did not start ("usb-storage: drive property not set", libvirt 10, QEMU 8.2). The drive now goes with its disc. A VM that has such an empty drive already is repaired when it is started from Virt Menu (`Host.start()`). libvirt's own autostart does not repair it.
2. **Add Deskflow and Add Drivers on an empty disk** (windows11 in the owner's log): the new root command `disk-look` reads the first 64 KB of each disk (`empty.py`), also while the VM runs. If all are blank, the person is told to install a system first, before any question or change. Anything unusual counts as not empty.
3. **Encrypted disk:** without a guest agent, `helper-put ... now` looks at the disk of the running VM, read-only, and gives up before the shutdown when it finds BitLocker or LUKS.
4. **4096-byte sectors:** disks with `<blockio logical_block_size='4096'/>` looked empty to us. Corrected in `guest.Disk`.
5. **Log:** work that repeats by itself logs the same failure once, not every 14 seconds.

Tested with real libvirt, libguestfs and the real root tool on Ubuntu 24.04 packages: empty disk, running and off; a small Ubuntu-like disk, where the helper was really written; a made-up BitLocker partition;
4096-byte sectors; a VM that 1.35.0 had left unable to start. Not tested: 26.04, a real Windows. Unit tests: 3 fail, also without the patch (no 7z, two in test_share_foreign.py).
