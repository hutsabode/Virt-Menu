# Where Full screen goes when nothing was chosen for the VM
For the source of 1.58.2.

## The order, as the owner confirmed it
1. This computer's second monitor (unchanged since 1.58.0).
2. With only one monitor here: a monitor at another running VM's card that shows nothing else now. One with a place under Arrange comes last. That VM needs the helper.
3. The monitor at the VM's own card. The VM shows itself there already, so Virt Menu says so and offers "Full screen here". If that monitor is known to show another screen of the VM, it gets the one that is open.
4. This computer's main monitor.

A choice in the arrow beside Full screen, also the entry for Virt Menu's own monitor, comes before all of that. The first entry there has a new text. RDP goes straight to 4, because it locks the VM's own desktop.
If a monitor can't be lent, the next one is tried.
The first time in a session, Virt Menu waits 1.5 seconds, so that the helpers can call.

F11 at a monitor of a VM's card ends a full screen there (`Loan.f11`), also one that goes to chosen monitors at cards only. It didn't before; only Scroll Lock did. The shown VM doesn't get F11 then. With Arrange, and with a full screen that covers monitors here and at cards together, F11 at the card's monitor still goes to the shown VM.

## Tested
One simulated monitor in a headless GNOME, with VNC, Direct Access, SPICE and a stand-in for RDP. The lent monitors were stand-ins, too: which one is picked, the message, on and off, F11 there, a busy monitor, one that fails, choices. All unit tests pass, two of them new.

## Not tested
Real cards and monitors, the real helper with F11, the wait at the first time, MeshCentral computers.
