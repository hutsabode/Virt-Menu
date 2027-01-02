/* Undoes pictures in the format of Windows' Remote Desktop (RFX in show.h). The format is called RemoteFX and is described in Microsoft's open specification [MS-RDPRFX].
 *
 * A picture is cut into tiles of 64x64 pixels. For each, brightness and two colours are kept apart. Each of these three was split into coarse and fine parts three times over (a wavelet), the fine
 * parts were rounded, and the many zeros that this leaves are written in a very short form. Here all of that goes backwards.
 *
 * Only what a film needs is here: whole tiles, one after the other. There is no connection, no sign-in and nothing else of Remote Desktop. Every number comes from outside of the VM, so each
 * is checked before it says where something is written. */
#include "show.h"
#include <emmintrin.h>

#define TILE 64
#define COUNT (TILE * TILE)

/* ---- the short form (RLGR) ---- */

struct bits { const uint8_t *at, *end; uint64_t now; int have; };       /* now: the next bits, the first one highest */

static void more(struct bits *b)
{
    while (b->have <= 56) {
        if (b->at < b->end) b->now |= (uint64_t)*b->at++ << (56 - b->have);
        b->have += 8;                               /* behind the end there are only zeros. Whoever calls stops by counting what it has written */
    }
}

static uint32_t take(struct bits *b, int n)         /* n: 0 to 24 */
{
    if (!n) return 0;
    more(b);
    uint32_t v = (uint32_t)(b->now >> (64 - n));
    b->now <<= n;
    b->have -= n;
    return v;
}

/* How many bits of this kind come before the next one of the other kind. That other one is read, too. most: when to give up, because the data is broken or over. */
static int run_of(struct bits *b, int ones, int most)
{
    int n = 0;
    for (;;) {
        more(b);
        uint64_t v = ones ? ~b->now : b->now;
        int k = v ? __builtin_clzll(v) : 64;
        if (k < 48) {                               /* so many bits are there in any case */
            b->now <<= k + 1;
            b->have -= k + 1;
            return n + k;
        }
        b->now <<= 48;
        b->have -= 48;
        n += 48;
        if (n > most) return n;
    }
}

static int least(int a, int b) { return a < b ? a : b; }
static int notless(int a, int b) { return a > b ? a : b; }

/* A number: how often it holds 2^kr, as a row of ones, and then the rest. kr follows the size of the numbers, in eighths. */
static uint32_t number(struct bits *b, int *krp)
{
    int kr = *krp >> 3, high = run_of(b, 1, 4096);
    uint32_t v = ((uint32_t)high << kr) | take(b, kr);
    if (!high) *krp = notless(*krp - 2, 0);
    else if (high > 1) *krp = least(*krp + high, 80);
    return v;
}

static int16_t with_sign(uint32_t v) { return (int16_t)(v & 1 ? -(int32_t)((v + 1) >> 1) : (int32_t)(v >> 1)); }      /* 0, -1, 1, -2, 2 and so on */

/* two: the kind that writes two numbers at a time (RLGR3). Otherwise RLGR1. out has to be all zero. */
static void unwrite(const uint8_t *in, size_t size, int two, int16_t *out)
{
    struct bits b = {in, in + size, 0, 0};
    int kp = 8, krp = 8, n = 0;
    while (n < COUNT && (b.at < b.end || b.now)) {
        int k = kp >> 3;
        if (k) {                                    /* a row of zeros, and what comes after it */
            int rows = run_of(&b, 0, COUNT);
            for (; rows > 0 && n < COUNT; rows--) {
                n += 1 << k;
                kp = least(kp + 4, 80);
                k = kp >> 3;
            }
            if (n >= COUNT) break;
            n += (int)take(&b, k);
            int minus = (int)take(&b, 1);
            uint32_t v = number(&b, &krp) + 1;
            kp = notless(kp - 6, 0);
            if (n >= COUNT) break;
            out[n++] = (int16_t)(minus ? -(int32_t)v : (int32_t)v);
        } else if (two) {
            uint32_t sum = number(&b, &krp), one = take(&b, sum ? least(32 - __builtin_clz(sum), 24) : 0), other = sum - one;
            if (one && other) kp = notless(kp - 6, 0);
            else if (!one && !other) kp = least(kp + 6, 80);
            out[n++] = with_sign(one);
            if (n < COUNT) out[n++] = with_sign(other);
        } else {
            uint32_t v = number(&b, &krp);
            kp = v ? notless(kp - 3, 0) : least(kp + 3, 80);
            out[n++] = with_sign(v);
        }
    }
}

