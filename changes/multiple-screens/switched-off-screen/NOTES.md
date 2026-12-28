# Switched-off screen (Linux helper 2.6.4)

Base: next-source.tar.gz with 1.32.0. Apply with `git apply switched-off-screen.patch`.

## The fault
KDE lists a switched-off screen, too, but without a geometry. ask_kde() stopped at the first one. In ubuntu-studio-26.04-NVIDIA the
simulated Virtual-1 is off and comes first, so the places of all screens were lost. The results:
- The mouse was off until the places had been measured with the pointer, and whenever that went wrong. The two real screens stand one
  above the other, so without places a click at height y landed at about 2y.
- "main one not known", and "Make Screen ... the main one" did nothing.

## Changes
- helper/linux.c: switched-off screens are passed over. The log says why places are not known, and the size of the whole desktop.
  The main screen is asked for again after 30 seconds if KDE did not say.
- Taken in: allshot/for-shared-helper/stills-places.patch (stills.c, stills.h, linux.c). Pictures for All Shot carry the places.
- picture.py, picture_memory.py, glass.py: the helper's log, the places and the first 8 clicks are in Virt Menu's own log.
- screens.py: "Move the taskbar to Screen N" replaces "Make Screen N the main one". Not offered while the main screen is unknown; an entry
  then says why. A message appears when the VM does not do it within 20 seconds.
- guest.py: Linux VMs need 2.6.4. The Windows helper is unchanged, so do not rebuild it.

## Tested
- The fault was made to happen with 2.6.3 in a KDE 6.6.4 VM (three screens, the first listed one switched off): main screen not known, and the places only measured with the pointer.
- 2.6.4, KDE, same case: one above the other, shifted, side by side, screens of 1024x768 and 1280x800, main screen not at 0,0.
  The pointer was within 2 pixels at every aimed point. For some seconds after a rearrangement it can still be off.
- 2.6.4, GNOME: four arrangements, exact.
- Window: clicks on both screens, moving the main screen there and back, both messages.
- Stills: two requests in the KDE VM, places and desktop size right.
- Unit tests: all passed.

## Not tested
- A real NVIDIA card, X11 desktops, the full "Set up again" with this version.
