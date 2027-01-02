/* Undoes JPEG pictures, which is how films come from virtual-virtman (JPEG in show.h).
 *
 * The work is done by stb_image.h, a well-known decoder in a single file that anyone may use (public domain). It is built in, so that the helper needs no other program in the VM and does the
 * same on Windows and Linux. Only its JPEG part is used, and it never opens a file. */
#include "show.h"
#include <emmintrin.h>
#define STB_IMAGE_IMPLEMENTATION
#define STB_IMAGE_STATIC
#define STBI_ONLY_JPEG
#define STBI_NO_STDIO
#define STBI_MAX_DIMENSIONS 16384                   /* no monitor is larger, and a broken picture can't ask for more memory than that */
#pragma GCC diagnostic ignored "-Wunused-function"  /* it has more than is needed here. The compiler says so only at the end of this file, so this holds for all of it */
#pragma GCC diagnostic ignored "-Wunused-parameter"
#pragma GCC diagnostic ignored "-Wsign-compare"
#pragma GCC diagnostic ignored "-Wunused-but-set-variable"
#include "stb_image.h"

int jpeg_undo(const uint8_t *in, size_t size, uint32_t *to, size_t line, int w, int h)
{
    int iw, ih, n;
    if (size > 1 << 28 || !stbi_info_from_memory(in, (int)size, &iw, &ih, &n) || iw != w || ih != h) return 0;        /* looked at first, so that nothing is unpacked in vain */
    uint8_t *made = stbi_load_from_memory(in, (int)size, &iw, &ih, &n, 4);
    if (!made) return 0;
    if (iw != w || ih != h) { stbi_image_free(made); return 0; }        /* a file can name its size twice */
    /* It gives red, green, blue. Windows and X11 want blue, green, red. Four pixels at a time */
    const __m128i keep = _mm_set1_epi32((int)0xff00ff00), low = _mm_set1_epi32(0xff);
    for (int y = 0; y < h; y++) {
        const uint32_t *p = (const uint32_t *)(const void *)made + (size_t)y * (size_t)w;
        uint32_t *d = to + (size_t)y * line;
        int x = 0;
        for (; x + 4 <= w; x += 4) {
            __m128i v = _mm_loadu_si128((const __m128i *)(p + x));
            v = _mm_or_si128(_mm_and_si128(v, keep), _mm_or_si128(_mm_slli_epi32(_mm_and_si128(v, low), 16), _mm_and_si128(_mm_srli_epi32(v, 16), low)));
            _mm_storeu_si128((__m128i *)(d + x), v);
        }
        for (; x < w; x++) d[x] = (p[x] & 0xff00ff00) | (p[x] & 0xff) << 16 | (p[x] >> 16 & 0xff);
    }
    stbi_image_free(made);
    return 1;
}
