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
enum { SHOW_TAKE = 1, SHOW_ROWS, SHOW_NOW, SHOW_POINTER, SHOW_GIVE, SHOW_BEAT, SHOW_ICON, SHOW_PACKED, SHOW_PARTS, SHOW_PLAY, SHOW_MOVE,
       SHOW_RECT, SHOW_RECT_PACKED, SHOW_FILM, SHOW_JPEG, SHOW_RFX, SHOW_FRONT, SHOW_PROGRAMS, SHOW_DRESS, SHOW_DRIVES };    /* to the VM. TAKE: a, b are the picture's size */
enum { SHOWN_MONITORS = 1, SHOWN_NOW, SHOWN_INPUT, SHOWN_LEFT, SHOWN_CLOCK, SHOWN_ICON, SHOWN_COVERS, SHOWN_ASKED, SHOWN_DRIVES };    /* from the VM. LEFT: the person here wants it back */
/* NOW from the VM: a pictures are on the screen, and drawing took b microseconds. For a film, a struct held comes after it. CLOCK: a microseconds went by from a key or button that was pressed
 * here to the next change of the picture. Both ends of each time are read from the same clock, because those of two VMs differ.
 * ICON to the VM: put an icon that opens this address where people look for programs, or take it away when there is no address. a is 1 when
 * it shall also open by itself at each sign-in. ICON from the VM: a is 1 when that worked.
 * PACKED is ROWS made smaller with LZ4. Most Windows VMs have a simulated Intel card on the private network, which is slow for whole pictures, and
 * windows with text and plain areas shrink to a small part. What does not get smaller, such as a photo, comes as ROWS.
 * PARTS: the window covers its monitor only here, and around it this VM's own desktop can be seen and used. a is 1 for that and 0 for the whole monitor. b is 1
 * when the computer that sends it has a mouse of its own that can be on the picture, too. Then the pointer that moved last is shown. After it
 * come the parts, each a struct part in pixels of the picture. There can be none, and then nothing is covered. It counts from the next NOW on, so that a part never shows
 * what the picture had there before.
 * PLAY: a struct pic_input that this VM's own mouse or keyboard shall do. Places are those of the picture on that monitor. It is how the mouse and the keys of the computer that the VM
 * runs on get to what is seen around the parts.
 * MOVE: a struct move. A part of the picture goes to another place in it, so what is there already is not sent again: a window that is dragged.
 * It counts from the next NOW on, like ROWS, and in the same order.
 * RECT: the pixels of a part of the picture. a: x | y << 16, b: width | height << 16, both counted in the picture. RECT_PACKED: the same, packed as in PACKED.
 * FILM: such a part in the colours of films, which is much less to send: first the brightness of each pixel, then the blue and then the red share of each square of 2x2 pixels (I420, 0 to 255
 * as in a JPEG picture). It is not exact, so the exact pixels follow once that part rests.
 * JPEG: such a part as JPEG pictures, the way MeshCentral sends a screen. For films that is a sixth of what FILM needs. It is cut into strips from side to side, one below the other, so that several of the VM's
 * processors can work on it at once. First comes a number: how many rows each strip has (the last one can have fewer). Then the size in bytes of each strip, and then the strips.
 * Not exact either, so the same holds as for FILM.
 * RFX: such a part in the picture format of Windows' Remote Desktop, RemoteFX, as FreeRDP makes it. Only the format is used: no connection of that kind, no sign-in and no encryption.
 * NOW to the VM: what came since the last one is a whole picture now. a is 0, or for a film when the picture was made, in microseconds by a clock of the other side. The pictures are then shown as
 * evenly as they were made, see hold().
 * FRONT: which window is in front where this VM's own desktop can be seen around the parts. b is 1 when that is the one that was clicked last, and 0 when the parts always are. a is 1 when one of
 * the other computer's programs was clicked there just now, so the parts come in front.
 * COVERS from the VM: a is 1 while windows of this VM are in front of the parts, and 0 when the parts are. After it come the places of what is in front of them, each as four numbers: x, y, width and
 * height in pixels of the picture. The other computer's mouse has to reach the VM there, and nothing else could tell that computer where.
 * PROGRAMS: from now on each program gets a window of its own, see show_programs.c. b is 1 for that, and 0 for the usual way. After it come all programs on this monitor, each a struct program, the
 * lowest one first. Like PARTS, it counts from the next NOW on. a goes up each time the program with the keys was chosen once more, so it comes in front even if it had the keys already.
 * DRESS: which program the window with the id a belongs to, so that it gets a button of its own in the taskbar, and how its icon looks. b: how many pictures of the icon there are. After it come the
 * name to group by, as SHOW_APP letters filled up with zeros, and for each picture its width in pixels, which is its height, too, and the pixels: blue, green, red and alpha.
 * ASKED from the VM: somebody there did something to the window of a program. a is its id, b one of ASKED_*. For a place, a struct area in pixels of the picture comes after it.
 * DRIVES: the programs of the other computer want to use the files of this one, or not any more. drives.h explains a, b and what follows, and also the answer with the same name.
 * MONITORS also says in b what this helper can do besides, so that an older one never gets a message that it does not know. */
