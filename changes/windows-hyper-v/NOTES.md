# Page "Nested Virtualization", first part (against 1.69.0, source 71d4c189d2bc)

Apply in the program's folder: `patch -p1 < nested-virtualization.patch`

- **Fix, the most urgent:** "Move to VirtIO" was marked as recommended for Windows VMs too. Windows can't start from it without having used the driver before. The mark is gone for Windows, and the page warns.
- The menu entry and page "VMs inside this VM" are now called "Nested Virtualization", also where other pages, problems and the README point to it.
- The page names the programs that fit: Hyper-V and possibly VirtualBox for Windows, QEMU/KVM for Linux. It says when a Windows release has no Hyper-V.
- New choice "Hyper-V in Windows", On or Off, the same for every VM. On gives the real processor and hides that it is virtual. Off puts everything back.

Tested: the whole suite (1,767 passed, 37 skipped; one test of the mouse wheel failed once under load and passed 3 of 3 alone). With libvirt 12 and QEMU 10.2.1, On and Off gave back
the identical definition, and a Linux kernel saw a processor that is not virtual and has AMD's help for VMs. The page was clicked through in the real window with a stand-in for the guest agent.

Not tested: a real Windows, Hyper-V or VirtualBox in one, and any computer with KVM. The reports for and against the Hyper-V settings are named in nested.py, hyperv_on().

# Second part: Windows updates that broke Hyper-V

Apply after the first: `patch -p1 < windows-updates.patch`. New files: virtmenu/hyperv_updates.py, virtmenu/hyperv_updates.json, tests/test_hyperv_updates.py.

- With "On" selected, the page compares the exact version of Windows with the list, and says how sure each entry is and how old the list is. It also says when an update waits for a restart.
- The version comes from the guest agent (reg.exe in the VM), or from the registry on the disk of a VM that is off ("drivers-look" reads it too).
- "Get the newest list" reads virtmenu/virtmenu/hyperv_updates.json from the main branch on GitHub. It only works once this release is there. To renew the list, change the entries and the date "looked".

Tested: whole suite, 1,774 passed and 37 skipped. The disk way was tried with a real registry file through libguestfs, the page in the real window with a stand-in for the guest agent.
Not tested: a real Windows.
