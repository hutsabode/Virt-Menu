# Kill All and Clear Screens

On top of 1.59.0 plus one-arrange.patch. Only Virt Menu changes, no helper. New file: virtmenu/all_off.py.

- Two buttons below Arrange and Set Screens.
- Kill All: one question that names the VMs, then all running VMs are asked to shut down. What still runs after 5 minutes is forced off. The time left is on the button, on every page. A second click stops the countdown or forces them off now. "Ask them, but force nothing" is in the first question. Paused VMs are left alone, and so is a VM that was off and was started again. Closing Virt Menu ends the countdown, and it asks first. All connections in the list count, not MeshCentral computers.
- Clear Screens: everything off this computer's monitors and those at VMs' cards, and the arrangement empty. No question. The old arrangement is under Saved arrangements as "Before Clear Screens". The places of the monitors (step 1) stay.

## Tested
Unit tests: 1555 passed, with new ones in tests/test_all_off.py. Whole program with simulated VMs and two monitors: every way through Kill All with a shortened wait, Clear Screens with the arrangement and with one full screen.

## Not tested
- The full 5 minutes in one go, and real VMs.
- Clear Screens with screens on monitors at VMs' cards.
- "Restart into ..." during a countdown.
