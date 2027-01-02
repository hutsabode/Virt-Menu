/* A window of its own for each program of the other computer, on a Linux VM's monitor. show_programs.c does the same for Windows, and its beginning explains the idea.
 *
 * These are X11 windows, also on a Wayland desktop. There a Wayland window can't choose its place and doesn't learn it, but one of the X server inside the desktop does both. GNOME and KDE treat it like
 * any other window: it is in Alt+Tab and in every panel, they decide what is in front, and they can move and tile it.
 *
 * What is different from Windows: nobody tells where the desktop's own Wayland windows are. So this VM can't say what they cover, and a click with the other computer's mouse always goes to the program.
 *
 * show_linux.c includes this file at the place where it is needed, because both work with the same connection to the X server. */

#include "unseen.h"

#define SETTLES 700                                 /* ms in which the other computer does what was asked for here. Until then, what it says about this window is from before */
#define RESTS 150                                   /* ms for which a window has to stand still before the other computer hears of its place. Nothing says when the desktop ends a move */
#define PLAYED 250                                  /* ms after which a pointer that moves here is this VM's own mouse again, and not the other computer's, see show_play() */
#define CORNER 12                                   /* how round corners are, in pixels */
#define NAMES 128                                   /* windows whose name and icon are kept */

struct own {
    Window w;
    GC gc;
    struct program is;                              /* what the other computer said last */
    struct box from;                                /* where the picture has it, only what lies on the monitor */
    struct box at;                                  /* where it is here, on the monitor. The same, but for the time after somebody here moved it */
    int cut_x, cut_y;                               /* how much of it lies left of and above the monitor */
    uint32_t *pixels;                               /* what it shows, also where something covers it */
    int guesses;                                    /* how often the colour of what was never seen may still be looked for, see unseen.h */
    long long guessed;                              /* when that was done last */
    int drawn;                                      /* something new came since then */
    int pw, ph;
    int is_new;                                     /* not seen yet */
    int small, full;                                /* minimized, and over all of the monitor, as this side has it */
    int large;                                      /* the desktop maximized or tiled it, see settle_programs() */
    uint32_t dressed;                               /* the number of the dress that it has, or 0 */
    long long asked;                                /* when somebody here did something with it last, or 0 */
    long long mine;                                 /* when this side moved it last. What the desktop says right after that is the answer, and not somebody's hand */
    long long moved;                                /* when the desktop moved it last without being asked, or 0 once the other computer knows */
};
static struct own own[SHOWS][PROGRAMS];             /* the lowest one first, as the other computer has them */
static int own_count[SHOWS], windowed[SHOWS];
static uint32_t count_had[SHOWS], front_had[SHOWS], focus_had[SHOWS];
static long long raised[SHOWS];                     /* when somebody brought one in front here last */
static Window under;                                /* the window in which a button of this VM's mouse went down last, whichever button it was */
static Window pressed;                              /* the window in which this VM's mouse has its left button down, or 0 */
static int press_x, press_y;                        /* where that mouse is, on the whole desktop */

static long long ms(void) { return show_clock() / 1000; }
static int soon(long long since) { return since && ms() - since < SETTLES; }

/* What DRESS said about a window: the program's name, and its icon as the property _NET_WM_ICON wants it, which is a long for each number. Use it locked. */
static struct name { uint32_t id, number; char app[SHOW_APP]; unsigned long *icon; int longs; } names[NAMES];
static uint32_t name_count, name_had;

/* The number that PNG files and this file use to tell whether something changed (CRC-32). */
static uint32_t sum_of(uint32_t c, const uint8_t *p, size_t n)
{
    for (c = ~c; n--; ) { c ^= *p++; for (int k = 0; k < 8; k++) c = c >> 1 ^ (c & 1 ? 0xedb88320u : 0); }
    return ~c;
}

/* What GNOME and KDE call a program: letters that every one of them takes, so the program's name is only in it as a number. */
static void id_of(char to[32], const char *app) { snprintf(to, 32, "virtmenu-host-%08x", sum_of(0, (const uint8_t *)app, strlen(app))); }

static uint8_t *put32(uint8_t *to, uint32_t v) { *to++ = (uint8_t)(v >> 24); *to++ = (uint8_t)(v >> 16); *to++ = (uint8_t)(v >> 8); *to++ = (uint8_t)v; return to; }

/* One part of a PNG file: its length, its name, what is in it, and its sum. */
static uint8_t *png_part(uint8_t *to, const char *name, const uint8_t *in, uint32_t n)
{
    uint8_t *from = put32(to, n);
    memcpy(from, name, 4);
    memcpy(from + 4, in, n);
    return put32(from + 4 + n, sum_of(0, from, 4 + n));
}

