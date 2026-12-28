# The guest tools' jobs in Virt Menu's helper (helper 2.12.0, Windows only)
Patch against 1.53.5 (`next-source.tar.gz`). Apply with `patch -p1`, then copy `bin/virtmenu-helper.exe` to `helper/bin/windows/`. It was built with Ubuntu 26.04's
compiler, which also gave the 2.11.0 file byte for byte. The Linux helper is unchanged. The README has the new checksum.

- `helper/tools.c`: when a folder `tools` is next to the program, it shows four ticks (drivers, guest agent, SPICE tools, helper) and installs Red Hat's own packages with
  Windows Installer. Without the folder, and with `/quiet` alone, everything is as before (All Shot, the builder). For scripts: `/parts:drivers,agent,spice,helper`.
- `virtmenu/tools_disc.py`: takes the packages out of virtmenu-drivers' disc, checks them against the bundle's checksums, and adds them to `virtmenu-helper.iso`. Runs from
  `postinst` and from a dpkg trigger (`debian/triggers`), so either package can come first. Our packages hold nothing new of Red Hat's: it is made on the person's computer.
- `helper/install.sh`: the same parts in Linux: helper, `qemu-guest-agent`, `spice-vdagent`, the last two from the VM's own system.
- Add Drivers also puts the SPICE tools in, and the guest agent when the VM is off (`tools_disc.for_vm`). The helper's service installs them.
- Texts: `ask_drivers()`, `desk_note()`, and the hints about the agents name Insert Deskflow CD.

Tested: unit tests (the known failure in test_identify.py only); the real driver disc and both packages on 26.04 in every order, removing and purging, with the dependencies left out;
the window, `/parts`, a second run, uninstalling, and the service's way under Wine. In Wine the guest agent, SPICE's agent and the QXL package installed.
Not tested: a real Windows. The VirtIO driver package can't install in Wine, which has no driver store, so its installation was only seen to be started and its failure reported.
In a brand-new Wine all installations failed with error 1627 until Wine's services ran. The same program then worked.
