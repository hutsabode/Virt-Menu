/* The window on a Linux VM's monitor that shows another picture. show.h explains the whole.
 *
 * It is an X11 window. Desktops on Wayland have an X server for older programs, and unlike a Wayland window, one there can choose
 * its monitor by position. The X libraries are looked up while running, so that the helper still starts on a system without them. */
#define _GNU_SOURCE
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#include <pthread.h>
#include <stdatomic.h>
#include <pwd.h>
#include <signal.h>
#include <sys/ipc.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/shm.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/Xatom.h>
#include <X11/keysym.h>
#include <X11/XKBlib.h>
#include <X11/extensions/XShm.h>
#include <X11/extensions/Xrandr.h>
#include <X11/extensions/shape.h>
#include <X11/Xcursor/Xcursor.h>
#include "show.h"
#include "share.h"
#include "drives.h"
#include "far.h"

uid_t person(void);                                 /* share_linux.c: who sits at the screen, or 0 */

/* ---- the X libraries ---- */

#define X_ALL(F) F(XOpenDisplay) F(XCreateWindow) F(XMapRaised) F(XDestroyWindow) F(XSelectInput) F(XNextEvent) F(XPending) F(XFlush) F(XSync) \
    F(XInternAtom) F(XChangeProperty) F(XSendEvent) F(XSetWMNormalHints) F(XCreateGC) F(XFreeGC) F(XPutImage) F(XCreateImage) F(XDefineCursor) \
    F(XFreeCursor) F(XGrabKeyboard) F(XUngrabKeyboard) F(XSetErrorHandler) F(XLookupKeysym) F(XkbSetDetectableAutoRepeat) F(XSetInputFocus) \
    F(XMoveResizeWindow) F(XStoreName) F(XGetInputFocus) F(XFree) F(XQueryExtension) F(XMatchVisualInfo) \
    F(XCreateColormap) F(XCreateBitmapFromData) F(XCreatePixmapCursor) F(XGetWindowProperty) F(XTranslateCoordinates) F(XUngrabPointer) \
    F(XRaiseWindow) F(XMapWindow) F(XUnmapWindow) F(XIconifyWindow) F(XSetWMHints)
#define EXT_ALL(F) F(XShmQueryExtension) F(XShmAttach) F(XShmDetach) F(XShmCreateImage) F(XShmPutImage)
#define SHAPE_ALL(F) F(XShapeQueryExtension) F(XShapeCombineRectangles)
#define RANDR_ALL(F) F(XRRGetMonitors) F(XRRFreeMonitors) F(XRRGetOutputProperty) F(XGetAtomName)
#define CURSOR_ALL(F) F(XcursorImageCreate) F(XcursorImageDestroy) F(XcursorImageLoadCursor)
#define DECLARE(f) static __typeof__(&f) p##f;
X_ALL(DECLARE) EXT_ALL(DECLARE) SHAPE_ALL(DECLARE) RANDR_ALL(DECLARE) CURSOR_ALL(DECLARE)

static int load(void)
{
    void *x = dlopen("libX11.so.6", RTLD_NOW | RTLD_GLOBAL), *e = dlopen("libXext.so.6", RTLD_NOW), *r = dlopen("libXrandr.so.2", RTLD_NOW),
         *c = dlopen("libXcursor.so.1", RTLD_NOW);
    if (!x || !r) return 0;                         /* shared memory and the pointer's shape are not essential, the other two are */
#define FIND_X(f) if (!(p##f = (__typeof__(p##f))dlsym(x, #f))) return 0;
#define FIND_E(f) if (e) p##f = (__typeof__(p##f))dlsym(e, #f);
#define FIND_R(f) if (!(p##f = (__typeof__(p##f))dlsym(r, #f)) && !(p##f = (__typeof__(p##f))dlsym(x, #f))) return 0;
#define FIND_C(f) if (c) p##f = (__typeof__(p##f))dlsym(c, #f);
    X_ALL(FIND_X) EXT_ALL(FIND_E) SHAPE_ALL(FIND_E) RANDR_ALL(FIND_R) CURSOR_ALL(FIND_C)
    return 1;
}

/* ---- the windows ---- */

static Display *dpy;
static Window front_of[SHOWS];
static GC gc_of[SHOWS];
static XImage *image_of[SHOWS];
static XShmSegmentInfo shared_of[SHOWS];
static Cursor shape_of[SHOWS];
static uint32_t shape_had[SHOWS];
static unsigned char held[SHOWS][256];              /* X key codes that are down in the other VM */
static struct place at[SHOWS], places[SHOWS];
static uint32_t cut_had[SHOWS];                     /* which PARTS a window's shape was made for */
static int seen_front[SHOWS];                       /* whether that window is there to be seen. With a window for each program it only holds the picture */
static long long played_at;                         /* when the other computer's mouse was moved here last, in ms. Another thread writes it */
static int cut_now[SHOWS];                          /* whether it was opened for parts of the monitor */
static int can_cut;                                 /* the X server knows windows of any shape */
static int player = -1;                             /* a pipe to the part of the helper that may use the mouse and the keys, see run_show() */
static pthread_mutex_t listing = PTHREAD_MUTEX_INITIALIZER;
static int count, wake[2], seen_visible[SHOWS], refused;

