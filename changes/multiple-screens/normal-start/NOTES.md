# Virt Menu opens at its normal size, on its own monitor

Order against 1.35.0: `../way-out/way-out.patch`, then `share-input/full-screen/full-screen.patch` (the one of 13:26 UTC), then this one. It changes
`look.py` and `tests/test_look.py`. No helper changes.

## What is known about the user's fault
- config.json holds `"maximized": true`. Versions up to 1.35.0 (1.34.0 too) follow that at every start.
- The user has two monitors, one above the other, the main one below. On GNOME Shell 50.1 with that layout, 1.35.0 then opens on the UPPER monitor,
  wherever it was saved, because it maximizes before the window is shown. There is no top bar there, so the window covers the whole monitor.
- xprop on the user's computer showed real FULLSCREEN and STICKY as well, also as root with no saved settings. This was NOT reproduced. Nothing in
  1.35.0 asks for full screen at a start, so something in the desktop may do it, for example an extension that remembers windows. That is a guess.

## What it does now
- A saved "maximized" from an older version is not followed. What this version saves carries `"kept": true` and does come back.
- A window that comes back maximized does so on the monitor where it was, because it is maximized only once it is shown.
- Full screen or maximizing in the first 3 seconds, which nobody asked for, is undone at once, and the window goes back to its place. At most 3 times.
- Nothing is saved in those 3 seconds.
- The log says what was saved, the free areas, each time this was undone, and the state after the start.

## Tested
Real GNOME Shell 50.1 in Ubuntu's mode with dock and top bar, headless, two 1920 x 1080 monitors one above the other, the window through XWayland:
nothing saved, old "maximized", new "maximized" on either monitor, a saved size as large as the monitor, and another X program that puts the window in
full screen, maximized and sticky, once and up to 9 times. It never stayed in full screen, and opened maximized only where this version had saved that.
Also under mutter alone with one monitor. All unit tests.

## Not tested
The user's own desktop and its extensions, and scaled monitors.
