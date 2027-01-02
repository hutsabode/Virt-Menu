#pragma once
/* Showing the programs of a computer that this one does not run on: a real computer, reached over a network that others use, too. far.c explains it. */
#include <stddef.h>
#include <stdint.h>

/* A picture of a bar that says whose windows these are. virtual-virtman draws it, so its words and letters are right in every language. What is right of "button" ends it all. */
struct far_bar { uint32_t w, h, button; uint32_t *pixels; };    /* blue, green, red and an unused byte each */

int far_ready(void);                                /* was this computer connected to another one's virtual-virtman with "far on"? */
int far_alone(void);                                /* and is the helper here only for that? Then nothing else of it has to run */
int far_secret(void);                               /* makes the word by which "line" knows "show". Before either of them starts. Returns 0 when that is impossible */
int far_first(void);                                /* is this computer a VM of the other one? Then windows keep to the VM's own line, and only the drives use this one. To be asked for early, like far_bar() */
int far_linked(void);                               /* may this process, "show", use the line? */
intptr_t far_dial(void);                            /* waits for the other computer, and returns an ordinary socket to it, or -1 */
intptr_t far_call(int drives);                      /* the first half of far_dial(): only says to "line" that somebody waits here. drives: for the files, see drives.c, and not for the windows */
int far_answered(intptr_t s);                       /* the second half: waits until the other computer is there. 0: it won't be */
int run_line(int drives);                           /* the part "line", or "drives", which is the same for the files. Does not return */
int far_command(int argc, const char *const *argv, int (*put_in)(void), int (*take_out)(void));     /* "far on FILE ANSWER" and "far off ANSWER" */
const struct far_bar *far_bar(void);                /* or NULL. To be asked for with the system's rights in Linux, before they are given up */
int far_shows(int *x, int *y, int *w);              /* is a window of the other computer to be seen here now? Then where the monitor with it is, and how wide */
void far_end(void);                                 /* the person here wants all of them gone */
void far_mark_alone(int on);                        /* remembers that the helper was put in only for this, or forgets it */
void far_bar_start(void);                           /* far_linux.c and far_windows.c: keeps the bar on the screen, in a thread of its own, while far_shows() */