static int complain(Display *d, XErrorEvent *e) { (void)d; (void)e; refused = 1; return 0; }       /* a window may be gone already. That is no reason to end */

/* The picture of this VM's screen comes from the kernel, which has only the finished one with every window in it. */
int show_hides(void) { return 0; }

/* What one thread of show_together() gets. */
struct errand { void (*job)(void *); void *what; };
static void *run_errand(void *p) { struct errand *e = p; e->job(e->what); return NULL; }

void show_together(void (*job)(void *), void *each, size_t size, int n)
{
    struct errand e[STRIPES];
    pthread_t t[STRIPES];
    int there[STRIPES] = {0};
    for (int i = 0; i < n - 1; i++) {               /* starting a thread takes far less than one strip does */
        e[i] = (struct errand){job, (char *)each + (size_t)i * size};
        there[i] = !pthread_create(&t[i], NULL, run_errand, &e[i]);
        if (!there[i]) job(e[i].what);              /* no thread to be had: then here */
    }
    if (n > 0) job((char *)each + (size_t)(n - 1) * size);
    for (int i = 0; i < n - 1; i++) if (there[i]) pthread_join(t[i], NULL);
}

int show_windowed(void) { return 1; }                /* see show_programs_linux.h */
int show_names(void) { return 1; }
int show_turns_front(void) { return 0; }             /* the one window for all programs isn't managed by the desktop, so it is always in front */
static void press_key(int n, XKeyEvent *e);
static void send_button(int n, XButtonEvent *e, int x, int y);

int show_cards(void) { return 0; }                  /* X11 brings the picture to the card by itself, out of memory that both share */
int show_cuts(void) { return can_cut && player >= 0; }

/* The mouse and the keys of the computer that this VM runs on, for what is seen around its programs. See PLAY in show.h. This process has only the person's rights, and playing
 * a mouse takes more, so another one does it. */
int show_play(const struct pic_input *e, int x, int y, int w, int h)
{
    struct pic_input f = *e;
    __atomic_store_n(&played_at, show_clock() / 1000, __ATOMIC_RELAXED);      /* see by_hand() */
    if ((f.type & 0xffff) == IN_MOVE_TO) {
        int left = 0, top = 0, right = 1, bottom = 1;
        if (f.a < 0 || f.b < 0 || f.a >= w || f.b >= h) return 0;
        pthread_mutex_lock(&listing);
        for (int i = 0; i < count; i++) {           /* the whole desktop */
            if (places[i].x < left) left = places[i].x;
            if (places[i].y < top) top = places[i].y;
            if (places[i].x + places[i].w > right) right = places[i].x + places[i].w;
            if (places[i].y + places[i].h > bottom) bottom = places[i].y + places[i].h;
        }
        pthread_mutex_unlock(&listing);
        f.type = IN_MOVE_FAR;                       /* the middle of the pixel */
        f.a = (int32_t)(((long long)(e->a + x - left) * 2 + 1) * 32768 / (right - left));
        f.b = (int32_t)(((long long)(e->b + y - top) * 2 + 1) * 32768 / (bottom - top));
    }
    return write(player, &f, sizeof f) == sizeof f;
}

void show_play_end(void)
{
    struct pic_input none = {0};                    /* no kind of its own: let go of everything */
    if (player >= 0 && write(player, &none, sizeof none) < 0) { /* the other one has ended, and lets go by itself */ }
}

void show_wake(void) { if (write(wake[1], "", 1) < 0) { /* full: it wakes up anyway */ } }

/* The connection asks for the monitors, but only the thread of the windows may speak to the X server. So it gets the last list. */
int show_places(struct place *to, int most)
{
    pthread_mutex_lock(&listing);
    int n = count < most ? count : most;
    memcpy(to, places, (size_t)n * sizeof *to);
    pthread_mutex_unlock(&listing);
    return n;
}

static int by_place(const void *a, const void *b)   /* from left to right */
{
    const struct place *p = a, *q = b;
    return p->x != q->x ? (p->x > q->x) - (p->x < q->x) : (p->y > q->y) - (p->y < q->y);
}

/* What the monitor says about itself. An X server passes it on. The one inside a Wayland desktop does not, but its names for the plugs are the kernel's, which
 * keeps the same data in a file that everybody can read. The kernel writes HDMI-A-1 where some desktops write HDMI-1. */
static void mark_monitor(struct place *p, const XRRMonitorInfo *m)
{
    uint8_t id[256];
    unsigned char *data = NULL;
    Atom kind;
    int format, i, card;
    unsigned long size = 0, more;
    if (m->noutput > 0 && !pXRRGetOutputProperty(dpy, m->outputs[0], pXInternAtom(dpy, "EDID", False), 0, 32, False, False, AnyPropertyType, &kind, &format, &size, &more, &data) &&
        data && format == 8 && size >= 128) {
        place_marks(p, data, size);
        pXFree(data);
        return;
    }
    if (data) pXFree(data);
    DIR *d = opendir("/sys/class/drm");
    for (struct dirent *e; d && (e = readdir(d));) {
        char path[300];
        if (sscanf(e->d_name, "card%d-%n", &card, &i) != 1) continue;
        const char *plug = e->d_name + i;
        if (strcmp(plug, p->name) && (strncmp(plug, "HDMI-A-", 7) || strncmp(p->name, "HDMI-", 5) || strcmp(plug + 7, p->name + 5))) continue;
        snprintf(path, sizeof path, "/sys/class/drm/%s/edid", e->d_name);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        ssize_t n = fd >= 0 ? read(fd, id, sizeof id) : 0;
        if (fd >= 0) close(fd);
        if (n < 128) continue;                      /* another card's plug of the same name, with nothing on it */
        place_marks(p, id, (size_t)n);
        break;
    }
    if (d) closedir(d);
}