/* An icon as a PNG file without any compression, which is the simplest thing that every desktop reads. bgra: blue, green, red and alpha of each pixel. The caller frees what it gets. */
static uint8_t *png(const uint8_t *bgra, uint32_t size, size_t *length)
{
    uint32_t row = 1 + 4 * size, raw = row * size;  /* a zero before each row: nothing is done to it. At most 64 x 64, so it fits into one block of 65535 bytes */
    uint8_t *in = malloc(raw + 11), *out = malloc(raw + 100), *p = in, *to = out, head[13] = {0};
    if (!in || !out) { free(in); free(out); return NULL; }
    *p++ = 0x78; *p++ = 1; *p++ = 1;                /* zlib, and one last block that is stored as it is */
    *p++ = (uint8_t)raw; *p++ = (uint8_t)(raw >> 8); *p++ = (uint8_t)~raw; *p++ = (uint8_t)(~raw >> 8);
    uint32_t a = 1, b = 0;
    for (uint32_t y = 0; y < size; y++) {
        uint8_t *line = p;
        *p++ = 0;
        for (uint32_t x = 0; x < size; x++, bgra += 4) { *p++ = bgra[2]; *p++ = bgra[1]; *p++ = bgra[0]; *p++ = bgra[3]; }
        while (line < p) { a = (a + *line++) % 65521; b = (b + a) % 65521; }
    }
    p = put32(p, b << 16 | a);
    memcpy(to, "\x89PNG\r\n\x1a\n", 8);
    put32(put32(head, size), size);
    head[8] = 8;                                    /* bits for each colour */
    head[9] = 6;                                    /* red, green, blue and alpha */
    to = png_part(png_part(png_part(to + 8, "IHDR", head, 13), "IDAT", in, (uint32_t)(p - in)), "IEND", head, 0);
    *length = (size_t)(to - out);
    free(in);
    return out;
}

static int put_bytes(const char *home, const char *name, const void *bytes, size_t n, mode_t mode);

/* StartupWMClass is what ties a window to this file: the second name of the two that dress() gives it. GNOME 51 no longer looks at the first one, which has the file's own name, so since
 * Fedora 45 all moved programs were one there, with the same icon. The computer outside gives no two programs the same name.
 * GNOME takes the icon and the name of a program only from the files of installed ones, and no longer from its windows. So each moved program gets such a file in the person's own folder, which no menu
 * shows. The files stay, because GNOME needs some seconds to notice a new one, and then it knows them at once the next time. */
static void install(const char *app, const uint8_t *picture, uint32_t size)
{
    const char *home = getenv("HOME");
    char id[32], name[80], text[1200], plain[2 * SHOW_APP + 1], *to = plain;
    size_t n = 0;
    if (!home || *home != '/' || strlen(home) > 300 || strpbrk(home, "\\\n")) return;
    for (const char *c = app; *c; c++) {            /* no line may end within the name, and a backslash means something there */
        if (*c == '\\') *to++ = '\\';
        *to++ = (unsigned char)*c < ' ' ? ' ' : *c;
    }
    *to = 0;
    id_of(id, app);
    uint8_t *file = picture ? png(picture, size, &n) : NULL;
    snprintf(name, sizeof name, ".local/share/virtmenu-host/%s.png", id);
    int icon = file && put_bytes(home, name, file, n, 0644);
    free(file);
    int all = snprintf(text, sizeof text, "[Desktop Entry]\nType=Application\nName=%s (host)\nComment=A program of the computer that this VM runs on. Move Programs shows it here\n"
                       "Exec=true\nNoDisplay=true\nStartupWMClass=%s (host)\n%s%s%s%s\n", plain, plain, icon ? "Icon=" : "", icon ? home : "", icon ? "/" : "", icon ? name : "");
    snprintf(name, sizeof name, ".local/share/applications/%s.desktop", id);
    if (!put_bytes(home, name, text, (size_t)all, 0644)) note("The icon of %s could not be written for this desktop.", app);
}

int show_dress(uint32_t id, const char *app, const uint8_t *pictures, int n)
{
    int longs = 0;
    const uint8_t *best = NULL;
    uint32_t largest = 0;
    const uint8_t *p = pictures;
    for (int i = 0; i < n; i++) {
        uint32_t size;
        memcpy(&size, p, 4);
        longs += 2 + (int)(size * size);
        if (size > largest) { largest = size; best = p + 4; }
        p += 4 + (size_t)size * size * 4;
    }
    install(app, best, largest);
    unsigned long *icon = longs ? malloc((size_t)longs * sizeof *icon) : NULL, *to = icon;
    for (int i = 0; icon && i < n; i++) {
        uint32_t size, c;
        memcpy(&size, pictures, 4);
        pictures += 4;
        *to++ = size;
        *to++ = size;
        for (uint32_t k = 0; k < size * size; k++, pictures += 4) { memcpy(&c, pictures, 4); *to++ = c; }
    }
    show_lock();
    struct name *d = &names[0];                     /* the one that this window had, or a free one, or the oldest */
    for (int i = 0; i < NAMES; i++) {
        if (names[i].number && names[i].id == id) { d = &names[i]; break; }
        if (names[i].number < d->number) d = &names[i];
    }
    free(d->icon);
    *d = (struct name){.id = id, .number = ++name_count, .icon = icon, .longs = icon ? longs : 0};
    snprintf(d->app, sizeof d->app, "%s", app);
    show_unlock();
    return 1;
}

