# Black monitors at first, and a slow "Take it off this monitor"
For the source of 1.54.1. Files: wall_windows.py, debug.py, app.py (one line), tests/test_own_screen.py.

## What it does
- While arranged screens cover every monitor that the main window reaches, the main window doesn't draw (`Wall.rest_main`). It draws again when the showing ends, when a part of it can be seen, when it gets the keyboard, or when one of its questions is open.
- "Take it off this monitor" hides that screen before the rest of the work.
- The log names stops of 0.7 seconds and more, with what the program was doing, at most every 20 seconds.

## Likely cause, inferred
In a Wayland session, a hidden XWayland window with OpenGL can wait about a second for each picture that it draws. All of Virt Menu's windows share one thread, so everything waits. Alt+Tab shows the hidden window in the switcher, which would end that.

## Tested
- Two stacked monitors in a headless GNOME, VM in Direct Access open in the main window, Arrange, Set Screens. Each drawing of the main window was made to take one second and asked for all the time, which is harsher than real life. Old code: the test never got past the first showing in 200 seconds. New code: both windows there after 0.5 s and both with pictures after 0.7 s, longest stop 0.15 s.
- Taking one off: gone at once, the other goes on. After the end the main window draws again.
- All unit tests pass, with two new ones.

## Not tested
The waiting itself could not be measured here: there is no real graphics card and no Wayland desktop with a screen. If it still stays black, the new lines in the log should show where it stands.
