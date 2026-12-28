# Windows mouse fix: patch against Virt Menu 1.19.0, on its own

Apply `windows-mouse.patch` to `wip/next-source.tar.gz` with `git apply`. Windows helper 2.4.1. The Linux helper stays 2.4.0.

**Fault:** when Windows moved its screens (another main screen, another resolution), the helper could keep a place from the middle of that change
for good, because it compared the desktop only with a measurement from after the change. Every click was then off by the same distance.

**Fix:** the place always comes fresh from Windows, twice a second for the mouse and once a second or more for the picture. If it differs, the picture is set up again.

**Tested:** under Wine with two screens. With a wrong place put in on purpose, helper 2.3.0 is off by that distance in every click, and 2.4.1 is exact on both screens.
A screen moved while running is exact, too. All unit tests pass.
**Not tested:** real Windows, direct copying. Wine only copies the slow way.
