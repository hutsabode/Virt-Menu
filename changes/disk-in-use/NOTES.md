# A start that fails because the VM's disk is in use

Made against virtmenu/wip/next-source.tar.gz of 23:33 UTC (sha256 3776cddd…). Run inside the source folder: `patch -p1`. The version number is left alone. Python only, no new package, no helper.

## What happened on the owner's computer
Both Ubuntu Studio VMs have ubuntu-studio-26.04-1.qcow2 as their disk (Debug report of December 23). QEMU refused the second one, and Virt Menu passed on its raw words. How the second VM was made isn't known.

## What changes
1. `disk_use.py` (new): looks before every start who has the VM's disks: a running VM, a saved one, one that is off and builds on the image, or a program that is in no list. Also through backing files, links, and a partition of a whole drive.
2. `disk_pages.py` (new): the question before the start, with "Shut down and start", "Give it a copy…", "Try it anyway". A failed start gets the same words (`core.DiskHeld`).
3. **Real drives:** libvirt starts two VMs on one real drive without a word (tried). Nothing but the new question warns about it. It asks each time.
4. Disks page: a line at a hard disk that another VM has, too, and "Give this VM a copy…". A copy gets a new MAC address where both VMs had the same one.
5. Adding or importing a disk that another VM has now asks first. Before, Add hardware said nothing, and virt-install refused a new VM outright.
6. "Shared between VMs" is now "Let several VMs write to it at the same time", with what that does as soon as it is ticked. The Clone text is clearer.
7. "Taking it out" in the log and the status line now names the file and the VM. Unplugging a VM's only disk (one on USB) asks first.
8. `virtmenu-gpu disk-users FILE` (new, root): which programs have a file open. Only reads.
9. New setting `builds_ok`: VMs for which "don't ask again" was chosen.

## Tested
- Real window with real libvirt 10.0 and QEMU 8.2 on Ubuntu 24.04, VMs without a system: cancel, try anyway, shut down and start, copy and start, both on at once afterwards, a leftover QEMU, a hidden program found as root, a real drive (loop device), saved, builds on it, Disks page, Add hardware.
- 16 new unit tests. All tests: 6 fail, the same 6 as without the patch here (test_assistant 1, test_share_foreign 2, test_tools_disc 3).
- After that full run only the hint in 6 and the README changed. Its behaviour was tried in the window, and the tests of the files around it were run again.

## Not tested
A VM with a system in it that shuts down by itself (it was ended by hand), Ubuntu 26.04's own libvirt and QEMU, Fedora, openSUSE, a VM on another computer, the password question for disk-users, creating a VM from a taken image through the form (only virt-install's options were tried).
On Btrfs, a program that is no VM isn't seen before the start, only after QEMU refuses.
