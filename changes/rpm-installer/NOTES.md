# RPM installer, against 1.58.0 (wip/next-source.tar.gz of 27 December, 18:34 UTC)

## Apply
    cd virtmenu && patch -p1 < rpm-installer.patch
No version number is changed. `build.sh` still reads debian/control, `build-rpm.sh` reads `virtmenu/__init__.py`.

## Build, both from the same folder
    sh build.sh OUT
    sh build-rpm.sh OUT
    sh build-rpm.sh drivers virtmenu-drivers_0.1.302_all.deb OUT      # only when the drivers change
Needs `sudo apt install rpm genisoimage` on Ubuntu (built here on 24.04, not tried on 26.04), or `rpm-build genisoimage dpkg` on Fedora.
The RPMs are not signed. `sudo dnf install ./file.rpm` accepts them, a plain `rpm -i` refuses them on Fedora 45.

The three RPM/DEB files here were built from the patched source as it is. If you change anything else, build again.
With a new version, change the two file names in README.md's Install section.

## What changed
- `stage.sh` (new) lays out the files for both installers. `build.sh` calls it. A new file for the program goes in there, once.
- `rpm/virtmenu.spec`, `rpm/drivers.spec`, `build-rpm.sh` (new).
- `virtmenu/distro.py` (new) holds everything that differs per system: package names, startup image, boot options, account of the VMs, firewall, SELinux.
  New code should ask it, and not name apt, update-grub, initramfs or libvirt-qemu itself.
- Texts that mean this computer say `{HOST}` ("Ubuntu" on Ubuntu, "Fedora" on Fedora). Texts about a VM's system stay as they are.
- `tests/conftest.py` (new), and test_wheel.py no longer depends on the order of the loop.

## The DEB
Built from the source before and after: same control files and scripts, same file list plus `distro.py`. Other files differ by the patch only.
It was NOT installed or run on Ubuntu here, and the tests were not run on Ubuntu. Please do both before the release.

## Tried on Fedora 45, in an emulated VM with SELinux enforcing and two simulated graphics cards
- Install with dnf, update from 1.57.0, removal.
- Passthrough: apply, restart, card on vfio-pci, VM starts with it, no SELinux denials, undo, restart, card back on its driver.
- Creating br0 with NetworkManager. The firewall rule of a shared port. The password question of pkexec.
- The window opens and shows the VM list and a running VM.
- Tests: 1,571 pass, 33 skipped. test_typist.py::test_nothing_of_the_text_is_said_or_logged failed once on a busy machine
  and passed 3 of 3 alone. The patch does not touch typist.py.

## Not tried
- Any real computer or real card, NVIDIA, and the handover of the only card, which closes the desktop.
- Sound through PipeWire or JACK, the QEMU Screen, RDP, VNC and SPICE pictures, USB, a Wayland desktop.
- Building an Ubuntu or Windows VM, Secure Boot, the boot messages (the file was still empty after a few seconds in the slow VM).
- openSUSE, at all. The spec has its package names, but they are from memory. Please do not call it supported yet.
- Fedora Silverblue and other image-based editions: setting up passthrough stops there with an explanation.
- RHEL and AlmaLinux: not supported, their QEMU lacks parts that Virt Menu uses.
- MeshCentral's server setup needs apt, and says so on Fedora.
