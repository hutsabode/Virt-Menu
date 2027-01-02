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
#include <emmintrin.h>
#include "show.h"
#include "drives.h"
#include "far.h"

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

void show_drives(uint32_t state, uint32_t what) { tell(SHOWN_DRIVES, state, what, NULL, 0); }

void show_covers(int monitor, int behind, const struct area *all, int n)
{
    struct area out[PARTS];
    const struct show *s = &shows[monitor];
    int k = 0;
    show_lock();
    for (int i = 0; i < n && k < PARTS && s->vw > 0 && s->vh > 0; i++) {       /* from the monitor to the picture, whole pixels outwards */
        long long x = (long long)(all[i].x - s->left) * s->w / s->vw, y = (long long)(all[i].y - s->top) * s->h / s->vh;
        long long xx = ((long long)(all[i].x + all[i].w - s->left) * s->w + s->vw - 1) / s->vw, yy = ((long long)(all[i].y + all[i].h - s->top) * s->h + s->vh - 1) / s->vh;
        if (x < 0) x = 0;
        if (y < 0) y = 0;
        if (xx > s->w) xx = s->w;
        if (yy > s->h) yy = s->h;
        if (xx > x && yy > y) out[k++] = (struct area){(int32_t)x, (int32_t)y, (int32_t)(xx - x), (int32_t)(yy - y)};
    }
    show_unlock();
    tell(SHOWN_COVERS | (uint32_t)monitor << 8, (uint32_t)behind, 0, out, (uint32_t)k * sizeof *out);
}

void show_asked(int monitor, uint32_t id, uint32_t what, const struct area *place)
{
    struct area p = {0, 0, 0, 0};
    const struct show *s = &shows[monitor];
    show_lock();
    if (place && s->vw > 0 && s->vh > 0)
        p = (struct area){(int32_t)((long long)(place->x - s->left) * s->w / s->vw), (int32_t)((long long)(place->y - s->top) * s->h / s->vh),
                          (int32_t)((long long)place->w * s->w / s->vw), (int32_t)((long long)place->h * s->h / s->vh)};
    show_unlock();
    tell(SHOWN_ASKED | (uint32_t)monitor << 8, id, what, &p, place ? sizeof p : 0);
}

static uint32_t held[SHOWS];                        /* the mouse buttons that are down on the other computer by our word, one bit each. Only the thread of the windows comes here */

void show_input(int monitor, uint32_t type, int32_t a, int32_t b, int32_t c)
{
    struct pic_input in = {type, a, b, c};
    if (type == IN_BUTTON && a > 0 && a < 32) held[monitor] = b ? held[monitor] | 1u << a : held[monitor] & ~(1u << a);
    if (((type & 0xffff) == IN_KEY || type == IN_BUTTON) && b) {
        long long now = show_clock();
        show_lock();                                /* a press that changes nothing within a second is not measured */
        if (!shows[monitor].pressed || now - shows[monitor].pressed > 1000000) { shows[monitor].pressed = now; shows[monitor].answered = 0; }
        show_unlock();
    }
    tell(SHOWN_INPUT | (uint32_t)monitor << 8, 0, 0, &in, sizeof in);
}

/* A program can close its window while the button is still down on it: a menu, or a close button that acts at once. The release then belongs to no window of ours. The button stayed down on the other
 * computer, where no click reached anything any more. */
void show_let_go(int monitor)
{
    for (int i = 1; i < 32; i++) if (held[monitor] & 1u << i) show_input(monitor, IN_BUTTON, i, 0, 0);
}

int show_mouse(int monitor, int x, int y, int sure)
{
    struct show *s = &shows[monitor];
    show_lock();
    int moved = x != s->mouse_x || y != s->mouse_y, ok = s->on && s->vw > 0 && s->vh > 0 && (sure || moved);
    if (moved) s->mouse_at = show_clock();
    s->mouse_x = x;
    s->mouse_y = y;
    if (ok) {                                       /* from the monitor's pixels to those of the picture. Beside it counts as its edge */
        x = (int)((long long)(x - s->left) * s->w / s->vw);
        y = (int)((long long)(y - s->top) * s->h / s->vh);
        x = x < 0 ? 0 : x >= (int)s->w ? (int)s->w - 1 : x;
        y = y < 0 ? 0 : y >= (int)s->h ? (int)s->h - 1 : y;
    }
    show_unlock();
    if (ok) show_input(monitor, IN_MOVE_TO, x, y, 0);
    return moved;
}

static long long turn_at;                           /* see show_turns(). Read and written locked */
static int32_t turn;

