/* A monitor of this VM shows something else: the part that Windows and Linux share. show.h explains the whole. */
#ifdef _WIN32
#include <winsock2.h>
#include <windows.h>
typedef SOCKET sock;
#define BAD INVALID_SOCKET
#define nap(ms) Sleep(ms)
static CRITICAL_SECTION picture, line;
#define LOCK(x) EnterCriticalSection(&x)
#define UNLOCK(x) LeaveCriticalSection(&x)
#else
#include <pthread.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
typedef int sock;
#define BAD (-1)
#define closesocket close
#define nap(ms) usleep((ms) * 1000)
static pthread_mutex_t picture = PTHREAD_MUTEX_INITIALIZER, line = PTHREAD_MUTEX_INITIALIZER;
#define LOCK(x) pthread_mutex_lock(&x)
#define UNLOCK(x) pthread_mutex_unlock(&x)
#endif
#include "show.h"

struct head { uint32_t kind, a, b, size; };

struct show shows[SHOWS];
static sock host = BAD;                             /* to Virt Menu. Changed and used for sending under the lock "line" */

void show_lock(void) { LOCK(picture); }
void show_unlock(void) { UNLOCK(picture); }

long long show_clock(void)
{
#ifdef _WIN32
    LARGE_INTEGER t, f;
    QueryPerformanceCounter(&t);
    QueryPerformanceFrequency(&f);
    return t.QuadPart / f.QuadPart * 1000000 + t.QuadPart % f.QuadPart * 1000000 / f.QuadPart;
#else
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000LL + t.tv_nsec / 1000;
#endif
}

/* ---- sending ---- */

/* A message either goes out whole or ends the connection. The socket gives up after a short time, so a host that hangs can
 * never hold up the window, and with it the key that gives the monitor back. */
static void tell(uint32_t kind, uint32_t a, uint32_t b, const void *data, uint32_t size)
{
    char all[sizeof(struct head) + SHOWS * sizeof(struct place)];
    struct head h = {kind, a, b, size};
    if (size > sizeof all - sizeof h) return;
    memcpy(all, &h, sizeof h);
    if (size) memcpy(all + sizeof h, data, size);
    LOCK(line);
    for (int at = 0, n = (int)(sizeof h + size); host != BAD && at < n;) {
        int r = (int)send(host, all + at, n - at, 0);
        if (r <= 0) { shutdown(host, 2); break; }
        at += r;
    }
    UNLOCK(line);
}

void show_input(int monitor, uint32_t type, int32_t a, int32_t b, int32_t c)
{
    struct pic_input in = {type, a, b, c};
    if (((type & 0xffff) == IN_KEY || type == IN_BUTTON) && b) {
        long long now = show_clock();
        show_lock();                                /* a press that changes nothing within a second is not measured */
        if (!shows[monitor].pressed || now - shows[monitor].pressed > 1000000) { shows[monitor].pressed = now; shows[monitor].answered = 0; }
        show_unlock();
    }
    tell(SHOWN_INPUT | (uint32_t)monitor << 8, 0, 0, &in, sizeof in);
}

void show_mouse(int monitor, int x, int y)
{
    struct show *s = &shows[monitor];
    show_lock();
    int ok = s->on && s->vw > 0 && s->vh > 0;
    if (ok) {                                       /* from the monitor's pixels to those of the picture. Beside it counts as its edge */
        x = (int)((long long)(x - s->left) * s->w / s->vw);
        y = (int)((long long)(y - s->top) * s->h / s->vh);
        x = x < 0 ? 0 : x >= (int)s->w ? (int)s->w - 1 : x;
        y = y < 0 ? 0 : y >= (int)s->h ? (int)s->h - 1 : y;
    }
    show_unlock();
    if (ok) show_input(monitor, IN_MOVE_TO, x, y, 0);
}

