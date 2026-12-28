# Taking a monitor from a running VM

`take-a-monitor.patch` goes on the 1.47.0 source of 06:28 (wip/next-source.tar.gz) with `patch -p1`. It needs helper 2.7.0, in `helper-2.7.0/`, which goes to `helper/bin/linux` and `helper/bin/windows`.
`helper/build.sh` and `helper/build-linux.sh` give the same files again. The Linux one now also needs libxrandr-dev and libxcursor-dev for its headers.

- New: `helper/show.c`, `show.h`, `show_windows.c`, `show_linux.c`, `virtmenu/lend.py`, `virtmenu/lend_pages.py`, `tests/test_lend.py`.
- Port 47800 on the private network, inside the range that the firewall rule opens already. It listens only once somebody opens "On this VM's monitors".
- New setting `lend_ok`: what the person has agreed to for each VM.
- The Debug report has a new part, "Monitors taken from VMs: how long each step took".

Tried: two running VMs, the Linux helper on an X11 desktop (openbox), the Windows helper in Wine, resolution change, a helper that hangs, a shown VM that is turned off, a Virt Menu that hangs, crashes and closes.
All unit tests: the same 4 fail as without the patch in this container.

Not tried: real Windows, a Wayland desktop (GNOME, KDE), a real graphics card, a monitor with scaling, several screens of the VM that is shown, the picture of a real helper through shared memory.
