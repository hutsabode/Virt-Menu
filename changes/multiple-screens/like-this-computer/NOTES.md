# Full screen as if the VM ran right on this computer, and helper 2.9.0

Against wip/next-source.tar.gz of 26 Dec 08:06 (1.48.0). It brings both programs of helper 2.9.0, built from the sources in this patch.

**What it does.** The arrow beside Full screen has three choices about monitors now: one monitor, "as if the VM ran on this computer", and several monitors chosen by hand.
The second one finds this computer's real monitors, leaves out simulated ones, and puts the VM's main screen on the main monitor and each other one where it fits best.
With Direct Access and helper 2.9.0, the VM's desktop is arranged like the monitors until full screen ends (`IN_PLACE`, `PIC_CAN_PLACE`, `helper/desk.c`).
The old arrangement is kept in config.json under `stood` until it is back in place. A screen of the VM that this computer doesn't show keeps its place, because it can be a real monitor at the VM's card.
With an older helper, only the matching is done, and a message says what is missing. RDP gets one screen for each real monitor. SPICE and VNC fill one monitor.

**Also in helper 2.9.0:** the list of a VM's monitors (`struct place` in show.h) carries each one's maker, model and serial number and its own name, after the zero that ends the old name.
The coming page for arranging all monitors uses it. An older Virt Menu doesn't see it.

**New files in the helper:** desk.c and desk.h. All three build scripts name desk.c.

**Tested:** all unit tests. The whole program in GNOME Shell with two monitors, against a simulated VM with four screens: start, the mouse on both monitors, F11, Pause and back, fewer screens, an older helper, closing the program.
The helper's part against real KDE (KWin) and GNOME desktops with three screens: stacked, three with one on top, and the old arrangement back.
**Not tested:** real Windows, real X11 with several screens, real monitors, All Shot with helper 2.9.0.
