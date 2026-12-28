# VNC shows the main screen, as an ordinary VNC server

`vnc-standard.patch` fits 1.28.0 as it is in `wip/next-source.tar.gz` of 24 December, 20:19 UTC (sha256 eb315abd…), which already holds Identify and helper 2.6.1.
It holds no helper files and no binaries.

- `virtmenu/card_vnc.py` is a complete VNC server (RFC 6143) on 127.0.0.1, port 15900 plus the VM's number on the private network. It is fed by the pictures that the helper sends for
  Direct Access. The VNC button connects to it like any other viewer.
- It needs neither the guest agent nor a new helper. It works with helpers 2.5.2, 2.6.0 and 2.6.1.
- Direct Access and VNC share one connection to the VM (`link.shared()`).
- `main_screen.py` is gone. A VM without Direct Access keeps its virtual screen in VNC, and the line below the screen offers the setup.
- The screens page shows both addresses. No password, only this computer, as with QEMU's VNC.

## 1.27.0 against "no rules of the protocols broken"

The helper's VNC part did not meet it: no ordinary viewer could connect to it, it ignored keys sent as letters, and it refused the versions 3.3 and 3.7 and small colour formats. RDP is
the VM's own server (GNOME or Windows) and FreeRDP. SPICE is QEMU's own server.

One choice that the standard leaves open: a viewer that asks to be alone does not throw the others out, as with QEMU's "force-shared".

## Tested

On an emulated Ubuntu 26.04 VM with two screens and the agent switched off for Virt Menu: the window with VNC, Direct Access and back, helper stopped and started. TigerVNC (also with
few colours) and gvncviewer: picture, mouse, keys. Unit tests for 3.3, 3.7 and 3.8, colour formats, palette, parts of the picture, letters as keys. In all tests 3 fail, the same as without the change in that system.

Not tested: a real Windows VM, a real card, a viewer other than these two.
