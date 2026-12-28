# openSUSE, and a correction for SELinux, against 1.58.4 (wip/next-source.tar.gz of 27 December, 21:16 UTC)

## Apply
    cd virtmenu
    git apply opensuse.patch            # it holds a binary file, so not "patch". It also applied to 1.58.3
    python3 readme.py README.md         # the Install section, with the file names that stand there now
No version number is changed. Building stays the same: `sh build.sh OUT` and `sh build-rpm.sh OUT`. The drivers' RPM is unchanged.

## What was wrong
- **All RPMs from 1.58.0 to 1.58.4 turn on SELinux's switch virt_hooks_unconfined without need.** I had that wrong. The switch only counts for libvirt's service for networks.
  Passthrough works on Fedora 45 with the switch off, because Fedora only watches the QEMU service. The new RPM turns the switch off again, unless there are hooks for networks.
- Those RPMs don't install on openSUSE: `qemu-char-spice` is called `qemu-chardev-spice` there. Once that was corrected, the window did not start (GtkSource and Secret
  were missing), and `pkexec` was missing.

## What the patch does
- rpm/virtmenu.spec: openSUSE's packages. At the first installation on openSUSE, libvirt is started and its network "default" turned on, as Fedora and Ubuntu do by themselves.
- data/virtmenu.cil: a rule for SELinux that lets libvirt run the hooks for VMs. The installer asks the kernel and loads it only where the hook would be blocked.
  That is none of the three systems today. The DEB leaves the file out.
- distro.hooks_blocked() asks the kernel, too, so "Check system" is right about it. New: `virtmenu-gpu selinux-blocks`, for the installer.
- data/ubuntu-cloudimage-keyring.gpg: Ubuntu's public key, from its package ubuntu-keyring. openSUSE has no package with it, and building an Ubuntu VM would have
  failed with a wrong message. The system's own copy still comes first. This one is in the DEB as well, and is the only change to its list of files.
- media.py: names on floppies look the same everywhere. openSUSE shows them in small letters otherwise.
- tests/test_distro.py (new).

## Tried, in emulated VMs with SELinux enforcing and two simulated graphics cards
- openSUSE Tumbleweed with GRUB, Tumbleweed with its new boot method (grub2-bls), and Leap 16: install, set up passthrough, restart, card on vfio-pci, VM starts with it,
  undo, restart, card back.
- Update from the released 1.58.4 on Fedora: the switch goes off, and a VM starts. Tumbleweed and Leap: update from my 1.58.0 build to one of 1.58.3.
- The rule: on Fedora with SELinux made stricter, no VM starts without it, "Check system" says why, and with it VMs start.
- The window opens on Tumbleweed and Leap, in containers without libvirt.
- Tests of 1.58.4 with the patch on Fedora 45: all 1,602 pass, 33 skipped. In earlier runs, test_typist.py::test_nothing_of_the_text_is_said_or_logged and once a test in
  test_lend.py failed while the computer was busy. The first waits a fixed quarter of a second.
- Tests on openSUSE, with the 1.58.0 state: all pass on Tumbleweed after the floppy correction. On Leap, test_lists.py::test_the_edge_is_painted_over_a_highlighted_line
  fails now and then, because it takes its picture before the window is drawn.

## Not tried
- The patched DEB on Ubuntu: it was built and its list of files compared, but not installed, and the tests were not run there.
- Real computers and cards, NVIDIA, handing over the only card, sound, the VMs' pictures, a desktop on openSUSE, building a VM.
- openSUSE with an encrypted disk that the TPM unlocks. Changing the boot options could make it ask for the recovery key once.
- openSUSE with systemd-boot. It uses the same tool as grub2-bls, sdbootutil.
- MicroOS, Aeon and Kalpa, whose system is read-only.
