/* How much of the picture goes out at a time, see pace.c. rdp.c and the few changed lines in FreeRDP (freerdp.patch) use it. */
#ifndef PACE_H
#define PACE_H
#include <stddef.h>
#include <stdint.h>
enum { PACE_QUANTS = 10 };                      /* the numbers that say how coarse RemoteFX makes a picture */
void pace_sent(uint32_t frame, size_t bytes, uint32_t count);    /* a picture of so many squares has gone out */
void pace_acked(uint32_t frame);                /* the viewer has shown it */
uint32_t pace_ahead(void);                      /* so many pictures may be on their way at once */
uint32_t pace_budget(void);                     /* before the squares are chosen: how many may go out again. Returns that, too */
void pace_quants(uint32_t *quants, uint32_t count);              /* fills in how coarse the next picture is, which has so many squares */
int pace_again(uint32_t square, uint32_t all);  /* whether this unchanged square goes out again, because it is still coarse over there */
void pace_done(uint32_t square, uint32_t all);  /* this square goes out in the next picture */
void pace_calm(int calm);                       /* whether anything moves now */
int pace_unsharp(void);                         /* whether some squares are still coarse or missing over there */
void pace_new(void);                            /* the screen has another size now, so nothing of it is over there */
#endif