void show_drawn(int monitor, long long began)
{
    struct show *s = &shows[monitor];
    long long now = show_clock(), since = 0;
    show_lock();
    int n = s->finished;
    s->finished = 0;
    if (s->answered) {
        since = now - s->pressed;
        s->pressed = s->answered = 0;
    }
    show_unlock();
    if (n) tell(SHOWN_NOW | (uint32_t)monitor << 8, (uint32_t)n, (uint32_t)(now - began), NULL, 0);
    if (since > 0 && since < 1000000) tell(SHOWN_CLOCK | (uint32_t)monitor << 8, (uint32_t)since, 0, NULL, 0);
}

/* The monitor is free at once, whether or not Virt Menu still answers. */
void show_leave(int monitor)
{
    show_lock();
    shows[monitor].on = 0;
    show_unlock();
    tell(SHOWN_LEFT | (uint32_t)monitor << 8, 0, 0, NULL, 0);
    show_wake();
}

/* ---- the picture ---- */

int show_fit(struct show *s, uint32_t *out, int w, int h)
{
    s->out = out;
    s->ow = w;
    s->oh = h;
    if (!out || !s->w || !s->h) return 0;
    s->vw = w;                                      /* as large as possible without a change of its shape */
    s->vh = (int)((long long)w * s->h / s->w);
    if (s->vh > h) {
        s->vh = h;
        s->vw = (int)((long long)h * s->w / s->h);
    }
    if (s->vw < 1) s->vw = 1;
    if (s->vh < 1) s->vh = 1;
    s->left = (w - s->vw) / 2;
    s->top = (h - s->vh) / 2;
    memset(out, 0, (size_t)w * h * 4);
    s->new_from = 0;
    s->new_to = s->h;
    return 1;
}

static uint32_t between(uint32_t a, uint32_t b, uint32_t part)      /* part: 0 to 256. Two color channels at a time */
{
    uint32_t rb = ((a & 0xff00ff) * (256 - part) + (b & 0xff00ff) * part) >> 8 & 0xff00ff;
    uint32_t g = ((a & 0x00ff00) * (256 - part) + (b & 0x00ff00) * part) >> 8 & 0x00ff00;
    return rb | g;
}

static void stain(struct show *s, uint32_t from, uint32_t to)       /* these rows of the picture must be drawn again */
{
    if (to > s->h) to = s->h;
    if (from >= to) return;
    if (s->new_from >= s->new_to) { s->new_from = from; s->new_to = to; return; }
    if (from < s->new_from) s->new_from = from;
    if (to > s->new_to) s->new_to = to;
}

/* The other VM's pointer is part of the drawing only while this VM's mouse is elsewhere. Otherwise this VM's own pointer
 * stands for it. That one follows the hand without any delay. */
static void draw_pointer(struct show *s)
{
    int x0 = s->px - (int)s->hot_x, y0 = s->py - (int)s->hot_y;    /* the corner of the shape. px, py is the point that clicks */
    s->drawn_h = 0;
    if (!s->visible || s->inside || !s->pw || !s->ph) return;
    for (int y = 0; y < (int)s->ph; y++)
        for (int x = 0; x < (int)s->pw; x++) {
            int tx = x0 + x, ty = y0 + y;
            if (tx < 0 || ty < 0 || tx >= (int)s->w || ty >= (int)s->h) continue;
            uint32_t c = s->shape[(uint32_t)y * s->pw + (uint32_t)x], a = c >> 24;
            uint32_t *p = &s->mixed[(size_t)ty * s->w + (uint32_t)tx];
            if (a) *p = between(*p, c, a + (a >> 7));
        }
    s->drawn_y = y0 < 0 ? 0 : y0;
    s->drawn_h = y0 + (int)s->ph - s->drawn_y;
    if (s->drawn_h < 0) s->drawn_h = 0;
}

