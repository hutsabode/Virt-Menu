/* Shows this computer's own screen over RDP, for one viewer. The program virtmenu-rdp.
 *
 * It stands between two ends and knows neither of them well:
 * - The screen comes from the VNC service of this computer (reach_serve.py), through the socket file that only root and the accounts of Virt Menu may open. So whatever that
 *   service shows, such as the lock screen and the sign-in, is there over RDP as well, and nobody's session is touched.
 * - The viewer is on standard input and output, which SSH carries. So nothing listens on the network, and SSH has done the login already.
 *
 * Why RDP at all, when the picture comes over VNC: here, VNC only crosses the memory of one computer. Over a long way it is slow, because it sends one picture for each question of
 * the viewer, without loss. RDP sends several pictures ahead, and packs them with loss, so that even photos become small.
 *
 * The protocol itself is FreeRDP's "shadow" server, linked into this program, because its library differs from one version of a system to the next.
 *
 * Usage: virtmenu-rdp [SOCKET]. When it can't show anything, its last words on standard error say why. */
#include <errno.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/rsa.h>
#include <openssl/x509.h>

#include <freerdp/freerdp.h>
#include <freerdp/input.h>
#include <freerdp/server/shadow.h>
#include <freerdp/settings.h>
#include <winpr/wlog.h>

#include "pace.h"

#define DOOR "/run/virtmenu-reach/vnc"
enum { RAW = 0, NEW_SIZE = -223, KEY_NUMBERS = -258, POINTER = -314 };   /* VNC's numbers for what a part of an answer holds */
enum { RATE = 30 };                             /* pictures per second at most. A desktop needs no more, and each one costs the other computer time */

/* What FreeRDP calls a subsystem: where the picture comes from and where the keys go. It has to begin with FreeRDP's own part. */
typedef struct {
    rdpShadowSubsystem common;
    pthread_t reader;
    int running;
    pthread_mutex_t sending;                    /* keys, mouse and wishes come from several threads */
    int numbers;                                /* whether the VNC service takes keys by their number */
    unsigned buttons;
    uint16_t x, y;
    int pause;                                  /* half of the Pause key has come, see on_key() */
    /* The last shape of the pointer. A viewer that is only just coming in has missed it. */
    pthread_mutex_t shape_lock;
    uint8_t *shape;
    unsigned hot_x, hot_y, shape_w, shape_h;
    volatile int shape_again;
} Screen;

static int vnc = -1;                            /* the connection to this computer's own VNC service */
static unsigned width, height;
static char folder[] = "/tmp/virtmenu-rdp.XXXXXX";
static rdpShadowServer *server;

/* -- small things ------------------------------------------------------------------------------------------------------------------------------------------ */

/* The end, with a reason for the person at the other computer. */
static void __attribute__((format(printf, 1, 2), noreturn)) give_up(const char *text, ...) {
    va_list a;
    va_start(a, text);
    vfprintf(stderr, text, a);
    va_end(a);
    fputc('\n', stderr);
    exit(1);
}

/* Exactly n bytes. Returns 0 when the other side has gone. */
static int get(int fd, void *to, size_t n) {
    for (uint8_t *p = to; n;) {
        ssize_t got = read(fd, p, n);
        if (got < 0 && errno == EINTR)
            continue;
        if (got <= 0)
            return 0;
        p += got, n -= (size_t)got;
    }
    return 1;
}

/* All of it. SSH switches its pipes to "do not wait", also for whoever shares them, so a full one is waited for here. */
static int put(int fd, const void *from, size_t n) {
    for (const uint8_t *p = from; n;) {
        ssize_t gone = write(fd, p, n);
        if (gone < 0 && errno == EAGAIN) {
            poll(&(struct pollfd){.fd = fd, .events = POLLOUT}, 1, -1);
            continue;
        }
        if (gone < 0 && errno == EINTR)
            continue;
        if (gone <= 0)
            return 0;
        p += gone, n -= (size_t)gone;
    }
    return 1;
}

