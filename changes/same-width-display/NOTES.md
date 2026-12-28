# The largest size of a display

`same-width.patch` goes on 1.34.0 (`patch -p1`). `same-width.png` shows This VM before and after. The owner approved it.

- Outside full screen, a display is never wider than under All VMs with a VM highlighted, where two lists are beside it. That is worked out
  from the window each time, so both follow when the window, the border or the text size changes.
- This VM shows the hardware list beside its menu while a display or the terminal is open. Its other pages keep the full room.
- A remote desktop has one list as wide as two. With the menu hidden (F9), the room of the menu stays empty beside a display.
- In `Menu.fit_side()`, `menu_width()`, `keep_free()`, `shows_display()` and `rebuild_parts()`, and `Look.lists_shown()`. The full screen bar is not touched.

Measured with one VM on and one off, every kind of view, three window sizes, the lists on either side, full screen and back. All tests pass
except two in `test_share_foreign.py`, which fail in this container without the patch too. Not tried with a passed-through card or on 26.04.
