# Full screen is left before the window closes, and undone faster at the start

Against `wip/next-source.tar.gz` with version 1.37.0 (sha256 at the end). It changes `app.py`, `look.py` and `tests/test_look.py`. No helper changes.

## What the user's log of 1.36.0 shows
At the start at 09:48:54 the window was put in full screen and sticky four times, 0.5 seconds apart. Virt Menu undid three of them and gave up, and
the last resort got it out after 5 seconds. The saved setting of Virt Menu was normal. The run before had been in full screen, with no line that
ends it. Nothing in Virt Menu asks for full screen at a start.

The source of the GNOME extension "Smart Auto Move" fits this: it stores full screen and "on all workspaces" of each window, puts it back at the next
start, looks after 500 ms whether it stayed, and tries up to three more times. Whether the user has it is NOT confirmed.

## What it does now
- Closing the window in full screen, or restarting into a newer version, first leaves full screen and closes 0.6 seconds later.
- Full screen that nobody asked for at the start is undone once after 0.9 seconds, not at once. The other program is content by then and stops.
- The last resort after 5 seconds stays, the one after 1.5 seconds is gone, because it would come in between.

## Tested
Real GNOME Shell 50.1 in Ubuntu's mode, headless, two monitors one above the other, with my own small program that remembers full screen like that
extension. The extension itself was not installed.
- Without the patch: the four times 0.5 seconds apart and the way out after 5.0 seconds, as in the user's log.
- With it, closed in full screen: the next start is normal, nothing puts it in full screen.
- With it, killed in full screen: one time in full screen, normal again after 1.1 seconds, and it stays so.
- All unit tests.

## Not covered
If Virt Menu is killed, or the computer goes off, in full screen, the next start still shows full screen for about a second.
eda787514af8c66d6c4e10a805ea89c6ebefe55feca6b8b3b624010d9079f02d  /mnt/project-files/virtmenu/wip/next-source.tar.gz
