# All Shot

One click, or one keyboard shortcut, puts every monitor of this computer and every running virtual
machine into one picture, or saves them as separate files. For Ubuntu 26.04 with KVM virtual machines (Virt Menu, virt-manager, virsh).

## Install

    sudo apt install ./allshot_1.5.0_amd64.deb

Log out and back in once, then open **All Shot** from the app list.

## Use

- Press **Take one picture of everything**, or **Ctrl+Print** at any time.
- The first time, Ubuntu asks if All Shot may take screenshots. Choose **Allow**.
- Each screen has two ticks. **Combined** puts it into the one picture, **Own file** saves it by itself.
  Tick either, both or neither, for each screen. **All screens** sets them all, also for VMs you start later.
- The shortcut uses the same ticks.
- In the combined picture, the monitors are placed as on your desk. The screens of a VM stay
  together, placed as in that VM's own display settings, with the VM's name above them.
- A single picture is saved in *Pictures/All Shot*. Several get a new folder there.
- A VM with several monitors gets a line for each of them after the first picture.
- While a VM's window has the keyboard, the VM gets the shortcut instead. Click outside of it first.

## VMs with their own graphics card

Normal VMs are copied from outside and need nothing. A passed-through graphics card, or 3D
acceleration, cannot be seen from outside, so the VM needs a small helper. Install it once per VM:

1. Start the VM and press **Set up helper** next to it. All Shot gives the VM a card on a private network
   and plugs in a small USB drive called ALLSHOT.
2. If the helper is already there, for example from Virt Menu, that is all. Otherwise, in the VM:
   - **Windows 11:** open the drive ALLSHOT, double-click *Windows 11 helper* and answer Yes.
   - **Ubuntu 26.04:** open the drive ALLSHOT, then type this in the Terminal:
     `sudo sh /media/$USER/ALLSHOT/ubuntu-helper.sh`
3. The window says when it works. If it asks for it, shut the VM down and start it again.

All Shot asks the helper for pictures only when you take one, and never sends it keys or mouse moves. The pictures go
over a network that ends inside this computer.

### If Windows warns about the helper

The helper has no paid signature, and it does what spyware also does: it runs as a service and copies the screen.
So Windows may warn about it or call it a threat. Check the file before you allow it. In the VM, open PowerShell
and type:

    Get-FileHash "$((Get-Volume -FileSystemLabel ALLSHOT).DriveLetter):\Windows 11 helper.exe"

It must show the same SHA-256 as the **Set up helper** window and `/var/lib/allshot/SHA256SUMS` on this computer.
If it does not, do not use the file. Anyone can build the same file from `helper/source/`.

**If you have the helper from All Shot 1.0 or 1.1:** the new one replaces it. If you had allowed the old one in
Windows, take that back in Windows Security > Virus & threat protection > Allowed threats.

**With Virt Menu:** both programs share one helper per VM, called *Virt Menu and All Shot Helper*, and work with it at the same time.
Whichever program sets it up first, the other one finds it. Removing it takes it away from both. You do not
need Virt Menu to use All Shot, and VMs with a SPICE or VNC display need no helper at all.
Since 1.3.0 both also share one private network, `virtmenu-picture`. A VM that is still on All Shot's former
network moves over when you press **Set up helper**, from its next start, and the former network goes away
once no VM uses it.

## If something is missing

- **A VM's screens are side by side although they are arranged differently in the VM:** in a Linux VM, press
  **Check helper**, which offers the newer helper if the VM has an old one. All Shot knows the arrangement on Windows, KDE
  and GNOME. For other desktops, and for SPICE and VNC displays, it puts the screens side by side.
- **A monitor of a VM is missing, and its place is empty:** check that it is ticked. All Shot names each monitor's graphics
  card, and says after a picture which monitors it left out. If it is ticked, press **Debug report** and send the text.
- **Monitors:** Settings > Apps > All Shot must allow screenshots.
- **The helper does not answer:** if you turned on Ubuntu's firewall, allow the private network:
  `sudo ufw allow in on virbr-vmpic`. In Windows, the helper's log is
  `C:\Program Files\Virt Menu Helper\helper.log`; in Ubuntu, `journalctl -u virtmenu-helper`.
- Protected video, such as Netflix, stays black. The programs do that on purpose.

## Remove

- Windows: Settings > Apps > Virt Menu and All Shot Helper. Ubuntu VM: `sudo virtmenu-helper uninstall`.
- This computer: `sudo apt remove allshot`. A VM keeps its private network card until you remove the one
  whose address starts with 52:54:00:76:6d from the VM's hardware list.

## Command line

`allshot list`, `allshot save [--folder DIR] [--monitors] [--vm NAME] [--separate]`, `allshot shoot` (what the shortcut runs).

## Develop

`./build.sh` builds the package, `python3 -m pytest tests` runs the tests. `helper/` is the helper shared with Virt
Menu, the same files in both programs. See `helper/NOTES.md`.
