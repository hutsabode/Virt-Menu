# virtio as the default display

`virtio-display.patch` goes on 1.35.0 (`patch -p1`). The version number is unchanged.

- New VMs get `<video><model type="virtio"/></video>`: from the form, the AI, the automatic builder and imported disk images. Before, virt-install gave QXL
  to Windows, Ubuntu 22.04, Mint and every system it did not know.
- Exceptions, in the new `display.py`: Windows 7 / Server 2008 R2 and older, DOS, macOS, Solaris, Haiku, and Linux and BSD from before their driver. They keep
  what they had (QXL or VGA). The form's system and the disc are both looked at.
- A virtual screen that is turned on, and has no display of its own kept, follows the same rule (`display.of_vm`).
- If the QEMU on another computer has no virtio display, virt-install chooses as before.
- Existing VMs are not changed. By hand: Details, Display and sound, video card, Model.

Tested with virt-install 5.1.0 of Ubuntu 26.04, but libvirt 10.0 and QEMU 8.2 of 24.04 and no KVM: the XML for 12 kinds of VM, and the rule against all systems in
Ubuntu's list. Pictures with virtio: Ubuntu's installer with UEFI, with its driver and with the driver blocked; its boot menu with BIOS;
ReactOS's setup, which has no virtio driver. The disc of virtmenu-drivers 0.1.302 has the display driver for Windows 8 to 11 and Server 2012 to 2025.
Not tested: a real Windows, before or after its driver is in.
The four tests that fail in this container (test_assistant 1, test_builder 1, test_share_foreign 2) also fail without the patch.
`test_host.py` with a real libvirt: 24 pass and 2 fail (edit_hardware, SPICE port and listen address), with and without the patch.
To run the 12 XML tests: set VIRTMENU_TEST_URI. They need virt-install 5.
