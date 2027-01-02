/* Reading a picture that lies in memory row by row, without the graphics card.
 *
 * Virtual cards keep the screen like that, and so does a desktop on a card whose driver can't draw in 3D: the processor draws there. NVIDIA cards with the kernel's own driver, nouveau, were such
 * a case, and GNOME picked 10 bits for each colour there. Only 8 bits were known here, so the picture "could not be read" although it lay there plainly. */
#ifndef PLAIN_H
#define PLAIN_H
#include <emmintrin.h>
#include <smmintrin.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define PLAIN_CODE(a, b, c, d) ((uint32_t)(a) | (uint32_t)(b) << 8 | (uint32_t)(c) << 16 | (uint32_t)(d) << 24)

/* How many bits each colour has and whether red and blue change places: 8 or 10, negative when they do. 0: not a picture that can be read here.
 * The letters are the kernel's names: X or A says only whether the last bits mean transparency, which a screen doesn't use. */
static inline int plain_kind(uint32_t format)
{
    switch (format) {
    case PLAIN_CODE('X', 'R', '2', '4'): case PLAIN_CODE('A', 'R', '2', '4'): return 8;
    case PLAIN_CODE('X', 'B', '2', '4'): case PLAIN_CODE('A', 'B', '2', '4'): return -8;
    case PLAIN_CODE('X', 'R', '3', '0'): case PLAIN_CODE('A', 'R', '3', '0'): return 10;
    case PLAIN_CODE('X', 'B', '3', '0'): case PLAIN_CODE('A', 'B', '3', '0'): return -10;
    }
    return 0;
}

/* Copies out of the memory of a graphics card. The processor doesn't keep such memory in its cache, and ordinary reading fetches a few bytes at a time. This instruction takes 64 at once, which is many
 * times faster there and no slower elsewhere. It wants addresses that are a multiple of 16, so the ends go the ordinary way. */
__attribute__((target("sse4.1"))) static inline void stream_row(uint8_t *to, const uint8_t *from, size_t n)
{
    size_t first = (16 - ((uintptr_t)from & 15)) & 15;
    if (first > n) first = n;
    memcpy(to, from, first);
    size_t i = first;
    for (; i + 16 <= n; i += 16) _mm_storeu_si128((__m128i *)(void *)(to + i), _mm_stream_load_si128((__m128i *)(uintptr_t)(from + i)));
    memcpy(to + i, from + i, n - i);
}

/* One row of n pixels as blue, green, red, in 8 bits each, in place. The first 8 of 10 bits are kept: the difference can't be seen. */
static inline void plain_row(uint32_t *row, size_t n, int kind)
{
    if (kind == 8) return;
    for (size_t i = 0; i < n; i++) {
        uint32_t v = row[i];
        if (kind == 10 || kind == -10) v = (v >> 22 & 0xff) << 16 | (v >> 12 & 0xff) << 8 | (v >> 2 & 0xff);
        if (kind < 0) v = (v & 0xff00ff00u) | (v >> 16 & 0xff) | (v & 0xff) << 16;
        row[i] = v | 0xff000000u;
    }
}
#endif