int show_mix(struct show *s, int *from, int *to)
{
    if (!s->out || !s->front || !s->mixed || s->vw < 1) return 0;
    if (s->drawn_h) stain(s, (uint32_t)s->drawn_y, (uint32_t)(s->drawn_y + s->drawn_h));    /* where it was, and where it is now */
    int top = s->py - (int)s->hot_y, end = top + (int)s->ph;
    if (s->visible && !s->inside && end > 0) stain(s, top < 0 ? 0 : (uint32_t)top, (uint32_t)end);
    uint32_t a = s->new_from, b = s->new_to;
    if (a >= b) return 0;
    s->new_from = s->new_to = 0;
    memcpy(s->mixed + (size_t)a * s->w, s->front + (size_t)a * s->w, (size_t)(b - a) * s->w * 4);
    draw_pointer(s);
    if (s->vw == (int)s->w && s->vh == (int)s->h) {
        for (uint32_t y = a; y < b; y++)
            memcpy(s->out + (size_t)(s->top + (int)y) * s->ow + s->left, s->mixed + (size_t)y * s->w, (size_t)s->w * 4);
        *from = s->top + (int)a;
        *to = s->top + (int)b;
        return 1;
    }
    /* Another size: each pixel is mixed from the four that are nearest. Positions are in 65536ths of a pixel. */
    long long sx = ((long long)s->w << 16) / s->vw, sy = ((long long)s->h << 16) / s->vh;
    int y0 = (int)((long long)a * s->vh / s->h) - 2, y1 = (int)((long long)b * s->vh / s->h) + 2;
    if (y0 < 0) y0 = 0;
    if (y1 > s->vh) y1 = s->vh;
    for (int y = y0; y < y1; y++) {
        long long fy = y * sy + sy / 2 - 32768;
        if (fy < 0) fy = 0;
        uint32_t r = (uint32_t)(fy >> 16), next = r + 1 < s->h ? r + 1 : r, py = (uint32_t)(fy >> 8 & 255);
        const uint32_t *p = s->mixed + (size_t)r * s->w, *q = s->mixed + (size_t)next * s->w;
        uint32_t *d = s->out + (size_t)(s->top + y) * s->ow + s->left;
        for (int x = 0; x < s->vw; x++) {
            long long fx = x * sx + sx / 2 - 32768;
            if (fx < 0) fx = 0;
            uint32_t c = (uint32_t)(fx >> 16), e = c + 1 < s->w ? c + 1 : c, px = (uint32_t)(fx >> 8 & 255);
            d[x] = between(between(p[c], p[e], px), between(q[c], q[e], px), py);
        }
    }
    *from = s->top + y0;
    *to = s->top + y1;
    return 1;
}

/* ---- receiving ---- */

static int get(sock from, void *data, size_t n)
{
    char *p = data;
    while (n) {
        int r = (int)recv(from, p, n > 1 << 20 ? 1 << 20 : (int)n, 0);
        if (r <= 0) return 0;                       /* also after SHOW_SILENCE without a word */
        p += r;
        n -= (size_t)r;
    }
    return 1;
}

static int resize(struct show *s, uint32_t w, uint32_t h)
{
    if (!w || !h || w > 16384 || h > 16384) return 0;
    if (w == s->w && h == s->h && s->back) return 1;
    free(s->back);
    free(s->front);
    free(s->mixed);
    s->back = calloc((size_t)w * h, 4);
    s->front = calloc((size_t)w * h, 4);
    s->mixed = calloc((size_t)w * h, 4);
    s->w = w;
    s->h = h;
    s->from = s->to = s->new_from = s->new_to = 0;
    s->drawn_h = 0;
    if (!s->back || !s->front || !s->mixed) { s->w = s->h = 0; return 0; }
    show_fit(s, s->out, s->ow, s->oh);
    return 1;
}

/* Undoes LZ4 (its block format): a row of pieces, each some bytes as they are and then a copy of earlier ones. The data comes from outside, so every length
 * is checked against what is left on both sides. Returns 1 only when it fills "out" exactly. */
