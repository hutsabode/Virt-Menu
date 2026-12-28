# Find the cards and their monitors. On the 1.50.4 source

- Monitors without a real serial number are now remembered by their kind and card, so one on the NVIDIA and one on the AMD card no longer get each other's place. Older places are taken over.
- One monitor of this computer can be the same as only one at a VM's card. "There are two of this kind" says that there are two.
- Every graphics card that a VM has, that is ticked for one, or that is hidden from this computer (vfio-pci) is listed in the first step, with one line on what is known or missing.
- Show and Full screen offer to start a VM that is off when monitors at its card were chosen.
- "Make it the main screen" for a VM's own monitor (through Direct Access, which has to be open).
- A click on a monitor says why the mouse doesn't go there. The log has "Monitors on the page", "Cards for VMs" and "The mouse on the desk".
- share_agent.py reports one more value ("fits"), so the background program has to be the new one.

Tested: unit tests, among them this computer's real monitor marks from the log, and the whole program with invented cards.
Not tested: real cards, Windows, making a monitor the main one from this page. Why the mouse stops at this computer's monitors on the real desk is not found yet; the new lines are there to say it.
