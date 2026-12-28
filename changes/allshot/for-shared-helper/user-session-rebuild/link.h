/* All Shot Helper: runs inside a VM and sends a picture of each of its monitors when the computer asks for one.
 *
 * It never listens. It calls the computer over a network card that exists only for this and is recognized by its
 * hardware address, which only the computer can choose. Nothing is ever sent over another card.
 * allshot/helper.py is the other end. All numbers are little-endian. */
#include <stddef.h>
#include <stdint.h>

#define LINK_PORT 47900              /* + the last number of the VM's address */
#define LINK_HELLO "ALLSHOT1"        /* helper to computer, 8 bytes */
#define LINK_ASK "SHOOT..1"          /* computer to helper, 8 bytes */

enum { MSG_PICTURE = 1, MSG_TEXT, MSG_END };

struct msg {
    uint32_t kind, index, width, height;
    int32_t x, y;                    /* where the monitor is on the VM's desktop, if known */
    uint32_t size, zero;             /* bytes that follow: BGRA rows without gaps, or UTF-8 text */
    char name[64];
};
_Static_assert(sizeof(struct msg) == 96, "layout");

#ifdef _WIN32
#define FORMAT gnu_printf
#else
#define FORMAT printf
#endif
void note(const char *format, ...) __attribute__((format(FORMAT, 1, 2)));

void link_wait(void);                /* returns when the computer wants pictures */
int link_picture(uint32_t index, uint32_t w, uint32_t h, int32_t x, int32_t y, const char *name, const void *bgra);
void link_text(const char *text);    /* why a monitor is missing, shown to the user */
void link_end(void);
void link_close(void);