#define SHOW_CAN_ICON 1
#define SHOW_CAN_UNPACK 2
#define SHOW_CAN_HIDE 4                             /* its windows are not in the pictures that the helper copies of this VM's own screens. Only Windows can do that */
#define SHOW_CAN_CUT 8                              /* PARTS and PLAY */
#define SHOW_CAN_MOVE 16                            /* MOVE */
#define SHOW_CAN_CARD 64                            /* it can draw with the VM's graphics card. TAKE asks for that with the highest bit of a, and NOW's answer has it when it is done so */
#define SHOWN_BY_CARD 0x80000000u
#define SHOW_CAN_PIECES 32                          /* RECT, RECT_PACKED and FILM */
#define SHOW_CAN_JPEG 128                           /* JPEG */
#define SHOW_CAN_RFX 256                            /* RFX */
#define SHOW_CAN_HOLD 512                           /* NOW with a time */
#define SHOW_CAN_TURN 1024                          /* FRONT, and it sends COVERS. Only Windows can do that, see show_turns_front() */
#define SHOW_CAN_WINDOWS 2048                       /* PROGRAMS, and it sends ASKED, see show_windowed() */
#define SHOW_CAN_DRESS 4096                         /* DRESS */
#define SHOW_CAN_NAMES 8192                         /* DRESS shall have the program's plain name. A Linux desktop shows it to people, and Windows only groups by it, without spaces */
#define SHOW_CAN_DRIVES 16384                       /* DRIVES. Only while the line of far.h is set up, because the files take that one */
#define SHOW_APP 64
int show_names(void);
#define ICONS 8                                     /* most pictures of one icon */
#define ICON_LARGEST 64
int show_dress(uint32_t id, const char *app, const uint8_t *pictures, int n);        /* DRESS has come. The sizes were checked already. show_*.c has it */
void show_undress(void);                            /* the other computer has gone, and the next one counts its windows anew */
#define PROGRAMS 48                                 /* most of them */
enum { ASKED_PLACE = 1, ASKED_MOVE, ASKED_FRONT, ASKED_CLOSE, ASKED_SMALL, ASKED_BACK, ASKED_LARGE };        /* MOVE: its size stays, also that of what can't be seen here */
#define PROGRAM_ROUND 1                             /* its corners may be */
#define PROGRAM_USUAL 2                             /* a window that people know as one, and not a menu or a tooltip */
#define PROGRAM_SMALL 4                             /* minimized */
#define PROGRAM_FOCUS 8                             /* it has the keys on the other computer */
#define PROGRAM_DRAG 16                             /* somebody moves it with the mouse */
#define PROGRAM_HERE 32                             /* and that mouse is on this monitor. When it is the other computer's own one, Windows gets the same drag, see PLAY_IT in show_programs.c */
struct program { uint32_t id; int32_t x, y, w, h; uint32_t flags; char title[80]; };        /* the place can go beyond the picture's edge */
int rfx_undo(const uint8_t *in, size_t size, uint32_t *to, size_t line, int w, int h);          /* returns 0 when it is broken. It never writes outside of w x h */
#define STRIPES 8                                   /* most of them in one JPEG message */
int jpeg_undo(const uint8_t *in, size_t size, uint32_t *to, size_t line, int w, int h);        /* one strip. line: pixels between two rows in "to". Returns 0 when it is broken or has another size */
void show_together(void (*job)(void *), void *each, size_t size, int n);     /* n jobs at the same time, and waits for all. each: what the first one gets, and size bytes further the next. show_*.c has it */
struct move { int32_t x, y, w, h, to_x, to_y; uint32_t fill, leave; };      /* leave: 1 when the place that it leaves gets the colour fill, as behind a window */
int show_hides(void);
int show_cuts(void);
int show_cards(void);
int show_turns_front(void);                         /* whether this system lets a window go behind another one that was clicked */
int show_windowed(void);                            /* whether this system can give each program a window of its own */
struct area { int32_t x, y, w, h; };
void show_asked(int monitor, uint32_t id, uint32_t what, const struct area *place);        /* says ASKED. The place is in the monitor's pixels */
void show_covers(int monitor, int behind, const struct area *all, int n);       /* says COVERS. Places in the monitor's pixels, at most PARTS */
#define PARTS 64                                    /* most of them. More windows than that are not worth a message of their own */
struct held { uint32_t waited, late, turns; };      /* for how many microseconds the picture was held back, how many after its time it was drawn, and for how many turns of the monitor the one before
                                                     * was to be seen, 0 when that isn't known. Virt Menu makes its report from these: two numbers were there anyway, and the third costs nothing */
