#pragma once                                    /* the still pictures need show.h besides stills.h, and both bring this along */
#include <stddef.h>
#include <stdio.h>
#include "picture.h"
#include "version.h"
#ifdef _WIN32
void note(const char *format, ...) __attribute__((format(gnu_printf, 1, 2)));     /* to the log file, and to the window once there is memory */
#else
void note(const char *format, ...) __attribute__((format(printf, 1, 2)));
#endif
void note_memory(struct pic *memory);
int run_capture(void *memory, size_t size);         /* does not return while things work */
int newer_than_us(FILE *program);
uint32_t private_address(const uint8_t card[5], uint32_t net);    /* of a network card that ends inside the computer, or 0 */
/* The window is .1 on the network of the card. */
#ifdef _WIN32
#define WINDOW_OF(me) (PIC_LINK_NET | 1)
#else
#define WINDOW_OF(me) (((me) & 0xffffff00u) | 1)
#endif
uint32_t my_address(void);                          /* on the private network, or 0 */
#ifdef _WIN32
uintptr_t dial(uint32_t from, uint32_t to, uint16_t port);    /* a connection over that card only */
#else
int dial(uint32_t from, uint32_t to, uint16_t port);          /* a connection over that card only */
#endif
int run_stills(void);                               /* does not return */
int run_show(void);                                 /* the same, for monitors that are lent, see show.h */
int link_possible(void);                            /* is there a private network card? */
void *open_link(int head, size_t *size);            /* memory whose contents are sent to the window. head: the monitor, 0 for the first */
void *open_link_memory(void);                       /* the first one's, or NULL */
void want_link(int head, int on);                   /* does the window want this monitor now? The first is always wanted */
void split_memory(struct pic *whole, size_t size, const uint32_t (*monitor)[2], int n);   /* give each monitor its part. n: 0 for no parts */
