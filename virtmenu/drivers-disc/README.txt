Virt Menu's disc for virtual machines
=====================================

Windows
  virtio-win-guest-tools.exe   Installs all VirtIO drivers, the guest agent and the SPICE tools.
  virtmenu\virtmenu-helper.exe Shows the picture of a graphics card in Virt Menu.
  $WinPEDriver$                Windows Setup looks here by itself, so that it finds a VirtIO disk.
                               If it does not: "Load driver", then viostor\w11\amd64 on this disc.

Linux
  The VirtIO drivers are part of Linux. Nothing has to be installed for them.
  sudo sh virtmenu/install.sh  Shows the picture of a graphics card in Virt Menu.

Where it comes from
  Everything outside the folders virtmenu and $WinPEDriver$ is Fedora's virtio-win disc, version
  @VERSION@, unchanged, without the debug symbols (*.pdb). $WinPEDriver$ holds copies of three of its drivers.
  License: virtio-win_license.txt
  Disc:    https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/
  Source:  https://github.com/virtio-win/kvm-guest-drivers-windows
           https://github.com/virtio-win/virtio-win-guest-tools-installer
           https://gitlab.com/qemu-project/qemu (guest agent)
           https://gitlab.freedesktop.org/spice (SPICE tools)