static uint16_t be16(const uint8_t *p) { return (uint16_t)(p[0] << 8 | p[1]); }
static uint32_t be32(const uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static void to16(uint8_t *p, unsigned v) { p[0] = (uint8_t)(v >> 8), p[1] = (uint8_t)v; }
static void to32(uint8_t *p, uint32_t v) { to16(p, v >> 16), to16(p + 2, v & 0xffff); }

/* A message to the VNC service, in one piece. */
static int tell(Screen *s, const void *what, size_t n) {
    pthread_mutex_lock(&s->sending);
    int good = put(vnc, what, n);
    pthread_mutex_unlock(&s->sending);
    return good;
}

/* -- the VNC side ------------------------------------------------------------------------------------------------------------------------------------------ */

/* Connect, and learn the size. Everything that can go wrong on this computer goes wrong here, before the viewer is let in. */
static void open_vnc(const char *path) {
    struct sockaddr_un at = {.sun_family = AF_UNIX};
    uint8_t b[24];
    if (strlen(path) >= sizeof at.sun_path)
        give_up("The path is too long.");
    strcpy(at.sun_path, path);
    vnc = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (connect(vnc, (struct sockaddr *)&at, sizeof at))            /* own_screens.py knows these words from Python */
        give_up(errno == ENOENT ? "FileNotFoundError" : errno == EACCES ? "PermissionError" : errno == ECONNREFUSED ? "ConnectionRefusedError" : "%s", strerror(errno));
    if (!get(vnc, b, 12) || !put(vnc, "RFB 003.008\n", 12) || !get(vnc, b, 1))
        give_up("The service for this computer's screen does not answer.");
    if (!b[0]) {                                /* it refuses, and says why */
        char why[2001] = "";
        if (get(vnc, b, 4)) {
            uint32_t n = be32(b);
            n = n < sizeof why ? n : sizeof why - 1;
            why[get(vnc, why, n) ? n : 0] = 0;
        }
        give_up("NO-PICTURE %s", why);
    }
    uint8_t ways[255], none = 1, shared = 1;
    if (!get(vnc, ways, b[0]) || !memchr(ways, 1, b[0]) || !put(vnc, &none, 1) || !get(vnc, b, 4) || be32(b) || !put(vnc, &shared, 1) || !get(vnc, b, 24))
        give_up("The service for this computer's screen wants a login.");
    width = be16(b), height = be16(b + 2);
    for (uint32_t left = be32(b + 20); left; left--)        /* its name */
        if (!get(vnc, b, 1))
            give_up("The service for this computer's screen has ended.");
    /* 32 bits, blue first: what FreeRDP calls BGRX32. The service has that by itself, but it is no promise */
    static const uint8_t colours[20] = {0, 0, 0, 0, 32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 16, 8, 0};
    static const int32_t can[] = {RAW, NEW_SIZE, KEY_NUMBERS, POINTER};     /* no packed pictures: that would only cost time inside of one computer */
    uint8_t kinds[4 + sizeof can] = {2};
    to16(kinds + 2, sizeof can / 4);
    for (size_t i = 0; i < sizeof can / 4; i++)
        to32(kinds + 4 + 4 * i, (uint32_t)can[i]);
    if (!width || !height || !put(vnc, colours, sizeof colours) || !put(vnc, kinds, sizeof kinds))
        give_up("The service for this computer's screen has ended.");
}

/* The next picture. changes: only what is different from the last one. */
static int ask(Screen *s, int changes) {
    uint8_t m[10] = {3, (uint8_t)changes};
    to16(m + 6, width), to16(m + 8, height);
    return tell(s, m, sizeof m);
}

static void set_monitor(Screen *s) {
    MONITOR_DEF all = {.left = 0, .top = 0, .right = (INT32)width - 1, .bottom = (INT32)height - 1, .flags = 1};
    s->common.monitors[0] = s->common.virtualScreen = all;
    s->common.numMonitors = 1;
}

static void free_shape(UINT32 id, SHADOW_MSG_OUT *m) {
    (void)id;
    SHADOW_MSG_OUT_POINTER_ALPHA_UPDATE *p = (void *)m;
    free(p->xorMaskData), free(p->andMaskData), free(p);
}

/* Give the viewer the shape of the pointer, which it draws itself, so the mouse feels as quick as on its own computer. */
static void show_shape(Screen *s) {
    pthread_mutex_lock(&s->shape_lock);
    SHADOW_MSG_OUT_POINTER_ALPHA_UPDATE *m = s->shape ? calloc(1, sizeof *m) : NULL;
    if (m) {
        m->xHot = s->hot_x, m->yHot = s->hot_y, m->width = s->shape_w, m->height = s->shape_h;
        m->common.Free = free_shape;
        if (shadow_subsystem_pointer_convert_alpha_pointer_data_to_format(s->shape, PIXEL_FORMAT_RGBA32, TRUE, m->width, m->height, m) < 0)
            free(m);
        else                                    /* it frees the message itself, also when nobody wants it */
            (void)shadow_client_boardcast_msg(server, NULL, SHADOW_MSG_OUT_POINTER_ALPHA_UPDATE_ID, (SHADOW_MSG_OUT *)m, NULL);
    }
    pthread_mutex_unlock(&s->shape_lock);
}

/* One part of an answer. Returns 0 when the connection is over or makes no sense. */
static int take_part(Screen *s, rdpShadowSurface *to, int *fresh) {
    uint8_t h[12];
    if (!get(vnc, h, 12))
        return 0;
    unsigned x = be16(h), y = be16(h + 2), w = be16(h + 4), n = be16(h + 6);
    switch ((int32_t)be32(h + 8)) {
    case KEY_NUMBERS:
        s->numbers = 1;
        return 1;
    case NEW_SIZE:                              /* another resolution, or another screen became the main one */
        if (!w || !n)
            return 0;
        width = w, height = n;
        set_monitor(s);
        pace_new();
        *fresh = 1;
        return shadow_screen_resize(server->screen);
    case POINTER: {
        uint8_t kind[4];
        size_t size = (size_t)w * n * 4;
        uint8_t *px = malloc(size ? size : 1);
        if (!px || !get(vnc, kind, 4) || be32(kind) != RAW || !get(vnc, px, size)) {
            free(px);
            return 0;
        }
        pthread_mutex_lock(&s->shape_lock);
        free(s->shape);
        s->shape = size ? px : (free(px), NULL);
        s->hot_x = x, s->hot_y = y, s->shape_w = w, s->shape_h = n;
        pthread_mutex_unlock(&s->shape_lock);
        s->shape_again = 1;
        return 1;
    }
    case RAW: {
        if (x + w > width || y + n > height)
            return 0;
        int good = 1;
        EnterCriticalSection(&to->lock);
        int fits = to->data && x + w <= to->width && y + n <= to->height;
        for (unsigned r = 0; good && fits && r < n; r++)
            good = get(vnc, to->data + (size_t)(y + r) * to->scanline + x * 4, (size_t)w * 4);
        if (good && fits && w && n) {
            RECTANGLE_16 part = {(UINT16)x, (UINT16)y, (UINT16)(x + w), (UINT16)(y + n)};
            good = region16_union_rect(&to->invalidRegion, &to->invalidRegion, &part);
        }
        LeaveCriticalSection(&to->lock);
        return good && fits;
    }
    default:
        return 0;
    }
}

/* Let the viewer's thread look at the whole picture again. It sends only what is different or still coarse over there. */
static void show_all(Screen *s) {
    rdpShadowSurface *to = server->surface;
    RECTANGLE_16 all = {0, 0, (UINT16)width, (UINT16)height};
    EnterCriticalSection(&to->lock);
    BOOL good = region16_union_rect(&to->invalidRegion, &to->invalidRegion, &all);
    LeaveCriticalSection(&to->lock);
    if (good)
        shadow_subsystem_frame_update(&s->common);
    EnterCriticalSection(&to->lock);
    region16_clear(&to->invalidRegion);
    LeaveCriticalSection(&to->lock);
}

/* Read what the VNC service says, for as long as there is a viewer. */
static void *read_vnc(void *me) {
    Screen *s = me;
    struct timespec last, now;
    clock_gettime(CLOCK_MONOTONIC, &last);
    int good = ask(s, 0);
    while (good && s->running) {
        /* The shape of the pointer goes again to a viewer that has just come in */
        struct pollfd wait = {.fd = vnc, .events = POLLIN};
        int ready = poll(&wait, 1, 100);
        if (s->shape_again) {
            s->shape_again = 0;
            show_shape(s);
        }
        if (ready <= 0) {                       /* nothing has moved for a tenth of a second: now the squares that went out coarse get sharp */
            pace_calm(1);
            if (pace_unsharp())
                show_all(s);
            continue;
        }
        uint8_t h[4];
        if (!get(vnc, h, 1))
            break;
        if (h[0] == 2)                          /* a bell */
            continue;
        if (h[0] == 3) {                        /* copied text, which this service never sends */
            uint8_t more[7];
            good = get(vnc, more, 7);
            for (uint32_t left = good ? be32(more + 3) : 0; good && left; left--)
                good = get(vnc, h, 1);
            continue;
        }
        if (h[0] || !get(vnc, h + 1, 3))
            break;
        rdpShadowSurface *to = server->surface;
        int fresh = 0;
        for (unsigned parts = be16(h + 2); good && parts; parts--)
            good = take_part(s, to, &fresh);
        if (!good)
            break;
        EnterCriticalSection(&to->lock);
        int news = !region16_is_empty(&to->invalidRegion);
        LeaveCriticalSection(&to->lock);
        if (news) {
            /* A line with a few changes now and then is no film. Only what goes on and on counts as moving */
            clock_gettime(CLOCK_MONOTONIC, &now);
            pace_calm((now.tv_sec - last.tv_sec) * 1000 + (now.tv_nsec - last.tv_nsec) / 1000000 > 100);
            shadow_subsystem_frame_update(&s->common);      /* returns when the viewer's thread has taken the changes, so none gets lost */
            EnterCriticalSection(&to->lock);
            region16_clear(&to->invalidRegion);
            LeaveCriticalSection(&to->lock);
        }
        /* Not faster than RATE. What changes meanwhile comes together in the next picture */
        clock_gettime(CLOCK_MONOTONIC, &now);
        long spent = (now.tv_sec - last.tv_sec) * 1000 + (now.tv_nsec - last.tv_nsec) / 1000000;
        if (news && spent < 1000 / RATE)
            usleep((useconds_t)(1000 / RATE - spent) * 1000);
        clock_gettime(CLOCK_MONOTONIC, &last);
        good = ask(s, !fresh);
    }
    if (s->running) {                           /* the service has ended, not the viewer */
        fputs("The service for this computer's screen has ended.\n", stderr);
        SetEvent(server->StopEvent);
    }
    return NULL;
}

/* -- keys and mouse ---------------------------------------------------------------------------------------------------------------------------------------- */

static BOOL no_sync(rdpShadowSubsystem *s, rdpShadowClient *c, UINT32 flags) {
    (void)s, (void)c, (void)flags;
    return TRUE;                                /* Caps Lock and the like: the keys themselves come through, and both computers keep their own lights */
}

/* A key by its number. RDP and VNC have the same numbers, the ones of the first PC keyboard, only the mark for the later keys differs. */
static BOOL on_key(rdpShadowSubsystem *sub, rdpShadowClient *c, UINT16 flags, UINT8 code) {
    (void)c;
    Screen *s = (Screen *)sub;
    /* Pause is the one key that RDP sends as two: a mark and what would be Num Lock alone. The first half is enough, and the second would switch Num Lock */
    int second = s->pause && code == 0x45;
    s->pause = !!(flags & KBD_FLAGS_EXTENDED1);
    if (second)
        return TRUE;
    uint8_t m[12] = {255, 0};
    to16(m + 2, !(flags & KBD_FLAGS_RELEASE));
    /* the letter stays 0: the service goes by the number */
    to32(m + 8, flags & KBD_FLAGS_EXTENDED1 ? 0xc6 : (uint32_t)code | (flags & KBD_FLAGS_EXTENDED ? 0x80 : 0));
    return s->numbers ? tell(s, m, sizeof m) : TRUE;
}

/* A letter that has no key on the viewer's keyboard, as phones send them. */
static BOOL on_letter(rdpShadowSubsystem *sub, rdpShadowClient *c, UINT16 flags, UINT16 code) {
    (void)c;
    uint8_t m[8] = {4, !(flags & KBD_FLAGS_RELEASE)};
    to32(m + 4, code < 0x100 ? code : 0x01000000u | code);          /* X's names for letters */
    return tell((Screen *)sub, m, sizeof m);
}

static BOOL send_mouse(Screen *s) {
    uint8_t m[6] = {5, (uint8_t)(s->buttons & 0x7f)};       /* bit 7 of the old message would mean another message. The two thumb buttons are left out, see on_mouse_more() */
    to16(m + 2, s->x), to16(m + 4, s->y);
    return tell(s, m, sizeof m);
}

/* The wheel is a button in VNC that is pressed once for each step. */
static BOOL turn_wheel(Screen *s, unsigned bit, int steps) {
    BOOL good = TRUE;
    for (int i = 0; good && i < steps; i++) {
        s->buttons |= 1u << bit;
        good = send_mouse(s);
        s->buttons &= ~(1u << bit);
        good = good && send_mouse(s);
    }
    return good;
}

static BOOL on_mouse(rdpShadowSubsystem *sub, rdpShadowClient *c, UINT16 flags, UINT16 x, UINT16 y) {
    (void)c;
    Screen *s = (Screen *)sub;
    if (flags & (PTR_FLAGS_WHEEL | PTR_FLAGS_HWHEEL)) {
        int back = !!(flags & PTR_FLAGS_WHEEL_NEGATIVE), turn = flags & WheelRotationMask;
        turn = back ? 0x100 - (turn & 0xff) : turn & 0xff;          /* a step is 120. Fine wheels send less, and that is still one step */
        int steps = turn > 120 ? turn / 120 : 1;
        return turn_wheel(s, flags & PTR_FLAGS_WHEEL ? (back ? 4 : 3) : (back ? 5 : 6), steps);
    }
    s->x = x, s->y = y;
    unsigned which = (flags & PTR_FLAGS_BUTTON1 ? 1u : 0) | (flags & PTR_FLAGS_BUTTON2 ? 4u : 0) | (flags & PTR_FLAGS_BUTTON3 ? 2u : 0);
    s->buttons = flags & PTR_FLAGS_DOWN ? s->buttons | which : s->buttons & ~which;
    return send_mouse(s);
}

/* The two buttons at the thumb. VNC's plain message has no room for the second one, so neither is passed on, but the movement is. */
static BOOL on_mouse_more(rdpShadowSubsystem *sub, rdpShadowClient *c, UINT16 flags, UINT16 x, UINT16 y) {
    (void)c, (void)flags;
    Screen *s = (Screen *)sub;
    s->x = x, s->y = y;
    return send_mouse(s);
}

/* -- what FreeRDP asks for ----------------------------------------------------------------------------------------------------------------------------------- */

static BOOL viewer_ready(rdpShadowSubsystem *sub, rdpShadowClient *c) {
    (void)c;
    ((Screen *)sub)->shape_again = 1;
    return TRUE;
}

static rdpShadowSubsystem *screen_new(void) {
    Screen *s = calloc(1, sizeof *s);
    if (!s)
        return NULL;
    pthread_mutex_init(&s->sending, NULL);
    pthread_mutex_init(&s->shape_lock, NULL);
    s->common.SynchronizeEvent = no_sync;
    s->common.KeyboardEvent = on_key;
    s->common.UnicodeKeyboardEvent = on_letter;
    s->common.MouseEvent = on_mouse;
    s->common.ExtendedMouseEvent = on_mouse_more;
    s->common.ClientCapabilities = viewer_ready;
    return &s->common;
}

static void screen_free(rdpShadowSubsystem *s) {
    if (s)
        free(((Screen *)s)->shape), free(s);
}

static int screen_init(rdpShadowSubsystem *s) {
    set_monitor((Screen *)s);
    s->captureFrameRate = RATE;
    return 1;
}

static int screen_uninit(rdpShadowSubsystem *s) {
    (void)s;
    return 1;
}

static int screen_start(rdpShadowSubsystem *sub) {
    Screen *s = (Screen *)sub;
    s->running = 1;
    return pthread_create(&s->reader, NULL, read_vnc, s) ? -1 : 1;
}

static int screen_stop(rdpShadowSubsystem *sub) {
    Screen *s = (Screen *)sub;
    if (s->running) {
        s->running = 0;
        shutdown(vnc, SHUT_RDWR);               /* the reader may wait for the service */
        if (!pthread_equal(s->reader, pthread_self()))
            pthread_join(s->reader, NULL);
    }
    return 1;
}

static UINT32 screen_monitors(MONITOR_DEF *monitors, UINT32 most) {
    if (most)
        monitors[0] = (MONITOR_DEF){.right = (INT32)width - 1, .bottom = (INT32)height - 1, .flags = 1};
    return most ? 1 : 0;
}

static int entry(RDP_SHADOW_ENTRY_POINTS *e) {
    e->New = screen_new, e->Free = screen_free, e->Init = screen_init, e->Uninit = screen_uninit;
    e->Start = screen_start, e->Stop = screen_stop, e->EnumMonitors = screen_monitors;
    return 1;
}

/* -- the viewer's side --------------------------------------------------------------------------------------------------------------------------------------- */

/* RDP wants a certificate. This one is made for one connection and thrown away: SSH has proved already which computer this is, and it encrypts everything. */
static int make_certificate(void) {
    char at[300];
    snprintf(at, sizeof at, "%s/shadow", folder);
    if (mkdir(at, 0700))
        return 0;
    EVP_PKEY *key = EVP_RSA_gen(2048);
    X509 *c = X509_new();
    int good = key && c;
    if (good) {
        X509_set_version(c, 2);
        ASN1_INTEGER_set(X509_get_serialNumber(c), 1);
        X509_gmtime_adj(X509_getm_notBefore(c), -86400);    /* the clocks of two computers differ */
        X509_gmtime_adj(X509_getm_notAfter(c), 30 * 86400);
        X509_set_pubkey(c, key);
        X509_NAME *n = X509_get_subject_name(c);
        X509_NAME_add_entry_by_txt(n, "CN", MBSTRING_ASC, (const unsigned char *)"virtmenu", -1, -1, 0);
        X509_set_issuer_name(c, n);
        good = X509_sign(c, key, EVP_sha256()) > 0;
    }
    snprintf(at, sizeof at, "%s/shadow/shadow.crt", folder);
    FILE *f = good ? fopen(at, "w") : NULL;
    good = f && PEM_write_X509(f, c);
    good = f && !fclose(f) && good;
    snprintf(at, sizeof at, "%s/shadow/shadow.key", folder);
    f = good ? fopen(at, "w") : NULL;
    good = f && PEM_write_PrivateKey(f, key, NULL, NULL, 0, NULL, NULL);
    good = f && !fclose(f) && good;
    X509_free(c), EVP_PKEY_free(key);
    return good;
}

static void clean_up(void) {
    static const char *const names[] = {"/shadow/shadow.crt", "/shadow/shadow.key", "/shadow", "/rdp", ""};
    char at[300];
    for (size_t i = 0; i < sizeof names / sizeof *names; i++) {
        snprintf(at, sizeof at, "%s%s", folder, names[i]);
        remove(at);
    }
}

typedef struct { int from, to; } Way;

/* Pass everything on in one direction. When one end has gone, the whole program is over. */
static void *pump(void *w) {
    Way *way = w;
    static __thread uint8_t b[1 << 16];
    for (;;) {
        ssize_t n = read(way->from, b, sizeof b);
        if (n < 0 && errno == EAGAIN) {
            poll(&(struct pollfd){.fd = way->from, .events = POLLIN}, 1, -1);
            continue;
        }
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0 || !put(way->to, b, (size_t)n))
            break;
    }
    SetEvent(server->StopEvent);
    return NULL;
}