void show_undress(void)
{
    show_lock();
    for (int i = 0; i < NAMES; i++) { free(names[i].icon); names[i] = (struct name){0}; }
    show_unlock();
}

/* Gives a window its program's name and icon. The first of the two names is that of the file, see install(), by which the panel and Alt+Tab group the windows. With the plain name, GNOME would put the
 * program behind one entry with the same program of this VM. */
static void dress(struct own *o)
{
    if (!(o->is.flags & PROGRAM_USUAL)) return;
    show_lock();
    for (int i = 0; i < NAMES; i++) {
        struct name *d = &names[i];
        if (!d->number || d->id != o->is.id || d->number == o->dressed) continue;
        char all[32 + SHOW_APP + 8], id[32];
        id_of(id, d->app);
        int n = snprintf(all, sizeof all, "%s%c%s (host)", id, 0, d->app);         /* each with its zero */
        pXChangeProperty(dpy, o->w, XA_WM_CLASS, XA_STRING, 8, PropModeReplace, (unsigned char *)all, n + 1);
        pXChangeProperty(dpy, o->w, atom("_KDE_NET_WM_DESKTOP_FILE"), atom("UTF8_STRING"), 8, PropModeReplace, (unsigned char *)id, (int)strlen(id));
        if (d->icon) pXChangeProperty(dpy, o->w, atom("_NET_WM_ICON"), XA_CARDINAL, 32, PropModeReplace, (unsigned char *)d->icon, d->longs);
        o->dressed = d->number;
    }
    show_unlock();
}

/* Names or icons of programs have come after their windows. */
static void dress_programs(void)
{
    show_lock();
    uint32_t now = name_count;
    show_unlock();
    if (now == name_had) return;
    name_had = now;
    for (int m = 0; m < SHOWS; m++) for (int i = 0; i < own_count[m]; i++) if (own[m][i].w) dress(&own[m][i]);
}

static struct own *find(Window w, int *n)
{
    for (int m = 0; w && m < SHOWS; m++)
        for (int i = 0; i < own_count[m]; i++) if (own[m][i].w == w) { *n = m; return &own[m][i]; }
    return NULL;
}

/* Asks the desktop for something about a window, as panels do. They may bring a window in front, which a program may not do by itself. */
static void ask(Window w, const char *what, long a, long b, long c, long d, long e)
{
    XEvent m = {.xclient = {.type = ClientMessage, .window = w, .message_type = atom(what), .format = 32, .data.l = {a, b, c, d, e}}};
    pXSendEvent(dpy, DefaultRootWindow(dpy), False, SubstructureNotifyMask | SubstructureRedirectMask, &m);
}

static void to_front(struct own *o)
{
    /* GNOME leaves its panel and the active window in front of one in full screen that isn't active. The answer isn't somebody's choice, see FocusIn */
    if (o->full) { o->mine = ms(); ask(o->w, "_NET_ACTIVE_WINDOW", 2, 0, 0, 0, 0); }
    else if (o->is.flags & PROGRAM_USUAL) ask(o->w, "_NET_RESTACK_WINDOW", 2, 0, Above, 0, 0);
    else pXRaiseWindow(dpy, o->w);                  /* a menu, which the desktop doesn't manage */
}

/* A list of numbers that a window has under this name. Returns how many there are. The caller frees it with XFree(). */
static unsigned long numbers(Window w, const char *name, unsigned long **to)
{
    Atom type;
    int format = 0;
    unsigned long n = 0, more;
    *to = NULL;
    if (pXGetWindowProperty(dpy, w, atom(name), 0, 4096, False, AnyPropertyType, &type, &format, &n, &more, (unsigned char **)to) || format != 32) {
        if (*to) pXFree(*to);
        *to = NULL;
        return 0;
    }
    return n;
}

static int has_state(Window w, const char *state)
{
    unsigned long *all, n = numbers(w, "_NET_WM_STATE", &all), found = 0;
    Atom a = atom(state);
    for (unsigned long i = 0; i < n; i++) found |= all[i] == a;
    if (all) pXFree(all);
    return (int)found;
}