static int unpack(const uint8_t *in, size_t in_size, uint8_t *out, size_t size)
{
    size_t i = 0, o = 0;
    while (i < in_size) {
        uint8_t token = in[i++], more;
        size_t n = token >> 4;                      /* bytes as they are. 15 means that more of the number follows */
        if (n == 15) do { if (i >= in_size) return 0; n += more = in[i++]; } while (more == 255);
        if (n > in_size - i || n > size - o) return 0;
        memcpy(out + o, in + i, n);
        i += n;
        o += n;
        if (i == in_size) break;                    /* the last piece has no copy */
        if (in_size - i < 2) return 0;
        size_t back = in[i] | (size_t)in[i + 1] << 8;
        i += 2;
        n = token & 15;
        if (n == 15) do { if (i >= in_size) return 0; n += more = in[i++]; } while (more == 255);
        n += 4;
        if (!back || back > o || n > size - o) return 0;
        /* The copy may overlap what it makes: that is how a plain area becomes short. What is there already repeats, so each round can copy twice as much. */
        for (size_t done = 0; done < n;) {
            size_t part = back + done < n - done ? back + done : n - done;
            memcpy(out + o + done, out + o - back, part);
            done += part;
        }
        o += n;
    }
    return o == size;
}

static void changed(struct show *s, uint32_t from, uint32_t rows)       /* these rows of back are new */
{
    if (s->from >= s->to) { s->from = from; s->to = from + rows; }
    if (from < s->from) s->from = from;
    if (from + rows > s->to) s->to = from + rows;
}

/* One message. Returns 0 when it makes no sense, which ends the connection. Only this thread writes to back, w and h, so rows can be
 * received without the lock, and drawing goes on meanwhile. */
