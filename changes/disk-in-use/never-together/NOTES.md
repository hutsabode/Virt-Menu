# Two VMs that have something in common never run together

On top of `disk-in-use.patch` (3776cddd1740 plus that patch). Inside the source folder: `patch -p1 < never-together.patch`. The version number is left alone. Python only, no new package, no helper.

## Decided by the owner, December 27, 2026
No way around it, for disks, drives and any other hardware in common. Also not for a drive that Ubuntu itself is using. This is an exception to the project's rule about never locking anything. The reason is at the top of `disk_use.py`. Please keep it.

## What changes
1. **Hook** (`gpu.hook()` calls `disk_use.gate()`): libvirt asks before every start of every VM, so virsh, virt-manager, automatic starts, saved VMs, snapshots and temporary VMs are refused, too. Notes are in `/run/virtmenu-starts`, for VMs that start at the same moment.
2. **In Virt Menu**: `Host.begin()` refuses before every start, `Host.refuse_plugging()` before a device goes into a running VM.
3. **What counts**: image files (also below others), drives and their partitions under any name, PCI devices with their IOMMU group, USB devices, drives behind a passed-through controller. Allowed: what nobody writes to, and two different partitions of one drive.
4. **Ubuntu's drives**: mounted, swap, or in an open RAID, LVM or encrypted volume. Where it can be unmounted, there is "Unmount it and start". An LVM or RAID volume that Linux opened by itself and nobody uses is closed instead of refused.
5. **The question** has no "Try it anyway" and no "both write" any more. "Start anyway" is only left where the other VM is off (its disk builds on this one) or saved.
6. **The tick for several VMs writing to one disk is gone** from the Disks page. Disks marked as shareable, for GFS2 or OCFS2, are refused as well.
7. **Give it a copy** with a saved state: says that the state only fits the old disk, and discards it after a yes.
8. A USB stick that Ubuntu can't let go of: the VM starts without it or not at all.
9. As you asked: what runs comes first, and VMs that are off share one sentence.
10. `only_for_one` is gone (`disk_use.find` does it), and with it `test_what_two_vms_can_not_share`. Its cases are in `test_disk_use.py`.

## The one gap
`virsh attach-disk`, or virt-manager, with a **real drive** into a VM that already runs: libvirt calls no hook for it. For image files QEMU's own lock refuses it, but not for a raw image marked as shareable. It's in the README.

## Tested (Ubuntu 24.04, libvirt 10.0, QEMU 8.2, small VMs without a system, the hook installed as the package does it)
- With virsh, refused: a second VM on one image, a drive by its other name, whole drive and partition both ways, a shareable raw image, a saved VM that goes on, a snapshot of a running VM, a temporary VM, both started at the same moment (3 times), two with automatic start, after a restart of libvirt, a mounted drive, a mounted partition, swap.
- With virsh, allowed: two partitions, one CD in two VMs, and the same start again once the other VM is off.
- In the real window: the question and its buttons, the hook refusing what the question missed, copy, shut down and start, unmount and start (`udisksctl` was a stand-in), saved, builds on it, Disks page, Add hardware. Plugging in was only tried with a direct call.
- All unit tests: 6 fail, the same 6 as without the patches (test_assistant 1, test_share_foreign 2, test_tools_disc 3).

## Not tested
- **Ubuntu 26.04 (libvirt 12, QEMU 10.2.1). Please try a normal start and a refused one there before the release**, because the hook now has a say in every start of every VM.
- Real passthrough cards, IOMMU groups and USB devices: only with made-up devices in the unit tests.
- Closing an idle LVM, RAID or encrypted volume: only in the unit tests, there is no device mapper here. The owner's Proxmox VM on the real Samsung SSD is the case for it.
- Fedora and openSUSE: SELinux may keep the hook from reading `/run/libvirt/qemu` or running `qemu-img`.
