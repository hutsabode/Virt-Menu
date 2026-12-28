# Choice of the main screen: patch against Virt Menu 1.19.1

Apply `main-screen.patch` to `wip/next-source.tar.gz` with `git apply`. Helper 2.5.0 for both systems, so every VM needs *Set up again* once.

**What it does:** the arrow next to *Full screen* marks the VM's main screen and can make another one the main one, after a question. It uses the display
settings of the desktop in the VM: GNOME (which asks there whether to keep it), KDE Plasma on Wayland, Windows. With an older helper it says what to do.

**Tested:** unit tests 629 passed, 6 skipped. KDE and GNOME in a Linux VM with two cards: changed and changed back. The menu in the real window with KDE.
Windows helper under Wine: pictures and mouse as before.
**Not tested:** the change itself on Windows (Wine accepts it, but does not do it), GNOME's own question (only its display part ran, without the shell), KDE on X11, real cards.

## Main screen is Screen 1

`main-is-screen-1.patch` goes on top of `main-screen.patch`. `main-screen-complete.patch` is both in one. Only Virt Menu itself changes, the binaries are the same.
The main screen of the VM is always Screen 1, the others follow in their old order. Needs helper 2.5.0 in the VM, older ones do not say which screen is the main one.
Tested with KDE in a Linux VM: the numbers and the menu follow when the main screen changes. Unit tests: 630 passed, 6 skipped. Windows only through Wine, which has the main screen first anyway.
