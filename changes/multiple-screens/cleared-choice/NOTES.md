# A cleared choice of monitors no longer stops Full screen
For the source of 1.58.3.

The owner got "No monitor is chosen for this VM" with ubuntu26.04. Full screen's page saves an empty choice when it is cleared, or when it is used without a screen on any monitor, and that counted as "only monitors at VMs' cards, and none of them". Now an empty choice, or one whose monitors are all gone, goes by the usual order: this computer's second monitor, another VM's card, its own card, the main monitor. The message is gone.

Tested with VNC and Direct Access on two simulated monitors: cleared, a monitor of this computer that is gone, a monitor at a card that is gone. The order with one monitor still works. All unit tests pass. That the owner's setting was empty is concluded from the message, not seen in the log.
