/* How two processes of the Windows helper agree on whose mouse and keys come next: capture.c, which plays them, and show_windows.c, whose windows can cover the screen. */
#ifndef THROUGH_H
#define THROUGH_H

/* Windows only. The live picture's process tells the windows here with this message whether the mouse goes through them now (wParam 1) or not (0) */
#define SHOW_THROUGH (WM_APP + 2)
#define SHOW_THROUGH_MARK L"VirtMenuThrough"        /* on the hidden window while it goes through them */
#define SHOW_KEY_MARK 0x564d5448u                   /* on keys that the live picture plays, so that the windows here leave them to the program beneath */

/* Another message to the same window, from the part that takes still pictures for All Shot (stills_windows.c). The windows are left out of every copy of the screen, see
 * show_hides(), so whoever wants to see what a person sees has to ask for their content. The one who asks makes this memory and says in it which monitor
 * is meant. The answer 1 means that a window covers it, and that its pixels are there: BGRA, with A 255 where the window is and 0 where the VM's own desktop shows. */
#define SHOW_COPY (WM_APP + 21)
#define SHOW_COPY_MEMORY L"Local\\VirtMenuCover"
struct cover { int32_t x, y, w, h; uint32_t pixels[]; };
#endif