/* The corners that the picture has black, because the other computer keeps what is beneath the programs black, are cut off the window. */
static void shape_own(struct own *o)
{
    int w = o->from.xx - o->from.x, h = o->from.yy - o->from.y, round = o->is.flags & PROGRAM_ROUND && w > 4 * CORNER && h > 4 * CORNER ? CORNER : 0, k = 0;
    XRectangle r[2 * CORNER + 1];
    if (!can_cut) return;
    for (int y = 0; y < round; y++) {
        int in = 0;                                 /* how far the circle is from the edge in this row, measured in the middle of each pixel */
        while (in < round && (2 * (round - in) - 1) * (2 * (round - in) - 1) + (2 * (round - y) - 1) * (2 * (round - y) - 1) > 4 * round * round) in++;
        r[k++] = (XRectangle){(short)in, (short)y, (unsigned short)(w - 2 * in), 1};
        r[k++] = (XRectangle){(short)in, (short)(h - 1 - y), (unsigned short)(w - 2 * in), 1};
    }
    r[k++] = (XRectangle){0, (short)round, (unsigned short)w, (unsigned short)(h - 2 * round)};
    pXShapeCombineRectangles(dpy, o->w, ShapeBounding, 0, 0, r, k, ShapeSet, Unsorted);
}

static void make_own(int n, struct own *o)
{
    int usual = o->is.flags & PROGRAM_USUAL, x = at[n].x + o->from.x, y = at[n].y + o->from.y, w = o->from.xx - o->from.x, h = o->from.yy - o->from.y;
    XSetWindowAttributes a = {.background_pixmap = None, .event_mask = KeyPressMask | KeyReleaseMask | ButtonPressMask | ButtonReleaseMask | PointerMotionMask | EnterWindowMask |
                              LeaveWindowMask | FocusChangeMask | ExposureMask | StructureNotifyMask | PropertyChangeMask, .override_redirect = !usual};
    o->w = pXCreateWindow(dpy, DefaultRootWindow(dpy), x, y, (unsigned)w, (unsigned)h, 0, CopyFromParent, InputOutput, CopyFromParent, CWBackPixmap | CWEventMask | CWOverrideRedirect, &a);
    o->gc = pXCreateGC(dpy, o->w, 0, NULL);
    if (shape_of[n]) pXDefineCursor(dpy, o->w, shape_of[n]);
    if (!usual) return;
    /* The other computer knows how small it can be. A static gravity means that places are those of the window itself, whatever the desktop puts around it */
    XSizeHints size = {.flags = USPosition | USSize | PPosition | PSize | PMinSize | PWinGravity, .x = x, .y = y, .width = w, .height = h, .min_width = 1, .min_height = 1, .win_gravity = StaticGravity};
    pXSetWMNormalHints(dpy, o->w, &size);
    unsigned long bare[5] = {2, 0, 0, 0, 0}, zero = 0;      /* the program brings its own title bar */
    Atom close = atom("WM_DELETE_WINDOW"), type = atom("_NET_WM_WINDOW_TYPE_NORMAL");
    pXChangeProperty(dpy, o->w, atom("_MOTIF_WM_HINTS"), atom("_MOTIF_WM_HINTS"), 32, PropModeReplace, (unsigned char *)bare, 5);
    pXChangeProperty(dpy, o->w, atom("WM_PROTOCOLS"), XA_ATOM, 32, PropModeReplace, (unsigned char *)&close, 1);
    pXChangeProperty(dpy, o->w, atom("_NET_WM_WINDOW_TYPE"), XA_ATOM, 32, PropModeReplace, (unsigned char *)&type, 1);
    pXChangeProperty(dpy, o->w, atom("_NET_WM_USER_TIME"), XA_CARDINAL, 32, PropModeReplace, (unsigned char *)&zero, 1);      /* 0: it isn't given the keyboard before somebody chooses it */
}

static void name_own(struct own *o)
{
    pXStoreName(dpy, o->w, o->is.title);            /* for old desktops, which know no letters beyond those of English */
    pXChangeProperty(dpy, o->w, atom("_NET_WM_NAME"), atom("UTF8_STRING"), 8, PropModeReplace, (unsigned char *)o->is.title, (int)strlen(o->is.title));
}

static void drop_own(int n, struct own *o)
{
    if (o->w && o->w == under) { show_let_go(n); under = 0; }      /* only for that one: a hint that closes during a drag elsewhere must not end the drag */
    if (o->w) { pXFreeGC(dpy, o->gc); pXDestroyWindow(dpy, o->w); }
    free(o->pixels);
    *o = (struct own){0};
}

static void close_programs(int n)
{
    if (!windowed[n]) return;
    release_keys(n);
    for (int i = 0; i < own_count[n]; i++) drop_own(n, &own[n][i]);
    own_count[n] = windowed[n] = 0;
    count_had[n] = focus_had[n] = 0;
    raised[n] = 0;
    pressed = 0;
}

