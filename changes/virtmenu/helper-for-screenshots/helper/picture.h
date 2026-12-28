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
#define PIC_LINK_PORT 47800
#define PIC_LINK_HELLO "VMLINK1"

enum { PIC_BY_GPU = 1, PIC_BY_GDI = 2 };
enum { IN_MOVE_TO = 1, IN_MOVE_BY, IN_BUTTON, IN_WHEEL, IN_KEY };

struct pic_input {
    uint32_t type;
    int32_t a, b, c;                 /* move: x, y   button: 1-5, down   wheel: up, right   key: scancode, down, extended,
                                        with the Linux key number in the upper half of type */
};

struct pic {
    char magic[8];
    char pad0[56];
    /* GUEST, at 64 */
    uint32_t beat, session, width, height, slots, seq, latest, method, fault;
    uint32_t copy_us;                /* how long the last picture took to copy, in microseconds */
    char pad1[24];
    char adapter[128];               /* at 128, UTF-8 */
    /* HOST, at 256 */
    char host_magic[8];
    uint32_t host_beat, reading, in_head;    /* reading: slot + 1, or 0 */
    char pad2[44];
    /* GUEST, at 320 */
    uint32_t in_tail;
    char pad3[60];
    /* GUEST, at 384: the mouse pointer. Its BGRA pixels are at PIC_CURSOR_AT. */
    uint32_t cur_seq, cur_visible;
    int32_t cur_x, cur_y;
    uint32_t cur_hot_x, cur_hot_y, cur_w, cur_h;
};

_Static_assert(__builtin_offsetof(struct pic, beat) == 64 && __builtin_offsetof(struct pic, adapter) == 128 &&
               __builtin_offsetof(struct pic, host_magic) == 256 && __builtin_offsetof(struct pic, in_tail) == 320 &&
               __builtin_offsetof(struct pic, cur_seq) == 384, "layout");

/* Tell the window what happens here, so that a debug report shows it. */
static inline void pic_log(struct pic *p, const char *text)
{
    uint32_t *total = (uint32_t *)((uint8_t *)p + PIC_LOG_AT), n = (uint32_t)strlen(text);
    char *ring = (char *)(total + 1);
    uint32_t at = __atomic_fetch_add(total, n + 1, __ATOMIC_ACQ_REL);
    for (uint32_t i = 0; i <= n; i++)
        ring[(at + i) % PIC_LOG_SIZE] = i < n ? text[i] : '\n';
}