/* ---- from coarse and fine parts to pixels ---- */

/* Puts four squares of n x n together to one of 2n x 2n: at p first the fine columns (HL), then the fine rows (LH), what is fine in both ways (HH), and the coarse part (LL). The result
 * takes their place. The even pixels come first, and the odd ones lie between two of them. Eight at a time wherever they lie side by side. */
static void together(int16_t *p, int16_t *t, int n)
{
    const int16_t *hl = p, *lh = p + n * n, *hh = p + 2 * n * n, *ll = p + 3 * n * n;
    int w = 2 * n;
    for (int y = 0; y < n; y++, ll += n, hl += n, lh += n, hh += n)         /* the columns: upper half from LL and HL, lower half from LH and HH */
        for (int part = 0; part < 2; part++) {
            const int16_t *low = part ? lh : ll, *high = part ? hh : hl;
            int16_t even[33], *d = t + (part * n + y) * w;
            even[0] = (int16_t)(low[0] - ((2 * high[0] + 1) >> 1));
            for (int x = 1; x < n; x++) even[x] = (int16_t)(low[x] - ((high[x - 1] + high[x] + 1) >> 1));
            even[n] = even[n - 1];                  /* the last odd one has a neighbour on one side only */
            for (int x = 0; x < n; x += 8) {
                __m128i e = _mm_loadu_si128((const __m128i *)(even + x)), f = _mm_loadu_si128((const __m128i *)(even + x + 1)), h = _mm_loadu_si128((const __m128i *)(high + x));
                /* (e + f) >> 1 without losing the highest bit is not needed: the values of a real picture are far smaller, and a broken one may look broken */
                __m128i o = _mm_add_epi16(_mm_slli_epi16(h, 1), _mm_srai_epi16(_mm_add_epi16(e, f), 1));
                _mm_storeu_si128((__m128i *)(d + 2 * x), _mm_unpacklo_epi16(e, o));
                _mm_storeu_si128((__m128i *)(d + 2 * x + 8), _mm_unpackhi_epi16(e, o));
            }
        }
    const __m128i one = _mm_set1_epi16(1);
    for (int y = 0; y < n; y++) {                   /* the even rows */
        const int16_t *low = t + y * w, *high = t + (n + y) * w, *above = y ? high - w : high;
        for (int x = 0; x < w; x += 8) {
            __m128i h = _mm_add_epi16(_mm_add_epi16(_mm_loadu_si128((const __m128i *)(high + x)), _mm_loadu_si128((const __m128i *)(above + x))), one);
            _mm_storeu_si128((__m128i *)(p + 2 * y * w + x), _mm_sub_epi16(_mm_loadu_si128((const __m128i *)(low + x)), _mm_srai_epi16(h, 1)));
        }
    }
    for (int y = 0; y < n; y++) {                   /* and the odd ones between them */
        const int16_t *high = t + (n + y) * w, *up = p + 2 * y * w, *down = y + 1 < n ? up + 2 * w : up;
        for (int x = 0; x < w; x += 8) {
            __m128i v = _mm_srai_epi16(_mm_add_epi16(_mm_loadu_si128((const __m128i *)(up + x)), _mm_loadu_si128((const __m128i *)(down + x))), 1);
            _mm_storeu_si128((__m128i *)(p + (2 * y + 1) * w + x), _mm_add_epi16(v, _mm_slli_epi16(_mm_loadu_si128((const __m128i *)(high + x)), 1)));
        }
    }
}