static void list_monitors(void)
{
    struct place now[SHOWS] = {0};
    int n = 0, k = 0;
    XRRMonitorInfo *m = pXRRGetMonitors(dpy, DefaultRootWindow(dpy), True, &n);
    for (int i = 0; m && i < n && k < SHOWS; i++) {
        struct place *p = &now[k++];
        *p = (struct place){m[i].x, m[i].y, m[i].width, m[i].height, (uint32_t)m[i].primary, ""};
        char *name = pXGetAtomName(dpy, m[i].name);
        snprintf(p->name, sizeof p->name, "%s", name ? name : "");
        mark_monitor(p, &m[i]);
    }
    if (m) pXRRFreeMonitors(m);
    qsort(now, (size_t)k, sizeof *now, by_place);
    pthread_mutex_lock(&listing);
    memcpy(places, now, sizeof places);
    count = k;
    pthread_mutex_unlock(&listing);
}

static Atom atom(const char *name) { return pXInternAtom(dpy, name, False); }

static int number_of(Window w)
{
    for (int i = 0; w && i < SHOWS; i++) if (front_of[i] == w) return i;
    return -1;
}

static void send_key(int n, unsigned code, int down)
{
    if (code < 8 || code > 255) return;
    held[n][code] = (unsigned char)down;
    show_input(n, IN_KEY | (code - 8) << 16, 0, down, 0);  /* Linux' own number is 8 less than X's. Virt Menu adds the PC scan code for Windows */
}

static void release_keys(int n)                     /* or a key would stay down in the other VM for ever */
{
    for (unsigned c = 8; c < 256; c++) if (held[n][c]) send_key(n, c, 0);
}

static void set_inside(int n, int inside)
{
    show_lock();
    shows[n].inside = inside;                       /* the pointer in the picture appears or disappears */
    show_unlock();
    show_wake();
}

#include "show_programs_linux.h"

static void drop_image(int n)
{
    if (!image_of[n]) return;
    if (shared_of[n].shmaddr) {
        pXShmDetach(dpy, &shared_of[n]);
        pXSync(dpy, False);
        shmdt(shared_of[n].shmaddr);
    } else
        free(image_of[n]->data);
    image_of[n]->data = NULL;
    XDestroyImage(image_of[n]);
    image_of[n] = NULL;
    shared_of[n].shmaddr = NULL;
}

/* Room for the monitor's pixels, shared with the X server when that is possible. Otherwise each picture is sent to it. */
static uint32_t *make_image(int n, int w, int h)
{
    Visual *v = DefaultVisual(dpy, DefaultScreen(dpy));
    unsigned depth = (unsigned)DefaultDepth(dpy, DefaultScreen(dpy));
    XShmSegmentInfo *m = &shared_of[n];
    m->shmaddr = NULL;
    if (pXShmQueryExtension && pXShmCreateImage && pXShmAttach && pXShmPutImage && pXShmDetach && pXShmQueryExtension(dpy)) {
        XImage *i = pXShmCreateImage(dpy, v, depth, ZPixmap, NULL, m, (unsigned)w, (unsigned)h);
        m->shmid = i ? shmget(IPC_PRIVATE, (size_t)i->bytes_per_line * h, IPC_CREAT | 0600) : -1;
        if (m->shmid >= 0) {
            m->shmaddr = i->data = shmat(m->shmid, NULL, 0);
            m->readOnly = False;
            refused = 0;
            if (m->shmaddr != (void *)-1 && pXShmAttach(dpy, m)) pXSync(dpy, False);
            else refused = 1;
            shmctl(m->shmid, IPC_RMID, NULL);       /* it goes when both have let go of it */
            if (!refused) { image_of[n] = i; return (uint32_t *)i->data; }
            if (m->shmaddr != (void *)-1) shmdt(m->shmaddr);
            m->shmaddr = i->data = NULL;
        }
        if (i) XDestroyImage(i);
    }
    char *data = malloc((size_t)w * h * 4);
    if (data) image_of[n] = pXCreateImage(dpy, v, depth, ZPixmap, 0, data, (unsigned)w, (unsigned)h, 32, w * 4);
    return image_of[n] ? (uint32_t *)data : NULL;
}

static void close_one(int n)
{
    close_programs(n);
    if (!front_of[n]) return;
    release_keys(n);
    pXUngrabKeyboard(dpy, CurrentTime);
    show_lock();
    shows[n].out = NULL;
    shows[n].inside = 0;
    show_unlock();
    drop_image(n);
    pXFreeGC(dpy, gc_of[n]);
    pXDestroyWindow(dpy, front_of[n]);
    front_of[n] = 0;
    pXFlush(dpy);
    note("Monitor %d is given back.", n + 1);
}

