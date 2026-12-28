# Insert Driver CD in the window of Add Drivers
Patch against 1.53.3 (`next-source.tar.gz`). Apply with `patch -p1`.
- Add Drivers looks at the VM's disk first without a password (`look_at_disks()`), then shows one window with both ways: Add Drivers and Insert Driver CD.
  With an encrypted disk the text says so and Insert Driver CD is the coloured button. Add Drivers stays.
- Linux, other Windows versions and an empty disk get Insert Driver CD in their window, too.
- `driver_disc()` now ends like `helper_disc()`: the VM's screen, a VM that is off starts (not with an empty disk), and the next step is a text below
  the screen (`drivers_by_hand`). Shared code: `show_for_disc()`.
- Unit tests: 5 failures, all outside this patch: no 7z here, two in test_share_foreign.py, one each in test_wheel.py and test_identify.py. The last two
  also fail here in the unchanged source.
- Real window with libvirt: a VM whose disk has BitLocker's mark, off and running, and a Linux VM.
- Not tested: a real Windows with BitLocker that installs from the CD.