struct part { int32_t x, y, w, h; uint32_t round; };    /* round: it is a window, whose corners may be. What is black in them is not covered */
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
struct box { int x, y, xx, yy; };                    /* a part of a picture: its first column and row, and those after its last. Nothing when xx is not more than x */
struct show {
    int on;                                         /* Virt Menu wants this monitor */
    uint32_t w, h;                                  /* of the picture */
    uint32_t *back, *front, *mixed;
    struct box fresh;                               /* the part of back that changed */
    struct box due;                                 /* the part of front that is not in out yet. A film in a window needs only that window's columns, which is much less to copy and to draw */
    int finished;                                   /* pictures whose arrival on the screen was not reported yet */
    int even;                                       /* the newest picture is one of a film, so it is held back a little and drawn in step with the monitor */
    long long arrived, show_at;                     /* by show_clock(): when the first picture arrived that is not on the screen yet, and when it is to be drawn. 0: at once */
    int base_known;
    uint32_t base;                                  /* the shortest way that a picture had lately: this computer's clock when it arrived less the other one's when it was made. Only differences count */
    uint32_t made, gap;                             /* when the newest picture was made, and the usual time between two */
    long long last;                                 /* when the picture before was drawn, or 0 */
    int32_t shift;                                  /* added to every waiting time, see beside_turns() */
    int32_t room;                                   /* by how much other pictures were later than that lately, in microseconds */
    int32_t spare;                                  /* how much less a picture may wait because waiting has cost pictures lately, in microseconds, see hold() */
    int visible;                                    /* the pointer of the VM that is shown */
    int32_t px, py;
    uint32_t hot_x, hot_y, pw, ph, shape_count, shape_drawn;       /* shape_drawn: the shape_count of the one in the drawing */
    uint32_t shape[PIC_CURSOR_MAX * PIC_CURSOR_MAX];
    struct box drawn;                               /* where the pointer is drawn now, in the picture */
    long long pressed;                              /* when a key or button went down that no change of the picture has followed yet, or 0 */
    int answered;                                   /* the change has come, but is not on the screen yet */
    int inside;                                     /* this VM's mouse is on the picture. Its own pointer then has the other's shape */
    int cut, parts, new_cut, new_parts;             /* see PARTS. The new ones wait for the next NOW */
    struct part part[PARTS], new_part[PARTS];
    uint8_t corner[PARTS][32][2];                   /* for each part and each of its rows with a corner: the fewest black pixels that were seen at its left and right end since the parts changed */
    uint32_t cut_count;                             /* goes up when they change, or a corner of one may have */
    int by_card, carded;                            /* whether the VM's graphics card shall draw, and whether it does */
    int turn;                                       /* whether the window that was clicked last is in front, see FRONT */
    int windowed, new_windowed, programs, new_programs;      /* see PROGRAMS */
    struct program program[PROGRAMS], new_program[PROGRAMS];
    uint32_t wanted_front;
    uint32_t program_count, program_front;          /* go up with each change of them, and each time the one with the keys comes in front */
    uint32_t to_front;                              /* goes up each time the parts are to come in front */
    int both;                                       /* two mice, see PARTS */
    long long mouse_at;                             /* when this VM's mouse moved on the window last, by show_clock() */
    int mouse_x, mouse_y;                           /* where this VM's pointer was on the window last. Its system also says that it "moved" when only the window did */
    /* for the window only */
    uint32_t *out;
    int ow, oh, left, top, vw, vh;                  /* the monitor's size, and where the picture is on it */
};
extern struct show shows[SHOWS];

