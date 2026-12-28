# Next VM: the note in the corner, and two faults

`next-vm-2.patch` goes on wip/next-source.tar.gz as it was on 26 December, 00:19 UTC (version 1.44.0, not released yet). Program only, no helper.

- The note "1 of 4" stands in the upper left corner of the screen, on VMs, MeshCentral computers and this computer's desktop. In full screen it is just
  below the height of the bar that drops down, on the desktop below the desktop's own bars. In the window there is no such note, as before: the line at the
  bottom says it. Identify's labels stay in the middle of their screens.
- With RDP, one press of the key could count as two when the next VM opened slowly.
- A press within about 0.3 seconds of arriving on the desktop was often lost (5 of 24 in a test, now 0 of 24).
- The log says how long the way back from the desktop took, and when a Pause came that was not taken, for example because Ctrl was held.

Tested: GNOME Shell in a test system with SPICE, VNC and RDP, window and full screen. Unit tests 417, 397 and 323 passed, with a display 27.
Not tested: a real computer, a MeshCentral computer (it uses the same code). The owner sees about one second from the desktop to the first VM. In the test it is
0.04 to 0.07 seconds, so it is not proven that the lost press was that second. The new line in the log will tell.
