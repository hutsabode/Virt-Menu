# In full screen, the edges of all monitors stay closed to the sharing

Against 1.38.0 (next-source.tar.gz). Python only. No helper or .exe change.

- `share.still_open()`: no edge at all while Virt Menu's window is in full screen on any monitor. It used to close only the filled monitor's edges, so
  a pointer thrown up at the bar crossed the monitor above and left at that one's outer edge. Its arguments are fewer now.
- The cost: while a VM is in full screen, the other monitors no longer lead to another computer. F11 first.

**Tested** on GNOME 50 with two 1920 x 1080 monitors, one above the other, and a stand-in for the other computer at the right. In 1.38.0 without this
patch, the pointer thrown up and to the right went to the other computer. With it, it stays. Once full screen ends, the edges open again.
Not tested: a real second computer, and the bar itself. My test window has no bar, and pressing F11 did not reach it on this test desktop.
Full suite: 1066 passed, 1 failed (`test_a_disc_whose_list_of_editions_is_empty_is_called_damaged`, known here since 1.34.0).
