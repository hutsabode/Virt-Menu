# The "1 of 4" note stands clear of the dock

Applies to 1.44.0, with or without `wheel-on-desktop.patch`.

- The note of Next VM now stands 140 pixels from the left and 62 from the top of the monitor (or of the VM's area in the window), the same at every stop. Ubuntu's dock is
  up to about 90 pixels wide, and a VM with Ubuntu shows its own in the same place.
- On this computer's desktop it is measured from the monitor and not from the free area, so that it doesn't jump. On a very narrow screen it moves left again.

Tested: GNOME Shell with two monitors, SPICE and VNC, window and full screen: 140, 62 at every stop where the note was seen. All unit tests pass. One earlier run right after
switching to the new source folder had five failures; four of them never came back, also not in 8 repeats of the wheel tests under load. Their cause isn't known.
Not tested: a real computer, a dock on another side, RDP and MeshCentral stops.
