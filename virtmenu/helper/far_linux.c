/* The bar on a Linux desktop that says whose windows are shown here, and ends it. far.h explains the whole.
 *
 * It is a small X11 window like those of show_linux.c, but with a connection to the X server of its own, because it lives in a thread of its own. The desktop doesn't manage it
 * (override_redirect), so it stands above everything and no program can be put over it by accident. It can be dragged aside, and never closed while windows are there. */
#include <dlfcn.h>
#include <poll.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include "helper.h"
#include "far.h"

#define ALL(F) F(XOpenDisplay) F(XCreateWindow) F(XMapRaised) F(XUnmapWindow) F(XRaiseWindow) F(XMoveWindow) F(XNextEvent) F(XPending) F(XFlush) F(XCreateGC) F(XPutImage) F(XCreateImage) F(XInitThreads)
#define DECLARE(f) static __typeof__(&f) q##f;
ALL(DECLARE)

static void *bar_thread(void *none)
{
    const struct far_bar *bar = far_bar();
    Display *d = qXOpenDisplay(NULL);
    (void)none;
    if (!d || !bar) return NULL;
    int screen = DefaultScreen(d), shown = 0, moved = 0, held = 0, at_x = 0, at_y = 0, from_x = 0, from_y = 0, x, y, w, pressed = 0;
    XSetWindowAttributes how = {.override_redirect = True, .event_mask = ExposureMask | ButtonPressMask | ButtonReleaseMask | ButtonMotionMask | VisibilityChangeMask};
    Window win = qXCreateWindow(d, RootWindow(d, screen), 0, 0, bar->w, bar->h, 0, CopyFromParent, InputOutput, CopyFromParent, CWOverrideRedirect | CWEventMask, &how);
    GC gc = qXCreateGC(d, win, 0, NULL);
    XImage *image = DefaultDepth(d, screen) >= 24 ? qXCreateImage(d, DefaultVisual(d, screen), (unsigned)DefaultDepth(d, screen), ZPixmap, 0, (char *)bar->pixels, bar->w, bar->h, 32, 0) : NULL;
    for (long long raised = 0;; raised++) {
        struct pollfd p = {.fd = ConnectionNumber(d), .events = POLLIN};
        if (!qXPending(d)) poll(&p, 1, 200);
        if (p.revents & (POLLHUP | POLLERR)) return NULL;
        int wanted = far_shows(&x, &y, &w);
        if (wanted && !shown) {
            if (!moved) at_x = x + (w - (int)bar->w) / 2, at_y = y;
            qXMoveWindow(d, win, at_x, at_y);
            qXMapRaised(d, win);
        } else if (!wanted && shown) {
            qXUnmapWindow(d, win);
            moved = held = 0;                       /* next time it stands where everybody finds it */
        }
        shown = wanted;
        while (qXPending(d)) {
            XEvent e;
            qXNextEvent(d, &e);
            if (e.type == Expose && image) qXPutImage(d, win, gc, image, 0, 0, 0, 0, bar->w, bar->h);
            else if (e.type == VisibilityNotify && e.xvisibility.state != VisibilityUnobscured && shown && raised > 2) {
                qXRaiseWindow(d, win);              /* another window of this kind came over it. Not more often than a few times a second, or two of them would fight */
                raised = 0;
            } else if (e.type == ButtonPress && e.xbutton.button == 1) {
                pressed = (uint32_t)e.xbutton.x >= bar->button;
                held = !pressed;
                from_x = e.xbutton.x;
                from_y = e.xbutton.y;
            } else if (e.type == MotionNotify && held) {
                at_x = e.xmotion.x_root - from_x;
                at_y = e.xmotion.y_root - from_y;
                moved = 1;
                qXMoveWindow(d, win, at_x, at_y);
            } else if (e.type == ButtonRelease && e.xbutton.button == 1) {
                if (pressed && e.xbutton.x >= (int)bar->button && e.xbutton.x < (int)bar->w && e.xbutton.y >= 0 && e.xbutton.y < (int)bar->h) far_end();
                pressed = held = 0;
            }
        }
        qXFlush(d);
    }
}

void far_bar_start(void)
{
    pthread_t t;
    void *x = dlopen("libX11.so.6", RTLD_NOW | RTLD_GLOBAL);
    if (!x) return;
#define FIND(f) if (!(q##f = (__typeof__(q##f))dlsym(x, #f))) return;
    ALL(FIND)
    qXInitThreads();                                /* before anything else of X. Newer libraries do it themselves */
    if (pthread_create(&t, NULL, bar_thread, NULL)) return;
    pthread_detach(t);
}