/* Gives it memory for a window of this size. What it showed stays, seen from the upper left corner, until something new comes. */
static void fit_own(struct own *o, int w, int h)
{
    if (o->pixels && w == o->pw && h == o->ph) return;
    uint32_t *more = calloc((size_t)w * (size_t)h, 4);
    if (!more) return;
    for (int y = 0; o->pixels && y < h && y < o->ph; y++) memcpy(more + (size_t)y * (size_t)w, o->pixels + (size_t)y * (size_t)o->pw, (size_t)(w < o->pw ? w : o->pw) * 4);
    free(o->pixels);
    o->pixels = more;
    o->guesses = GUESSES;
    o->guessed = 0;
    o->pw = w;
    o->ph = h;
}

/* Draws all of a window from its own memory: when it is new, has another size, or the X server lost what was in it. */
static void paint_own(struct own *o)
{
    if (!o->pixels) return;
    XImage *i = pXCreateImage(dpy, DefaultVisual(dpy, DefaultScreen(dpy)), (unsigned)DefaultDepth(dpy, DefaultScreen(dpy)), ZPixmap, 0, (char *)o->pixels, (unsigned)o->pw, (unsigned)o->ph, 32, o->pw * 4);
    if (!i) return;
    pXPutImage(dpy, o->w, o->gc, i, 0, 0, 0, 0, (unsigned)o->pw, (unsigned)o->ph);
    i->data = NULL;                                 /* the memory is ours */
    XDestroyImage(i);
}

static int meet(struct box *to, struct box a, struct box b)      /* what lies in both */
{
    *to = (struct box){a.x > b.x ? a.x : b.x, a.y > b.y ? a.y : b.y, a.xx < b.xx ? a.xx : b.xx, a.yy < b.yy ? a.yy : b.yy};
    return to->xx > to->x && to->yy > to->y;
}

/* Takes b away from the n boxes in all. Returns how many there are then. With too many pieces, some are left out: they come with the next picture that has them. */
static int without(struct box *all, int n, struct box b)
{
    int k = 0;
    struct box out[PARTS];
    for (int i = 0; i < n; i++) {
        struct box a = all[i], c;
        if (!meet(&c, a, b)) { if (k < PARTS) out[k++] = a; continue; }
        struct box four[4] = {{a.x, a.y, a.xx, c.y}, {a.x, c.yy, a.xx, a.yy}, {a.x, c.y, c.x, c.yy}, {c.xx, c.y, a.xx, c.yy}};
        for (int j = 0; j < 4; j++) if (four[j].xx > four[j].x && four[j].yy > four[j].y && k < PARTS) out[k++] = four[j];
    }
    memcpy(all, out, (size_t)k * sizeof *out);
    return k;
}

/* This part of the monitor has another picture now. Where one program covers another, the picture has nothing of the lower one, which keeps what it had there. */
static void draw_programs(int n, struct box news)
{
    const struct show *s = &shows[n];
    struct box screen = {0, 0, s->ow, s->oh};
    if (!s->out || !image_of[n]) return;
    for (int i = 0; i < own_count[n]; i++) {
        struct own *o = &own[n][i];
        struct box all[PARTS], is = {o->from.x, o->from.y, o->from.x + o->pw, o->from.y + o->ph};
        if (o->is.flags & PROGRAM_SMALL || !o->pixels || !meet(&all[0], news, is) || !meet(&all[0], all[0], screen)) continue;
        int k = 1;
        for (int j = i + 1; j < own_count[n] && k; j++) if (!(own[n][j].is.flags & PROGRAM_SMALL)) k = without(all, k, own[n][j].from);
        for (int j = 0; j < k; j++) {
            struct box b = all[j];
            unsigned w = (unsigned)(b.xx - b.x), h = (unsigned)(b.yy - b.y);
            for (int y = b.y; y < b.yy; y++) see(o->pixels + (size_t)(y - is.y) * (size_t)o->pw + (b.x - is.x), s->out + (size_t)y * (size_t)s->ow + b.x, w);
            if (shared_of[n].shmaddr) pXShmPutImage(dpy, o->w, o->gc, image_of[n], b.x, b.y, b.x - is.x, b.y - is.y, w, h, False);
            else pXPutImage(dpy, o->w, o->gc, image_of[n], b.x, b.y, b.x - is.x, b.y - is.y, w, h);
        }
        if (k) o->drawn = 1;
    }
}

/* Gives what was never seen a colour, see unseen.h. Not at once with each picture: the first one of a new window can still be that of what was there before, and then nothing might follow.
 * Returns whether it has to be called again soon. */
static int guess_programs(int n)
{
    int more = 0;
    for (int i = 0; i < own_count[n]; i++) {
        struct own *o = &own[n][i];
        if (!o->drawn || !o->guesses || !o->pixels) continue;
        if (ms() - o->guessed < GUESS_EVERY) { more = 1; continue; }
        o->guessed = ms();
        o->guesses--;
        o->drawn = 0;
        if (fill_unseen(o->pixels, (size_t)o->pw * (size_t)o->ph)) paint_own(o);
        else o->guesses = 0;                        /* all of it is real */
    }
    return more;
}

