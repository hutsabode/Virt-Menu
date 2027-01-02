#pragma once
/* The files of this computer for the programs of another one, whose windows are shown here. drives.c explains it. */
#include <stddef.h>
#include <stdint.h>

/* DRIVES to the helper, see show.h:
 *   a   DRIVES_OFF, DRIVES_LOOK or DRIVES_CHANGE
 *   b   DRIVES_ASK: the person here has to agree first. DRIVES_ANEW: somebody has just asked for it at the other computer, so an earlier no or stop doesn't count any more.
 *       The rest, from bit 8 on, is the number of this wish, which comes back in the answer
 *   after it, unless it is OFF, come the pictures: the bar that says who uses the files, with the button Stop, and with DRIVES_ASK the question, with Allow and then Don't allow.
 *       Each is a struct drives_head and its pixels: blue, green, red and an unused byte. virtual-virtman draws them, so that both systems show the same and every letter is there
 * DRIVES from the helper: a is one of DRIVES_IS_*, and b has the number of the wish from bit 8 on, and below it what was wanted. */
enum { DRIVES_OFF, DRIVES_LOOK, DRIVES_CHANGE };
enum { DRIVES_ASK = 1, DRIVES_ANEW = 2 };
enum { DRIVES_IS_OFF, DRIVES_IS_READY, DRIVES_IS_ASKING, DRIVES_IS_REFUSED, DRIVES_IS_UNANSWERED, DRIVES_IS_STOPPED };
struct drives_head { uint32_t w, h; struct { uint32_t x, y, w, h; } button[2]; };      /* a button that isn't there has the width 0 */
#define DRIVES_WIDEST 1400
#define DRIVES_HIGHEST 900
#define DRIVES_LARGEST (2 * (sizeof(struct drives_head) + 4 * DRIVES_WIDEST * DRIVES_HIGHEST))
#define DRIVES_HELLO "VMDRIVE"                      /* the first word on the line with the files, and then '1' for DRIVES_LOOK or '2' for DRIVES_CHANGE. SFTP comes after it */

void drives_start(void);                            /* in the part "show", with the rights of the person who is signed in, and never with the system's */
int drives_can(void);                               /* did it start? */
int drives_want(uint32_t level, uint32_t how, const uint8_t *pictures, size_t size);       /* a message DRIVES. 0: it makes no sense */

/* For the window, which is in drives_linux.c and drives_windows.c */
enum { DRIVES_NOTHING, DRIVES_BAR, DRIVES_QUESTION };
struct drives_seen { int kind; uint32_t count; struct drives_head head; uint32_t *pixels; };    /* what is to be seen now. count goes up with each other picture */
int drives_see(struct drives_seen *now);            /* fills it in. Returns 1 when it has changed, and then pixels are a copy that belongs to the caller. It frees the one before */
void drives_click(const struct drives_seen *seen, int x, int y);      /* the mouse button came up at this place of the picture, and went down on the same button */
int drives_button(const struct drives_seen *seen, int x, int y);      /* which button is there, or -1 */
void drives_place(const struct drives_seen *seen, int *x, int *y);    /* where the picture belongs on the screen at first */
void drives_window_start(void);