/* Gives a window the shape of the host's programs. The X server sends the mouse beside it to what is seen there. */
static void shape_window(int n, struct show *s)
{
    static struct strip strips[STRIPS];
    static XRectangle r[STRIPS];
    int k = show_strips(s, strips);
    cut_had[n] = s->cut_count;
    for (int i = 0; i < k; i++) r[i] = (XRectangle){(short)strips[i].x, (short)strips[i].y, (unsigned short)strips[i].w, (unsigned short)strips[i].h};
    pXShapeCombineRectangles(dpy, front_of[n], ShapeBounding, 0, 0, r, k, ShapeSet, Unsorted);
}

static void open_one(int n)
{
    struct place *p = &at[n];
    int cut = cut_now[n] = shows[n].cut;
    Window root = DefaultRootWindow(dpy);
    XSetWindowAttributes a = {.background_pixel = 0, .event_mask = KeyPressMask | KeyReleaseMask | ButtonPressMask | ButtonReleaseMask |
                              PointerMotionMask | EnterWindowMask | LeaveWindowMask | FocusChangeMask | ExposureMask,
                              /* For parts of the monitor, the desktop is not asked: a window in full screen would hide its panel, which is to stay in sight */
                              .override_redirect = cut};
    front_of[n] = pXCreateWindow(dpy, root, p->x, p->y, (unsigned)p->w, (unsigned)p->h, 0, CopyFromParent, InputOutput, CopyFromParent,
                                 CWBackPixel | CWEventMask | CWOverrideRedirect, &a);
    gc_of[n] = pXCreateGC(dpy, front_of[n], 0, NULL);
    pXStoreName(dpy, front_of[n], "Virt Menu");
    XSizeHints size = {.flags = USPosition | USSize | PPosition | PSize, .x = p->x, .y = p->y, .width = p->w, .height = p->h};
    pXSetWMNormalHints(dpy, front_of[n], &size);
    /* In full screen it also covers the desktop's panels. A user time of 0 asks the desktop not to give it the keyboard before somebody clicks on it. */
    Atom state[] = {atom("_NET_WM_STATE_FULLSCREEN"), atom("_NET_WM_STATE_ABOVE"), atom("_NET_WM_STATE_SKIP_TASKBAR"), atom("_NET_WM_STATE_SKIP_PAGER")};
    unsigned long zero = 0;
    pXChangeProperty(dpy, front_of[n], atom("_NET_WM_STATE"), XA_ATOM, 32, PropModeReplace, (unsigned char *)state, 4);
    pXChangeProperty(dpy, front_of[n], atom("_NET_WM_USER_TIME"), XA_CARDINAL, 32, PropModeReplace, (unsigned char *)&zero, 1);
    uint32_t *out = make_image(n, p->w, p->h);
    show_lock();
    show_fit(&shows[n], out, p->w, p->h);
    show_unlock();
    if (cut) {                                      /* before it is seen, or it would cover everything for a moment */
        show_lock();
        shape_window(n, &shows[n]);
        show_unlock();
    }
    seen_front[n] = 0;                              /* look_after() decides whether it is seen */
    shape_had[n] = 0;
    note("Monitor %d (%d x %d) shows another picture now, %u x %u%s.", n + 1, p->w, p->h, shows[n].w, shows[n].h, shared_of[n].shmaddr ? "" : ", without shared memory");
}

static void set_cursor(int n, struct show *s, int seen)       /* this VM's pointer takes the shape of the other one's */
{
    Cursor old = shape_of[n];
    uint32_t w = seen && s->pw ? s->pw : 1, h = seen && s->ph ? s->ph : 1;
    if (!pXcursorImageCreate || !pXcursorImageLoadCursor || !pXcursorImageDestroy) return;
    XcursorImage *i = pXcursorImageCreate((int)w, (int)h);
    if (!i) return;
    i->xhot = w > 1 ? s->hot_x : 0;
    i->yhot = w > 1 ? s->hot_y : 0;
    if (i->xhot >= w) i->xhot = w - 1;
    if (i->yhot >= h) i->yhot = h - 1;
    for (uint32_t k = 0; k < w * h; k++) {          /* X wants the colors already multiplied by how solid they are */
        uint32_t c = seen && s->pw ? s->shape[k] : 0, a = c >> 24;
        i->pixels[k] = a << 24 | ((c >> 16 & 255) * a / 255) << 16 | ((c >> 8 & 255) * a / 255) << 8 | (c & 255) * a / 255;
    }
    shape_of[n] = pXcursorImageLoadCursor(dpy, i);
    pXcursorImageDestroy(i);
    pXDefineCursor(dpy, front_of[n], shape_of[n]);
    for (int k = 0; k < own_count[n]; k++) pXDefineCursor(dpy, own[n][k].w, shape_of[n]);
    if (old) pXFreeCursor(dpy, old);
}

#include "stay_on.h"