/* Puts ours into the order of the other computer. The desktop's own windows may stay between them, so a window only goes down when it stands above one that it belongs under. */
static void order(int n, uint32_t focus, int called)
{
    int top = -1, fresh = 0;
    for (int i = 0; i < own_count[n]; i++) if (!(own[n][i].is.flags & PROGRAM_SMALL)) { top = i; fresh = own[n][i].is_new; }
    if (top < 0) return;
    if (fresh || ((called || focus != focus_had[n]) && focus)) to_front(&own[n][top]);      /* a new one, or one that was chosen on the other computer */
    unsigned long *all, k = numbers(DefaultRootWindow(dpy), "_NET_CLIENT_LIST_STACKING", &all);      /* the lowest one first */
    for (int i = top - 1, above = top; i >= 0; i--) {
        struct own *o = &own[n][i], *over = &own[n][above];
        if (o->is.flags & PROGRAM_SMALL || !(o->is.flags & PROGRAM_USUAL)) continue;
        if (over->is.flags & PROGRAM_USUAL) {
            unsigned long low = k, high = k;
            for (unsigned long j = 0; j < k; j++) { if (all[j] == o->w) low = j; if (all[j] == over->w) high = j; }
            if (above == top && fresh) high = k;    /* it went up just now, or isn't in the list yet */
            if (low < k && high < k && low > high) ask(o->w, "_NET_RESTACK_WINDOW", 2, (long)over->w, Below, 0, 0);
        }
        above = i;
    }
    if (all) pXFree(all);
}

static void place_own(int n, struct own *o)
{
    o->mine = ms();
    o->moved = 0;
    pXMoveResizeWindow(dpy, o->w, at[n].x + o->at.x, at[n].y + o->at.y, (unsigned)(o->at.xx - o->at.x), (unsigned)(o->at.yy - o->at.y));
}

/* Has the desktop move a window with the mouse button that is down already, as programs do that draw their own title bar. */
static void begin_move(int n, Window w)
{
    show_input(n, IN_BUTTON, 1, 0, 0);
    pXUngrabPointer(dpy, CurrentTime);
    ask(w, "_NET_WM_MOVERESIZE", press_x, press_y, 8 /* move */, Button1, 1);
    pressed = 0;
}

/* Tells the other computer where the desktop has put windows, once they stand still. Returns whether one still moves, so that somebody looks again soon. */
static int settle_programs(int n)
{
    int more = 0;
    for (int i = 0; i < own_count[n]; i++) {
        struct own *o = &own[n][i];
        if (!o->moved) continue;
        if (ms() - o->moved < RESTS) { more = 1; continue; }
        struct area a = {o->at.x - o->cut_x, o->at.y - o->cut_y, o->at.xx - o->at.x, o->at.yy - o->at.y};
        /* What lies beyond the monitor's edge can't be seen here, but still belongs to the window. Another size, as after tiling, is meant for all of it */
        int same = a.w == o->from.xx - o->from.x && a.h == o->from.yy - o->from.y;
        if (!same) { a.x += o->cut_x; a.y += o->cut_y; o->cut_x = o->cut_y = 0; }
        show_asked(n, o->is.id, same ? ASKED_MOVE : ASKED_PLACE, &a);
        o->asked = ms();
        o->moved = 0;
        if (o->large) {
            /* The desktop doesn't let a maximized or tiled window be moved from here, and the other computer could never move it again. So it becomes a usual one, at the same place */
            o->large = 0;
            ask(o->w, "_NET_WM_STATE", 0, (long)atom("_NET_WM_STATE_MAXIMIZED_VERT"), (long)atom("_NET_WM_STATE_MAXIMIZED_HORZ"), 2, 0);
            place_own(n, o);
        }
    }
    return more;
}

