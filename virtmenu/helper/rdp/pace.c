/* Fits the picture to the line: quick and coarser while things move, sharp when they stop.
 *
 * A slow line can't take thirty sharp pictures in a second. If they were sent all the same, they would pile up on the way, and the person would see their mouse click seconds later.
 * So the time that a picture takes until the viewer has shown it is measured. The shortest one is the length of the way itself, which nobody can change. What comes on top of
 * that is the queue. How much gets through in a second is known from the same answers. So a picture that would take too long is made coarser before it goes out. When the queue grows all the same, the next pictures get coarser, and when it is gone, they get finer again. Which squares went out coarse is noted, and they
 * go out once more, sharp, as soon as there is room.
 *
 * Only the thread of the one viewer uses most of this. The others read or write single numbers. */
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "pace.h"

enum {
    LEVELS = 5,
    SLOW = 90, QUICK = 30,                      /* milliseconds of queue: above the first it gets coarser, below the second finer */
    REST = 1000,                                /* so long the line has to be quick before it gets finer, or it would swing to and fro */
    FORGET = 15000,                             /* the shortest way is measured anew after this, because the way can change */
    NOTES = 64,
    ROOM = 150, ROOM_SHARP = 100,               /* milliseconds that one picture may take on the line, and one with squares that only get sharp */
    AT_ONCE = 200                               /* so many squares get sharp in one picture at most. A screen of 1920 x 1080 has 510 */
};

/* RemoteFX divides a picture into waves, the wide ones first and the finest last. A larger number leaves out more of them. The first line is what FreeRDP always uses.
 * The eye misses the finest waves least, above all while things move. */
static const uint32_t how[LEVELS][PACE_QUANTS] = {
    {6, 6, 6, 6, 7, 7, 8, 8, 8, 9},
    {6, 6, 6, 7, 8, 8, 9, 9, 9, 10},
    {6, 7, 7, 8, 9, 9, 10, 10, 10, 12},
    {7, 8, 8, 9, 10, 10, 11, 12, 12, 13},
    {8, 9, 9, 10, 11, 11, 13, 14, 14, 15}};

static struct { uint32_t frame; int64_t at; uint64_t sum; } notes[NOTES];       /* sum: all bytes up to and with this one */
static uint64_t total, sum_acked;
static int64_t acked_at;
static double rate = 2.5e6;                     /* bytes per second that get through. It begins as a middling line, and the first answers correct it */
static double each[LEVELS] = {3500, 2600, 1700, 1000, 600};       /* bytes of a square at each level. Text and photos take more, plain areas less, so it is measured */
static int used;
static volatile int level, calm = 1;
static int64_t way = -1, way_at, changed_at, slow_at;
static uint32_t newest, last_acked;
static uint8_t *coarse;                         /* for each square, whether it is coarse over there, or has never been sent */
static uint32_t squares, budget;
static volatile uint32_t left;
static volatile int renew;

static int64_t now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000;
}

/* queue: how long a picture had to wait. */
static void judge(int64_t queue) {
    int64_t t = now();
    if (queue > QUICK)
        slow_at = t;
    /* What was changed shows only after a whole way there and back, so that is waited for */
    if (queue > SLOW && level < LEVELS - 1 && t - changed_at > way + 60)
        level++, changed_at = t;
    else if (level && t - slow_at > REST && t - changed_at > REST)
        level--, changed_at = t;
}

void pace_sent(uint32_t frame, size_t bytes, uint32_t count) {
    total += bytes;
    notes[frame % NOTES].frame = frame;
    notes[frame % NOTES].at = now();
    notes[frame % NOTES].sum = total;
    newest = frame;
    if (count >= 8)                             /* a few squares say little */
        each[used] += ((double)bytes / count - each[used]) * 0.3;
    /* The oldest picture that is still on its way tells of a queue before the viewer does */
    uint32_t oldest = last_acked + 1;
    if (way >= 0 && oldest < newest && notes[oldest % NOTES].frame == oldest)
        judge(now() - notes[oldest % NOTES].at - way);
}

void pace_acked(uint32_t frame) {
    last_acked = frame;
    if (notes[frame % NOTES].frame != frame || !notes[frame % NOTES].at)
        return;
    int64_t t = now(), sent = notes[frame % NOTES].at, took = t - sent;
    uint64_t sum = notes[frame % NOTES].sum;
    /* The speed of the line shows only while it is busy: this picture was on its way already when the one before it arrived, or it took clearly longer than the way */
    int64_t busy = sent < acked_at ? t - acked_at : way >= 0 && took > way + 40 ? took - way : 0;
    if (busy >= 5 && sum > sum_acked + 4000)
        rate += ((double)(sum - sum_acked) * 1000 / (double)busy - rate) * 0.3;
    sum_acked = sum, acked_at = t;
    if (way < 0 || took <= way || t - way_at > FORGET)
        way = took, way_at = t;
    judge(took - way);
}

/* As many as the way holds at 30 pictures per second, and a few more, because the viewer needs some time as well. Fewer would leave the line empty now and then, which is
 * what makes VNC slow over a long way.
 * But when more bytes are on their way than the line takes in the time for one picture, the next one waits for an answer. What changes meanwhile comes with it. */
uint32_t pace_ahead(void) {
    if (way >= 0 && (double)(total - sum_acked) * 1000 > rate * (double)(way + ROOM))
        return 1;
    int64_t n = way < 0 ? 4 : way * 30 / 1000 + 3;
    return (uint32_t)(n > NOTES / 2 ? NOTES / 2 : n);
}

void pace_quants(uint32_t *quants, uint32_t count) {
    /* The coarsest that is needed: for what is coming now, and while things move, for what has piled up */
    int l = calm ? 0 : level;
    while (l < LEVELS - 1 && count * each[l] * 1000 > rate * ROOM)
        l++;
    used = l;
    memcpy(quants, how[l], sizeof how[0]);
}

uint32_t pace_budget(void) {
    double n = level && !calm ? 0 : rate * ROOM_SHARP / 1000 / each[0] / (calm ? 1 : 6);
    return budget = n > AT_ONCE ? AT_ONCE : (uint32_t)n + (calm ? 1 : 0);
}

static int room(uint32_t all) {
    if (all == squares && !renew)
        return coarse != NULL;
    free(coarse);
    coarse = malloc(all ? all : 1), squares = all, renew = 0;
    if (coarse)                                 /* nothing is there yet, which is as good as coarse */
        memset(coarse, 1, all), left = all;
    return coarse != NULL;
}

int pace_again(uint32_t square, uint32_t all) {
    if (!room(all) || square >= all || !coarse[square] || !budget)
        return 0;
    budget--;
    return 1;
}

void pace_done(uint32_t square, uint32_t all) {
    if (!room(all) || square >= all)
        return;
    uint8_t is = used > 0;
    left += (uint32_t)is - coarse[square];
    coarse[square] = is;
}

void pace_calm(int is) { calm = is; }
void pace_new(void) { renew = 1; }
/* Also before the first square has gone out. FreeRDP drops a picture that comes before the viewer is ready for it, and when nothing moves there, no other one would come */
int pace_unsharp(void) { return left > 0 || renew || !squares; }