/* One of the three parts of a tile. by: by how many bits each of its ten squares was rounded, from the coarsest to the finest as they stand in the data. */
static void undo_part(const uint8_t *in, size_t size, int two, const uint8_t *by, int16_t *p, int16_t *t)
{
    static const struct { short at, n; char by; } squares[10] = {{0, 1024, 8}, {1024, 1024, 7}, {2048, 1024, 9}, {3072, 256, 5}, {3328, 256, 4}, {3584, 256, 6},
                                                                {3840, 64, 2}, {3904, 64, 1}, {3968, 64, 3}, {4032, 64, 0}};
    memset(p, 0, COUNT * sizeof *p);
    unwrite(in, size, two, p);
    for (int i = 4033; i < COUNT; i++) p[i] = (int16_t)(p[i] + p[i - 1]);       /* of the coarsest square, only the steps from one to the next are kept */
    for (int i = 0; i < 10; i++) {
        __m128i left = _mm_cvtsi32_si128(by[(int)squares[i].by] ? by[(int)squares[i].by] - 1 : 0);
        for (int k = squares[i].at; k < squares[i].at + squares[i].n; k += 8)
            _mm_storeu_si128((__m128i *)(p + k), _mm_sll_epi16(_mm_loadu_si128((const __m128i *)(p + k)), left));
    }
    together(p + 3840, t, 8);
    together(p + 3072, t, 16);
    together(p, t, 32);
}

/* ---- a message ---- */

struct tile { const uint8_t *in[3]; uint16_t size[3]; const uint8_t *quant[3]; int x, y; };
struct share { const struct tile *tile; int n, two, w, h; uint32_t *to; size_t line; };    /* what one thread does */

static void undo_tiles(void *arg)
{
    struct share *s = arg;
    int16_t part[3][COUNT], t[COUNT];
    /* The numbers are 32 times as large as colours, and the brightness is counted from the middle. Shifted by 1 more, the products keep a bit for rounding */
    const __m128i middle = _mm_set1_epi16(4096 + 16), rv = _mm_set1_epi16(13190), gu = _mm_set1_epi16(-22527), gv = _mm_set1_epi16(18717), bu = _mm_set1_epi16(-15078), solid = _mm_set1_epi8(-1);
    for (int i = 0; i < s->n; i++) {
        const struct tile *c = &s->tile[i];
        for (int k = 0; k < 3; k++) {
            uint8_t by[10];                         /* two in each byte, the lower half first */
            for (int q = 0; q < 10; q++) by[q] = c->quant[k][q / 2] >> (q % 2 * 4) & 15;
            undo_part(c->in[k], c->size[k], s->two, by, part[k], t);
        }
        int wide = least(TILE, s->w - c->x), high = least(TILE, s->h - c->y);
        for (int y = 0; y < high; y++) {
            uint32_t row[TILE], *to = s->to + (size_t)(c->y + y) * s->line + c->x, *d = wide == TILE ? to : row;
            for (int x = 0; x < TILE; x += 8) {
                __m128i l = _mm_add_epi16(_mm_loadu_si128((const __m128i *)&part[0][y * TILE + x]), middle);
                __m128i u = _mm_loadu_si128((const __m128i *)&part[1][y * TILE + x]), v = _mm_loadu_si128((const __m128i *)&part[2][y * TILE + x]);
                /* red = l + 1.4025 v, green = l - 0.3437 u - 0.7144 v, blue = l + 1.7699 u. mulhi() gives the product by a 65536th, so that is v + 2 * 0.2013 v, and so on */
                __m128i r = _mm_add_epi16(l, _mm_add_epi16(v, _mm_slli_epi16(_mm_mulhi_epi16(v, rv), 1)));
                __m128i g = _mm_sub_epi16(_mm_add_epi16(l, _mm_mulhi_epi16(u, gu)), _mm_sub_epi16(v, _mm_mulhi_epi16(v, gv)));
                __m128i b = _mm_add_epi16(l, _mm_add_epi16(_mm_slli_epi16(u, 1), _mm_mulhi_epi16(u, bu)));
                r = _mm_srai_epi16(r, 5); g = _mm_srai_epi16(g, 5); b = _mm_srai_epi16(b, 5);
                __m128i bg = _mm_unpacklo_epi8(_mm_packus_epi16(b, b), _mm_packus_epi16(g, g)), ra = _mm_unpacklo_epi8(_mm_packus_epi16(r, r), solid);
                _mm_storeu_si128((__m128i *)(d + x), _mm_unpacklo_epi16(bg, ra));
                _mm_storeu_si128((__m128i *)(d + x + 4), _mm_unpackhi_epi16(bg, ra));
            }
            if (d == row) memcpy(to, row, (size_t)wide * 4);
        }
    }
}

