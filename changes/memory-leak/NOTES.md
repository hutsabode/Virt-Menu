# QEMU Screen kept every picture in memory

`memory-leak.patch` is made on the 1.60.0 source (wip/next-source.tar.gz of 2026-12-27 22:21). Apply it with `patch -p2` inside the source folder. The version number is unchanged.
It changes `virtmenu/qemu_screen.py` and adds `tests/test_qemu_memory.py`. No new packages, no new helper.

## What was wrong
1. QEMU sends each new picture or changed piece as a D-Bus call. PyGObject never frees the `Gio.DBusMethodInvocation` that a registered object gets with each call, and that holds the message with all its pixels. Seen with PyGObject 3.48.2 and with 3.56.2, the one in Ubuntu 26.04. The calls are now taken by a filter on the connection, before that object is made, and answered from there. The work is still done in the feed's own thread, in order.
2. A feed that was closed stayed for good, with its picture and open files, because what it had registered with GLib was never taken back. Now it is.

## Measured (3 VMs, 21 clicks from VM to VM while their screens changed)
- 1.60.0: 107 MB at first, 304 MB at the end. With the patch: 67 MB all the time.
- Closing and opening one QEMU Screen of 2560 x 1440: 42 MB more each time. With the patch it stays level after the first few.
- Growth goes with what QEMU sends, so it also happens without clicks, and for every VM whose QEMU Screen has been opened, also while another VM shows.
- SPICE, VNC and Direct Access (also two monitors, and mixed with QEMU Screen) don't grow, in the window. Direct Access and QEMU Screen were also tried in full screen on one monitor.

## Tests
- The new tests fail in 1.60.0 (2 of 4) and pass with the patch, on Ubuntu 24.04 and with the libraries of Ubuntu 26.04.
- The whole suite: six tests fail in this container without the patch, too (test_assistant, three in test_tools_disc, test_awake, test_identify).

## Not tested
- The person's computer, real graphics cards and their drivers (drawing was done in software here), sound, RDP, MeshCentral, full screen on several monitors.

## Seen on the way, not changed
QEMU 8.2 (Ubuntu 24.04) crashes, and the VM with it, when two programs take turns at the D-Bus line of the same VM. Two copies of Virt Menu at once did that, with and without this patch. Later tests showed that one copy alone can meet it too, in a very harsh test: see "Seen on the way" in ../memory-pages/NOTES.md.
