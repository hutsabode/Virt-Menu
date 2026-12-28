# Full screen only on monitors at passthrough cards

Apply on the 1.50.0 source (wip/next-source.tar.gz of 26 December, 19:26 UTC).

Before: when only monitors at VMs' cards were chosen under "Choose where each screen goes", Virt Menu still put a screen on this computer's main monitor.
Now: nothing opens on this computer's monitors. The chosen monitors show the VM, Virt Menu stays an ordinary window, and it goes on while other pages are open. F11 or
Full screen on the VM's page ends it, and Scroll Lock on such a monitor gives that one back. A VM that has the card must run; its monitor is tried again every two seconds.

A choice made with 1.50.0 can hold the unwanted entry for the main monitor. It can't be told apart from a real choice, so it stays until "Its desktop" is chosen for that monitor.

Tested: unit tests, and the whole program in GNOME Shell with simulated monitors and a stand-in for the loan (on, other page, F11, button, choice changed meanwhile, own monitor added).
Not tested: real cards, monitors and Windows. RDP can't be shown on these monitors, and the program says so. "Arrange all screens" already left this computer's monitors alone, by reading only.
