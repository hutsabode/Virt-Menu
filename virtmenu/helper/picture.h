#pragma once                                    /* the still pictures need show.h besides stills.h, and both bring this along */
/* The memory that the VM and the Virt Menu window share. virtmenu/picture.py reads the same layout.
 * All numbers are little-endian. The guest writes GUEST fields, the window writes HOST fields. */
#include <stdint.h>
#include <string.h>

#define PIC_MAGIC "VMPIC01"          /* guest, at 0 */
#define PIC_HOST_MAGIC "VMHOST1"     /* host, at 256 */
#define PIC_SLOTS 3
#define PIC_CURSOR_MAX 128
#define PIC_CURSOR_AT 0x1000
#define PIC_INPUT_AT 0x11000
#define PIC_INPUTS 512
#define PIC_LOG_AT 0x14000            /* u32: bytes written so far, then a ring of UTF-8 lines */
#define PIC_LOG_SIZE 0x8000
#define PIC_FRAMES_AT 0x20000        /* slots follow each other, each rounded up to 4096 bytes */

/* The private network of link.c: the window listens on .1, at a port that follows from the VM's address. */
#define PIC_LINK_NET 0x0ad54d00u     /* 10.213.77.0/24 */
#define PIC_INNER_NET 0x0ad54f00u    /* 10.213.79.0/24, for the VMs of a computer that is itself a VM on the first one */
#define PIC_LINK_PORT 47800
#define PIC_LINK_HELLO "VMLINK1"
#define PIC_LINK_HEAD "VMHEAD0"      /* the same for a further monitor, with its number in place of the 0. Only if the window asked for all */

#define PIC_HEADS 8                  /* monitors that are sent at the same time */

enum { PIC_BY_GPU = 1, PIC_BY_GDI = 2 };
enum { IN_MOVE_TO = 1, IN_MOVE_BY, IN_BUTTON, IN_WHEEL, IN_KEY, IN_MONITOR, IN_MOVE_FAR, IN_MAIN, IN_ONLY, IN_PLACE };

struct pic_input {
    uint32_t type;
    int32_t a, b, c;                 /* move: x, y   button: 1-5, down   wheel: up, right   key: scancode, down, extended,
                                        with the Linux key number in the upper half of type
                                        move: c is the monitor that x, y are on, from 1. 0: the one that is shown here
                                        monitor: which one to show, from 0. b is 1 to get all of them at once, see struct pic_split
                                        main: a is the monitor, from 0, that becomes the main one of the desktop
                                        only: a is one of ONLY_, sent again every second, because the helper forgets it when it starts anew
                                        place: a is a monitor, from 0. b: x and y, c: width and height, of the one that shows it, each 16 bits
                                        with x and the width in the lower half. Then once more with a = PLACE_DONE, see there
                                        move far: 0 to 65535 across all monitors, from share.c only */
};

struct pic {
    char magic[8];
    uint32_t since;                  /* what seq was when the picture got its present size. The first one of that size is there once seq differs */
    char pad0[52];
    /* GUEST, at 64 */
    uint32_t beat, session, width, height, slots, seq, latest, method, fault;
    uint32_t copy_us;                /* how long the last picture took to copy, in microseconds */
    uint32_t monitors, monitor;      /* how many there are to choose from, and which one this is */
    uint16_t desk_x, desk_y, desk_w, desk_h;    /* where this monitor sits on the VM's desktop, and how large all of that is, in
                                        pixels of this monitor. All zero: not known */
    uint32_t can;                    /* what this helper can do: PIC_CAN_ALL and the others */
    uint32_t main;                   /* which monitor has the desktop's panels, from 1. 0: not known */
    char adapter[128];               /* at 128, UTF-8: the graphics card. Since 2.6.1, after the zero that ends it: "M=", what the monitor calls
                                        itself, and another zero. Written by pic_names(). It is in here because this field already goes over the private
                                        network, and older windows stop reading at the first zero, so any helper still works with any window */
    /* HOST, at 256 */
    char host_magic[8];
    uint32_t host_beat, reading, in_head;    /* reading: slot + 1, or 0 */
    char pad2[44];
    /* GUEST, at 320 */
    uint32_t in_tail;
    uint32_t cards;                  /* how many of the monitors are on real graphics cards. They are always the first ones. 0: none */
    char pad3[56];
    /* GUEST, at 384: the mouse pointer. Its BGRA pixels are at PIC_CURSOR_AT. */
    uint32_t cur_seq, cur_visible;
    int32_t cur_x, cur_y;
    uint32_t cur_hot_x, cur_hot_y, cur_w, cur_h;
};

