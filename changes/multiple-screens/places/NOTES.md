# VMs with and without a place under Arrange
For the source of 1.58.4.

## The rule, in the owner's words: unassigned VM screens go before assigned ones, and assigned screens go to their assigned screen, whatever that is
- A VM with a place goes to that monitor with Full screen, whichever it is: the main one, another one of this computer, or one at a VM's card. A place that Arrange gave it by itself, because its screen was open, counts only after it was shown that way or put there by hand (`cfg["wall"]["auto"]`).
- A VM without a place takes the first monitor in the usual order, also when another VM is arranged or showing there. One without an arrangement is preferred within the same step.
- Set Screens, while such a VM's screen is open, shows the saved arrangement and this VM on top of it. Once more ends all of it. In all other cases Set Screens is as before.
- What was arranged there comes back as soon as the VM without a place is taken off, or when the VM that belongs there is opened and Full screen or Set Screens is pressed (`Wall.under`). The saved arrangement doesn't change.
- Full screen of a VM that the arrangement shows on its own monitor takes it off there, so the button always does something.
- A choice in the arrow beside Full screen still goes first.

## Tested
Two simulated monitors: VNC, Direct Access, SPICE and real RDP, in all of these cases. A monitor at a VM's card with stand-ins for the helpers. All unit tests pass, with one more case for the loans.

## Not tested
Real monitors and cards, MeshCentral computers.