/* Returns after how many milliseconds a picture is to be drawn that is held back, see hold() in show.c, or -1. */
static int look_after(void)
{
    int next = -1, any = 0;
    for (int i = 0; i < SHOWS; i++) {
        struct show *s = &shows[i];
        struct box b;
        long long began = show_clock();
        show_lock();
        int on = s->on && i < count;
        show_unlock();
        if (!on) { close_one(i); continue; }
        any = 1;
        if (front_of[i] && memcmp(&at[i], &places[i], 4 * sizeof(int32_t))) close_one(i);      /* another resolution */
        if (front_of[i] && s->cut != cut_now[i]) close_one(i);
        if (!front_of[i]) { at[i] = places[i]; open_one(i); }
        show_lock();
        /* Until the first picture is there with its programs, the window for all of them isn't shown, or it would cover everything for a moment */
        int each = s->windowed, blank = !s->finished && !each && s->new_windowed;
        show_unlock();
        if (!blank && seen_front[i] == each) {
            seen_front[i] = !each;
            if (each) pXUnmapWindow(dpy, front_of[i]);
            else { close_programs(i); pXMapRaised(dpy, front_of[i]); }
            show_lock();
            show_again(s);
            show_unlock();
        }
        if (each && (settle_programs(i) | guess_programs(i)) && (next < 0 || next > 50)) next = 50;
        show_lock();
        int seen = s->visible && (s->inside || !s->both);
        if (s->shape_count != shape_had[i] || seen != seen_visible[i]) {
            shape_had[i] = s->shape_count;
            seen_visible[i] = seen;
            set_cursor(i, s, seen);
        }
        long long wait = show_wait(s, began);
        if (wait >= 500) {                          /* poll() counts whole milliseconds, so the nearest one has to do */
            int ms = (int)((wait + 500) / 1000);
            if (next < 0 || ms < next) next = ms;
            show_unlock();
            continue;
        }
        if (each && s->front) { show_unlock(); follow_programs(i); dress_programs(); show_lock(); }
        if (!each && s->cut && s->cut_count != cut_had[i]) {
            shape_window(i, s);
            show_again(s);                          /* the X server does not keep what the old shape left out */
        }
        int draw = image_of[i] && show_mix(s, &b), report = s->finished;
        show_unlock();
        if (draw && each) {
            draw_programs(i, b);
            if (guess_programs(i) && (next < 0 || next > 50)) next = 50;
        }
        else if (draw) {
            if (shared_of[i].shmaddr) pXShmPutImage(dpy, front_of[i], gc_of[i], image_of[i], b.x, b.y, b.x, b.y, (unsigned)(b.xx - b.x), (unsigned)(b.yy - b.y), False);
            else pXPutImage(dpy, front_of[i], gc_of[i], image_of[i], b.x, b.y, b.x, b.y, (unsigned)(b.xx - b.x), (unsigned)(b.yy - b.y));
        }
        if (draw) pXSync(dpy, False);               /* the X server has read the memory, so it may change again */
        if (report) show_drawn(i, began);
    }
    stay_on(any);
    pXFlush(dpy);
    return next;
}

/* A button of this VM's mouse or its wheel. x, y: where the window's corner is on the monitor. */
static void send_button(int n, XButtonEvent *e, int x, int y)
{
    unsigned b = e->button;
    int down = e->type == ButtonPress;
    show_mouse(n, e->x + x, e->y + y, 1);
    if (b >= 4 && b <= 7) {                         /* the wheel. A notch is 120, as everywhere in the helper */
        if (down) show_input(n, IN_WHEEL, b == 4 ? 120 : b == 5 ? -120 : 0, b == 6 ? -120 : b == 7 ? 120 : 0, 0);
    } else
        show_input(n, IN_BUTTON, b > 7 ? (int)b - 4 : (int)b, down, 0);
}

static void press_key(int n, XKeyEvent *e)
{
    if (pXLookupKeysym(e, 0) == XK_Scroll_Lock) {   /* the way out */
        if (e->type == KeyPress) { release_keys(n); show_leave(n); }
    } else
        send_key(n, e->keycode, e->type == KeyPress);
}

static void event(XEvent *e)
{
    int n = number_of(e->xany.window);
    if (program_event(e) || n < 0) return;
    switch (e->type) {
    case MotionNotify: if (show_mouse(n, e->xmotion.x, e->xmotion.y, 0) && shows[n].both && !shows[n].inside) set_inside(n, 1); break;
    case EnterNotify: case LeaveNotify:
        if (e->xcrossing.mode == NotifyNormal && (e->type == LeaveNotify || !shows[n].both)) set_inside(n, e->type == EnterNotify);
        break;
    case ButtonPress: case ButtonRelease:
        send_button(n, &e->xbutton, 0, 0);
        if (e->type == ButtonPress && e->xbutton.button < 4) pXSetInputFocus(dpy, front_of[n], RevertToParent, CurrentTime);
        break;
    case FocusIn:                                   /* also Alt+Tab and the like, where the desktop allows that */
        if (e->xfocus.mode != NotifyGrab && e->xfocus.mode != NotifyUngrab) pXGrabKeyboard(dpy, front_of[n], True, GrabModeAsync, GrabModeAsync, CurrentTime);
        break;
    case FocusOut:
        if (e->xfocus.mode != NotifyGrab && e->xfocus.mode != NotifyUngrab) { release_keys(n); pXUngrabKeyboard(dpy, CurrentTime); }
        break;
    case KeyPress: case KeyRelease: press_key(n, &e->xkey); break;
    case Expose:                                    /* something was in front of it: draw everything again */
        show_lock();
        show_again(&shows[n]);
        show_unlock();
        break;
    }
}

