# Always out of full screen, mouse with older helpers, transparent labels

`full-screen-exit.patch` applies to 1.28.0 (wip/next-source.tar.gz) with `git apply`. The helper is unchanged: still 2.6.1, no new binaries.

- **Way out:** a note for five seconds each time full screen starts. F11 no longer toggles back when the key stays down. The bar comes along the
  whole top edge (away from the middle after 0.7 s), also when the desktop does not call our window the active one, and its timer survives an
  error. Leaving with the desktop's own keys works at the second try within ten seconds; before, it was undone every time.
- **Mouse:** the VM is told the pointer's place again when the picture moves. PICTURE_NEEDS for Linux is 2.5.2 now: helpers before that can forget
  where the monitors are, and the mouse is then off for up to half a minute. Virt Menu did not call 2.5.0 and 2.5.1 old.
- **Labels** of Identify and of the note: almost transparent ground, white letters with a dark outline.

Tested: 709 unit tests pass, 7 are skipped. Real window with a KDE VM with two screens: all ways out, also while the VM was stopped and while the
mouse was locked; mouse right at the first movement. Not tested: a Wayland desktop on the computer itself, only X11 with openbox; RDP.
