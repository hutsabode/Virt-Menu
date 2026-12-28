# Full screen on several monitors with RDP

Goes on top of ../several-monitors/several-monitors.patch. It doesn't change the helper.

**What it does.** The monitors chosen on the page "Full screen on several monitors" now count for RDP, too. Windows (or any RDP server that can do it) then makes one screen for each of
them, as "Use all my monitors" does in Windows' own Remote Desktop. FreeRDP tells the server about several monitors only when it has a window of its own, so it connects anew when full screen
begins and ends. That takes a few seconds, and the programs in the VM go on running. F11, Pause, the wheel click, the bar at the top and this computer's turn work with that window, too.
When Next VM goes on to another VM, the connection stays and its window is put aside.

**Limits.** SPICE and VNC show one screen here, so they use one monitor. The page says so.

**Tested:** all unit tests, and the whole program in GNOME Shell with two monitors against a real RDP server (xrdp), which then had two screens of 1920 x 1080 and one again afterwards.
**Not tested:** Windows as the other side, Ubuntu's own Remote Desktop as the other side, real monitors, monitors of different sizes or with a gap between them.