void show_drawn(int monitor, long long began)
{
    struct show *s = &shows[monitor];
    long long now = show_clock(), since = 0;
    show_lock();
    int n = s->finished, even = s->even;
    long long waited = began - s->arrived, late = s->show_at ? began - s->show_at : 0;
    if (turn && even) late -= turn * 3 / 4;         /* the time is in the middle of a turn, and drawing begins with the next one, see beside_turns(). That is as it should be, and not late */
    struct held held = {waited > 0 ? (uint32_t)waited : 0, late > 0 ? (uint32_t)late : 0,
                        turn && s->last && began - s->last < 1000000 ? (uint32_t)((began - s->last + turn / 2) / turn) : 0};
    if (n) s->last = even ? began : 0;
    s->finished = 0;
    s->show_at = 0;
    if (s->answered) {
        since = now - s->pressed;
        s->pressed = s->answered = 0;
    }
    show_unlock();
    if (n) tell(SHOWN_NOW | (uint32_t)monitor << 8, (uint32_t)n | (s->carded ? SHOWN_BY_CARD : 0), (uint32_t)(now - began), even ? &held : NULL, even ? sizeof held : 0);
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

/* Makes a larger, so that b is in it as well. */
static void join(struct box *a, struct box b)
{
    if (b.x >= b.xx || b.y >= b.yy) return;
    if (a->x >= a->xx || a->y >= a->yy) { *a = b; return; }
    if (b.x < a->x) a->x = b.x;
    if (b.y < a->y) a->y = b.y;
    if (b.xx > a->xx) a->xx = b.xx;
    if (b.yy > a->yy) a->yy = b.yy;
}

#define HOLD 25000                                  /* microseconds, the longest time for which a picture is held back. Speech and lips may be apart by twice as much before anybody notices */

void show_turns(long long at, int32_t length)
{
    show_lock();
    turn_at = at;
    turn = length >= 4000 && length <= 45000 ? length : 0;
    show_unlock();
}

/* Moves the time at which a film's pictures are drawn away from the moment at which the monitor begins a new turn.
 *
 * A monitor with 60 turns a second shows a film's 24 pictures for 3, 2, 3, 2 turns. The eye is used to that from television. But if the pictures come right when a turn begins, chance decides whether one
 * is still in time: it becomes 3, 3, 1, 3, 2, and movement jitters though every picture comes at almost the right moment. So the times are shifted until they lie well inside the turns. They
 * move against each other slowly, because no two clocks are equally fast, and so the shift follows them. Once in a long while it has to skip a whole turn. */
static int32_t beside_turns(struct show *s, long long when)
{
    if (!turn || s->gap < (uint32_t)turn * 3 / 2) { s->shift = -1; return 0; }        /* as fast as the monitor, or nearly: then a shift would only cost pictures */
    int32_t in = (int32_t)(((when - turn_at) % turn + turn) % turn);                  /* how far inside of a turn it would be */
    if (s->shift < 0 || s->shift >= turn) s->shift = (turn / 2 - in + turn) % turn;
    in = (in + s->shift) % turn;
    if (in < turn / 4) s->shift += turn / 100;
    if (in > turn - turn / 4) s->shift -= turn / 100;
    if (s->shift < 0) s->shift += turn;
    if (s->shift >= turn) s->shift -= turn;
    return s->shift;
}

/* Decides when a picture of a film is to be drawn. Its pictures are made at even distances, but one takes 8 ms to get here and the next one 20, because all VMs share the same processors. Shown as they come,
 * the film jerks though none is missing. So each one waits until the slowest one of late would have been here as well, and then all of them are equally late.
 * made: see NOW. The two clocks have nothing in common, but the shortest way that was seen stands for "no delay". Call it locked. */
static void hold(struct show *s, uint32_t made)
{
    long long now = show_clock();
    /* A picture that came while the one before still waited takes its place, and that one is never seen. Now and then this does no harm. But when a film comes in bursts, or this VM is slow, waiting would
     * cost picture after picture, and a film that is a little uneven is far better than one with holes. So each loss shortens the waiting, down to none, and it comes back within some seconds */
    if (s->finished && s->show_at && made) s->spare = s->spare + HOLD / 4 < HOLD ? s->spare + HOLD / 4 : HOLD;
    else s->spare -= s->spare / 128 + (s->spare > 0);
    if (!s->finished) { s->arrived = now; s->show_at = 0; }
    s->even = made != 0;
    if (!made) { s->show_at = s->base_known = 0; s->shift = -1; return; }
    uint32_t way = (uint32_t)now - made;            /* these numbers go round after 71 minutes, and so does their difference, which does no harm */
    int32_t late = (int32_t)(way - s->base);
    if (!s->base_known || late < 0 || late > 1000000) {     /* the first one, a new shortest way, or the film stood still or the other side has another clock now */
        if (!s->base_known || late > 1000000) s->room = 0;
        else s->room -= late;                       /* the others were later than was known until now */
        s->base = way;
        s->base_known = 1;
        late = 0;
    }
    uint32_t gap = made - s->made;
    s->made = made;
    if (gap < 200000) s->gap = s->gap ? (s->gap * 7 + gap) / 8 : gap;
    /* Not longer than a good half of the time between two pictures. Otherwise the next one arrives while this one waits, and takes its place: a film of 60 pictures a second would lose some */
    int32_t most = s->gap && s->gap * 5 / 8 < HOLD ? (int32_t)(s->gap * 5 / 8) : HOLD;
    most = most > s->spare ? most - s->spare : 0;
    int32_t drift = late / 256;                     /* two clocks drift apart, and a way can become longer for good. What the pictures wait stays the same */
    s->base += (uint32_t)drift;
    s->room -= drift;
    late -= drift;
    s->room -= s->room / 512;                       /* one slow picture is forgotten after some seconds */
    if (late > s->room) s->room = late;
    if (s->room > most) s->room = most;
    /* When one is waiting already, this newer one takes its place and its time. If the time began anew, a fast film would never be shown */
    if (!s->show_at) {
        s->show_at = now + (late < s->room ? s->room - late : 0);
        if (s->spare < HOLD / 2) s->show_at += beside_turns(s, s->show_at);
    }
}

long long show_wait(const struct show *s, long long now)
{
    long long wait = s->finished && s->show_at ? s->show_at - now : 0;
    return wait < 0 ? 0 : wait > HOLD + turn ? HOLD + turn : wait;
}

void show_again(struct show *s) { s->due = (struct box){0, 0, (int)s->w, (int)s->h}; }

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
    show_again(s);
    return 1;
}

