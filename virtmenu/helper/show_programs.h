/* A window of its own for each program of the other computer, see show_programs.c. Everything here is called by the thread of show_windows.c, and without the lock. */
#ifndef SHOW_PROGRAMS_H
#define SHOW_PROGRAMS_H
#include <windows.h>
#include "show.h"

void programs_start(WNDPROC mouse_and_keys);        /* what to do with messages that every window here handles in the same way */
void programs_follow(int n, const struct place *at);        /* makes the windows on this monitor fit what PROGRAMS said */
void programs_draw(int n, struct box news);         /* this part of the monitor has another picture now */
void programs_guess(int n);                         /* gives what was never seen a colour, see unseen.h. Called about every tenth of a second, and not with each picture: the first one of a new
                                                       window can still be that of what was there before it, and then nothing might follow */
void programs_close(int n);
void programs_dress(void);                          /* icons or names of programs have come: the windows get them */
int programs_moving(void);                          /* whether Windows moves one of them with the mouse just now */
int programs_monitor(HWND w);                       /* the monitor that this window belongs to, or -1 when it isn't a program's */
int programs_popup(HWND w);                         /* a menu or a tooltip, which never gets the keys */
POINT programs_place(HWND w);                       /* where its upper left corner is in the picture, on the monitor's scale */
int programs_covers(int n, struct area *to, int most);      /* what windows of this VM cover there, with nothing of ours in front of them */
void programs_copy(int n, uint32_t *to, int w, int h, const struct area *hidden, int count);      /* for a still picture: all of them as they are, without what is hidden */
#endif
