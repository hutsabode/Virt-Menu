# One style for every list

`one-list-style.patch` goes on 1.32.0 (`patch -p1`). The version number is unchanged.
The owner wants the bold frame with the desktop's own colours, see `desktop-colors.png` (`less-orange.png` is an older version).

- `look.py`: `frames()` is the frame, mixed from the theme's colours. Highlighted lines, links and the main buttons are exactly the theme's, so the main buttons are green in Ubuntu's standard theme. Those no longer have the contrast of 7 to 1; text on a page still does. README says so. Checked with Yaru, Yaru-dark, Yaru-blue-dark and Adwaita-dark.
- `ui.py`: `Sunken` (the frame), `Lines` and `add_line()` (a list and its lines), `beside()` (buttons at the right of the list). `Facts` and `Table` use them.
- A new list must go through these. `tests/test_lists.py` fails when a page makes its own.
- Changed on the way: a click highlights the line in every list. Buttons that stood below a list now stand at its right.
- The two lists of the menu take about 20 pixels more width each, for the panel around them.
- Not changed: the boxes to choose from (radio buttons, for example the systems on Create), the advice panel, and text boxes such as logs.
- The Delete window cut off the last lines of each disk, before this patch too. It now shows them whole.
- Tests: all pass except two in `test_share_foreign.py`, which fail here without the patch too.
