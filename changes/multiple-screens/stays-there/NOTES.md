# What is put on a VM's monitor stays there, and a way back to step 1 (on the 1.50.6 source)

1. The user saw Windows' own desktop on a monitor that should have shown another screen. A fault of ours fits: Wall.show() (after any change while shown) and Spread.changed() stop the old loan and start a new one on the same monitor at once. The old one's last message, GIVE, could arrive after the new one's TAKE. The helper then closes the window, and TAKE is not sent again. On this VM's monitors has Give back and Show as separate steps, so it didn't happen there. Now the new loan waits for the old one (at most 8 s). No new helper is needed.
2. A click on a monitor with something chosen says whether the VM has drawn it, that Show or Full screen wasn't pressed yet, or why the last picture there ended.
3. "Move the monitors" goes to step 1 (it was "Back to step 1"): at the top and among the buttons below on both pages, in the arrow menu beside Full screen, and in the bar of the arranged screens.

Tested: all unit tests (412, 526 and 428 in three parts), one of them fails with the old code. In the whole program with an invented VM, the old order (GIVE last) was seen without the correction and is right with it. All ways to step 1 but the bar's button and the menu entry's own click; the function behind the menu entry ran.
Not tested: Windows, real cards. That this was the cause on the user's computer is not proven.
