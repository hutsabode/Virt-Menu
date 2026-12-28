# F11 always leads out of full screen

Patch against the released 1.35.0 (`wip/next-source.tar.gz`, sha256 de0b779a...). It changes `app.py`, `screens.py` and `tests/test_identify.py`. No helper changes.

## What was wrong
- F11 only counted while a VM's display showed. On any other page it did nothing, also when the window filled the monitor.
- In full screen, when a page took the place of the display, neither F11 nor the bar's button led out: leaving stopped halfway with an error.
- Full screen that the desktop turned on was unknown to Virt Menu, so F11 on a VM's screen turned it "on" instead of off.
- Pressing F11 again and again could lead back in.

## What it does now
- F11 leaves full screen from every page, whoever turned it on. Escape does so on pages without a display. No failing step stops the others.
- F11 on a page without a display gives a maximized window its normal size.
- Full screen ends by itself 1.5 seconds after a page took the place of the display.
- If the desktop keeps the window in full screen a second after leaving, the window is made smaller.
  The same 1.5 and 5 seconds after Virt Menu starts, when nobody can have asked for full screen yet.
- When the desktop takes full screen away twice within a minute (before: 10 seconds), it stays away.
- The bar also comes when the X server names no window, as long as the mouse moves.
- The log tells each start and end of full screen, who asked for it, and when the desktop maximizes the window.

## Tested
- The whole program under GNOME's compositor (mutter 50.1, Wayland, one 1920 x 1080 monitor), with real key presses: each case above, a locked mouse,
  a VM that turns off, F11 pressed 2, 3 and 4 times quickly, and held for 3 seconds. All unit tests.
- 1.35.0 did not go full screen by itself on the pages Mouse and keyboard and New computer, also not after dragging the empty computer there.
  So why the user's window filled the screen is still open. The new log lines are there to show it.

- Starts of the program: put in full screen by the desktop (it leaves by itself), saved as maximized (it opens maximized, F11 makes it normal),
  saved as large as the monitor, and saved larger than the monitor (it opens at 1500 x 950).

## Known limit
- If the saved normal size is as large as the monitor, F11 on a maximized window ends "maximized", but the window still fills almost all of the screen.
  The saved size is handled in look.py, which this patch does not touch.

## Not tested
- RDP, SPICE and VNC displays, and GNOME Shell itself.
