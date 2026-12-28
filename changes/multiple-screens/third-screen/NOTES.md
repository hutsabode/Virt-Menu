# Third screen of win11 (Windows helper 2.5.1, Linux helper stays 2.5.0)

third-screen.patch goes on wip/next-source.tar.gz of 1.21.0. The exe is inside it and also in bin/windows/.

- helper/capture.c: a screen that does not change gets its first picture by an ordinary copy after 0.4 s. Windows' direct copying only reports changes.
- helper/capture.c: monitors in Windows' own list that no graphics card reports are added last and copied the slow way.
- helper/capture.c: a further screen that cannot be copied tells its number, size and place, with fault 3.
- helper log: "Windows has N monitors: ...", with card and position, again whenever it changes. It is in the Debug report.
- picture.py, glass.py: such a screen keeps its place as a black area, and the line below says what is wrong.
- gpu_pages.py: the helper disc button is folded away under "Set up again fails: install the helper by hand".
- guest.py: Windows VMs with a helper older than 2.5.1 are told to press Set up again.

Tested: unit tests 630 passed, 6 skipped. Under Wine with three screens, and with three faults put in on purpose: a screen that the card
does not report, one that cannot be copied, and three that never change. The real window code against that helper. Not tested on real Windows.
The page with the folded button was not looked at in the running program.
shared-helper/ needs the new exe and source, too.