static uint32_t between(uint32_t a, uint32_t b, uint32_t part)      /* part: 0 to 256. Two color channels at a time */
{
    uint32_t rb = ((a & 0xff00ff) * (256 - part) + (b & 0xff00ff) * part) >> 8 & 0xff00ff;
    uint32_t g = ((a & 0x00ff00) * (256 - part) + (b & 0x00ff00) * part) >> 8 & 0x00ff00;
    return rb | g;
}

/* Where the other VM's pointer is in the picture. The pointer is part of the drawing only while this VM's mouse is elsewhere. Otherwise this VM's own pointer
 * stands for it. That one follows the hand without any delay. */
struct box show_pointer(const struct show *s)
{
    struct box b = {s->px - (int)s->hot_x, s->py - (int)s->hot_y, 0, 0};
    if (!s->visible || s->inside || !s->pw || !s->ph) return (struct box){0, 0, 0, 0};
    b.xx = b.x + (int)s->pw;
    b.yy = b.y + (int)s->ph;
    if (b.x < 0) b.x = 0;
    if (b.y < 0) b.y = 0;
    if (b.xx > (int)s->w) b.xx = (int)s->w;
    if (b.yy > (int)s->h) b.yy = (int)s->h;
    return b;
}

/* to: where the picture's first pixel is. line: how many pixels lie between two rows there. */
static void draw_pointer(struct show *s, uint32_t *to, int line)
{
    struct box b = s->drawn = show_pointer(s);
    for (int y = b.y; y < b.yy; y++)
        for (int x = b.x; x < b.xx; x++) {
            uint32_t c = s->shape[(uint32_t)(y - (s->py - (int)s->hot_y)) * s->pw + (uint32_t)(x - (s->px - (int)s->hot_x))], a = c >> 24;
            uint32_t *p = &to[(ptrdiff_t)y * line + x];
            if (a) *p = between(*p, c, a + (a >> 7));
        }
}

static void copy_box(uint32_t *to, int to_line, const uint32_t *from, int from_line, struct box b)
{
    for (int y = b.y; y < b.yy; y++)
        memcpy(to + (ptrdiff_t)y * to_line + b.x, from + (ptrdiff_t)y * from_line + b.x, (size_t)(b.xx - b.x) * 4);
}

/* One row of the picture in the width that it has on the monitor, from x0 up to x1. step: how far one pixel of the monitor goes in the picture, in 65536ths. The result is the same as
 * between() gives, but two pixels at a time with SSE2, which every 64-bit PC has. */
static void wide_row(uint32_t *to, const uint32_t *from, uint32_t w, long long step, int x0, int x1)
{
    const __m128i zero = _mm_setzero_si128();
    int x = x0;
    long long at = x0 * step + step / 2 - 32768;
    for (; x < x1 && at < 0; x++, at += step) to[x] = from[0];                     /* left of the middle of the first pixel there is nothing to mix */
    for (; x + 1 < x1 && ((at + step) >> 16) + 1 < w; x += 2, at += 2 * step) {     /* both neighbours are there, and can be read at once */
        short p = (short)(at >> 8 & 255), q = (short)((at + step) >> 8 & 255);
        __m128i a = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(from + (at >> 16))), zero);
        __m128i b = _mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)(from + ((at + step) >> 16))), zero);
        /* The left neighbours of both, each with its share, and then the right ones. 255 * 256 is the most that comes out, which 16 bits hold */
        __m128i right = _mm_unpacklo_epi64(_mm_set1_epi16(p), _mm_set1_epi16(q)), left = _mm_sub_epi16(_mm_set1_epi16(256), right);
        __m128i sum = _mm_add_epi16(_mm_mullo_epi16(_mm_unpacklo_epi64(a, b), left), _mm_mullo_epi16(_mm_unpackhi_epi64(a, b), right));
        _mm_storel_epi64((__m128i *)(to + x), _mm_packus_epi16(_mm_srli_epi16(sum, 8), zero));
    }
    for (; x < x1; x++, at += step) {               /* the right edge, where the last pixel has no neighbour */
        uint32_t c = (uint32_t)(at >> 16), e = c + 1 < w ? c + 1 : c;
        to[x] = between(from[c], from[e], (uint32_t)(at >> 8 & 255));
    }
}

/* Mixes two such rows. part: the share of the lower one, 0 to 255 of 256. Four pixels at a time. */
static void between_rows(uint32_t *to, const uint32_t *upper, const uint32_t *lower, uint32_t part, int x0, int x1)
{
    const __m128i zero = _mm_setzero_si128(), p = _mm_set1_epi16((short)part), q = _mm_set1_epi16((short)(256 - part)), colours = _mm_set1_epi32(0xffffff);
    int x = x0;
    for (; x + 4 <= x1; x += 4) {
        __m128i a = _mm_loadu_si128((const __m128i *)(upper + x)), b = _mm_loadu_si128((const __m128i *)(lower + x));
        __m128i l = _mm_add_epi16(_mm_mullo_epi16(_mm_unpacklo_epi8(a, zero), q), _mm_mullo_epi16(_mm_unpacklo_epi8(b, zero), p));
        __m128i h = _mm_add_epi16(_mm_mullo_epi16(_mm_unpackhi_epi8(a, zero), q), _mm_mullo_epi16(_mm_unpackhi_epi8(b, zero), p));
        _mm_storeu_si128((__m128i *)(to + x), _mm_and_si128(_mm_packus_epi16(_mm_srli_epi16(l, 8), _mm_srli_epi16(h, 8)), colours));     /* the fourth byte is never shown */
    }
    for (; x < x1; x++) to[x] = between(upper[x], lower[x], part);
}

