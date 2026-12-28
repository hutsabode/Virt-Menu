# put-it-there, on 1.50.8 (wip/next-source.tar.gz with no-flash in it)

The user is stuck on this page, so please release at once.

- Arrangement page: "1. Layout" and "2. Screens" always at the top, "Clear the screens", "Clear the layout", "Bring the layout back".
- A screen let go up to 60 pixels beside a monitor goes to the closest one. Farther away, the page and the log say that nothing changed.
- Show no longer asks before a picture goes to a monitor at a VM's card. Its default answer was Cancel, and after that nothing was shown or logged. The warning stands on the page when the
  screen is put there. "On this VM's monitors" still asks once for each VM.
- The log names every drop, what each of the monitors shall show at Show, and why one can't.
- What was put on a VM's monitor comes back by itself when Windows' monitors change or the helper starts again.
- In full screen, too, the mouse follows the layout of the page instead of Windows' own arrangement.

Not known: which of the silent ways the user's choice took. The 1.50.7 log can't tell, and the same layout works here.

Tested: all unit tests; the whole program with drags sent to the page's own handlers and the user's layout; the case with the real Windows helper in Wine.
Not tested: real Windows, real cards. The mouse in full screen has unit tests only.
