# More screens for a VM, added by hand

Apply on the 1.50.2 source in this order: top-edge/top-edge.patch, share-input/drag-at-edge/drag-at-edge.patch, add-screens.patch.

1. The arrangement page has "Add a screen to a VM", and the page of one VM "Add a screen…". Reason: a VM offers as many screens as its card has monitors, so one with a single cable had only
   its main screen to put on another monitor. First the VM's virtual screen joins its desktop (no restart). After that, each step adds a virtio video card, after showing the change and
   with a question before the restart. New file more_screens.py, new setting "joins".
2. While Scroll Lock keeps the mouse in a VM, all edges are closed in full screen (found by the sharing thread).

The bar with a monitor above (top-edge.patch): rest the pointer at the middle of the upper edge for a quarter of a second, and it drops down. Without a monitor above it comes at once, as before.

Tested: unit tests; the page and both buttons in the whole program, saving through libvirt's test driver; QEMU starts with three virtio video cards.
Not tested: Windows or Linux in a VM with a second virtual card, and whether the virtual screen joins on real hardware. Edges closed with Scroll Lock: only read, not run.
