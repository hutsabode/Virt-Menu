# No flash of Windows' desktop when a lent monitor changes (on the 1.50.7 source)

After each change on the arrangement page, all lent monitors were given back and lent anew. The VM's own desktop flashed up on every one, for up to 2 seconds with the Windows helper in Wine.
- Wall.show() keeps the loans that stay the same.
- A new picture on a monitor takes over from the old one without a give-back in between. If the new source brings nothing for 2 seconds, the monitor is given back until it does.
No new helper is needed.

Tested: all unit tests (412, 527 and 428 in three parts). From start to finish with the real Windows helper 'show' in Wine, with four monitors placed as the user has them: Ubuntu-like VNC picture on the left one, another screen there and back, the right one too, four fast changes, to step 1 and back, its own desktop again, End. A picture of all four monitors was right after each step.
Not tested: real Windows, real cards.