/* Makes the windows on this monitor fit what PROGRAMS said. */
static void follow_programs(int n)
{
    static struct program now[PROGRAMS];
    static struct own next[PROGRAMS];
    struct show *s = &shows[n];
    int k = 0;
    uint32_t focus = 0;
    show_lock();
    uint32_t number = s->program_count, called = s->program_front;
    int all = s->programs, left = s->left, top = s->top, vw = s->vw, vh = s->vh, w = (int)s->w, h = (int)s->h;
    memcpy(now, s->program, sizeof now);
    show_unlock();
    if (windowed[n] && number == count_had[n]) {
        /* While somebody here has moved a window or brought it in front, the other computer isn't listened to. If it had other ideas, such as a smallest size, they count now */
        int waits = raised[n] && !soon(raised[n]);
        for (int i = 0; i < own_count[n]; i++) waits |= own[n][i].asked && !soon(own[n][i].asked) && !own[n][i].moved;
        if (!waits) return;
    }
    if (vw < 1 || vh < 1 || !w || !h) return;
    memset(next, 0, sizeof next);
    for (int i = 0; i < all; i++) {
        struct program *p = &now[i];
        struct own o = {0};
        for (int j = 0; j < own_count[n]; j++) if (own[n][j].w && own[n][j].is.id == p->id) { o = own[n][j]; own[n][j] = (struct own){0}; break; }
        struct box full = {left + (int)((long long)p->x * vw / w), top + (int)((long long)p->y * vh / h), left + (int)((long long)(p->x + p->w) * vw / w), top + (int)((long long)(p->y + p->h) * vh / h)};
        struct box screen = {left, top, left + vw, top + vh}, r;
        int small = !!(p->flags & PROGRAM_SMALL);
        if (!meet(&r, full, screen)) {
            if (!small) { drop_own(n, &o); continue; }
            r = (struct box){left, top, left + 1, top + 1};         /* it only has to be in the panel */
        }
        int waits = soon(o.asked) || o.moved, drags = p->flags & PROGRAM_DRAG && !(o.is.flags & PROGRAM_DRAG), titled = strcmp(o.is.title, p->title), rounded = (o.is.flags ^ p->flags) & PROGRAM_ROUND;
        o.is_new = !o.w;
        o.is = *p;
        if (o.is_new || !waits) {
            struct box old = o.at;
            int resized = o.is_new || r.xx - r.x != o.pw || r.yy - r.y != o.ph;
            o.asked = 0;
            if (!small) {
                o.at = o.from = r;
                o.cut_x = r.x - full.x;
                o.cut_y = r.y - full.y;
                fit_own(&o, r.xx - r.x, r.yy - r.y);
            } else if (o.is_new) o.at = o.from = r;
            if (o.is_new) { make_own(n, &o); name_own(&o); dress(&o); }
            /* A film over all of the monitor covers the panel as well, which only a window in full screen may. But the desktop keeps such a one above all others, so it is one only while nothing else is
             * in front of it, such as a dialog. Menus are above it anyway */
            int fills = p->flags & PROGRAM_USUAL && !small && r.x <= 0 && r.y <= 0 && r.xx >= at[n].w && r.yy >= at[n].h;
            for (int j = i + 1; j < all && fills; j++) fills = !(now[j].flags & PROGRAM_USUAL) || now[j].flags & PROGRAM_SMALL;
            if (fills != o.full && !small) {
                Atom state = atom("_NET_WM_STATE_FULLSCREEN");
                o.full = fills;
                o.mine = ms();
                if (o.is_new) pXChangeProperty(dpy, o.w, atom("_NET_WM_STATE"), XA_ATOM, 32, PropModeReplace, (unsigned char *)&state, 1);
                else ask(o.w, "_NET_WM_STATE", fills, (long)state, 0, 2, 0);
            }
            if (!small && !o.is_new && (old.x != r.x || old.y != r.y || old.xx != r.xx || old.yy != r.yy)) place_own(n, &o);
            if (!small && (resized || rounded)) shape_own(&o);
            if (small != o.small && !o.is_new) {
                o.small = small;
                o.mine = ms();
                if (small) pXIconifyWindow(dpy, o.w, DefaultScreen(dpy));
                else pXMapWindow(dpy, o.w);
            }
        } else {
            o.from = small ? o.from : r;            /* the picture has it there already */
            if (!small) fit_own(&o, r.xx - r.x, r.yy - r.y);
        }
        if (titled && !o.is_new) name_own(&o);
        if (p->flags & PROGRAM_FOCUS) focus = p->id;
        next[k] = o;
        /* The program's own title bar was pressed with this VM's mouse, and the other computer says that a move begins. From here on it is the desktop's move, with its tiling at the edges. The other
         * computer hears that the button is up, and afterwards where the window has come to */
        if (drags && o.w && o.w == pressed) begin_move(n, o.w);
        k++;
    }
    for (int j = 0; j < own_count[n]; j++) if (own[n][j].w) drop_own(n, &own[n][j]);      /* closed, or on another monitor now */
    memcpy(own[n], next, sizeof next);
    own_count[n] = k;
    windowed[n] = 1;
    draw_programs(n, (struct box){0, 0, at[n].w, at[n].h});         /* before a new one is seen */
    for (int i = 0; i < k; i++) {
        struct own *o = &own[n][i];
        if (!o->is_new) continue;
        o->mine = ms();
        o->small = !!(o->is.flags & PROGRAM_SMALL);
        if (o->small) {
            XWMHints as = {.flags = StateHint | InputHint, .input = True, .initial_state = IconicState};
            pXSetWMHints(dpy, o->w, &as);
        }
        pXMapWindow(dpy, o->w);
        paint_own(o);
    }
    if (!soon(raised[n])) {                         /* else it is looked at once more when that is over */
        order(n, focus, called != front_had[n]);
        raised[n] = 0;
        focus_had[n] = focus;
        front_had[n] = called;
    }
    for (int i = 0; i < k; i++) own[n][i].is_new = 0;
    count_had[n] = number;
}

