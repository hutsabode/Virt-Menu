/* Showing another VM's picture, or Virt Menu, on one of this VM's own monitors, while this VM keeps running underneath.
 *
 * It is the live picture's way in the other direction. There a VM sends its monitors to Virt Menu. Here Virt Menu sends a picture
 * into the VM, and a window without a frame covers one monitor with it. Virt Menu is in charge: it says which monitor, and what is on it.
 *
 * show.c has everything that Windows and Linux have in common: the connection, the picture and its scaling. show_windows.c and
 * show_linux.c only put a window on a monitor and take the mouse and the keys from it. virtmenu/lend.py is the other end. */
#ifndef SHOW_H
#define SHOW_H
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "helper.h"

#define SHOW_PORT 47800                             /* 47800 + a VM's number belongs to its picture, and no VM has the number 0 */
#define SHOW_HELLO "VMSHOW1"
#define SHOWS 8                                     /* monitors */
#define SHOW_SILENCE 2500                           /* ms without a word from Virt Menu, after which every monitor is given back */

/* Every message starts with four numbers: kind | monitor << 8, a, b and the size of what follows. */
enum { SHOW_TAKE = 1, SHOW_ROWS, SHOW_NOW, SHOW_POINTER, SHOW_GIVE, SHOW_BEAT, SHOW_ICON, SHOW_PACKED };    /* to the VM. TAKE: a, b are the picture's size */
enum { SHOWN_MONITORS = 1, SHOWN_NOW, SHOWN_INPUT, SHOWN_LEFT, SHOWN_CLOCK, SHOWN_ICON };    /* from the VM. LEFT: the person here wants it back */
/* NOW: a pictures are on the screen, and drawing took b microseconds. CLOCK: a microseconds went by from a key or button that was pressed
 * here to the next change of the picture. Both ends of each time are read from the same clock, because those of two VMs differ.
 * ICON to the VM: put an icon that opens this address where people look for programs, or take it away when there is no address. a is 1 when
 * it shall also open by itself at each sign-in. ICON from the VM: a is 1 when that worked.
 * PACKED is ROWS made smaller with LZ4. Most Windows VMs have a simulated Intel card on the private network, which is slow for whole pictures, and
 * windows with text and plain areas shrink to a small part. What does not get smaller, such as a photo, comes as ROWS.
 * MONITORS also says in b what this helper can do besides, so that an older one never gets a message that it does not know. */
#define SHOW_CAN_ICON 1
#define SHOW_CAN_UNPACK 2
#define SHOW_CAN_HIDE 4                             /* its windows are not in the pictures that the helper copies of this VM's own screens. Only Windows can do that */
int show_hides(void);
#define SHOW_ADDRESS 120                            /* longest one, with its zero */

struct place {                                      /* one of this VM's monitors, as Virt Menu gets to know it */
    int32_t x, y, w, h;
    uint32_t main;
    char name[108];                                 /* after the zero that ends it: what place_marks() writes. An older Virt Menu stops at the zero */
};

/* Adds what tells this monitor from all others: "E=", then maker, model and serial number in hexadecimal, and "M=" with the name that it gives itself, each
 * ended by a zero. One monitor can have cables to two computers, for example to this VM's card and to the computer that the VM runs on. Virt Menu
 * finds out by comparing these. id: the block of data that each monitor has about itself (EDID). Its bytes 8 to 15 are the numbers, and from byte 54 on it has
 * room for four notes. One that starts with three zeros and 0xfc is the name. */
static inline void place_marks(struct place *p, const uint8_t *id, size_t size)
{
    size_t at = strnlen(p->name, sizeof p->name) + 1;
    if (size < 128 || at + 2 + 16 + 1 + 2 + 13 + 1 > sizeof p->name) return;
    __builtin_memcpy(p->name + at, "E=", 2);
    at += 2;
    for (int i = 0; i < 16; i++) p->name[at++] = "0123456789abcdef"[id[8 + i / 2] >> (i % 2 ? 0 : 4) & 15];
    p->name[at++] = 0;
    for (const uint8_t *n = id + 54; n < id + 126; n += 18) {
        if (n[0] || n[1] || n[2] || n[3] != 0xfc) continue;
        p->name[at++] = 'M';
        p->name[at++] = '=';
        for (int i = 5; i < 18 && n[i] >= ' '; i++) p->name[at++] = (char)n[i];
        return;
    }
}

/* What is on one monitor. "back" is filled by the connection. A finished picture goes to "front", and from there together with the
 * pointer to "out", which has the monitor's size and is what the window draws. */
struct show {
    int on;                                         /* Virt Menu wants this monitor */
    uint32_t w, h;                                  /* of the picture */
    uint32_t *back, *front, *mixed;
    uint32_t from, to;                              /* rows of back that changed */
    uint32_t new_from, new_to;                      /* rows of front that are not in out yet */
    int finished;                                   /* pictures whose arrival on the screen was not reported yet */
    int visible;                                    /* the pointer of the VM that is shown */
    int32_t px, py;
    uint32_t hot_x, hot_y, pw, ph, shape_count;
    uint32_t shape[PIC_CURSOR_MAX * PIC_CURSOR_MAX];
    int drawn_y, drawn_h;                           /* where the pointer is drawn now */
    long long pressed;                              /* when a key or button went down that no change of the picture has followed yet, or 0 */
    int answered;                                   /* the change has come, but is not on the screen yet */
    int inside;                                     /* this VM's mouse is on the picture. Its own pointer then has the other's shape */
    /* for the window only */
    uint32_t *out;
    int ow, oh, left, top, vw, vh;                  /* the monitor's size, and where the picture is on it */
};
extern struct show shows[SHOWS];

void show_lock(void);
void show_unlock(void);
void show_start(void);                              /* the connection, in a thread of its own */
int show_fit(struct show *s, uint32_t *out, int w, int h);              /* a window with this many pixels is there now. Call it locked */
int show_mix(struct show *s, int *from, int *to);   /* brings out up to date and says which rows changed. Call it locked */
long long show_clock(void);                         /* microseconds since some moment in the past */
void show_drawn(int monitor, long long began);      /* the picture is on the screen now. began: when drawing did, by show_clock() */
void show_input(int monitor, uint32_t type, int32_t a, int32_t b, int32_t c);
void show_mouse(int monitor, int x, int y);         /* on the window */
void show_leave(int monitor);                       /* the person gives the monitor back */

int show_places(struct place *to, int most);        /* the monitors, in an order that stays the same */
int show_icon(const char *address, int start);      /* see ICON. address: checked, or "" */
void show_wake(void);                               /* something in shows[] is new. Called by the connection */
#endif
