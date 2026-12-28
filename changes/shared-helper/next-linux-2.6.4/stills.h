/* Still pictures of every monitor of a VM, for All Shot. Sent when the computer asks for them.
 *
 * It never listens. It calls the computer over a network card that exists only for this and is recognized by its
 * hardware address, which only the computer can choose. Nothing is ever sent over another card.
 * allshot/helper.py in All Shot is the other end. All numbers are little-endian. */
#include "helper.h"

#define LINK_PORT 47900              /* + the last number of the VM's address */
#define LINK_HELLO "ALLSHOT1"        /* helper to computer, 8 bytes */
#define LINK_ASK "SHOOT..1"          /* computer to helper, 8 bytes */
#define LINK_ABOUT "ABOUT..1"        /* or this: answers with one text, "VM-PICTURE-HELPER 2.0.0", and the end. Older helpers just close. */

enum { MSG_PICTURE = 1, MSG_TEXT, MSG_END };

struct msg {
    uint32_t kind, index, width, height;
    int32_t x, y;                    /* where the monitor is on the VM's desktop, if known */
    uint32_t size;                   /* bytes that follow: BGRA rows without gaps, or UTF-8 text */
    uint32_t desk;                   /* Linux, where each monitor can have a scale of its own: the size of the whole desktop, and then x and y, too, are in
                                        pixels of this monitor. Width in the lower half, height in the upper. 0: not known, or x and y are in
                                        pixels that all monitors share (Windows) */
    char name[64];
};
_Static_assert(sizeof(struct msg) == 96, "layout");

void link_wait(void);                /* returns when the computer wants pictures */
int link_picture(uint32_t index, uint32_t w, uint32_t h, int32_t x, int32_t y, const char *name, const void *bgra);
#ifndef _WIN32
extern uint32_t link_desk;          /* what goes into desk with the next picture */
#endif
void link_text(const char *text);    /* why a monitor is missing, shown to the user */
void link_end(void);
void link_close(void);