static int settings(rdpSettings *s) {
    /* TLS alone: the login was SSH's. "Progressive" packs with loss, and only the squares that have changed */
    static const struct { FreeRDP_Settings_Keys_Bool key; BOOL on; } want[] = {
        {FreeRDP_NlaSecurity, FALSE}, {FreeRDP_ExtSecurity, FALSE}, {FreeRDP_TlsSecurity, TRUE}, {FreeRDP_RdpSecurity, FALSE}, {FreeRDP_NSCodec, TRUE}, {FreeRDP_RemoteFxCodec, TRUE},
        {FreeRDP_RemoteFxImageCodec, TRUE}, {FreeRDP_SupportGraphicsPipeline, TRUE}, {FreeRDP_GfxH264, FALSE}, {FreeRDP_GfxAVC444, FALSE}, {FreeRDP_GfxAVC444v2, FALSE},
        {FreeRDP_GfxProgressive, TRUE}, {FreeRDP_GfxProgressiveV2, TRUE}, {FreeRDP_MouseUseRelativeMove, FALSE}, {FreeRDP_HasRelativeMouseEvent, FALSE}};
    for (size_t i = 0; i < sizeof want / sizeof *want; i++)
        if (!freerdp_settings_set_bool(s, want[i].key, want[i].on))
            return 0;
    return freerdp_settings_set_uint32(s, FreeRDP_ColorDepth, 32) && freerdp_settings_set_uint32(s, FreeRDP_RemoteFxRlgrMode, RLGR3);
}

