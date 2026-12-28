# Insert Deskflow CD, below every VM's screen
Patch against 1.41.0 (the `next-source.tar.gz` of Dec 25 that has share.welcome in helper_disc). Apply with `patch -p1`.
- New button after Put in a CD. The helper's disc is gone from More. The driver disc stays there, now called "Insert Driver CD".
- `helper_disc()` shows no message box any more. It goes to `screen|...` from every page, starts a VM that is off, and the text below the screen says
  what to do (`installs_by_hand`, `desk_note()`) until the new helper answers or "Hide this text" is pressed.
- The buttons that belong to the text have their own line now. In the row of the fixed buttons they pushed the window wider (1317 instead of 1059 pixels).
- Tested: unit tests (only the 3 known failures: no 7z here, and two in test_share_foreign.py), the real window with libvirt, VM off and running.
- Not tested: a real Windows or Ubuntu that installs from the disc, and that the text goes away when the new helper answers.
