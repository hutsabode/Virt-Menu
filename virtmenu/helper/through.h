/* How two processes of the Windows helper agree on whose mouse and keys come next: capture.c, which plays them, and show_windows.c, whose windows can cover the screen. */
#ifndef THROUGH_H
#define THROUGH_H

/* Windows only. The live picture's process tells the windows here with this message whether the mouse goes through them now (wParam 1) or not (0) */
#define SHOW_THROUGH (WM_APP + 2)
#define SHOW_THROUGH_MARK L"VirtMenuThrough"        /* on the hidden window while it goes through them */
#define SHOW_KEY_MARK 0x564d5448u                   /* on keys that the live picture plays, so that the windows here leave them to the program beneath */

#endif
