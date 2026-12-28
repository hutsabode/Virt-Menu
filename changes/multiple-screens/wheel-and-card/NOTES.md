# wheel-and-card, on 1.50.9

1. The mouse wheel changed lists, numbers and sliders that came under the pointer while a page scrolled. On the arrangement page that put the next VM on the chosen monitor without a click.
   It is the likely cause of Proxmox on the LG TV, and perhaps of the choice for the NVIDIA monitor that got lost in 1.50.7. Now the wheel only scrolls, in the whole program (ui.py).
2. A monitor at a card goes with the card to the VM that runs with it. Until now it stayed with the VM whose helper told of it last, even when that one was off. When nothing can show there,
   the bar, the page and the log name the card, the VM and what is missing.
3. A screen that waits for its second click is put down when a showing begins or ends.
4. The log tells what started each placement (a drag, two clicks, the list), who ended a showing, how many new pictures a shown screen had and when the last one came, and whether the
   VM's screen changed after a click.
5. The menu entry is called "Clear this monitor".

Tested: unit tests. The whole program with real wheel events, which changed the choice in 1.50.9 and scroll the page now. The monitor that changes its VM, with a made-up card.
Not tested: real Windows, real cards. Which VM has the NVIDIA card on the user's computer, and why its helper doesn't answer, is not known. The new text will say.
