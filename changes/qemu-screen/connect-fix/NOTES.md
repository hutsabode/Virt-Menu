# QEMU Screen: connects for ordinary users, and works beside a graphics card
Patch against 1.58.0 (`wip/next-source.tar.gz`, sha256 4b0cc1df...). Apply with `patch -p1`. Version number and helper unchanged, no new dependency.

**The fault (win11-3).** libvirt makes the socket to QEMU as root and hands it over. QEMU accepts only the sign-in of the user who made it. GLib always names the user that Virt Menu
runs as, so the line only worked for root, and all earlier tests ran as root. An ordinary user is refused.
- `qemu_screen.sign_in()` now does the sign-in and names the socket's maker. `register()` writes the one message that carries a socket, because GLib sends those only after its own sign-in.
- Every step has 5 seconds. Without a picture after 5 seconds the line is given up for single pictures. After 20 seconds without any, the page says so and offers "Connect again".
- The log names each step, also the first one.

**With a graphics card.** `launch()` gives every VM with a virtual screen the line, not only those without a card. `no_line` still turns it off. What opens by itself is unchanged.
Without a virtual screen the page says why QEMU has no picture, and "Add a virtual screen..." adds one, with the note about two monitors.

Tested as an ordinary user: Ubuntu 26.04 (GLib 2.88, QEMU 10.2.1, AppArmor on): 1.58.0 is refused, the patched one is smooth after 0.5 s; the real window here with real QEMUs, the card only pretended.
Unit tests: 5 failures, the same without the patch (test_identify 1, test_share_foreign 2, test_assistant 1, test_builder 1 for want of 7z; test_wheel now and then).
Not explained: the user's log of 1.58.0 has no line at all from QEMU Screen for win11-3. Here 1.58.0 logs the refusal and shows single pictures. If it happens again, the log now says where.
Not tested: Windows, a real card.
