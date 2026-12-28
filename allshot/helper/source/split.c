/* Shares the memory out when all monitors of a card are sent at once. */
#include "helper.h"

#define PAGE 4096u
#define STORE(x, v) __atomic_store_n(&(x), (v), __ATOMIC_RELEASE)

static uint32_t pages_for(const uint32_t size[2], uint32_t pictures)
{
    return PIC_FRAMES_AT / PAGE + pictures * (uint32_t)(((size_t)size[0] * size[1] * 4 + PAGE - 1) / PAGE);
}

/* Three pictures for each monitor, or two when that is too much. When even that is too much, the first ones get theirs and the
 * others only room to say so. */
void split_memory(struct pic *whole, size_t size, const uint32_t (*monitor)[2], int n)
{
    struct pic_split *s = (struct pic_split *)((uint8_t *)whole + PIC_SPLIT_AT);
    const uint32_t least = PIC_FRAMES_AT / PAGE + 1, all = (uint32_t)(size / PAGE);
    uint32_t pictures = PIC_SLOTS, at = 0;
    if (n > PIC_HEADS) n = PIC_HEADS;
    if (n && all / least < (uint32_t)n) n = 0;
    STORE(s->seq, s->seq | 1);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    for (; pictures > 2; pictures--) {
        uint32_t sum = 0;
        for (int i = 0; i < n; i++) sum += pages_for(monitor[i], pictures);
        if (sum <= all) break;
    }
    for (int i = 0; i < n; i++) {
        uint32_t want = pages_for(monitor[i], pictures), left = all - at - (uint32_t)(n - 1 - i) * least;
        s->part[i].page = at;
        s->part[i].pages = want <= left ? want : least;
        at += s->part[i].pages;
    }
    s->heads = (uint32_t)n;
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    STORE(s->seq, s->seq + 1);
}