static int take(sock from, const struct head *h)
{
    uint32_t kind = h->kind & 255, which = h->kind >> 8;
    if (which >= SHOWS) return 0;
    struct show *s = &shows[which];
    int ok = 1;
    if (kind == SHOW_BEAT) return h->size == 0;
    if (kind == SHOW_ICON && h->size < SHOW_ADDRESS) {
        char address[SHOW_ADDRESS] = "";
        if (h->size && !get(from, address, h->size)) return 0;
        /* It goes into a command, so it may only be what Virt Menu's own addresses look like: a page on the private network */
        if (h->size && (strncmp(address, "http://10.213.", 14) || strspn(address, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:/.#-_") != h->size)) return 0;
        tell(SHOWN_ICON, (uint32_t)show_icon(address, h->a == 1), 0, NULL, 0);
        return 1;
    }
    if (kind == SHOW_TAKE && !h->size) {
        show_lock();
        ok = resize(s, h->a, h->b);
        s->on = ok;
        show_unlock();
    } else if (kind == SHOW_GIVE && !h->size) {
        show_lock();
        s->on = 0;
        show_unlock();
    } else if (kind == SHOW_ROWS) {
        if (!s->back || h->a >= s->h || !h->b || h->b > s->h - h->a || h->size != (uint64_t)h->b * s->w * 4) return 0;
        if (!get(from, s->back + (size_t)h->a * s->w, h->size)) return 0;
        changed(s, h->a, h->b);
        return 1;
    } else if (kind == SHOW_PACKED) {
        static uint8_t *packed;                     /* only this thread uses it. It stays as large as the largest message */
        static size_t room;
        if (!s->back || h->a >= s->h || !h->b || h->b > s->h - h->a || h->size >= (uint64_t)h->b * s->w * 4) return 0;
        if (h->size > room) {
            free(packed);
            packed = malloc(h->size);
            room = packed ? h->size : 0;
            if (!packed) return 0;
        }
        if (!get(from, packed, h->size) || !unpack(packed, h->size, (uint8_t *)(s->back + (size_t)h->a * s->w), (size_t)h->b * s->w * 4)) return 0;
        changed(s, h->a, h->b);
        return 1;
    } else if (kind == SHOW_NOW && !h->size) {
        if (!s->back) return 0;
        show_lock();
        if (s->from < s->to) {
            memcpy(s->front + (size_t)s->from * s->w, s->back + (size_t)s->from * s->w, (size_t)(s->to - s->from) * s->w * 4);
            stain(s, s->from, s->to);
            if (s->pressed) s->answered = 1;
        }
        s->from = s->to = 0;
        s->finished++;
        show_unlock();
    } else if (kind == SHOW_POINTER && h->size >= 32 && h->size <= 32 + sizeof s->shape) {
        static uint32_t in[8 + PIC_CURSOR_MAX * PIC_CURSOR_MAX];        /* laid out like picture.h's: number, visible, x, y, hot x, hot y, w, h */
        if (!get(from, in, h->size)) return 0;
        if (in[6] > PIC_CURSOR_MAX || in[7] > PIC_CURSOR_MAX) return 0;
        show_lock();
        s->visible = in[1] != 0;
        s->px = (int32_t)in[2];
        s->py = (int32_t)in[3];
        if (h->size == 32 + in[6] * in[7] * 4 && h->size > 32) {
            s->hot_x = in[4];
            s->hot_y = in[5];
            s->pw = in[6];
            s->ph = in[7];
            memcpy(s->shape, in + 8, h->size - 32);
            s->shape_count++;
        }
        show_unlock();
    } else
        return 0;
    show_wake();
    return ok;
}

/* Virt Menu is there or not, and it comes and goes. Whenever the connection ends, for whatever reason, all monitors are given back. */
static void connection(void)
{
    struct place now[SHOWS], told[SHOWS];
    for (;; nap(1000)) {
        uint32_t me = my_address();
        sock s = me ? (sock)dial(me, WINDOW_OF(me), SHOW_PORT) : BAD;
        if (s == BAD) continue;
#ifdef _WIN32
        DWORD hear = SHOW_SILENCE, speak = 300;
#else
        struct timeval hear = {SHOW_SILENCE / 1000, SHOW_SILENCE % 1000 * 1000}, speak = {0, 300000};
#endif
        setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (void *)&hear, sizeof hear);
        setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, (void *)&speak, sizeof speak);
        int ok = send(s, SHOW_HELLO, 8, 0) == 8, count = -1;
        LOCK(line);
        host = s;
        UNLOCK(line);
        note("Lending monitors: Virt Menu is there.");
        for (struct head h; ok;) {
            /* A beat comes several times a second. That is often enough to notice a monitor that was plugged in or moved. */
            memset(now, 0, sizeof now);
            int n = show_places(now, SHOWS);
            if (n != count || memcmp(now, told, sizeof now)) {
                tell(SHOWN_MONITORS, (uint32_t)n, SHOW_CAN_ICON | SHOW_CAN_UNPACK | (show_hides() ? SHOW_CAN_HIDE : 0), now, (uint32_t)n * sizeof *now);
                memcpy(told, now, sizeof told);
                count = n;
            }
            do ok = get(s, &h, sizeof h) && take(s, &h);
            while (ok && (h.kind & 255) != SHOW_BEAT);
        }
        LOCK(line);
        host = BAD;
        UNLOCK(line);
        closesocket(s);
        show_lock();
        for (int i = 0; i < SHOWS; i++) shows[i].on = shows[i].finished = 0;
        show_unlock();
        show_wake();
        note("Lending monitors: Virt Menu has gone, and every monitor is this VM's own again.");
    }
}

#ifdef _WIN32
static DWORD WINAPI connector(void *none) { (void)none; connection(); return 0; }
void show_start(void)
{
    InitializeCriticalSection(&picture);
    InitializeCriticalSection(&line);
    link_possible();                                /* wakes Windows' network functions */
    CloseHandle(CreateThread(NULL, 0, connector, NULL, 0, NULL));
}
#else
static void *connector(void *none) { (void)none; connection(); return NULL; }
void show_start(void)
{
    pthread_t t;
    signal(SIGPIPE, SIG_IGN);
    if (pthread_create(&t, NULL, connector, NULL)) exit(1);
}
#endif
