/* Works out where the VM's monitors go on its desktop so that they stand to each other like the monitors of the computer that shows them.
 *
 * The places cannot simply be copied. A monitor of the VM can be larger or smaller than the one that shows it, and then there would be gaps or
 * overlaps, which no desktop accepts. So only the way they touch is taken over: which edge, and how far along it. */
#include <math.h>
#include "desk.h"

/* How far b is from a on each side: right, left, below, above. Below zero: not on that side. */
static int side_of(const struct desk_part *a, const struct desk_part *b, double *gap)
{
    const double away[] = {b->x - (a->x + a->w), a->x - (b->x + b->w), b->y - (a->y + a->h), a->y - (b->y + b->h)};
    int side = 0;
    for (int i = 1; i < 4; i++) if (away[i] > away[side]) side = i;
    *gap = away[side] > 0 ? away[side] : 0;
    return side;
}

/* How long the edge is that the two share, or how far apart they are along it, below zero. */
static double shared(const struct desk_part *a, const struct desk_part *b, int side)
{
    return side < 2 ? fmin(a->y + a->h, b->y + b->h) - fmax(a->y, b->y) : fmin(a->x + a->w, b->x + b->w) - fmax(a->x, b->x);
}

/* The same step along an edge for monitors of other sizes. from, long_a, long_b: there. to_a, to_b: how long the two edges are here. At least one
 * pixel stays shared, because GNOME and Windows want monitors that touch, and a corner alone is not enough for that. */
static double along(double from, double long_a, double long_b, double to_a, double to_b)
{
    double at = from >= 0 ? from * to_a / long_a : from * to_b / long_b;
    return round(fmax(1 - to_b, fmin(at, to_a - 1)));
}

/* Puts one beside another that has its place, and moves it on in the same direction while it covers a third one. */
static void put_beside(struct desk_part *p, int n, const struct desk_part *a, struct desk_part *b, int side)
{
    if (side < 2) {
        b->at_x = side ? a->at_x - b->wide : a->at_x + a->wide;
        b->at_y = a->at_y + along(b->y - a->y, a->h, b->h, a->high, b->high);
    } else {
        b->at_y = side == 3 ? a->at_y - b->high : a->at_y + a->high;
        b->at_x = a->at_x + along(b->x - a->x, a->w, b->w, a->wide, b->wide);
    }
    for (int i = 0; i < n; i++) {
        const struct desk_part *c = &p[i];
        if (!c->done || c->at_x >= b->at_x + b->wide || b->at_x >= c->at_x + c->wide || c->at_y >= b->at_y + b->high || b->at_y >= c->at_y + c->high) continue;
        switch (side) {
        case 0: b->at_x = c->at_x + c->wide; break;
        case 1: b->at_x = c->at_x - b->wide; break;
        case 2: b->at_y = c->at_y + c->high; break;
        default: b->at_y = c->at_y - b->high;
        }
        i = -1;                                     /* it may cover one now that was clear before */
    }
    b->done = 1;
}

/* p: x, y, w, h: a monitor of that computer. w is 0 for a monitor of the VM that shows on none. wide, high: the VM's monitor. Sets at_x, at_y. */
void desk_lay_out(struct desk_part *p, int n)
{
    int first = -1, last = -1;
    for (int i = 0; i < n; i++) {
        p[i].done = 0;
        p[i].at_x = p[i].at_y = 0;
        if (first < 0 && p[i].w > 0 && p[i].h > 0) first = i;
    }
    if (first >= 0) p[first].done = 1;
    for (;;) {                                      /* always the pair that stands closest, and of those the one with the longest shared edge */
        int from = -1, to = -1, side = 0;
        double best = 0, edge = 0, gap;
        for (int i = 0; i < n; i++)
            for (int j = 0; j < n; j++) {
                if (!p[i].done || p[j].done || p[j].w <= 0 || p[j].h <= 0) continue;
                int s = side_of(&p[i], &p[j], &gap);
                double e = shared(&p[i], &p[j], s);
                if (from < 0 || gap < best || (gap == best && e > edge)) { from = i; to = j; side = s; best = gap; edge = e; }
            }
        if (from < 0) break;
        put_beside(p, n, &p[from], &p[to], side);
    }
    for (int i = 0; i < n; i++) if (p[i].done && (last < 0 || p[i].at_x + p[i].wide > p[last].at_x + p[last].wide)) last = i;
    for (int i = 0; i < n; i++) {                   /* those that show nowhere: out of the way, at the right end */
        if (p[i].done) continue;
        if (last >= 0) { p[i].at_x = p[last].at_x + p[last].wide; p[i].at_y = p[last].at_y; }
        p[i].done = 1;
        last = i;
    }
}
