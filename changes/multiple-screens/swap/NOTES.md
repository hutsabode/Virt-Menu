# swap, on 1.50.10. It includes connect-the-card, so only this patch is needed

**The user's bug: "flashing screens".** Two VMs swapped monitors. Each helper copied its whole screen, with our window that covers it, so each picture had the other one in it, for ever.
The user confirmed that it stops when only one of the two is shown.

Windows helper 2.11.0 (the exe is in the patch, and helper/build.sh makes the same one again):
- Our windows are left out of every copy (WDA_EXCLUDEFROMCAPTURE, Windows 10 2004 and later), so the desktop beneath is sent.
- The mouse of a window that shows this VM elsewhere goes through our windows, and so do its keys. The mouse of somebody at that monitor still reaches our window.
- The Linux helper stays 2.10.0. Its source has one new function that says "can't", and its binary is unchanged.

Virt Menu:
- With an older helper or a Linux VM, a picture that comes back to itself goes out only every 3 seconds, and a click isn't sent round.
- Click such a monitor on the arrangement page, and it says what it shows, why, and what helps.

From connect-the-card: a monitor that can't show anything names the reason first, such as a helper that is too old, with a button to that VM. The user's log has proved that cause: the helper
was 2.6.1, lending needs 2.7.0, and after Add Deskflow both monitors got a picture.

Tested: all unit tests, and loans with the new helper in Wine (they come, go, move and come back as before). NOT tested, because Wine can't show it: that real Windows leaves our windows out
of the copy, that clicks go through them, and a real swap. BOTH Windows VMs of the user need the new helper (Add Deskflow in each): they have 2.9.0 and 2.10.0.
