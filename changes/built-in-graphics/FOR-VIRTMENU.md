# Built-in AMD graphics: what Virt Menu could automate

Researched 2026-12-22. Nothing here was tested on real hardware by us.

## Identify the computer
Board: /sys/class/dmi/id/board_vendor, board_name. BIOS: bios_version, bios_date. Processor: /proc/cpuinfo.
Chip: 1002:164e Raphael (Ryzen 7000), 1002:13c0 Granite Ridge (9000). Sound: 1002:1640, same slot, function 1.

## Board entry: ASUS ROG STRIX X670E-E GAMING WIFI
Check board_name on the real computer before matching on it.

| Setting | Path | Value | Source |
|---|---|---|---|
| SVM Mode | Advanced > CPU Configuration | Enabled | Strix X670E-F manual, page 37 |
| IOMMU | Advanced > AMD CBS | Enabled (has Disabled/Enabled/Auto) | X670E-F, -A, -I manuals, page 47 |
| Primary Video Device | Advanced > NB Configuration | PCIE Video (or IGFX Video) | X670E-F manual, page 46 |
| UMA Frame Buffer Size | Advanced > NB Configuration | fixed, e.g. 2G (Auto, 64M to 8G) | X670E-F manual, page 46 |
| Integrated Graphics | Advanced > NB Configuration | Force (Disabled/Force/Auto) | NOT in the X670E-F manual page read. ASUS 800-series manual; the item also exists on PRIME X670E-PRO (ASUS forum) |

The X670E-E edition itself was not read; the series manuals share their layout.
Manual: https://www.manualowl.com/m/Asus/ROG-STRIX-X670E-F-GAMING-WIFI/Manual/683433?page=46 (also 37, 47)
800 series: https://dlcdnets.asus.com/pub/ASUS/mb/13MANUAL/E25269_AMD_800_Series_BIOS_manual_EM_WEB.pdf
IOMMU groups on this exact board: https://gist.github.com/issmirnov/52ea759aff0e54e9e4b18a55a0c04485
(graphics and sound alone in their groups; PSP .2 and USB .3/.4 in the same slot stay with the host).

## Same on every board
- hostdev function 0: rom = the chip's own video BIOS (VFCT table, see igpu.py). Function 1: rom = GOP driver.
  Separate guest slots work (libvirt example: https://github.com/ekremx25/ryzen-7900x-vfio-guide).
- The GOP driver is AMD firmware, so do not ship it without checking the license. Let the user pick a file, and check that
  the option ROM has an image of code type 3 (igpu.py, rom_images).
- Ubuntu 26.04's OVMF source (edk2 2025.11) runs option ROMs without a signature check, so Secure Boot is no obstacle.
- Never blacklist amdgpu when another AMD card runs the desktop. Reserve by address, as Virt Menu does.
- Reserve at boot. Re-binding to amdgpu after a VM used the chip can crash the host.
- After a forced stop, advise a restart of the computer before the next start.
- Remind the user to save the video BIOS again after a motherboard BIOS update.
- Linux VMs: one report needed only the video BIOS on function 0. Results are mixed.

## What the program should do by itself
The user asked on 2026-12-22 not to need any of this knowledge. Only BIOS changes are left to them.

1. Detect: board, BIOS version, processor, all graphics chips, which one drives Ubuntu's screen, groups, VFCT table.
2. If something only the BIOS can change is wrong, show just those settings with the board's menu names, and stop:
   - no svm flag: SVM Mode. No IOMMU groups: IOMMU.
   - Ryzen 7000/9000 desktop processor but no 164e/13c0 device: Integrated Graphics. (The 7500F and other F models have none.)
   - built-in chip has boot_vga=1: Primary Video Device, and the monitor cable must move to the other card.
   Re-check after the restart and carry on where it stopped.
3. When the user picks "built-in graphics" for a VM:
   - Take functions 0 and 1 plus whatever expand() adds for their groups. Refuse, in plain words, if a group holds
     something Ubuntu needs. Never add .2 (security chip) just because it is in the same slot.
   - Refuse if it is the only working graphics chip for Ubuntu.
   - Save the video BIOS from VFCT, and save it again whenever bios_version or the processor changes.
   - Get the GOP file that fits the processor. Ask once before downloading, name the source, check the option ROM type,
     and record a checksum. No match: let the user browse to a file. License of the collection's files: not checked.
   - Write both rom entries, and keep them when setup runs again. plan["rom"] already takes one path per address, but
     save_rom() names files per address, and the page fills in the GPU's only.
   - Mode boot, hide_kvm on, virtual screen kept until the driver works in the VM.
4. Clean stop, the main weak point: the Virt Menu helper already runs in the VM, so it could disable the chip in Windows at
   shutdown and enable it at start. Only for these device IDs. The approach is from the 7900X guide's reset guard
   (a Windows service that acts on PRESHUTDOWN). Not tested by us.
5. Record how the VM stopped. After Force off, Reset or a crash, say that the computer must restart before the next start.
6. Afterwards, read the result (guest: device problem code; host: kernel messages about the chip) and explain it in words.

igpu.py is a standard-library sketch of steps 1 and 3 (VFCT and option ROM parsing), tested on made-up data only.

## The user's computer (igpu.py check, 2026-12-22)
board_name "ROG STRIX X670E-E GAMING WIFI", BIOS 4003 (09/18/2026), Ryzen 9 7900X, kernel 7.0.0-48-generic.
01:00.0 10de:2507 vfio-pci group 12 | 04:00.0 1002:73bf amdgpu group 15, no monitor |
14:00.0 1002:164e amdgpu group 22, boot_vga, monitors DP-4 and HDMI-A-2 | 14:00.1 1002:1640 alone in its group.
VFCT has the chip's video BIOS. No VM uses the chip.
Ubuntu's screens are on the built-in chip, so reserving it now would leave Ubuntu without a picture.
gpu.review() only warns when no remaining card has a monitor. For the chip that has Ubuntu's only monitors, make it an error
until a monitor is seen on a card that stays with Ubuntu.