int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "--version")) {
        printf("virtmenu-rdp, with FreeRDP %s\n", freerdp_get_version_string());
        return 0;
    }
    signal(SIGPIPE, SIG_IGN);
    umask(077);
    /* Standard output belongs to the viewer. Whatever else is printed there by mistake must not get into it, so it moves, and the usual number goes to standard error */
    int in = dup(0), out = dup(1);
    dup2(2, 1);
    WLog_SetLogLevel(WLog_GetRoot(), getenv("VIRTMENU_RDP_DEBUG") ? WLOG_DEBUG : WLOG_OFF);
    open_vnc(argc > 1 ? argv[1] : DOOR);
    if (!mkdtemp(folder))
        give_up("No folder could be made in /tmp: %s", strerror(errno));
    atexit(clean_up);
    if (!make_certificate())
        give_up("No certificate could be made.");
    shadow_subsystem_set_entry(entry);
    server = shadow_server_new();
    if (!server || !settings(server->settings))
        give_up("The RDP server could not be set up.");
    char at[sizeof folder + 4];
    snprintf(at, sizeof at, "%s/rdp", folder);
    server->authentication = FALSE;
    server->ShowMouseCursor = TRUE;
    server->maxClientsConnected = 1;
    server->ConfigPath = strdup(folder);
    server->ipcSocket = strdup(at);             /* in a folder of our own, so no other account gets to it */
    if (shadow_server_init(server) < 0 || shadow_server_start(server) < 0)
        give_up("The RDP server could not be started.");
    struct sockaddr_un to = {.sun_family = AF_UNIX};
    strcpy(to.sun_path, at);
    int inner = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (connect(inner, (struct sockaddr *)&to, sizeof to))
        give_up("The RDP server does not answer: %s", strerror(errno));
    static Way ways[2];
    ways[0] = (Way){in, inner}, ways[1] = (Way){inner, out};
    pthread_t t;
    if (pthread_create(&t, NULL, pump, &ways[0]) || pthread_create(&t, NULL, pump, &ways[1]))
        give_up("The RDP server could not be started.");
    WaitForSingleObject(server->StopEvent, INFINITE);
    clean_up();
    _exit(0);                                   /* the threads of both sides may be in the middle of something, and nothing is left that needs an orderly end */
}
