/* What a program's window shows where its picture was never seen.
 *
 * The other computer sends its monitor as it looks. Where one program covers another, the picture has nothing of the lower one. The desktop here shows that part all the same: in the preview
 * over the taskbar's button, in Alt+Tab, and for a moment when the window comes forward. It was black there, which looked like a broken picture. Now it has the window's most common
 * colour, which is its background in nearly every program. The real picture takes its place as soon as that part is seen.
 *
 * The highest byte of a pixel isn't used for colours, so it says whether the pixel is real. */
#ifndef UNSEEN_H
#define UNSEEN_H
#include <stddef.h>
#include <stdint.h>

#define SEEN 0xff000000u
#define GUESS_EVERY 300                             /* milliseconds. The colour is looked for again, because the first pictures of a new window can still show what was there before it */
#define GUESSES 10                                  /* so often at most, so that a window that stays covered costs nothing after that */

/* Takes a row of the monitor's picture over as real. */
static inline void see(uint32_t *to, const uint32_t *from, size_t n)
{
    for (size_t i = 0; i < n; i++) to[i] = from[i] | SEEN;
}

/* Gives everything that was never seen the most common colour among what was. Returns how many pixels those are. */
static inline size_t fill_unseen(uint32_t *pixels, size_t n)
{
    struct { uint32_t colour, count; } found[256] = {{0, 0}};
    size_t step = n / 4001 | 1, missing = 0;        /* about 4000 samples are enough, and an odd step doesn't stay in one column */
    uint32_t best = 0, most = 0;
    for (size_t i = 0; i < n; i++) missing += (pixels[i] & SEEN) != SEEN;
    if (!missing) return 0;
    for (size_t i = 0; i < n; i += step) {
        uint32_t c = pixels[i];
        if ((c & SEEN) != SEEN) continue;
        unsigned at = (c * 2654435761u) >> 24;      /* a small table. Where two colours want the same place, the more common one wins in the end */
        if (found[at].count && found[at].colour != c) { found[at].count--; continue; }
        found[at].colour = c;
        if (++found[at].count > most) { most = found[at].count; best = c & ~SEEN; }
    }
    for (size_t i = 0; i < n; i++) if ((pixels[i] & SEEN) != SEEN) pixels[i] = best;
    return missing;
}
#endif
