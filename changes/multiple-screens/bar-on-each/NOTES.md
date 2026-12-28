# A bar on each covered monitor, which can free that one alone

Applies to 1.53.3. Helper unchanged.

- **The fault:** with a monitor above, a quick move to the upper edge runs on to that monitor. The X server hears no more of the pointer there (Wayland), and the bar of the arranged screens knew nothing of that. The
  bar of a single VM's full screen did. That code is now shared: `full_screen.Upward`. Reproduced with the old version, gone with this one. The old bar also never showed by itself, so nobody could know of it.
- Each of this computer's monitors with a screen has its own bar. It shows for 6 s at first.
- **Take it off this monitor** frees that monitor. The others go on without a new connection, and the arrangement stays as it is: End and Show bring it back (`Wall.aside`).
- README has it.

Tested: all unit tests; in GNOME (Wayland, Virt Menu over XWayland, as on the user's computer) with a real pointer on two monitors one above the other: resting at the edge, a quick throw with an empty desktop above, both
monitors covered, a click on the new button, two screens of one VM where the one with the connection is taken off, the last one taken off. The full screen of a single VM still behaves the same.
Not tested: the user's own monitors; a monitor that stands upright, where the bar has two rows; the bar while the shared mouse is on a VM's monitor.
Not changed: when one VM alone fills several monitors by "Full screen", only the first of them has a bar.
