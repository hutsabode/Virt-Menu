# Deskflow, Barrier and Input Leap as clients of Virt Menu

`deskflow.patch` fits the source of Virt Menu 1.9.0. Use `git apply` in the folder `virtmenu`. The version is unchanged. No helper file changed,
so both helpers stay 2.1.0 byte for byte.

## What is new
- share_foreign.py: the server side of protocol 1.6, on TCP port 24800, inside the background program. Off until the person turns it on.
- share_keys.py: which letter a key is, from the desktop's keyboard layout, through libxkbcommon.
- share_others_pages.py: the page "Deskflow and Barrier" (menu, under this computer). share.json has a new key "others".
- `virtmenu-gpu share-port on|off` opens the port in Ubuntu's firewall for home networks. The page only calls it when that firewall is on.
- debian/control: libxkbcommon0, python3-openssl and iproute2 (moved from Recommends).
- share_agent.py: `Guest` and the new `Foreign` share `share.Line` and have the same methods. The main loop is GLib's, because Gtk's could hang on its way out.

## Who may join
Nobody until the person clicks Allow. From outside this computer: TLS 1.2 or newer and a certificate, which is remembered by its SHA-256.
VMs on a bridge without a real network card may do without; those are known by address and name only.

## Tested
- The real deskflow-core 1.26 and barrierc 2.4 from Ubuntu 26.04, both on X11, against real GNOME 50: joining, Allow, mouse, buttons, wheel,
  Shift, Ctrl, Shift+Tab, repeating keys, copied text both ways, Scroll Lock, one that hangs, reconnecting, Shift held while leaving.
- A client for our own helper beside a Deskflow one at the same time.
- 15 new unit tests. All others pass, except the one in test_assistant.py that also fails here without the patch.

## Not tested
Input Leap itself (only its source was compared), Deskflow on Windows, macOS or Wayland, a second real computer, and the firewall rule.