int show_mix(struct show *s, struct box *news)
{
    if (!s->out || !s->front || !s->mixed || s->vw < 1) return 0;
    struct box now = show_pointer(s), b;
    int moved = memcmp(&now, &s->drawn, sizeof now) || (now.xx > now.x && s->shape_drawn != s->shape_count);
    if (moved) join(&s->due, s->drawn);             /* where it was, and where it is now */
    /* A pointer that rests is drawn again only when something beneath it changed, and then as a whole: half of it would be mixed into itself */
    int pointer = moved || (s->due.x < now.xx && s->due.xx > now.x && s->due.y < now.yy && s->due.yy > now.y);
    if (pointer) join(&s->due, now);
    b = s->due;
    if (b.x < 0) b.x = 0;
    if (b.y < 0) b.y = 0;
    if (b.xx > (int)s->w) b.xx = (int)s->w;
    if (b.yy > (int)s->h) b.yy = (int)s->h;
    s->due = (struct box){0, 0, 0, 0};
    if (b.x >= b.xx || b.y >= b.yy) return 0;
    s->shape_drawn = s->shape_count;
    if (s->vw == (int)s->w && s->vh == (int)s->h) { /* the usual case, so nothing is copied twice */
        uint32_t *to = s->out + (ptrdiff_t)s->top * s->ow + s->left;
        copy_box(to, s->ow, s->front, (int)s->w, b);
        if (pointer) draw_pointer(s, to, s->ow);
        *news = (struct box){s->left + b.x, s->top + b.y, s->left + b.xx, s->top + b.yy};
        return 1;
    }
    copy_box(s->mixed, (int)s->w, s->front, (int)s->w, b);
    if (pointer) draw_pointer(s, s->mixed, (int)s->w);
    /* Another size: each pixel is mixed from the four that are nearest. Positions are in 65536ths of a pixel. */
    long long sx = ((long long)s->w << 16) / s->vw, sy = ((long long)s->h << 16) / s->vh;
    int y0 = (int)((long long)b.y * s->vh / s->h) - 2, y1 = (int)((long long)b.yy * s->vh / s->h) + 2;
    int x0 = (int)((long long)b.x * s->vw / s->w) - 2, x1 = (int)((long long)b.xx * s->vw / s->w) + 2;
    if (y0 < 0) y0 = 0;
    if (y1 > s->vh) y1 = s->vh;
    if (x0 < 0) x0 = 0;
    if (x1 > s->vw) x1 = s->vw;
    /* Two rows of the picture that already have the new width. Going down, the next row of the monitor mostly lies between the same two, so each is made once instead of for every row.
     * That and four pixels at a time make it about five times as fast as pixel by pixel. All callers hold the lock, so one memory does for all monitors */
    static uint32_t *room;
    static int room_for;
    if (room_for < s->vw) {
        uint32_t *more = realloc(room, (size_t)s->vw * 2 * 4);
        if (!more) { s->due = b; return 0; }        /* perhaps there is memory at the next picture */
        room = more;
        room_for = s->vw;
    }
    uint32_t *line[2] = {room, room + s->vw};
    long long which[2] = {-1, -1};                  /* the row of the picture that each of them has. None yet: the picture has changed since the last call */
    for (int y = y0; y < y1; y++) {
        long long fy = y * sy + sy / 2 - 32768;
        if (fy < 0) fy = 0;
        uint32_t r = (uint32_t)(fy >> 16), next = r + 1 < s->h ? r + 1 : r;
        if (which[0] != r && which[1] == r) {       /* the lower one has become the upper one */
            uint32_t *l = line[0];
            line[0] = line[1];
            line[1] = l;
            which[1] = which[0];
            which[0] = r;
        }
        if (which[0] != r) {
            wide_row(line[0], s->mixed + (size_t)r * s->w, s->w, sx, x0, x1);
            which[0] = r;
        }
        if (next != r && which[1] != next) {
            wide_row(line[1], s->mixed + (size_t)next * s->w, s->w, sx, x0, x1);
            which[1] = next;
        }
        between_rows(s->out + (size_t)(s->top + y) * s->ow + s->left, line[0], next == r ? line[0] : line[1], (uint32_t)(fy >> 8 & 255), x0, x1);
    }
    *news = (struct box){s->left + x0, s->top + y0, s->left + x1, s->top + y1};
    return 1;
}

/* A window's corner is up to so many pixels round. In there, the picture is black where the window has ended: the computer that sends it keeps everything beneath black. */
#define ROUND 16

/* How many pixels of this row are black from this corner on, going "step" at a time. */
static int black(const struct show *s, int x, int y, int step, int most)
{
    int n = 0;
    if (y < 0 || y >= (int)s->h) return 0;
    while (n < most && x >= 0 && x < (int)s->w && !(s->front[(size_t)y * s->w + (uint32_t)x] & 0xffffff)) { n++; x += step; }
    return n;
}

