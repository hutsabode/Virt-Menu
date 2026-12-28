# Full screen on several of this computer's monitors (for the version after 1.47.0)

Made against wip/next-source.tar.gz of Dec 26 06:45 (1.47.0, with the mouse at the edge and "Virt Menu on a VM's own monitors"). It doesn't change the helper.

**What it does.** The arrow beside "Full screen" has "Full screen on several monitors…" for every VM. The page lets the person choose which of the VM's screens fills
which monitor of this computer. "Full screen" then uses all of them at once: one whole VM screen on each monitor. The mouse goes from one to the other as this computer
has them arranged. F11, Pause, the wheel click and Scroll Lock work on each. What was on the monitors stays behind the windows and is back afterwards. Nothing
changes until the person chooses it.

If the person picks a screen in the bar that is on another monitor, the two change places. The mouse at the edge works from each monitor.

**Limits.** Direct Access only. RDP, SPICE and VNC use one monitor, and the page says so. The bar at the top and the labels of Identify show on the main monitor only.

**Tested:** all unit tests (new: tests/test_spread.py), and the whole program in GNOME Shell with two monitors and a stand-in for the VM with four screens.
**Not tested:** real monitors and a real card, monitors with different sizes or scales, desktops other than GNOME, three or more monitors.
