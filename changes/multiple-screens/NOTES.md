# Multiple screens on a passed-through card: patch against Virt Menu 1.16.0

Apply `multiple-screens.patch` in the source folder with `git apply` (it has binary files). Version number and changelog are left to the release.

**What it does:** Direct GPU Access shows all screens of the VM's card in one picture, placed as on the VM's desktop. The arrow next to
Full screen picks one screen, and the bar in full screen changes between them. F11 is all screens. The choices only appear when the VM has several screens.

**Files:** new `helper/split.c`, `virtmenu/arrange.py`, `virtmenu/glass.py`, `tests/test_monitors.py`. `picture.py` keeps your console switch;
a new frame on any screen counts (`newest()`). `guest.PICTURE_NEEDS` is now 2.3.0 for both systems, so older helpers are offered the new one.
README has the new paragraph and the new SHA-256.

**Helper:** 2.3.0 for both systems. `shared-helper/` still has the old one: copy `helper/` there, including `split.c`, with new SHA256SUMS.
Both files can be rebuilt byte for byte (Windows: Ubuntu 26.04's compiler; Linux: Zig 0.17.1).
The Windows program had to change (one thread per screen, sharing out the memory). It uses no Windows functions of a new kind, but Defender has not seen it.

**Shared memory:** new VMs get 64 MiB (1080p), 128 (1440p) or 256 (4K), which is enough for three screens. *Set up again* enlarges it in VMs that have less.

**Tested**
- All tests pass on Ubuntu 26.04: 613 passed, 6 skipped. After a last change of one text in advice.py only the tests near it were run again.
- Linux VM with a test card with three outputs, shared memory and private network: pictures, mouse on every screen, screens switched off, on and resized.
- Windows helper under Wine with three screens, both ways, also with the real window code: the same. Wine has no direct copying, so only the slow way ran.
- New window with helper 2.2.0: one screen at a time, and a line that says how to get all.

**Not tested:** real graphics cards, real Windows and its direct copying of several screens, Defender, All Shot with 2.3.0, dragging a window from screen to screen,
two cards in one VM, Ctrl+Alt+F1 with several screens.
