# This computer in the list of VMs

`in-the-list.patch` goes on 1.42.0 + multiple-screens/this-computer/this-computer.patch + meshcentral/meshcentral-after-this-computer.patch, in that
order. Program only: the helpers in the VMs are unchanged.

## What it does
- This computer has a line below the VMs, in the menu and in the table of All VMs. With two connections to this computer it is there once.
- Its page (new file virtmenu/here_pages.py): Show its screen, Suspend, Restart, Shut down, and buttons to the pages that were already there for its
  hardware, storage, mouse and keyboard, graphics cards, networking and Next VM. A right click on the line gives the same.
- Suspend, Restart and Shut down always ask first, say that it is the real computer, and name the VMs that run on it. Then: systemctl suspend, reboot, poweroff.
- The green bar of a running line now goes through the column Starts at boot also when the line has no tick box (ui.py).

## Tested
GNOME Shell in a test system: list, page, every button and link, the menu, the three questions, Show its screen and back with Pause.
The power commands were replaced by a stand-in, so nothing was really shut down. Unit tests: 417, 397 and 321 passed.

## Not tested
- A real computer, and really suspending, restarting or shutting down.
