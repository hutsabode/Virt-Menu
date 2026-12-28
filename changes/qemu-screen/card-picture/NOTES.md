# QEMU Screen and SPICE stay black on a VM whose desktop is on its own card (Win11 amdgpu)
Patch against 1.58.3 (`wip/next-source.tar.gz`, sha256 8a977901...). It has the new Windows helper in it, so apply it with `git apply`, not `patch`. Virt Menu's version number is unchanged.
**Helper 2.13.0, Windows only**, built with Ubuntu 26.04's compiler (which also gives the 2.12.0 file byte for byte): sha256 5f499670b75e16336ee4924f7318c87e25459ff5e1d8a5551a60f90d69d5e9f1.
The new helper has to get into the VM once: Add Deskflow.

**Cause.** Windows keeps the virtual screen off the desktop. For QEMU Screen and SPICE the helper asked Windows to duplicate the card's monitor there (SDC_TOPOLOGY_CLONE). Windows refused with
error 31, probably because the monitors are on two different cards, and the helper gave up.

- `helper/repeat_windows.c`: then the virtual screen extends the desktop, and a window that lets every click through covers it with the picture of the card's first monitor, pointer included. The card's
  monitor stays the main one. Direct Access takes the virtual screen off again, as before. With several monitors on the card it is done the same way; before, the virtual screen only stood empty beside them.
- When neither works, the text below the screen says so. With an older helper it says that Add Deskflow brings the way out. Before, it said nothing about it.

Tested: the drawing in Wine 26.04 on two halves of one screen (same picture, other sizes, a monitor that goes and comes back, clicks go through, stopping, no leak in 5 s, 5 % of a processor at 400 x 300);
unit tests (5 known failures, the same without the patch); the package builds.
**Not tested: a real Windows.** That covers the switch to the extended desktop with a VirtIO screen, the speed at 1920 x 1080, the sign-in screen, and whether QEMU's mouse lands on the main monitor as expected.
Known: the drawing goes on in the VM until Direct Access is opened or the helper ends, because nothing tells the helper that QEMU Screen was closed.
