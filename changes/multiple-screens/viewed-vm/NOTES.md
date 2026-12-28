# Arrange begins with the VM that the person is looking at

Applies to 1.53.1. Helper unchanged. Set Screens is untouched, as the user asked.

- Arrange, and "Arrange the screens of all VMs…" beside Full screen: coming from a VM's screen (or its full screen page), that VM goes on this computer's main monitor and is chosen, and the page opens at
  2. Screens. If it is on a monitor already, that one is only chosen. A VM that is off isn't placed, and the page says so.
- If another screen was there, the page names it, and the button "Put … back" undoes it, also later, as long as the VM is still in its place (cfg["wall"]["swapped"]).
- While a showing is on, the new place counts from the next Show, because it would otherwise cover the main monitor with this page on it.
- README has it.

Tested: all unit tests; the whole program on two simulated monitors, for all of the cases above.
Not tested: real monitors.
