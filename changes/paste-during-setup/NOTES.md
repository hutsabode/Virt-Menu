# Copied text typed into a VM

`type-copied-text.patch` goes on 1.36.0 (next-source.tar.gz of 13:46 UTC) (`git apply` or `patch -p1`). The version number is unchanged. No change to the helper, no new package.

- New file `typist.py`. Ctrl+V in a VM's screen (Direct Access, SPICE, VNC) types the copied text with libvirt's sendKey while nothing in the VM takes copied text.
  `Doorkeeper.receives()` in copying.py decides that at each Ctrl+V: SPICE's agent, or a helper that answers. So it ends by itself after the installation.
- It waits until Ctrl is up, and goes only to the VM whose screen is in use. Keys pressed meanwhile are kept out of the VM. Esc stops it.
- After Ctrl+C or Ctrl+X in the VM, Ctrl+V is left to the VM until something is copied on this computer.
- **Type the copied text…** under **More**, for every VM. It has the VM's keyboard layout, kept in the settings as `vm_keyboards`. With RDP it only explains that RDP pastes by itself.
- Asks first for several lines, more than 500 characters, or characters that the keyboard does not have. A product key goes without dashes.
- The text is never logged. Do not pass any of it to `App.message()`, which writes to the log.

Tested in the program's window and in full screen, with VNC and SPICE and a real QEMU VM (Linux text console, no KVM), with all ASCII characters: American on PS/2, USB and virtio keyboards,
German and French on PS/2. American international only against its table.
Not tested: Direct Access, Windows itself with this code, GNOME on Wayland, a VM that is very busy, Caps Lock in a real VM.
The same four tests fail here as in 1.35.0 without the patch (test_assistant, test_awake, two in test_share_foreign).