/* Whether the pointer is moved by this VM's own mouse. The other computer's is played here while it is on this monitor, and what comes of that must not go back to it. */
static int by_hand(void) { return ms() - __atomic_load_n(&played_at, __ATOMIC_RELAXED) > PLAYED; }

/* Returns 0 when the event belongs to none of these windows. */
static int program_event(XEvent *e)
{
    int n = 0;
    struct own *o = find(e->xany.window, &n);
    if (!o) return 0;
    switch (e->type) {
    case MotionNotify:
        if (!by_hand()) break;
        press_x = e->xmotion.x_root;
        press_y = e->xmotion.y_root;
        if (show_mouse(n, e->xmotion.x + o->from.x, e->xmotion.y + o->from.y, 0) && shows[n].both && !shows[n].inside) set_inside(n, 1);
        break;
    case EnterNotify: case LeaveNotify:
        if (by_hand() && e->xcrossing.mode == NotifyNormal && (e->type == LeaveNotify || !shows[n].both)) set_inside(n, e->type == EnterNotify);
        break;
    case ButtonPress: case ButtonRelease:
        if (!by_hand()) break;
        press_x = e->xbutton.x_root;
        press_y = e->xbutton.y_root;
        if (e->type == ButtonPress) under = o->w;
        if (e->xbutton.button == 1) pressed = e->type == ButtonPress ? o->w : 0;
        send_button(n, &e->xbutton, o->from.x, o->from.y);
        break;
    case FocusIn:                                   /* somebody clicked on it, or chose it with Alt+Tab or in a panel */
        if (e->xfocus.mode == NotifyGrab || e->xfocus.mode == NotifyUngrab || soon(o->mine)) break;
        raised[n] = ms();
        show_asked(n, o->is.id, ASKED_FRONT, NULL);
        break;
    case FocusOut:
        if (e->xfocus.mode != NotifyGrab && e->xfocus.mode != NotifyUngrab) release_keys(n);
        break;
    case KeyPress: case KeyRelease: press_key(n, &e->xkey); break;
    case Expose: if (!e->xexpose.count) paint_own(o); break;
    case ClientMessage:
        if ((Atom)e->xclient.data.l[0] == atom("WM_DELETE_WINDOW")) show_asked(n, o->is.id, ASKED_CLOSE, NULL);        /* the program decides, perhaps after a question */
        break;
    case ConfigureNotify: {
        int x = 0, y = 0;
        Window child;
        /* The desktop can have put a frame around it, and then the event counts from there */
        if (!(o->is.flags & PROGRAM_USUAL) || !pXTranslateCoordinates(dpy, o->w, DefaultRootWindow(dpy), 0, 0, &x, &y, &child)) break;
        struct box now = {x - at[n].x, y - at[n].y, x - at[n].x + e->xconfigure.width, y - at[n].y + e->xconfigure.height};
        if (soon(o->mine) || o->small || !memcmp(&now, &o->at, sizeof now)) break;
        o->at = now;
        o->moved = ms();
        break;
    }
    case PropertyNotify: {
        if (!(o->is.flags & PROGRAM_USUAL)) break;
        /* A new window that didn't get the keys is said to want attention, and GNOME tells the person that the program "is ready". Nobody needs that */
        if (e->xproperty.atom == atom("_NET_WM_STATE") && has_state(o->w, "_NET_WM_STATE_DEMANDS_ATTENTION")) ask(o->w, "_NET_WM_STATE", 0, (long)atom("_NET_WM_STATE_DEMANDS_ATTENTION"), 0, 2, 0);
        if (e->xproperty.atom == atom("_NET_WM_STATE")) o->large = has_state(o->w, "_NET_WM_STATE_MAXIMIZED_VERT") || has_state(o->w, "_NET_WM_STATE_MAXIMIZED_HORZ");
        if (e->xproperty.atom != atom("WM_STATE")) break;
        unsigned long *state, many = numbers(o->w, "WM_STATE", &state);
        int small = many && state[0] == IconicState;
        if (state) pXFree(state);
        if (!many || small == o->small || soon(o->mine)) break;
        o->small = small;
        o->is.flags = small ? o->is.flags | PROGRAM_SMALL : o->is.flags & ~(uint32_t)PROGRAM_SMALL;
        o->asked = ms();
        show_asked(n, o->is.id, small ? ASKED_SMALL : ASKED_BACK, NULL);
        break;
    }
    }
    return 1;
}
