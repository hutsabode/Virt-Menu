# A larger grid for the screens

`larger-grid.patch` is against the source of 1.11.1 in `virtmenu/wip/next-source.tar.gz`. The helper does not change.

- The grid starts at 7 by 5 instead of 5 by 3. There is always a free row and column around what is in it, and another one comes about
  every 0.6 seconds while a screen is held at the edge. A screen can be up to 50 squares away in each direction (`share.FARTHEST`).
- The squares shrink from 150 pixels until two lines of text just fit, in the text size that the person chose. Then the grid scrolls, also
  during a drag. Pointing at a square shows its whole name and state.
- Saved places stay valid. 1.11.1 and older ignore places outside their 5 by 3, so going back to one of them loses those.
- In a square, "not connected" is now "offline" and "out of reach" is "not in line", because they have to fit.

Tested with real drags on X11 (Xvfb): growing to the left, right and bottom, scrolling during a drag, and what is saved after each. The way of
the pointer over far places is covered by unit tests. Not tried on a Wayland desktop with a real mouse, nor with the larger text sizes.
