# One graphics card for several VMs, and a check that only warns

`reuse-gpu.patch` goes on 1.36.0 with `patch -p1`. It also applies after firmware-tpm, type-copied-text, remove-button, no-locks and remove-anyway, in that order. The version number is unchanged.
No helper change, no new package, no new root command.

- **Fault:** `gpu.review()` refused a card that another VM had with the other choice under "When". Now the newest choice counts for all VMs with that card (`one_mode()`), and the page names those that change.
  "When" follows the card until the person chooses it.
- Under each device: "Belongs to win11-AMDGPU (running)". It goes by libvirt's definitions (`Host.hardware_users()`), so cards given in virt-manager count, too.
- **Starting a VM while another one has the card:** it names that VM and offers "Shut down and start" (`free_hardware()`). Cancel changes nothing. If libvirt refuses the start for another reason, that is as before.
- **The check never stops the setup.** What probably goes wrong is a `gpu.Risk`, a kind of warning: red, and "Do it anyway?" before the changes are shown. With all cards reserved or no monitor left, it says how to get back
  (`virtmenu_off`, or SSH). "Set up passthrough" is never grey.
- Still an error, because Linux can't do it: a disk that Ubuntu runs from, chipset parts, a device that is not there.
- When the person reserves every card, the setup gets `every_card`, and the udev rule then leaves out its check that keeps the last card for Ubuntu. All other setups keep that check.

Tested: unit tests, alone and with the five other patches (two in test_share_foreign.py fail with and without this patch), and the real window with libvirt's test driver and simulated PCI devices like the owner's three cards.
Not tested: real cards, a real restart with every card reserved, a VM that ignores the shutdown request.

# start-anyway.patch, on top of reuse-gpu.patch

- **Fault (the owner, 25 December):** `prepare()` refused a VM that was running. windows11-AMDGPU was being installed, so its card could not be added. A running VM can now be set up. Only its definition for the next start changes,
  and the page says that a shutdown is needed, not a restart from inside.
- **Start without the card this time**, a third choice when another VM has the card: `Host.start_once()` starts the VM without it and keeps the setup. Without a virtual screen it gets a VGA one for that start.
  libvirt's hook now only hands over what is in the VM's definition at that start.
- **A card that counts as taken although no VM runs** (`core.CardHeld`): a leftover note in libvirt, or a QEMU process that libvirt doesn't know. The window says which and offers to free it.
  New root command `let-go ADDRESS,… [PID …]`: ends the processes the person agreed to, if they are QEMU with this hardware, and starts libvirt's service again. A leftover note of Virt Menu itself is cleared without asking.
- A reserved card that fell back to Ubuntu's driver is taken at the start if no program uses it, without a restart.

Tested: unit tests with the five other patches (the same two fail in test_share_foreign.py), the window with libvirt's test driver, and `apply()` with a copy of the owner's setups.
Not tested: real cards, a real restart of libvirt's service with VMs on, the start without the card with real QEMU.

# no-reserving.patch (third patch, against 1.37.0)

The owner: "remove the ability to reserve a gpu or any other hardware as should always be taken upon boot" and "you could have a flag in use but not a reserve".

What changes
- The choice "When" and the choice "When the VM gets it" on the build screen are gone. So are the page and the root command `reserve`. A VM takes its hardware when it starts
  and gives it back when it stops.
- A card says "in use by X" only while X runs with it. VMs that are off are not named on it.

What happens to the cards that are reserved now on the owner's computer
- `load_plans()` reads the old mode "boot" as "switch". Nothing is asked. The rule for udev stays the same, letter for letter, so no restart is needed.
- The Radeon and the RTX 3050 stay on vfio-pci while no VM runs. They belong to no VM, and whichever starts first takes them.
- `/etc/virtmenu/reserved.json`, if there is one, stays in effect and can be given back under Undo passthrough.

What happens to the card that Ubuntu's desktop is using
- It is never kept from Ubuntu (`gpu.idle_cards()`): Ubuntu keeps its last card, and every card that has all of its monitors. If a VM has such a card, it changes hands when the VM
  starts, and Virt Menu asks before the desktop closes.
- A card that Ubuntu's driver has right after the first setup: Virt Menu asks before the start. After one restart Ubuntu leaves it alone and nothing closes.
- A start from another program (virt-manager, virsh) can't ask. It closes the desktop if the desktop uses the card.

Still open: the card "What should Ubuntu do with a VM's GPU while no VM uses it?". This patch does "Leave it alone". For "Use it for the desktop", `idle_cards()` returns [].

Tested with simulated cards and the owner's plans.json, also with the Radeon added by `virsh attach-device --config` (it is not added twice). Not tested on real cards.
All tests pass except two in tests/test_share_foreign.py, which fail here without this patch, too.