_Static_assert(__builtin_offsetof(struct pic, beat) == 64 && __builtin_offsetof(struct pic, adapter) == 128 &&
               __builtin_offsetof(struct pic, host_magic) == 256 && __builtin_offsetof(struct pic, in_tail) == 320 &&
               __builtin_offsetof(struct pic, cur_seq) == 384, "layout");

/* Fills in pic->adapter. monitor: "" when that does not say its name. */
static inline void pic_names(char to[128], const char *card, const char *monitor)
{
    size_t at = 0;
    __builtin_memset(to, 0, 128);
    for (; at < 80 && card[at]; at++) to[at] = card[at];
    while (at && card[at] && (card[at] & 0xc0) == 0x80) to[--at] = 0;      /* no half letters, where a long name is cut */
    at++;
    to[at++] = 'M';
    to[at++] = '=';
    for (size_t i = 0; at < 127 && monitor[i]; i++) to[at++] = monitor[i];
}

enum { PIC_CAN_ALL = 1, PIC_CAN_MAIN = 2, PIC_CAN_ONLY = 4, PIC_CAN_PLACE = 8 };     /* send all monitors at once, make another one the main one, IN_ONLY, IN_PLACE */

/* A VM with its own graphics card can have the virtual screen as well. Its desktop then spreads over both, and windows can open where nobody
 * looks. What the window wants about that: nothing, only the card's screens, or the virtual screen as well. ONLY_CARD is done once, so that a person can still change it inside the VM.
 * ONLY_CARD_NOW does it again, because somebody pressed the button for it.
 * ONLY_SAME: the virtual screen repeats the card's main picture in the same size. That is for SPICE, which can show nothing but the virtual screen. */
enum { ONLY_AS_IT_IS, ONLY_CARD, ONLY_BOTH, ONLY_CARD_NOW, ONLY_SAME };

/* In full screen on several monitors, the VM's desktop can stand like the monitors that show it, so that the mouse and the windows go on where a
 * person sees it. The window tells where those are, see IN_PLACE, and PLACE_DONE says that this was all: the helper does it now. Old places
 * are brought back the same way, so the helper has to remember nothing, and it doesn't matter if it started anew in between. */
enum { PLACE_DONE = -1 };

/* With all monitors in one memory, each has a part that is laid out like the whole one. The first monitor's starts at 0. Written by the
 * guest. While nothing is split, heads is 0. A window reads it again when seq has changed. Odd: being written. */
#define PIC_SPLIT_AT 512
struct pic_split {
    uint32_t seq, heads;
    struct { uint32_t page, pages; } part[PIC_HEADS];    /* of 4096 bytes */
};

_Static_assert(__builtin_offsetof(struct pic, desk_x) == 112 && __builtin_offsetof(struct pic, can) == 120, "layout");

/* Tell the window what happens here, so that a debug report shows it. */
static inline void pic_log(struct pic *p, const char *text)
{
    uint32_t *total = (uint32_t *)((uint8_t *)p + PIC_LOG_AT), n = (uint32_t)strlen(text);
    char *ring = (char *)(total + 1);
    uint32_t at = __atomic_fetch_add(total, n + 1, __ATOMIC_ACQ_REL);
    for (uint32_t i = 0; i <= n; i++)
        ring[(at + i) % PIC_LOG_SIZE] = i < n ? text[i] : '\n';
}
