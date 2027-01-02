/* The bar on a Linux desktop that says that another computer uses the files here, and the question before that. drives.c decides which of them is to be seen.
 *
 * It is a small X11 window like the one of far_linux.c, in a thread and with a connection to the X server of its own. The desktop doesn't manage it, so it never gets the keyboard: whoever is typing
 * when the question appears can't answer it by accident. Only the mouse can. */
#include <dlfcn.h>
#include <poll.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include "helper.h"
#include "drives.h"

#define ALL(F) F(XOpenDisplay) F(XCreateWindow) F(XMapRaised) F(XUnmapWindow) F(XRaiseWindow) F(XMoveResizeWindow) F(XMoveWindow) F(XNextEvent) F(XPending) F(XFlush) F(XCreateGC) F(XPutImage) F(XCreateImage) F(XInitThreads)
#define DECLARE(f) static __typeof__(&f) q##f;
ALL(DECLARE)

static long long ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static void *window_thread(void *none)
{
    Display *d = qXOpenDisplay(NULL);
    (void)none;
    if (!d) return NULL;
    int screen = DefaultScreen(d), x = 0, y = 0, held = 0, pressed = -1, from_x = 0, from_y = 0;
    XSetWindowAttributes how = {.override_redirect = True, .event_mask = ExposureMask | ButtonPressMask | ButtonReleaseMask | ButtonMotionMask | VisibilityChangeMask};
    Window win = qXCreateWindow(d, RootWindow(d, screen), 0, 0, 16, 16, 0, CopyFromParent, InputOutput, CopyFromParent, CWOverrideRedirect | CWEventMask, &how);
    GC gc = qXCreateGC(d, win, 0, NULL);
    XImage *image = NULL;
    struct drives_seen seen = {0};
    for (long long raised = 0, since = 0;;) {
        struct pollfd p = {.fd = ConnectionNumber(d), .events = POLLIN};
        int kind = seen.kind;
        if (!qXPending(d)) poll(&p, 1, 200);
        if (p.revents & (POLLHUP | POLLERR)) return NULL;
        if (drives_see(&seen)) {
            if (image) { image->data = NULL; XDestroyImage(image); image = NULL; }        /* the pixels belong to "seen" */
            if (!seen.kind) qXUnmapWindow(d, win);
            else {
                if (DefaultDepth(d, screen) >= 24)
                    image = qXCreateImage(d, DefaultVisual(d, screen), (unsigned)DefaultDepth(d, screen), ZPixmap, 0, (char *)seen.pixels, seen.head.w, seen.head.h, 32, 0);
                if (kind != seen.kind) drives_place(&seen, &x, &y), since = ms();
                qXMoveResizeWindow(d, win, x, y, seen.head.w, seen.head.h);
                qXMapRaised(d, win);
                if (image) qXPutImage(d, win, gc, image, 0, 0, 0, 0, seen.head.w, seen.head.h);
            }
            held = 0;
            pressed = -1;
        }
        while (qXPending(d)) {
            XEvent e;
            qXNextEvent(d, &e);
            if (e.type == Expose && image) qXPutImage(d, win, gc, image, 0, 0, 0, 0, seen.head.w, seen.head.h);
            else if (e.type == VisibilityNotify && e.xvisibility.state != VisibilityUnobscured && seen.kind && ms() - raised > 600) {
                qXRaiseWindow(d, win);              /* something came over it. Not more often, or two such windows would fight */
                raised = ms();
            } else if (e.type == ButtonPress && e.xbutton.button == 1) {
                /* A click that was meant for what had been there a moment before doesn't count */
                pressed = ms() - since > 700 ? drives_button(&seen, e.xbutton.x, e.xbutton.y) : -1;
                held = pressed < 0;
                from_x = e.xbutton.x;
                from_y = e.xbutton.y;
            } else if (e.type == MotionNotify && held) {
                x = e.xmotion.x_root - from_x;
                y = e.xmotion.y_root - from_y;
                qXMoveWindow(d, win, x, y);
            } else if (e.type == ButtonRelease && e.xbutton.button == 1) {
                if (pressed >= 0 && drives_button(&seen, e.xbutton.x, e.xbutton.y) == pressed) drives_click(&seen, e.xbutton.x, e.xbutton.y);
                held = 0;
                pressed = -1;
            }
        }
        qXFlush(d);
    }
}

void drives_window_start(void)
{
    pthread_t t;
    void *x = dlopen("libX11.so.6", RTLD_NOW | RTLD_GLOBAL);
    if (!x) return;
#define FIND(f) if (!(q##f = (__typeof__(q##f))dlsym(x, #f))) return;
    ALL(FIND)
    qXInitThreads();
    if (pthread_create(&t, NULL, window_thread, NULL)) return;
    pthread_detach(t);
}
