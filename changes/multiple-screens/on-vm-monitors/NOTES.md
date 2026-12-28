# Virt Menu on a VM's own monitors

For the version after 1.46.0. `on-vm-monitors.patch` applies to 1.46.0 (wip/next-source.tar.gz of Dec 26, 06:14) with `patch -p1`. No new helper.

## What it does
- New page "On this VM's monitors" in every VM's column. Off for every VM until it is turned on, after a plain warning.
- A second, independent Virt Menu runs on this computer on a screen in memory (Xvnc) and shows in the VM's own browser, the same in Windows and Linux.
- Way in: only over the private network, port 47801 (inside the range that the firewall rule has already), from the VM's address, with a code. Other sites in the VM's
  browser are refused.
- "Put the icon into" the VM uses the guest agent. It can also open at each sign-in.

## For the release
- `debian/control`: `tigervnc-standalone-server` is a new Recommends. Without it the page says what to install.
- `build.sh` copies `virtmenu/in_vm_page` (noVNC 1.7.0, MPL 2.0, and pako, MIT, with their licences). I built the package once from the merged source.
- `core.save_config()` now writes only the settings that this program changed, because two Virt Menus can run at once.
- The VNC display now shares its server. Before, a second viewer sent the first one away.

## Tested
- libvirt with two running VMs (SPICE and VNC, no system in them), the real program, and Chromium in a network of its own with the VM's address: wrong code, right code, size
  changes, choosing a VM, full screen and its bar, turning it off while it shows, closing the first window. A VM without permission gets nothing.
- The first window kept its SPICE display while the second one showed the same VM over VNC.
- Unit tests: 18 new ones, and one for the main screen of a VM with a card. The 4 that fail here fail without the patch, too.

## Not tested
- A real Windows or Linux VM, Edge and Firefox. The Windows icon script never ran. A real card's picture in the second window (only a stand-in helper).
- Ubuntu 26.04: this container has 24.04.
- Copying text between the second window and the VM's own programs does not work, because browsers allow that only on encrypted pages.
