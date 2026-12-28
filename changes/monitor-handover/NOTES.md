# Handing a card's monitors between Ubuntu and a VM, with the desktop open

**State: stopped twice on 26 December 2026, the second time after the code was begun (see the end).** The owner prefers to keep the cards hidden from Ubuntu and to let the VMs start them, as Virt Menu does today.
No release was changed and nothing was tested. These are findings from reading the 1.50.4 source and Mutter 50.1 (Ubuntu 26.04), and a plan.

## The idea
Ubuntu uses all cards and monitors. When a VM with a card starts, only that card's monitors go dark, the card goes to the VM, and it comes back afterwards.
The whole card moves, so all of its monitors go together. The built-in graphics (0000:14:00.0, the boot card) keep the desktop.

## What the computer looks like (debug report of 23 December)
- RTX 3050 at 01:00.0 and RX 6800 XT at 04:00.0, both on vfio-pci. The kernel options also name them: `vfio_pci.ids=10de:2507,10de:228e,1002:73bf,1002:ab28`.
  Removing Virt Menu's udev rule alone may therefore not give them back to Ubuntu.
- The desktop is GNOME (gnome-shell in the slowdown report of 23 December). The owner reports that both cards went to VMs and came back, but gdm3 had to be stopped.

## What the program does already (gpu.py)
- `detach()` and `attach()` take a card from Ubuntu's driver at the VM's start and give it back at its end.
- `desktop_uses()` closes the desktop as soon as gnome-shell has the card open. It also does so for any card with a frame buffer, although only the boot card's matters.
- `idle_cards()` is what keeps the cards hidden. There is no choice per card.

## Why gdm3 had to be stopped
Mutter 50.1 adds a card that appears, but has no code that drops one that disappears: it keeps the card's file open until the session ends.
- NVIDIA's own driver: as far as I know it can't be unloaded or taken while that file is open. With GNOME the desktop would still have to close. Not tested.
- amdgpu and nouveau: as far as I know they can be taken away with files open, so the desktop might stay. Not tested. Each round would leave an old file open in GNOME.
- KWin (KDE) is reported to let go after a "remove" event: https://github.com/Bensikrac/VFIO-Nvidia-dynamic-unbind (tested there on Arch only).

## Plan, if it is taken up again
1. Before the card is taken: write `off` to `/sys/class/drm/cardN-*/status`, then `remove` to `cardN/uevent`, and wait until `enabled` says disabled.
2. Close the desktop only if there is no other card, if it is the boot card, or if NVIDIA's driver is still held open.
3. A list of cards that Ubuntu may use between VMs, for example `/etc/virtmenu/desktop-cards.json`. `idle_cards()` leaves them out.
4. For these cards, vfio-pci must forget the numbers from the kernel options (`/sys/bus/pci/drivers/vfio-pci/remove_id`), but never while a VM has the card.
5. VMs that got their card in virt-manager have no plan in Virt Menu, so `hook()` skips them. They need the same hand-over.
6. A switch per card in the menu, and no stand-in monitor on the arrangement page while Ubuntu itself shows that card.
7. First test: a simulated PC with real gnome-shell and two cards. `build-test-pc.sh` makes the Ubuntu 26.04 root for it in under three minutes (mmdebstrap finished here). It was not booted.

## Second round: unfinished code, never run
`unfinished-on-1.50.6.patch` goes on the 1.50.6 source with `patch -p1`. **Do not release it as it is.** It compiles, but no test was run, not even the old unit tests.
It takes the way with closing GNOME, which the owner has done by hand.

Written:
- `hand_over.py`: the choice per card, giving a card back to Ubuntu's driver, a second try for a card that doesn't return, checks before the desktop closes (IOMMU, memory).
- `gpu.py`: these cards are left out of the hidden ones, VMs set up in virt-manager get the hand-over too, the log is written to the disk at once, `virtmenu-gpu monitors on|off ADDRESS`.
- `vfio-bind desktop`: at every start, vfio-pci forgets cards that `vfio_pci.ids` names.

Missing: the page in Virt Menu, better words in the question before a start, new tests, the simulated PC, the README.

Likely fault in 1.50.6, from reading only: `hook()` opens the way to the person's PipeWire before `detach()` closes the desktop. That PipeWire ends soon after the desktop does, so a VM with
PipeWire sound may then not start. It only matters when the desktop closes, not for hidden cards. The patch changes the order and keeps the account's PipeWire running.