int run_windows(void)                               /* as the person whose desktop it is */
{
    if (!load()) { note("Lending monitors: this system has no X libraries (libX11, libXrandr)."); sleep(60); return 1; }
    if (far_linked() && !far_first() && !my_address()) far_bar_start();          /* a VM's own windows need no bar */
    if (far_linked() && (far_first() || !my_address())) drives_start();         /* who sits at a real computer has to know whose windows these are, and who uses the files */
    dpy = pXOpenDisplay(NULL);
    if (!dpy) { note("Lending monitors: the desktop's X server %s does not let us in.", getenv("DISPLAY") ? getenv("DISPLAY") : "(none)"); sleep(5); return 1; }
    if (pipe2(wake, O_CLOEXEC | O_NONBLOCK)) return 1;
    pXSetErrorHandler(complain);
    pXkbSetDetectableAutoRepeat(dpy, True, NULL);   /* a key that is held must not look like many short ones */
    int first, errors;
    can_cut = pXShapeQueryExtension && pXShapeCombineRectangles && pXShapeQueryExtension(dpy, &first, &errors);
    list_monitors();
    show_start();
    int next = -1;
    for (int rounds = 0;; rounds++) {
        struct pollfd p[2] = {{.fd = ConnectionNumber(dpy), .events = POLLIN}, {.fd = wake[0], .events = POLLIN}};
        char drop[256];
        int quiet = !pXPending(dpy) && !poll(p, 2, next < 0 ? 500 : next) && next < 0;
        if (p[0].revents & (POLLHUP | POLLERR)) return 0;      /* the person has signed out */
        while (read(wake[0], drop, sizeof drop) > 0) { }
        while (pXPending(dpy)) {
            XEvent e;
            pXNextEvent(dpy, &e);
            event(&e);
        }
        if (quiet || rounds % 64 == 0) list_monitors();
        next = look_after();
    }
}

/* ---- the icon that opens Virt Menu ---- */

/* Writes one file below the person's home and makes the folders on the way. */
static int put_bytes(const char *home, const char *name, const void *text, size_t n, mode_t mode)
{
    char path[600];
    if (snprintf(path, sizeof path, "%s/%s", home, name) >= (int)sizeof path) return 0;
    for (char *p = path + strlen(home) + 1; (p = strchr(p, '/')); *p++ = '/') {
        *p = 0;
        if (mkdir(path, 0755) && errno != EEXIST) return 0;
    }
    /* The same is there already: the desktop reads all of its programs again for each new file */
    int old = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    char *had = old >= 0 ? malloc(n + 1) : NULL;
    int same = had && read(old, had, n + 1) == (ssize_t)n && !memcmp(had, text, n);
    free(had);
    if (old >= 0) close(old);
    if (same) return 1;
    unlink(path);
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, mode);
    int ok = fd >= 0 && write(fd, text, n) == (ssize_t)n;
    if (fd >= 0 && close(fd)) ok = 0;
    return ok;
}

static int put_file(const char *home, const char *name, const char *text, mode_t mode) { return put_bytes(home, name, text, strlen(text), mode); }

/* Puts it among the programs of the person who is signed in. This part of the helper runs with that person's rights, so everything goes below their
 * home. The names are those of virtmenu/in_vm.py, which puts the same icon there for everybody when the VM has a guest agent. */
int show_icon(const char *address, int start)
{
    static const char *names[] = {".local/share/virtmenu-window.sh", ".local/share/applications/virtmenu-window.desktop", ".config/autostart/virtmenu-window.desktop",
                                  ".local/share/icons/hicolor/scalable/apps/virtmenu-window.svg"};
    const char *home = getenv("HOME");
    char script[1200], entry[900], path[600];
    if (!home || *home != '/' || strlen(home) > 300 || strpbrk(home, "\"'`$\\%\n")) return 0;      /* letters that would mean something in the files below */
    for (int i = 0; i < 4; i++) {                   /* what was wanted before */
        snprintf(path, sizeof path, "%s/%s", home, names[i]);
        unlink(path);
    }
    if (!*address) { note("The Virt Menu icon was taken away."); return 1; }
    /* Chrome and its relatives can show the page as a window of its own, without tabs. Firefox can't, so it gets a new window. */
    snprintf(script, sizeof script, "#!/bin/sh\n"
             "# Opens Virt Menu, which runs on the computer that this VM is on. Its page \"On this VM's monitors\" put this here and takes it away again.\n"
             "for b in google-chrome google-chrome-stable chromium chromium-browser microsoft-edge brave-browser; do\n"
             "    command -v \"$b\" >/dev/null && exec \"$b\" --app='%s'\ndone\n"
             "command -v firefox >/dev/null && exec firefox --new-window '%s'\nexec xdg-open '%s'\n", address, address, address);
    snprintf(entry, sizeof entry, "[Desktop Entry]\nType=Application\nName=Virt Menu\nComment=Start and switch the VMs of this computer\nExec=\"%s/%s\"\n"
             "Icon=virtmenu-window\nTerminal=false\nCategories=System;\n", home, names[0]);
    int ok = put_file(home, names[0], script, 0755) && put_file(home, names[1], entry, 0644) && (!start || put_file(home, names[2], entry, 0644)) &&
             put_file(home, names[3], "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 64 64\"><rect x=\"4\" y=\"8\" width=\"56\" height=\"40\" rx=\"5\" fill=\"#24466b\"/><rect x=\"8\" y=\"12\" width=\"14\" height=\"32\" rx=\"2\" fill=\"#8fb8e0\"/><path d=\"M11 18h8M11 24h8M11 30h8M11 36h5\" stroke=\"#24466b\" stroke-width=\"2.4\" stroke-linecap=\"round\"/><rect x=\"25\" y=\"12\" width=\"31\" height=\"32\" rx=\"2\" fill=\"#0f2238\"/><path d=\"M36 20l12 8-12 8z\" fill=\"#6fd08c\"/><path d=\"M22 56h20M32 48v8\" stroke=\"#24466b\" stroke-width=\"5\" stroke-linecap=\"round\"/></svg>", 0644);
    note(ok ? "The Virt Menu icon is among the programs." : "The Virt Menu icon could not be written.");
    return ok;
}

