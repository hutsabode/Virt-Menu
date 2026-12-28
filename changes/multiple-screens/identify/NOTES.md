# Identify, for 1.28.0

`identify.patch` applies to wip/next-source.tar.gz (1.28.0 in progress, Dec 24 20:09 UTC). Apply with `git apply`, it holds binaries.

- **More > Identify**, and a button in the bar at the top in full screen: for five seconds each screen that shows has a label with the VM's
  name, the screen's number, the monitor's name, its card and the resolution. Same for every VM and display. New file `virtmenu/identify.py`.
- **Helper 2.6.1, both systems.** It tells the monitor's name, inside the old field for the card's name, so old and new helpers and windows mix.
  On Windows its log also names monitors that Windows leaves unused.
- **The helper's VNC part is gone** (vnc.c, vnc.h). So this must ship together with the change of "Show main screen over RDP and VNC", which has
  Virt Menu serve VNC itself. With main_screen.py still in use, VNC would lose the main screen.
- The binaries in the patch are the only pair for 1.28.0. That other change needs none. The hash in README.md belongs to this .exe.

Tested: 695 unit tests pass, 7 are skipped. GNOME VM with two screens: window, all screens, full screen, boot screen, mouse goes through. Windows
helper under Wine: two monitors, names, mouse, a moved screen. Not tested: real Windows, a real monitor's name on a real card.
