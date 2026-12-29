# Hard drives of this computer for VMs

`host-hard-drives.patch` goes on virtmenu/wip/next-source.tar.gz of 1.70.0 (sha256 f492fb5a7b3d…). Inside the source folder: `patch -p1`. The version number is left alone. Python only. It needs no new package (lsblk and qemu-img are there already).

## What changes
1. **The list** (`pick_drive.py`, new): each drive with its partitions, and buttons sda, UUID, by-label, by-id. What shows is what is saved. by-id comes first, because it always means the same drive.
   It is in both ways to create a VM (Disk), in Add hardware, and behind "Hard drives of this computer…" where a VM starts from a disk that has a system already.
2. **What is found out** (`host_drives.py`, new): from lsblk and /dev/disk. A name that a drive doesn't have is replaced by its by-id name, and the page says so.
3. **Warnings** stand below the chosen line. Before the VM is created there is one question that names the drive and what is on it (`DiskPages.ask_drive`).
4. **A drive that Ubuntu uses** can be chosen, and the VM is then created without starting. The firm refusal at the start in disk_use.py is unchanged.
5. **"Install it for me" with Ubuntu** writes the image to the drive, as root in the approved build (`builder.serve`, order "drive"). It looks again right before writing whether the drive is in use. Windows Setup erases the drive by itself.

## Faults that were there before, found on the way and fixed
- "Nothing yet" started the VM although it says that it only saves it (`create_vm`).
- "The network (PXE)" could not create a VM at all: "Choose what to install from first".
- virt-install lost the backslash in names such as `by-label/My\x20Games` (`core.opts`).

## Tested
All unit tests on Ubuntu 24.04, 13 of them new. In the real window with real libvirt 10.0, with loop devices as drives and links in /dev/disk made by hand: the four kinds of names, creating, starting, a mounted drive, Add hardware,
starting from a drive, and writing an image as root. The scripts are in `test/`.

## Not tested
Real hard drives, Ubuntu 26.04, the password question, a whole Ubuntu or Windows installation on a drive, "Unmount and erase", Fedora and openSUSE.

## For the VirtualBox source
While "vbox" is chosen, hide the row "drive" as well, not only "disk", "size" and "disk_path". In the answers, disk is then "new", "existing", "drive" or "none", and with "drive" the path is in disk_path.
