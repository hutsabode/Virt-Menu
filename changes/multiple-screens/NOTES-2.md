# Multiple screens, second part: patch against Virt Menu 1.18.0

Apply `multiple-screens-2.patch` to `wip/next-source.tar.gz` of 02:13 with `git apply` (it has binary files). Version and changelog are left to the release.

**Fixed**
- The screen of the VM's virtual video card is one of its screens (Linux and Windows helper). It was left out as soon as the real card showed something.
- The arrangement comes from the desktop's own settings (GNOME, KDE Plasma, Windows) and is followed when it changes. Other Linux desktops: measured with the pointer, as before.
- The virtual screen could arrive black, and the helper could keep the desktop from using it when it started before the desktop.
- *Insert the helper disc* put in the driver disc, whose helper is as old as that package (0.1.302 has 2.0.x). It now always puts in this version's own helper disc, afresh, and then says what to do inside the VM.
- With an older helper, the picture says so and names *Set up again*. It did not for Windows.
- SPICE and VNC: a note says that they show only the virtual screen, with a button to all screens.
- Several screens stand on All Shot's dark grey.

**Helper:** 2.4.0 for both systems. `shared-helper/` needs the new `helper/` folder and binaries. The disc of `virtmenu-drivers` still has the old helper in its folder `virtmenu`, until that package is built again.

**Tested:** 622 tests passed, 6 skipped. Linux VM with a virtio screen and a second (test) card, KDE and GNOME: both screens, places, exact mouse, arrangement changed while running, shared memory; private network with KDE. Real window: all screens, one screen full screen. Windows helper under Wine: three screens, and a test build that counts two of them as virtual.

**Not tested:** real graphics cards, real Windows with a second card, Defender, the disc button in a running VM, fractional scaling, All Shot with 2.4.0.
