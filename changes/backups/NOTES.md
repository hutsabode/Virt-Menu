# Backups of VMs, for the next release

`backups.patch` is made on the 1.50.12 source (wip/next-source.tar.gz of 2026-12-27 00:24). Apply it with `patch -p2` inside the source folder. The version number is unchanged.

New: `virtmenu/backup.py` (does the work, no GTK), `virtmenu/backup_pages.py`, `virtmenu/inside_backup.py` (root, reads files in a backup), `data/virtmenu-backup` plus a systemd user service and timer, `tests/test_backup.py`.
Small changes in: advice, app (one question before a VM starts), core (hides our helper VM and pools), debug, details, gpu (command `look-in`), jobs, menu, screens, build.sh, README.
**After `patch`, run `chmod 755 data/virtmenu-backup`.** build.sh installs it with the right mode in any case. No new packages, no new helper.

## Tested here (Ubuntu 24.04, libvirt 10.0, QEMU 8.2 without KVM)
- Backups of a test VM with UEFI, Secure Boot, TPM, a qcow2 and a raw disk, running and off, as an ordinary user in the group libvirt, into a folder that only this user can open.
- What is written during a backup stays out of it. A killed backup, a stopped one, two at once, the VM switched off in the middle, a full drive, a drive that is not there.
- Bring back: beside, in place, with deletion of the old disks, after the VM was deleted. The firmware's memory and the TPM come back, and the VM starts with them.
- Files copied out of NTFS and ext4, through the page and as another user.
- Unit tests: all pass except five that fail in this container without the patch, too: test_assistant (no 7z), test_identify, two in test_share_foreign, test_wheel.

## Not tested
- Ubuntu 26.04 with its newer libvirt, QEMU and AppArmor. **Please try one backup of a running VM and one Bring back there, if you can.**
- A real Windows, a graphics card passed through, the guest agent's freeze, large disks, a real USB drive.
- The timer in a real session. Its command (`virtmenu-backup due`) was run by hand, and turning the timer on and off was only tried without a running systemd.
- The password question (pkexec) before the files in a backup open.