static uint32_t le(const uint8_t *p, int n) { uint32_t v = 0; while (n--) v = v << 8 | p[n]; return v; }

int rfx_undo(const uint8_t *in, size_t size, uint32_t *to, size_t line, int w, int h)
{
    int drawn = 0;
    while (size >= 6) {                             /* a row of blocks, each with its kind and its whole length */
        uint32_t kind = le(in, 2), all = le(in + 2, 4);
        if (all < 6 || all > size) return 0;
        const uint8_t *p = in, *end = in + all;
        in += all;
        size -= all;
        if (kind != 0xccc7) continue;               /* the others say what is known here already: versions, the size, where a picture begins and ends */
        if (all < 22 || le(p + 8, 2) != 0xcac2 || p[15] != TILE) return 0;
        uint32_t how = le(p + 12, 2) >> 10 & 15, quants = p[14], n = le(p + 16, 2);
        const uint8_t *quant = p + 22;
        if ((how != 1 && how != 4) || !n || (size_t)(end - quant) < quants * 5) return 0;
        struct tile *tile = malloc(n * sizeof *tile);
        if (!tile) return 0;
        p = quant + quants * 5;
        uint32_t k = 0;
        for (; k < n; k++) {
            struct tile *t = &tile[k];
            if (end - p < 19 || le(p, 2) != 0xcac3) break;
            uint32_t long_ = le(p + 2, 4), sum = 19;
            for (int i = 0; i < 3; i++) sum += t->size[i] = (uint16_t)le(p + 13 + 2 * i, 2);
            if (long_ > (size_t)(end - p) || sum > long_ || p[6] >= quants || p[7] >= quants || p[8] >= quants) break;
            t->x = (int)le(p + 9, 2) * TILE;
            t->y = (int)le(p + 11, 2) * TILE;
            if (t->x >= w || t->y >= h) break;
            t->in[0] = p + 19;
            t->in[1] = t->in[0] + t->size[0];
            t->in[2] = t->in[1] + t->size[1];
            for (int i = 0; i < 3; i++) t->quant[i] = quant + p[6 + i] * 5;
            p += long_;
        }
        if (k == n) {
            struct share each[STRIPES / 2];         /* four threads. A VM often has no more processors than that to spare */
            int threads = least(STRIPES / 2, (int)n), from = 0;
            for (int i = 0; i < threads; i++) {
                int upto = (int)((uint64_t)n * (unsigned)(i + 1) / (unsigned)threads);
                each[i] = (struct share){tile + from, upto - from, how == 4, w, h, to, line};
                from = upto;
            }
            show_together(undo_tiles, each, sizeof *each, threads);
            drawn = 1;
        }
        free(tile);
        if (k < n) return 0;
    }
    return drawn && !size;
}