void show_lock(void);
void show_unlock(void);
void show_start(void);                              /* the connection, in a thread of its own */
int show_fit(struct show *s, uint32_t *out, int w, int h);              /* a window with this many pixels is there now. Call it locked */
struct box show_pointer(const struct show *s);     /* where the other VM's pointer is to be drawn in the picture, if at all */
int show_mix(struct show *s, struct box *news);     /* brings out up to date and says which part of it changed. Call it locked */
void show_again(struct show *s);                    /* the whole picture has to be drawn again. Call it locked */
long long show_clock(void);                         /* microseconds since some moment in the past */
long long show_wait(const struct show *s, long long now);  /* in how many microseconds the picture is to be drawn. 0: now. Call it locked */
void show_turns(long long at, int32_t length);      /* the monitor begins a new turn at this moment by show_clock(), and then again and again after so many microseconds. 0: not known */
void show_drawn(int monitor, long long began);      /* the picture is on the screen now. began: when drawing did, by show_clock() */
void show_input(int monitor, uint32_t type, int32_t a, int32_t b, int32_t c);
void show_let_go(int monitor);                      /* the window under a pressed mouse button is about to go, so its end would reach nobody: the other computer hears it now */
int show_mouse(int monitor, int x, int y, int sure);        /* on the window. sure: also when it was there already, for a click. Returns whether it has moved */
struct strip { int x, y, w, h; };                   /* of the window, in the monitor's pixels */
#define STRIPS (PARTS * (2 * 16 + 1))
int show_strips(struct show *s, struct strip *to);        /* what the window covers now, as at most STRIPS strips. Call it locked, and only when s->cut is 1 */
int show_play(const struct pic_input *e, int x, int y, int w, int h);  /* PLAY, with a place in 65536ths of this area of this VM's desktop. show_*.c has it */
void show_play_end(void);                           /* lets go of all keys and buttons that PLAY pressed */
void show_drives(uint32_t state, uint32_t what);     /* says DRIVES */
void show_leave(int monitor);                       /* the person gives the monitor back */

int show_seen_at(void *window, void *rect);         /* for Windows: whether this window can be seen, and where */
int show_places(struct place *to, int most);        /* the monitors, in an order that stays the same */
int show_icon(const char *address, int start);      /* see ICON. address: checked, or "" */
void show_wake(void);                               /* something in shows[] is new. Called by the connection */
#endif