int show_strips(struct show *s, struct strip *to)
{
    int n = 0;
    if (!s->front || s->vw < 1 || s->vh < 1) return 0;
#define AT_X(v) (s->left + (int)((long long)(v) * s->vw / s->w))
#define AT_Y(v) (s->top + (int)((long long)(v) * s->vh / s->h))
    for (int i = 0; i < s->parts; i++) {
        const struct part *p = &s->part[i];
        int high = !p->round ? 0 : p->h / 2 < ROUND ? p->h / 2 : ROUND, wide = p->w / 2 < ROUND ? p->w / 2 : ROUND, end = p->y + p->h;
        for (int k = 0; k < 2 * high; k++) {        /* the upper rows with a corner, and then the lower ones */
            int y = k < high ? p->y + k : end - (k - high) - 1, inside = k < high ? k : k - high;
            /* A dark program can be black everywhere, so not more goes than a circle leaves out in this row, and a pixel to spare */
            int most = 0;
            while (most < wide && (ROUND - most) * (ROUND - most) + (ROUND - inside) * (ROUND - inside) > ROUND * ROUND) most++;
            if (most < wide) most++;
            int l = black(s, p->x, y, 1, most), r = black(s, p->x + p->w - 1, y, -1, most);
            /* The corner of a window never changes, but a film in it can be black there now and then. Without this the window here would get another shape with every picture, which costs
             * a lot and flickers. A corner that is really round stays black all the time */
            uint8_t *seen = s->corner[i][k];
            if (l < seen[0]) seen[0] = (uint8_t)l; else l = seen[0];
            if (r < seen[1]) seen[1] = (uint8_t)r; else r = seen[1];
            struct strip t = {AT_X(p->x + l), AT_Y(y), 0, 0};
            t.w = AT_X(p->x + p->w - r) - t.x;
            t.h = AT_Y(y + 1) - t.y;
            if (t.w > 0 && t.h > 0) to[n++] = t;
        }
        /* and all that is between the corners */
        struct strip t = {AT_X(p->x), AT_Y(p->y + high), 0, 0};
        t.w = AT_X(p->x + p->w) - t.x;
        t.h = AT_Y(end - high) - t.y;
        if (t.w > 0 && t.h > 0) to[n++] = t;
    }
    return n;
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
    s->fresh = s->due = s->drawn = (struct box){0, 0, 0, 0};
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

static void changed(struct show *s, uint32_t x, uint32_t y, uint32_t w, uint32_t h)       /* this part of back is new */
{
    join(&s->fresh, (struct box){(int)x, (int)y, (int)(x + w), (int)(y + h)});
}

/* Moves a part of back, as MOVE in show.h says. Nothing outside of the picture is ever touched. virtmenu/blit.py does the same to its copy. */
static int move_part(struct show *s, const struct move *m)
{
    int w = (int)s->w, h = (int)s->h;
    if (!s->back || m->w < 1 || m->h < 1 || m->w > w || m->h > h || m->x < 0 || m->y < 0 || m->to_x < 0 || m->to_y < 0 ||
        m->x > w - m->w || m->to_x > w - m->w || m->y > h - m->h || m->to_y > h - m->h) return 0;
    int down = m->to_y > m->y;
    for (int i = 0; i < m->h; i++) {                /* from the end when it goes down, so that no row is overwritten before it was moved */
        int r = down ? m->h - 1 - i : i;
        memmove(s->back + (size_t)(m->to_y + r) * s->w + m->to_x, s->back + (size_t)(m->y + r) * s->w + m->x, (size_t)m->w * 4);
    }
    for (int r = m->y; m->leave && r < m->y + m->h; r++) {
        int from = m->x, to = m->x + m->w, away = m->to_x - m->x;
        if (r >= m->to_y && r < m->to_y + m->h && away < m->w && -away < m->w) {
            if (away >= 0) to = m->to_x; else from = m->to_x + m->w;
        }
        for (int x = from; x < to; x++) s->back[(size_t)r * s->w + x] = m->fill;
    }
    changed(s, (uint32_t)m->to_x, (uint32_t)m->to_y, (uint32_t)m->w, (uint32_t)m->h);
    if (m->leave) changed(s, (uint32_t)m->x, (uint32_t)m->y, (uint32_t)m->w, (uint32_t)m->h);
    return 1;
}

/* Two rows of a film to the pixels that Windows and X11 draw: blue, green, red. bright: the brightness of each pixel. blue, red: one value for each two pixels, around 128.
 * Eight pixels at a time with SSE2, which every 64-bit PC has. The numbers are those of JPEG: red = Y + 1.402 V, green = Y - 0.344 U - 0.714 V, blue = Y + 1.772 U. They are
 * calculated in 16ths, so nothing is lost before the rounding at the end. */
static void film_row(uint32_t *out, const uint8_t *bright, const uint8_t *blue, const uint8_t *red, int w)
{
    const __m128i zero = _mm_setzero_si128(), solid = _mm_set1_epi16(255), half = _mm_set1_epi16(8), middle = _mm_set1_epi16(128);
    const __m128i rv = _mm_set1_epi16(5743), gu = _mm_set1_epi16(1410), gv = _mm_set1_epi16(2925), bu = _mm_set1_epi16(7258);      /* times 4096 */
    for (int x = 0; x < w; x += 8) {
        uint8_t y8[8] = {0}, u4[4] = {0}, v4[4] = {0};
        uint32_t last[8];
        int n = w - x < 8 ? w - x : 8;
        int32_t u32, v32;
        if (n == 8) {                               /* nearly always. Sizes that are known here cost next to nothing */
            memcpy(y8, bright + x, 8);
            memcpy(&u32, blue + x / 2, 4);
            memcpy(&v32, red + x / 2, 4);
        } else {                                    /* the end of a row: nothing beyond it may be read */
            memcpy(y8, bright + x, (size_t)n);
            memcpy(u4, blue + x / 2, (size_t)(n + 1) / 2);
            memcpy(v4, red + x / 2, (size_t)(n + 1) / 2);
            memcpy(&u32, u4, 4);
            memcpy(&v32, v4, 4);
        }
        __m128i y = _mm_add_epi16(_mm_slli_epi16(_mm_unpacklo_epi8(_mm_loadl_epi64((const __m128i *)y8), zero), 4), half);
        __m128i u = _mm_cvtsi32_si128(u32), v = _mm_cvtsi32_si128(v32);
        u = _mm_slli_epi16(_mm_sub_epi16(_mm_unpacklo_epi8(_mm_unpacklo_epi8(u, u), zero), middle), 8);
        v = _mm_slli_epi16(_mm_sub_epi16(_mm_unpacklo_epi8(_mm_unpacklo_epi8(v, v), zero), middle), 8);
        __m128i r = _mm_srai_epi16(_mm_add_epi16(y, _mm_mulhi_epi16(v, rv)), 4);
        __m128i g = _mm_srai_epi16(_mm_sub_epi16(_mm_sub_epi16(y, _mm_mulhi_epi16(u, gu)), _mm_mulhi_epi16(v, gv)), 4);
        __m128i b = _mm_srai_epi16(_mm_add_epi16(y, _mm_mulhi_epi16(u, bu)), 4);
        __m128i bg = _mm_unpacklo_epi8(_mm_packus_epi16(b, b), _mm_packus_epi16(g, g)), ra = _mm_unpacklo_epi8(_mm_packus_epi16(r, r), _mm_packus_epi16(solid, solid));
        if (n == 8) {
            _mm_storeu_si128((__m128i *)(out + x), _mm_unpacklo_epi16(bg, ra));
            _mm_storeu_si128((__m128i *)(out + x + 4), _mm_unpackhi_epi16(bg, ra));
        } else {
            _mm_storeu_si128((__m128i *)last, _mm_unpacklo_epi16(bg, ra));
            _mm_storeu_si128((__m128i *)(last + 4), _mm_unpackhi_epi16(bg, ra));
            memcpy(out + x, last, (size_t)n * 4);
        }
    }
}

/* One strip of a JPEG message, for show_together(). */
struct stripe { const uint8_t *in; size_t size, line; uint32_t *to; int w, h, ok; };
static void undo_stripe(void *p) { struct stripe *t = p; t->ok = jpeg_undo(t->in, t->size, t->to, t->line, t->w, t->h); }

/* The whole of a JPEG message, see show.h. Its sizes come from outside, so each is checked against what is left. */
static int undo_jpeg(const uint8_t *in, size_t size, uint32_t *to, size_t line, uint32_t w, uint32_t rows)
{
    struct stripe all[STRIPES];
    uint32_t high, one, n = 0;
    if (size < 4) return 0;
    memcpy(&high, in, 4);
    if (!high || high > 16384 || (rows + high - 1) / high > STRIPES) return 0;
    size_t count = (rows + high - 1) / high, at = 4 + 4 * count;
    if (size < at) return 0;
    for (; n < count; n++) {
        memcpy(&one, in + 4 + 4 * n, 4);
        if (!one || one > size - at) return 0;
        all[n] = (struct stripe){in + at, one, line, to + (size_t)n * high * line, (int)w, (int)(n + 1 < count ? high : rows - n * high), 0};
        at += one;
    }
    if (at != size) return 0;
    show_together(undo_stripe, all, sizeof *all, (int)count);
    for (n = 0; n < count; n++) if (!all[n].ok) return 0;
    return 1;
}

/* RECT, RECT_PACKED, FILM, JPEG and RFX. All that comes from outside is checked before anything is written. */
static int piece(sock from, struct show *s, uint32_t kind, const struct head *h)
{
    static uint8_t *in, *flat;                      /* only this thread uses them. They stay as large as the largest piece */
    static size_t in_room, flat_room;
    uint32_t x = h->a & 0xffff, y = h->a >> 16, w = h->b & 0xffff, rows = h->b >> 16;
    if (!s->back || !w || !rows || w > s->w || rows > s->h || x > s->w - w || y > s->h - rows) return 0;
    size_t all = (size_t)w * rows * 4, half = (w + 1) / 2, colours = half * ((rows + 1) / 2);
    if (kind == SHOW_FILM ? h->size != (size_t)w * rows + 2 * colours : kind == SHOW_RECT ? h->size != all : !h->size || h->size >= all) return 0;
    uint32_t *to = s->back + (size_t)y * s->w + x;
    int whole = w == s->w;                          /* then the rows lie one after the other in back, too, and nothing has to be copied twice */
    if (kind == SHOW_RECT && whole) {
        if (!get(from, to, all)) return 0;
        changed(s, x, y, w, rows);
        return 1;
    }
    if (h->size > in_room) {
        free(in);
        in = malloc(h->size);
        in_room = in ? h->size : 0;
    }
    if (kind == SHOW_RECT_PACKED && !whole && all > flat_room) {
        free(flat);
        flat = malloc(all);
        flat_room = flat ? all : 0;
    }
    if (!in || (kind == SHOW_RECT_PACKED && !whole && !flat) || !get(from, in, h->size)) return 0;
    const uint8_t *pixels = in;
    if (kind == SHOW_RECT_PACKED) {
        if (!unpack(in, h->size, whole ? (uint8_t *)to : flat, all)) return 0;
        pixels = flat;
    }
    if (kind == SHOW_JPEG || kind == SHOW_RFX) {
        if (!(kind == SHOW_JPEG ? undo_jpeg(in, h->size, to, s->w, w, rows) : rfx_undo(in, h->size, to, s->w, (int)w, (int)rows))) return 0;
        changed(s, x, y, w, rows);
        return 1;
    }
    for (uint32_t r = 0; r < rows; r++) {
        uint32_t *out = to + (size_t)r * s->w;
        if (kind == SHOW_FILM) film_row(out, in + (size_t)r * w, in + (size_t)w * rows + r / 2 * half, in + (size_t)w * rows + colours + r / 2 * half, (int)w);
        else if (!whole) memcpy(out, pixels + (size_t)r * w * 4, (size_t)w * 4);
    }
    changed(s, x, y, w, rows);
    return 1;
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
        s->by_card = h->a >> 31;
        ok = resize(s, h->a & 0x7fffffff, h->b);
        if (!s->on && s->new_cut) {                 /* PARTS came before this. Until there is a picture, nothing is covered, or the whole monitor would be black for a moment */
            s->cut = 1;
            s->parts = 0;
            s->cut_count++;
        }
        s->on = ok;
        show_unlock();
    } else if (kind == SHOW_GIVE && !h->size) {
        show_lock();
        s->on = 0;
        s->cut = s->parts = s->new_cut = s->new_parts = s->turn = s->windowed = s->new_windowed = s->programs = s->new_programs = 0;     /* the next one to cover this monitor says for itself what it wants */
        s->cut_count++;
        show_unlock();
    } else if (kind == SHOW_PARTS) {
        struct part in[PARTS];
        if (h->size > sizeof in || h->size % sizeof *in || (h->size && !get(from, in, h->size))) return 0;
        show_lock();
        s->new_cut = h->a == 1;
        s->both = h->b == 1;
        s->new_parts = 0;
        for (uint32_t i = 0; i < h->size / sizeof *in; i++) {      /* what lies outside of the picture is left out here, so nothing later has to look at it again */
            struct part p = in[i];
            if (p.x < 0 || p.y < 0 || p.w < 1 || p.h < 1 || p.x > 16384 || p.y > 16384 || p.w > 16384 || p.h > 16384) continue;
            s->new_part[s->new_parts++] = p;
        }
        show_unlock();
        return 1;
    } else if (kind == SHOW_PROGRAMS) {
        static struct program in[PROGRAMS];         /* only this thread uses it */
        if (h->size > sizeof in || h->size % sizeof *in || (h->size && !get(from, in, h->size))) return 0;
        show_lock();
        s->new_windowed = h->b == 1;
        s->new_programs = 0;
        s->wanted_front = h->a;
        for (uint32_t i = 0; i < h->size / sizeof *in; i++) {
            struct program p = in[i];
            if (abs(p.x) > 65536 || abs(p.y) > 65536 || p.w < 1 || p.h < 1 || p.w > 16384 || p.h > 16384) continue;
            p.title[sizeof p.title - 1] = 0;
            s->new_program[s->new_programs++] = p;
        }
        show_unlock();
        return 1;
    } else if (kind == SHOW_DRESS) {
        static uint8_t in[SHOW_APP + ICONS * (4 + ICON_LARGEST * ICON_LARGEST * 4)];     /* only this thread uses it */
        if (h->size < SHOW_APP || h->size > sizeof in || h->b > ICONS || !get(from, in, h->size)) return 0;
        in[SHOW_APP - 1] = 0;
        size_t at = SHOW_APP;
        for (uint32_t i = 0; i < h->b; i++) {       /* every picture has to be there in full */
            uint32_t size;
            if (h->size - at < 4) return 0;
            memcpy(&size, in + at, 4);
            if (size < 1 || size > ICON_LARGEST || h->size - at - 4 < (size_t)size * size * 4) return 0;
            at += 4 + (size_t)size * size * 4;
        }
        if (at != h->size) return 0;
        show_dress(h->a, (const char *)in, in + SHOW_APP, (int)h->b);
        show_wake();
        return 1;
    } else if (kind == SHOW_DRIVES && h->size <= DRIVES_LARGEST) {
        uint8_t *in = h->size ? malloc(h->size) : NULL;
        ok = (!h->size || (in && get(from, in, h->size))) && drives_want(h->a, h->b, in, h->size);
        free(in);
        return ok;
    } else if (kind == SHOW_FRONT && !h->size) {
        show_lock();
        s->turn = h->b == 1;
        if (h->a == 1 || !s->turn) s->to_front++;
        show_unlock();
    } else if (kind == SHOW_PLAY && h->size == sizeof(struct pic_input)) {
        struct pic_input e;
        struct place all[SHOWS];
        if (!get(from, &e, sizeof e)) return 0;
        uint32_t type = e.type & 0xffff;
        if (type != IN_MOVE_TO && type != IN_BUTTON && type != IN_WHEEL && type != IN_KEY) return 0;
        if ((int)which >= show_places(all, SHOWS)) return 1;       /* it was plugged out a moment ago */
        show_lock();
        if (type == IN_MOVE_TO && s->w && s->h) {   /* from the picture to the monitor. The window hears of this move, too, and must not send it back */
            int vw = s->out ? s->vw : all[which].w, vh = s->out ? s->vh : all[which].h, left = s->out ? s->left : 0, top = s->out ? s->top : 0;
            e.a = left + (int)((long long)e.a * vw / s->w);
            e.b = top + (int)((long long)e.b * vh / s->h);
            s->mouse_x = e.a;
            s->mouse_y = e.b;
            s->inside = 0;                          /* this move is the other computer's, whose pointer is the one to be seen */
        }
        show_unlock();
        show_play(&e, all[which].x, all[which].y, all[which].w, all[which].h);
        return 1;
    } else if (kind == SHOW_ROWS) {
        if (!s->back || h->a >= s->h || !h->b || h->b > s->h - h->a || h->size != (uint64_t)h->b * s->w * 4) return 0;
        if (!get(from, s->back + (size_t)h->a * s->w, h->size)) return 0;
        changed(s, 0, h->a, s->w, h->b);
        return 1;
    } else if (kind == SHOW_RECT || kind == SHOW_RECT_PACKED || kind == SHOW_FILM || kind == SHOW_JPEG || kind == SHOW_RFX) {
        return piece(from, s, kind, h);
    } else if (kind == SHOW_MOVE) {
        struct move m;
        return h->size == sizeof m && get(from, &m, sizeof m) && move_part(s, &m);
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
        changed(s, 0, h->a, s->w, h->b);
        return 1;
    } else if (kind == SHOW_NOW && !h->size) {
        if (!s->back) return 0;
        show_lock();
        if (s->cut != s->new_cut || s->parts != s->new_parts || memcmp(s->part, s->new_part, (size_t)s->parts * sizeof *s->part)) {
            s->cut = s->new_cut;
            s->parts = 0;
            for (int i = 0; i < s->new_parts; i++) {
                struct part p = s->new_part[i];
                if (p.x >= (int)s->w || p.y >= (int)s->h) continue;
                if (p.w > (int)s->w - p.x) p.w = (int)s->w - p.x;
                if (p.h > (int)s->h - p.y) p.h = (int)s->h - p.y;
                s->part[s->parts++] = p;
            }
            memset(s->corner, 255, sizeof s->corner);
            s->cut_count++;
            show_again(s);                      /* what was not covered before has to be drawn */
        }
        if (s->windowed != s->new_windowed || s->programs != s->new_programs || s->program_front != s->wanted_front ||
            memcmp(s->program, s->new_program, (size_t)s->programs * sizeof *s->program)) {
            s->windowed = s->new_windowed;
            s->programs = s->new_programs;
            s->program_front = s->wanted_front;
            memcpy(s->program, s->new_program, (size_t)s->programs * sizeof *s->program);
            s->program_count++;
        }
        struct box f = s->fresh;
        for (int i = 0; f.y < f.yy && s->cut && i < s->parts; i++)
            if (s->part[i].round && f.y < s->part[i].y + s->part[i].h && f.yy > s->part[i].y) { s->cut_count++; break; }      /* its corners may look different now */
        if (f.y < f.yy) {
            copy_box(s->front, (int)s->w, s->back, (int)s->w, f);
            join(&s->due, f);
            if (s->pressed) s->answered = 1;
        }
        s->fresh = (struct box){0, 0, 0, 0};
        hold(s, h->a);
        s->finished++;
        show_unlock();
    } else if (kind == SHOW_POINTER && h->size >= 32 && h->size <= 32 + sizeof s->shape) {
        static uint32_t in[8 + PIC_CURSOR_MAX * PIC_CURSOR_MAX];        /* laid out like picture.h's: number, visible, x, y, hot x, hot y, w, h */
        if (!get(from, in, h->size)) return 0;
        if (in[6] > PIC_CURSOR_MAX || in[7] > PIC_CURSOR_MAX) return 0;
        show_lock();
        /* This VM's pointer rests on the window, and the other mouse goes on. What follows this VM's own moves comes back a moment later, and doesn't count as that */
        if (s->both && s->inside && in[1] && ((int32_t)in[2] != s->px || (int32_t)in[3] != s->py) && show_clock() - s->mouse_at > 300000) s->inside = 0;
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
        /* Virt Menu on the computer that this VM runs on. Without a private network card this is no such VM, but it can be connected to another computer, see far.c. A VM waits for its card, which can
         * come later than this, because nobody would ever answer on the other line: see far_first() */
        sock s = me ? (sock)dial(me, WINDOW_OF(me), SHOW_PORT) : far_linked() && !far_first() ? (sock)far_dial() : BAD;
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
                tell(SHOWN_MONITORS, (uint32_t)n, SHOW_CAN_ICON | SHOW_CAN_UNPACK | (show_hides() ? SHOW_CAN_HIDE : 0) | (show_cuts() ? SHOW_CAN_CUT : 0) | SHOW_CAN_MOVE | SHOW_CAN_PIECES | SHOW_CAN_JPEG | SHOW_CAN_RFX | SHOW_CAN_HOLD | (show_cards() ? SHOW_CAN_CARD : 0) | (show_turns_front() ? SHOW_CAN_TURN : 0) | (show_windowed() ? SHOW_CAN_WINDOWS | SHOW_CAN_DRESS | (show_names() ? SHOW_CAN_NAMES : 0) : 0) | (drives_can() ? SHOW_CAN_DRIVES : 0), now, (uint32_t)n * sizeof *now);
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
        for (int i = 0; i < SHOWS; i++) shows[i].on = shows[i].finished = shows[i].cut = shows[i].parts = shows[i].new_cut = shows[i].new_parts = shows[i].turn = shows[i].windowed = shows[i].new_windowed = shows[i].programs = shows[i].new_programs = 0;
        show_unlock();
        show_play_end();
        show_undress();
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
