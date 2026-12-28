# Set up again: the real reason, the disc right there, and a line about the boot screen

setup.patch applies with `git apply` to next-source.tar.gz of 1.27.0 (Dec 24 17:13 UTC). No helper change.

- guest.py: Disk.why_nothing() looks at every part of the disk (BitLocker, LUKS, NTFS that can't be mounted, empty) and logs what is there. NeedsDisc is raised when only the disc helps.
- gpu.py: helper-put prints DISC then. gpu_pages.py: root_steps(disc=...) shows "Insert the helper disc" in the failed dialog. helper_disc() inserts it, starts the VM and says what to do on the card's monitor. share_pages.py uses the same.
- virtual_screen.py: a line below the screen, for every VM and view, says that this is only the boot screen because the helper is not in the VM.

Tested: 688 unit tests passed, 7 skipped. Real libguestfs on three made-up disks: one with BitLocker's signature, an empty one, NTFS without Windows. The failed dialog and its button with a stand-in for the root tool.
Not tested: a disk that Windows itself encrypted, inserting the disc into a real VM from the new button.