/* ---- whose desktop is it? ---- */

static const char *value(const char *all, size_t n, const char *name)
{
    size_t len = strlen(name);
    for (const char *p = all; p < all + n; p += strlen(p) + 1) if (!strncmp(p, name, len) && p[len] == '=') return p + len + 1;
    return NULL;
}

/* The address and the key file of the X server that this person's desktop has. Only the programs of the desktop know them. */
static int find_desktop(uid_t uid, char display[64], char key[256])
{
    static char all[1 << 17];
    DIR *d = opendir("/proc");
    struct dirent *e;
    struct stat st;
    *display = *key = 0;
    while (d && !*key && (e = readdir(d))) {
        char path[300];
        if (*e->d_name < '1' || *e->d_name > '9') continue;
        snprintf(path, sizeof path, "/proc/%.20s/environ", e->d_name);
        int fd = stat(path, &st) || st.st_uid != uid ? -1 : open(path, O_RDONLY | O_CLOEXEC);
        size_t n = 0;
        ssize_t got;
        while (fd >= 0 && n < sizeof all - 1 && (got = read(fd, all + n, sizeof all - 1 - n)) > 0) n += (size_t)got;
        if (fd >= 0) close(fd);
        all[n] = 0;
        const char *a = value(all, n, "DISPLAY"), *k = value(all, n, "XAUTHORITY");
        if (!a || *a != ':') continue;              /* over the network, or none */
        snprintf(display, 64, "%s", a);
        snprintf(key, 256, "%s", k ? k : "");
    }
    if (d) closedir(d);
    return *display != 0;
}

/* From now on this process is that person's, on that desktop. 0: it did not work, and it must not go on. */
static int become(uid_t uid, const char *display, const char *key)
{
    struct passwd *who = getpwuid(uid);
    if (!who || initgroups(who->pw_name, who->pw_gid) || setgid(who->pw_gid) || setuid(uid)) return 0;
    setenv("DISPLAY", display, 1);
    setenv("HOME", who->pw_dir, 1);
    if (*key) setenv("XAUTHORITY", key, 1);
    char folder[64], bus[96];                       /* where the desktop listens for what stay_on.h asks */
    snprintf(folder, sizeof folder, "/run/user/%u", (unsigned)uid);
    snprintf(bus, sizeof bus, "unix:path=%s/bus", folder);
    setenv("XDG_RUNTIME_DIR", folder, 1);
    setenv("DBUS_SESSION_BUS_ADDRESS", bus, 1);
    return 1;
}

/* The service is the system's, but a window belongs to a person's desktop. So the window's part runs as that person, with nothing but that
 * person's rights, for as long as they are signed in. */
int run_show(void)
{
    char display[64], key[256];
    for (;; sleep(2)) {
        uid_t uid = person();
        if (!uid || !(my_address() || far_linked()) || !find_desktop(uid, display, key)) continue;
        far_first();
        far_bar();                                  /* read now, with the system's rights */
        int ends[2] = {-1, -1};                     /* whole messages, and the child never waits: a mouse that comes late is of no use */
        /* NetBSD runs this helper through its Linux layer, and has no such pipe. A pair of sockets keeps messages whole as well. Without either, single windows can't be shown, see show_cuts() */
        if (pipe2(ends, O_CLOEXEC | O_DIRECT | O_NONBLOCK) && socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0, ends)) ends[0] = ends[1] = -1;
        pid_t parent = getpid(), child = fork();
        if (!child) {
            player = ends[1];
            if (ends[0] >= 0) close(ends[0]);
            prctl(PR_SET_PDEATHSIG, SIGTERM);
            setpriority(PRIO_PROCESS, 0, -10);      /* a film waits for nobody. Only root may do that, so it comes before become() */
            if (getppid() != parent || !become(uid, display, key)) _exit(1);
            prctl(PR_SET_PDEATHSIG, SIGTERM);       /* another account clears it */
            _exit(run_windows());
        }
        if (ends[1] >= 0) close(ends[1]);
        int playing = 0;
        time_t looked = time(NULL);
        while (child > 0 && !waitpid(child, NULL, WNOHANG)) {
            /* The child has only the person's rights, so what it sends is no more than that person could do with a mouse and a keyboard */
            struct pollfd p = {.fd = ends[0], .events = POLLIN};
            struct pic_input e;
            if (poll(&p, 1, 1000) > 0 && p.revents & (POLLHUP | POLLERR) && !(p.revents & POLLIN)) usleep(100000);
            while (ends[0] >= 0 && read(ends[0], &e, sizeof e) == sizeof e) {
                uint32_t type = e.type & 0xffff;
                if (!type) { if (playing) let_go(); }
                else if ((type == IN_MOVE_FAR || type == IN_BUTTON || type == IN_WHEEL || type == IN_KEY) && (playing || (playing = start_playing()))) play(&e);
            }
            if (time(NULL) == looked) continue;
            looked = time(NULL);
            if (person() != uid) kill(child, SIGTERM);          /* somebody else sits there now */
        }
        if (playing) let_go();
        if (ends[0] >= 0) close(ends[0]);
    }
}

