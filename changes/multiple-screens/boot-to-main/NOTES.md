# From the boot screen to the main screen, for every VM

boot-to-main.patch applies with `git apply` to wip/next-source.tar.gz of Dec 24 16:32 UTC (1.27.0 in progress).

Cause: Windows (and GNOME) can go on calling the simulated screen, on which the VM booted, its main one. Direct Access and the helper's VNC followed that.

- arrange.py, picture.py, glass.py: a screen on a real card is always Screen 1 and the default; simulated ones come last. Any screen with a picture ends the boot screen, not only the first monitor. A restart in the VM brings the boot screen back, then the main screen again.
- screens.py, virtual_screen.py: ", simulated" in the list of screens; texts below the screen for a helper that does not answer (after 90 s), for SPICE or VNC picked by hand, and an offer to make Screen 1 the VM's main one ("Leave it" is kept in the settings as keep_main).
- helper: new field pic->cards, used by vnc.c. Both binaries are rebuilt and still 2.6.0; README has the new hash. Direct Access needs no new helper for this fix. VNC does.

Tested: unit tests 673 passed, 7 skipped. Real window with a GNOME VM whose main screen is the simulated one: boot, desktop, hard restart, desktop again; it opened on the card's screen each time. That VM ran a test build of the Linux helper in which vkms counts as the real card. Windows helper under Wine: two screens and the mouse are right.
Not tested: real Windows, a Radeon, the helper's VNC with this change, the final Linux binary in a VM, clicking the new buttons (their texts have unit tests).
