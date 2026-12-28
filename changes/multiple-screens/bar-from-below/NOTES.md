# The bar of full screen always comes

Against `wip/next-source.tar.gz` 1.38.0 (sha256 bf9c5652...), which already holds leave-before-closing.patch. It changes `screens.py` and
`tests/test_identify.py`. No helper changes.

## Changes
- With a monitor right above, the mouse goes on to it when it is thrown up, and the bar never came. Now the bar comes out when the pointer leaves
  through the middle of the upper edge, at any speed, and waits 2.5 seconds for it. Once per crossing, and not at the corners.
- Full screen that the desktop turned on had no bar at all. A VM's display now gets the bar and the note with the way out. A page leaves full screen.

## Tested
- Real GNOME Shell 50.1, two 1920 x 1080 monitors one above the other: thrown up at 15, 40, 120 and 400 pixels per 12 ms, the bar came out each
  time and went after 2.7 seconds. When the mouse came back to it, it stayed. Up at the left corner it stayed in.
- mutter: full screen by the desktop on a VM's display (bar, F11 leaves), right after leaving, and on a page. All unit tests.

## Not covered here
The mouse going to another computer (nas) at the far edge of the upper monitor. The sharing thread has that part. With it open, the pointer can still
leave this computer when it is thrown up, and F11 then goes there, too.
