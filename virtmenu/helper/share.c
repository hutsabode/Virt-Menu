/* This computer's mouse and keyboard cross over into the VM, and back at the edge of its screens. virtmenu/share.py is the
 * other end: it knows where the pointer is and says where to put it. Here is only the connection, over the private network
 * card alone, and the text that was copied. Nothing is watched in the VM. */
#include <stdlib.h>
#include "helper.h"
#include "share.h"
#ifdef _WIN32
#include <winsock2.h>
#include <windows.h>
typedef SOCKET sock;
#define BAD INVALID_SOCKET
#define nap(ms) Sleep(ms)
#define now_ms() ((long long)GetTickCount64())
#else
#include <signal.h>
#include <sys/select.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
typedef int sock;
#define BAD (-1)
#define closesocket close
#define nap(ms) usleep((ms) * 1000)
static long long now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}
#endif

#define PORT 48055
#define MOST_TEXT (1 << 20)
enum { BEAT = 1, TO, BY, BUTTON, WHEEL, KEY, ENTER, LEAVE, TEXT, SCREEN };
struct head { uint32_t kind; int32_t a, b; uint32_t size; };

static sock line;
static int32_t at_x = -1, at_y = -1;              /* where the pointer was put last, or -1 */

static int put(const void *data, size_t n)
{
    for (const char *p = data; n;) {
        int r = (int)send(line, p, (int)n, 0);
        if (r <= 0) return 0;
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

static int get(void *data, size_t n)
{
    for (char *p = data; n;) {
        int r = (int)recv(line, p, (int)n, 0);      /* the socket gives up after a few seconds */
        if (r <= 0) return 0;
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

static int tell(uint32_t kind, int32_t a, int32_t b, const void *data, size_t size)
{
    struct head h = {kind, a, b, (uint32_t)size};
    return put(&h, sizeof h) && (!size || put(data, size));
}

/* One message from the computer. 0: the connection is of no more use. */
static int follow(void)
{
    static char *text;                              /* what was copied last on either side */
    struct head h;
    if (!get(&h, sizeof h) || h.size > (h.kind == TEXT ? MOST_TEXT : 0)) return 0;
    switch (h.kind) {
    case BEAT:
        break;
    case ENTER:
        pointer_away(0, 0, 0);
        break;
    case TO:
        play(&(struct pic_input){IN_MOVE_FAR, h.a, h.b, 0});
        at_x = h.a;
        at_y = h.b;
        break;
    case BY:
        play(&(struct pic_input){IN_MOVE_BY, h.a, h.b, 0});
        break;
    case BUTTON:
        play(&(struct pic_input){IN_BUTTON, h.a, h.b, 0});
        break;
    case WHEEL:
        play(&(struct pic_input){IN_WHEEL, h.a, h.b, 0});
        break;
    case KEY:                                       /* the Linux number; pressed, scancode, extended */
        play(&(struct pic_input){IN_KEY | (uint32_t)(h.a & 0xffff) << 16, h.b >> 8 & 0xff, h.b & 1, h.b >> 16 & 1});
        break;
    case LEAVE:
        let_go();
        pointer_away(1, at_x, at_y);                /* after the buttons came up, or that would happen in the wrong window */
        if (h.a) {                                  /* bring along what was copied here */
            char *now = copied_text(MOST_TEXT);
            if (now && *now && (!text || strcmp(now, text))) {
                free(text);
                text = now;
                return tell(TEXT, 0, 0, text, strlen(text));
            }
            free(now);
        }
        break;
    case TEXT: {
        char *new = malloc(h.size + 1);
        if (!new || !get(new, h.size)) { free(new); return 0; }
        new[h.size] = 0;
        copy_text(new);
        free(text);
        text = new;
        break;
    }
    default:
        return 0;
    }
    return 1;
}

static void serve(void)
{
    int w = 0, h = 0;
    long long heard = now_ms(), looked = -10000, beat = 0;
    at_x = at_y = -1;                               /* it may have been moved here since the last connection */
    if (!put("VMSHARE1", 8)) return;
    for (;;) {
        fd_set in;
        struct timeval wait = {0, 250000};
        FD_ZERO(&in);
        FD_SET(line, &in);
        int n = select((int)line + 1, &in, NULL, NULL, &wait);
        long long now = now_ms();
        if (n < 0) return;
        if (n > 0) {
            if (!follow()) return;
            heard = now;
        }
        if (now - heard > 5000) return;             /* the computer hangs, or its program does */
        if (now - looked > 2000) {
            int w2 = 0, h2 = 0;
            whole_desktop(&w2, &h2);
            if (w2 > 0 && h2 > 0 && (w2 != w || h2 != h) && !tell(SCREEN, w = w2, h = h2, NULL, 0)) return;
            looked = now_ms();
        }
        if (now - beat > 500) {
            if (!tell(BEAT, 0, 0, NULL, 0)) return;
            beat = now;
        }
    }
}

int run_share(void)
{
#ifndef _WIN32
    signal(SIGPIPE, SIG_IGN);
#endif
    for (;;) {
        uint32_t me = link_possible() ? my_address() : 0;
        if (!me) {                                  /* this VM has no private network card */
            nap(3000);
            continue;
        }
        line = dial(me, WINDOW_OF(me), PORT);
        if (line == BAD) {                          /* nobody shares a mouse now */
            nap(1000);
            continue;
        }
#ifdef _WIN32
        DWORD patience = 5000;
#else
        struct timeval patience = {5, 0};
#endif
        setsockopt(line, SOL_SOCKET, SO_RCVTIMEO, (void *)&patience, sizeof patience);
        setsockopt(line, SOL_SOCKET, SO_SNDTIMEO, (void *)&patience, sizeof patience);
        note("Connected for the mouse and keyboard.");
        if (!start_playing()) nap(2000);
        else serve();
        let_go();
        pointer_away(0, 0, 0);                      /* nobody shares a mouse any more, so the pointer must not stay hidden */
        closesocket(line);
        note("The connection for the mouse and keyboard ended.");
        nap(1000);
    }
}