/* ---- the pointer while the mouse is on another screen ----
 *
 * No desktop has an order for hiding it, but it looks the way the window under it wants. So a tiny window that cannot be seen goes under it, and
 * wants none. It ends with its process, and the pointer is back then, whatever goes wrong. */

/* As the person whose desktop it is. x, y: 0 to 65535 across the whole desktop. */
static void cover_pointer(int x, int y)
{
    static const char nothing[1];
    int a, b, c, known = 0, was_x = 0, was_y = 0;
    if (!load() || !(dpy = pXOpenDisplay(NULL))) return;
    pXSetErrorHandler(complain);
    int screen = DefaultScreen(dpy), size = 9;
    Window root = RootWindow(dpy, screen);
    int px = (int)((long)x * DisplayWidth(dpy, screen) / 65536), py = (int)((long)y * DisplayHeight(dpy, screen) / 65536);
    XSetWindowAttributes how = {.override_redirect = True, .event_mask = EnterWindowMask | LeaveWindowMask | PointerMotionMask | ButtonPressMask};
    XVisualInfo clear;
    Pixmap none = pXCreateBitmapFromData(dpy, root, nothing, 1, 1);
    XColor black = {0};
    how.cursor = pXCreatePixmapCursor(dpy, none, none, &black, &black, 0, 0);
    Window w;
    if (pXQueryExtension(dpy, "XWAYLAND", &a, &b, &c)) {   /* a desktop on Wayland takes only windows with a picture, so it is one of clear glass */
        if (!pXMatchVisualInfo(dpy, screen, 32, TrueColor, &clear)) return;
        how.colormap = pXCreateColormap(dpy, root, clear.visual, AllocNone);
        w = pXCreateWindow(dpy, root, px - size / 2, py - size / 2, size, size, 0, 32, InputOutput, clear.visual,
                           CWOverrideRedirect | CWEventMask | CWCursor | CWColormap | CWBackPixel | CWBorderPixel, &how);
    } else                                          /* X11 has windows without a picture. Glass could turn out black there */
        w = pXCreateWindow(dpy, root, px - size / 2, py - size / 2, size, size, 0, 0, InputOnly, CopyFromParent,
                           CWOverrideRedirect | CWEventMask | CWCursor, &how);
    pXMapRaised(dpy, w);
    pXSync(dpy, False);
    long long since = show_clock();
    for (int nudged = 0;;) {
        struct pollfd p = {.fd = ConnectionNumber(dpy), .events = POLLIN};
        if (!pXPending(dpy)) poll(&p, 1, nudged < 2 ? 60 : -1);
        if (p.revents & (POLLHUP | POLLERR)) return;
        if (nudged < 2 && show_clock() - since > 60000 * (nudged + 1)) {
            /* Some desktops look at what is under the pointer only when it moves. This is much less than a pixel, there and back. */
            play(&(struct pic_input){IN_MOVE_FAR, nudged ? x : x ? x - 1 : 1, y, 0});
            nudged++;
        }
        while (pXPending(dpy)) {
            XEvent e;
            pXNextEvent(dpy, &e);
            int to_x = e.type == MotionNotify ? e.xmotion.x_root : e.xcrossing.x_root, to_y = e.type == MotionNotify ? e.xmotion.y_root : e.xcrossing.y_root;
            if (e.type == EnterNotify || e.type == MotionNotify) {
                if (!known++) { was_x = to_x; was_y = to_y; }
                if (abs(to_x - was_x) > 1 || abs(to_y - was_y) > 1) return;     /* another mouse of this VM moved it */
            } else if (e.type == LeaveNotify || e.type == ButtonPress)
                return;
        }
    }
}

void pointer_away(int away, int x, int y)
{
    static pid_t cover;
    if (cover > 0) {
        kill(cover, SIGKILL);
        waitpid(cover, NULL, 0);
    }
    cover = 0;
    if (!away || x < 0) return;
    pid_t parent = getpid();
    if ((cover = fork())) return;                   /* looking for the desktop takes a moment, and the network does not wait */
    char display[64], key[256];
    uid_t uid = person();
    prctl(PR_SET_PDEATHSIG, SIGKILL);
    if (uid && getppid() == parent && find_desktop(uid, display, key) && become(uid, display, key)) {
        prctl(PR_SET_PDEATHSIG, SIGKILL);           /* another account clears it */
        if (getppid() == parent) cover_pointer(x, y);
    }
    _exit(0);
}
