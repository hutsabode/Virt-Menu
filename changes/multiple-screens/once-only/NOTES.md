# once-only, on 1.50.8

Two requests of the user about the arrangement page, on both forms of it (all VMs, and one VM).

- Clear one monitor: right-click it, press "Clear this monitor" at the top, or press Delete. All others stay as they are. In step 1 the same takes a VM's monitor off the desk.
- Each screen is there once: a screen on a monitor leaves the rows below. It comes back when the monitor is cleared or gets another screen. Putting it on another monitor moves it.
- In step 2, dragging a monitor now drags what it shows, onto another monitor or off the grid, which clears it. Before, it moved the monitor itself, and for this computer's own ones that
  changed the display settings. Monitors are moved in step 1.
- An arrangement from before with the same screen on two monitors keeps both until that screen is put somewhere again.

Tested: unit tests, and the whole program with the real Windows helper in Wine, with mouse events sent to the page's own handlers.
Not tested: real Windows, real cards. The right-click menu was built and its entries were used in the test, but it was not opened at the pointer there, only with the menu key.
